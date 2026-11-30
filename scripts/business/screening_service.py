"""
选股服务 (Business 层)。

提供选股筛选的业务逻辑，与 CLI 层解耦。

拆分说明（v2.3.0）：
- screening_service.py: 核心服务类 ScreeningService + 上下文 dataclass + 辅助函数 + 因子计算
- screening_pipeline.py: 管线编排（run_screening, analyze_code, analyze_code_phase1）
- universe_loader.py: 股票池加载（load_universe, load_full_market_universe, pre_screen_quotes, apply_portfolio_constraints）

所有公开 API 的导入路径保持不变（通过本文件 re-export）。
"""

import logging
from typing import List, Dict, Any, Optional

from common import (
    board_type,
    board_exact_limit_pct,
    get_shared_executor,
    normalize_finance_code,
    normalize_quote_code,
    to_float,
)
from common.exceptions import ValidationError
from common.validators import validate_code
from data import get_quotes, get_kline, get_finance
from data.helpers import (
    fetch_finance_first,
)
from classifier import infer_industry
from strategies import (
    chip_score_static,
    get_strategy,
    strategy_exists,
)
from strategies.factors.registry import (
    compute_all_factors,
    compute_phase_factors,
    get_factor_keys,
)
from dataclasses import dataclass, field

from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)


def _limit(key: str, default):
    """读取 limits.yaml 中的阈值；无 config 时回退到硬编码默认。"""
    from config.loader import safe_get

    return safe_get("limits.yaml", key, default)


def _board_limit(board: str) -> float:
    """获取板块精确涨跌停限制（%）。

    涨跌停硬过滤必须用精确阈值（主板 10.0、创业板/科创板 20.0、北交所 30.0），
    而非预警宽松阈值（低 0.5%），否则会误排除 9.5%-9.99% 仍可交易的股票。
    """
    return board_exact_limit_pct(board)


def _min_survival_cap(board: str) -> float:
    """获取板块最低生存市值（亿），低于此视为退市风险。
    2026更新：注册制退市常态化，提高阈值。"""
    return _limit(
        f"min_survival_cap.{board}",
        {
            "主板": 5,
            "创业板": 3,
            "科创板": 3,
            "北交所": 2,
        }.get(board, 5),
    )


def _goodwill_threshold() -> float:
    return _limit("goodwill_ratio_warning", 30)


def _pledge_threshold() -> float:
    return _limit("pledge_ratio_warning", 70)


# _st_prefixes() 已删除，ST 检测统一使用 data.pool.is_st


@dataclass
class AnalyzeContext:
    """_analyze_stock 的参数封装。"""

    code: str
    quote: dict
    fin_records: list
    strategy: str
    filters: dict
    kline_bars: list | None = None
    phase1: bool = False
    regime: str = "neutral"
    no_chip: bool = False


@dataclass
class ResultRowContext:
    """build_result_row 的参数封装。"""

    code: str
    quote_dict: dict
    fin: dict
    features: dict
    industry: str
    total: float
    parts: dict
    rejected: list
    # P1（2026-11-27 审查 §4.9）：硬过滤软警告必须在入选行可见。
    # 财务过期时 EPS<0/商誉超阈/质押超阈按设计降级为 warnings 而非 rejected，
    # 但原 ResultRowContext 没有 warnings 字段，只有 rejected 早退分支带 warnings
    # → 入选行的软警告被静默丢弃（等价于静默放弃硬过滤条件）。
    # 缺省空列表保持向后兼容（不输出 None）。
    warnings: list = field(default_factory=list)


def compute_features(code: str, bars=None) -> dict:
    """计算技术指标特征（模块级函数，供 screener.py 等外部复用）。

    v2.4.1: 统一委托给 technical.pipeline.compute_indicators()，消除双份实现（T12）。

    Args:
        code: 股票代码（带 sh/sz 前缀）
        bars: 预取的 KlineBar 列表（可选，为 None 时自动获取）
    Returns:
        技术指标 dict：trend/ret20/ma10/ma20/volume_ratio/macd_signal/rsi/rsi_signal/vol_price_signal/closes
    """
    from technical.pipeline import compute_indicators

    if bars is None:
        from data import get_kline

        bars = get_kline(code, scale=240, datalen=240)

    result = compute_indicators(bars, code=code)

    # 补齐 compute_indicators 在数据不足时省略的字段，保持下游兼容
    result.setdefault("ma10", 0)
    result.setdefault("ma20", 0)
    result.setdefault("volume_ratio", 1.0)
    result.setdefault("rsi_signal", 0)

    return result


class ScreeningService:
    """选股服务。"""

    def __init__(self):
        self.default_strategy = "balanced"

    def screen(
        self,
        codes: List[str],
        strategy: str = "balanced",
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        选股筛选。

        Args:
            codes: 股票代码列表
            strategy: 策略名称
            filters: 筛选条件

        Returns:
            筛选结果列表
        """
        filters = filters or {}

        # 验证策略（走锁内 API 而非直读 STRATEGIES）
        if not strategy_exists(strategy):
            logger.warning(f"未知策略 {strategy}，使用默认策略")
            strategy = self.default_strategy

        # 标准化代码
        normalized_codes = []
        for c in codes:
            try:
                if validate_code(c):
                    normalized_codes.append(normalize_quote_code(c))
            except ValidationError:
                logger.warning(f"跳过无效代码: {c}")

        if not normalized_codes:
            return []

        # 获取行情数据
        quotes = get_quotes(normalized_codes)
        # quote.code 是纯数字（如 "600519"），normalized_codes 带 sh/sz 前缀
        # 用 normalize_quote_code 做反向映射，保证 lookup 命中
        quote_map = {normalize_quote_code(q.code): q for q in quotes}

        # 预获取财务数据和K线数据（并行）
        fin_cache = self._prefetch_finance(normalized_codes)
        kline_cache = self._prefetch_kline(normalized_codes)

        # 分析每只股票
        results = []
        for code in normalized_codes:
            quote = quote_map.get(code)
            if not quote:
                continue

            try:
                stock_result = self._analyze_stock(
                    AnalyzeContext(
                        code=code,
                        quote=quote,
                        fin_records=fin_cache.get(code, []),
                        strategy=strategy,
                        filters=filters,
                        kline_bars=kline_cache.get(code),
                    )
                )
                if stock_result:
                    results.append(stock_result)
            except Exception as e:
                logger.warning(f"分析失败 {code}: {e}")
                continue

        # 排序
        results.sort(key=lambda r: r.get("score", 0), reverse=True)

        return results

    def _prefetch_finance(self, codes: List[str]) -> Dict[str, List[dict]]:
        """预获取财务数据。"""
        from common import parallel_fetch_dict

        def fetch_one(code):
            try:
                # 解构 (records, meta) tuple
                records, _meta = get_finance(normalize_finance_code(code))
                return [r.to_dict() for r in records]
            except Exception as e:
                logger.warning("获取财务数据失败 %s: %s", code, e)
                return []

        return parallel_fetch_dict(codes, fetch_one, label="finance")

    def _prefetch_kline(self, codes: List[str], scale: int = 240, datalen: int = 240) -> Dict[str, list]:
        """预获取K线数据（并行）。"""
        from common import parallel_fetch_dict

        def fetch_one(code):
            try:
                bars = get_kline(code, scale=scale, datalen=datalen)
                return bars
            except Exception as e:
                logger.warning("获取K线失败 %s: %s", code, e)
                return []

        return parallel_fetch_dict(codes, fetch_one, label="kline")

    def _analyze_stock(self, ctx: AnalyzeContext) -> Optional[Dict[str, Any]]:
        """分析单只股票。

        Args:
            ctx: 分析上下文（code, quote, fin_records, strategy, filters,
                 kline_bars, phase1, regime, no_chip）
        """
        quote_dict = ctx.quote.to_dict() if hasattr(ctx.quote, "to_dict") else ctx.quote
        fin = ctx.fin_records[0] if ctx.fin_records else {}

        # 行业分类
        industry = infer_industry(
            quote_dict.get("name", ""),
            ctx.code,
            fetcher_industry=quote_dict.get("industry", ""),
        )

        # 硬过滤
        rejected, filter_warnings = self._hard_filter(quote_dict, fin, ctx.filters, code=ctx.code)
        if rejected:
            return {
                "code": ctx.code,
                "name": quote_dict.get("name", ""),
                "score": 0,
                "rejected": rejected,
                "warnings": filter_warnings,
            }

        # 计算因子得分（传入策略权重，跳过权重为 0 的因子）
        features = self._compute_features(ctx.code, ctx.kline_bars)
        parts = compute_factor_parts(fin, quote_dict, features, industry, weights=get_strategy(ctx.strategy))
        if ctx.no_chip:
            parts["chip"] = 50
        # 情绪参考列（v1.26 阶段 1）：权重 0 不影响评分，只作参考
        attach_sentiment_reference(parts, ctx.code)

        # 两阶段策略：Stage 1 硬条件过滤（review#2）
        # 走锁内 API 而非直读 STRATEGIES
        if ctx.phase1 and get_strategy(ctx.strategy).get("two_stage"):
            from strategies.filters.turning_point import turning_point_filter

            pass_, reason = turning_point_filter(quote_dict, fin, features)
            if not pass_:
                rejected = list(rejected) + [f"未通过拐点过滤: {reason}"]
                return build_result_row(
                    ResultRowContext(
                        code=ctx.code,
                        quote_dict=quote_dict,
                        fin=fin,
                        features=features,
                        industry=industry,
                        total=0,
                        parts=parts,
                        rejected=rejected,
                        # P1：phase1 硬过滤的软警告同样透传，不随入选/剔除丢失
                        warnings=filter_warnings,
                    )
                )

        total = compute_weighted_score(parts, ctx.strategy, regime=ctx.regime)
        return build_result_row(
            ResultRowContext(
                code=ctx.code,
                quote_dict=quote_dict,
                fin=fin,
                features=features,
                industry=industry,
                total=total,
                parts=parts,
                rejected=[],
                # P1（2026-11-27 审查 §4.9）：正常入选行也必须带出硬过滤软警告，
                # 否则"财务过期降级为警告"在结果里完全不可见。
                warnings=filter_warnings,
            )
        )

    @staticmethod
    def _vol_price_signal_desc(signal: int) -> str:
        return "配合" if signal > 0 else "背离" if signal < 0 else "中性"

    @staticmethod
    def _compute_features(code: str, bars=None) -> dict:
        """计算技术指标特征（委托给模块级 compute_features）。"""
        return compute_features(code, bars=bars)

    # [review P3] code 由 AnalyzeContext 显式传入（quote 可能无 code），
    # 用于财务时效校验按板块差异化 deadline；默认 "" 保持直接调用兼容。
    def _hard_filter(self, quote: dict, fin: dict, filters: dict, code: str = "") -> tuple:
        """硬过滤。

        Args:
            quote: 行情 dict（含 total_cap/amount/change_pct/code/name）
            fin: 财务 dict（兼容标准化字段名与东财原始字段名）
            filters: 筛选条件 dict，支持：
                - min_amount (float, 万元): 最低成交额
                - min_cap (float, 亿): 最低市值
                - filter_loss (bool): 是否过滤亏损股（默认 True）
                - exclude_loss (bool): 附加排除 EPS<=0（需显式设置）
                - pledge_warning (bool): 质押率过高仅预警（默认 False）

        Returns:
            (reasons, warnings) 元组：reasons 非空表示硬拒绝，
            warnings 为软警告（不应导致拒绝）。分离避免 warning 误拒。
        """
        reasons = []
        warnings = []
        name = quote.get("name", "")
        code = code or quote.get("code", "")  # [review P3] 优先使用上下文传入的 code
        bd = board_type(code)
        eps = to_float(fin.get("eps", fin.get("EPSJB")))

        # (#2) 财务数据时效性校验：report_date 过期时将财务硬过滤降级为软警告
        fin_stale = False
        try:
            from business.finance_freshness import check_finance_freshness

            # [review P3] 传 code 才能按板块差异化披露 deadline 判定过期
            fin_stale, stale_msg = check_finance_freshness(fin, code=code)
            if fin_stale:
                warnings.append(f"{stale_msg}(财务硬过滤降级为警告)")
        except Exception as e:
            # v1.16.0 MEDIUM
            from common.exceptions import log_silent_fallback

            log_silent_fallback(
                location="business.screening_service.check_freshness",
                exception=e,
                fallback_reason="财务时效校验失败 → 不阻断过滤，但放弃时效保证",
            )
            pass  # 时效校验失败不阻断过滤

        # 退市风险：市值过小（提高阈值，注册制后退市常态化）
        min_survival_cap = _min_survival_cap(bd)
        if 0 < to_float(quote.get("total_cap")) < min_survival_cap:
            reasons.append(f"市值<{min_survival_cap}亿(退市风险)")

        # ST 检测 + 财务类退市风险预警
        # 统一使用 data.pool.is_st（子串匹配，与 pool 层一致），
        # 避免 startswith(["ST","*ST"]) 漏判 S*ST 等变体。
        from data.pool import is_st

        is_st_flag = is_st(name)
        if is_st_flag:
            reasons.append("ST风险")
        else:
            # 财务类退市风险预警（2026新增）：营收<1亿+净利润为负+审计意见非标
            # FinanceRecord 暂无营收绝对值字段（只有 revenue_yoy 同比%），
            # 原读 fin.get("revenue", TOTALOPERATEREVE) 永远为 0，预警永不触发，
            # 形成虚假安全感。改为基于 revenue_yoy 异常下滑的近似预警：
            # 营收同比大幅下滑（<-30%）+ 亏损，提示退市风险。
            revenue_yoy = to_float(fin.get("revenue_yoy", fin.get("TOTALOPERATEREVETZ", 0)))
            if eps < 0 and revenue_yoy < -30:
                warnings.append("营收大幅下滑+亏损(退市风险警示)")

        # 亏损过滤（改为可配置，默认过滤）
        # (#2) 财务数据过期时降级为软警告，避免基于过时 EPS 误伤
        filter_loss = filters.get("filter_loss", True)
        if filter_loss and eps < 0:
            if fin_stale:
                warnings.append("EPS<0(亏损,财务数据过期降级)")
            else:
                reasons.append("EPS<0(亏损)")

        # 商誉减值风险（无数据时跳过）
        # (#2) 财务数据过期时降级为软警告
        goodwill_ratio = to_float(fin.get("goodwill_ratio", fin.get("GOODWILL_RATIO", 0)))
        # [review P1-22] 文案显示的是阈值，不是实际值（goodwill=45 时真实阈值是 30）
        if goodwill_ratio > _goodwill_threshold():
            if fin_stale:
                warnings.append(f"商誉/总资产>{_goodwill_threshold():.0f}%(减值风险,财务数据过期降级)")
            else:
                reasons.append(f"商誉/总资产>{_goodwill_threshold():.0f}%(减值风险)")

        # 股权质押率过高（降为预警而非硬过滤，2026更新）
        # (#2) 财务数据过期时降级为软警告
        pledge_ratio = to_float(fin.get("pledge_ratio", fin.get("PLEDGE_RATIO", 0)))
        pledge_as_warning = filters.get("pledge_warning", False)
        # [review P1-22] 同上：展示 _pledge_threshold() 而非实际质押率
        if pledge_ratio > _pledge_threshold():
            if pledge_as_warning or fin_stale:
                warnings.append(f"质押率>{_pledge_threshold():.0f}%(偏高)")
            else:
                reasons.append(f"质押率>{_pledge_threshold():.0f}%(爆仓风险)")

        # 板块差异化阈值
        base_min_amount = filters.get("min_amount", 5000)
        base_min_cap = filters.get("min_cap", 40)
        # v1.x: --no-board-strict 时（板块模式默认）整体放宽容差，
        # 避免主题池 20 只被硬过滤砍剩 2 只。
        board_relax = filters.get("board_relax", False)
        relax = 0.7 if board_relax else 1.0
        board_min_amount = {
            "主板": base_min_amount,
            "创业板": _limit("min_amount.创业板", int(base_min_amount * 0.7 * relax)),
            "科创板": _limit("min_amount.科创板", int(base_min_amount * 0.7 * relax)),
            "北交所": _limit("min_amount.北交所", int(base_min_amount * 1.5 * relax)),
        }
        board_min_cap = {
            "主板": base_min_cap,
            "创业板": _limit("min_total_cap.创业板", int(base_min_cap * 0.6 * relax)),
            "科创板": _limit("min_total_cap.科创板", int(base_min_cap * 0.6 * relax)),
            "北交所": _limit("min_total_cap.北交所", int(base_min_cap * 0.4 * relax)),
        }
        min_amt = board_min_amount.get(bd, base_min_amount)
        min_cap = board_min_cap.get(bd, base_min_cap)

        if to_float(quote.get("amount")) / 10000 < min_amt:
            label = f"成交额<{min_amt:.0f}万"
            if bd != "主板":
                label += f"({bd}阈值)"
            reasons.append(label)
        if to_float(quote.get("total_cap")) < min_cap:
            label = f"市值<{min_cap:.0f}亿"
            if bd != "主板":
                label += f"({bd}阈值)"
            reasons.append(label)

        # (#3) 涨跌停过滤：区分一字板（无量涨停）与换手板（有量涨停）
        # 一字板 T+1 无法买入 -> 硬过滤；换手板可参与 -> 软警告
        # 跌停一律硬过滤（T+1 无法卖出但买入无意义）
        change_pct = to_float(quote.get("change_pct", 0))
        board_limit = _board_limit(bd)
        if change_pct >= board_limit:
            # 涨停：判定一字板 vs 换手板
            allow_tradable = filters.get("allow_tradable_limit_up", False)
            if allow_tradable:
                try:
                    from data.zt_pool import is_one_word_limit_up

                    if is_one_word_limit_up(code):
                        reasons.append("一字涨停(无量,无法买入)")
                    else:
                        warnings.append("涨停(有量,可参与)")
                except Exception as e:
                    # v1.16.0 MEDIUM
                    from common.exceptions import log_silent_fallback

                    log_silent_fallback(
                        location="business.screening_service.zt_filter",
                        exception=e,
                        fallback_reason="zt_pool 不可用 → 回退硬过滤（可能掩盖真实涨跌停）",
                    )
                    # zt_pool 不可用时回退硬过滤
                    reasons.append("涨跌停限制")
            else:
                reasons.append("涨跌停限制")
        elif change_pct <= -board_limit:
            reasons.append("涨跌停限制")

        # 排除亏损（来自 filters）
        # (#2) 财务数据过期时降级为软警告
        if filters.get("exclude_loss") and eps <= 0:
            if fin_stale:
                warnings.append("EPS<=0(财务数据过期降级)")
            else:
                reasons.append("EPS<=0")

        # 返回 (reasons, warnings) 元组，warnings 不导致拒绝
        return reasons, warnings


def compute_factor_parts(fin, quote_dict, features, industry, weights=None):
    """计算所有因子得分（自动发现已注册因子）。

    Args:
        weights: 策略权重 dict。传入时权重为 0 的因子跳过计算，
                 None 时全量计算（向后兼容）。
    """
    code = quote_dict.get("code", "")
    return compute_all_factors(fin, quote_dict, features, industry, code, weights)


# 两阶段管线：
# Phase 1（轻量快速筛选）：仅算不依赖 K 线的因子
#   quality / valuation / liquidity / chip(static)
# Phase 2（精准评分）：在 Phase 1 Top N×3 上补 K 线依赖因子
#   momentum / volatility / dividend
PHASE1_FACTORS = ("quality", "valuation", "liquidity", "chip")
PHASE2_FACTORS = ("momentum", "volatility", "dividend")


def compute_phase1_parts(fin, quote_dict, industry: str, weights=None) -> dict:
    """Phase 1：算 quality/valuation/liquidity/chip（不依赖 K 线）。

    适用于全市场 5000 只初筛，3-5 秒内完成。
    chip 使用静态评分（仅股东户数变化率，零网络开销）。

    Args:
        weights: 策略权重 dict。传入时权重为 0 的因子跳过计算。
    """
    code = quote_dict.get("code", "")
    parts = compute_phase_factors(1, fin, quote_dict, {}, industry, code, weights=weights)
    # Phase 1 chip 使用静态评分
    parts["chip"] = chip_score_static(code)
    return parts


def compute_phase2_parts(features: dict, quote_dict: dict, fin: dict, industry: str) -> dict:
    """Phase 2：算 momentum/volatility/dividend（依赖 K 线）。

    仅对 Phase 1 Top N×3 候选调用，节省 K 线获取量。
    chip 在 Phase 1 已用静态评分，Phase 2 不重复计算。
    """
    code = quote_dict.get("code", "")
    # Phase 2 跳过 chip 因子（chip 注册为 phase=2 但 Phase 1 已用静态评分）。
    # 避免 compute_phase_factors 执行 chip_score_dynamic（3 次网络请求）后又被 pop 丢弃。
    parts = compute_phase_factors(2, fin, quote_dict, features, industry, code, exclude={"chip"})
    return parts


def compute_weighted_score(parts, strategy, regime=None):
    """按策略权重加权求和，支持 market regime overlay。

    Args:
        parts: 6 因子分 dict
        strategy: 策略名
        regime: 可选 RegimeState 枚举（bull/bear/range/panic）。
                None 时不应用 overlay。
    """
    weights = get_strategy(strategy)
    if regime is not None:
        from strategies.regime import compute_overlay_weights

        weights = compute_overlay_weights(weights, regime)

    # 检查 key 不匹配：parts 有但 weights 没有，或反之
    all_keys = (set(parts) | set(weights)) - {"label", "two_stage"}
    part_keys = set(parts) - {"label", "two_stage"}
    weight_keys = set(weights) - {"label", "two_stage"}
    missing_weights = part_keys - weight_keys
    missing_parts = weight_keys - part_keys
    if missing_weights or missing_parts:
        import logging

        logger = logging.getLogger(__name__)
        if missing_weights:
            logger.debug(
                "compute_weighted_score: 因子 %s 有分数但无权重（策略 %s），按零贡献处理",
                missing_weights,
                strategy,
            )
        if missing_parts:
            logger.debug(
                "compute_weighted_score: 因子 %s 有权重但无分数（策略 %s），按中性50处理",
                missing_parts,
                strategy,
            )

    # 缺失因子使用 50（中性值）而非 0，避免因数据缺失严重拉低综合评分
    # （None 也视为缺失——因子不可得时值为 None，与 key 不存在等价）
    total_score = 0.0
    for k in all_keys:
        v = parts.get(k)
        if v is None:
            v = 50
        total_score += v * weights.get(k, 0)
    return total_score


def normalize_factors_batch(
    parts_list: List[Dict[str, float]],
) -> List[Dict[str, float]]:
    """对一批股票因子做 cross-sectional 分位数归一化。

    v2.x (#8) 全量替换为分位数归一化：
    - 大样本（>=30）：将每个因子的原始值在全截面上排百分位，直接映射到 [0, 100]
      此方法不依赖分布假设，保证各因子评分在截面上均匀分散，最大化区分度
    - 小样本（<30）：降级回 MAD（中位数绝对离差）标准化
      MAD = median(|x - median|)，稳健不受极值影响
      normed = 50 + (x - median) / (1.4826 * MAD) * 15

    解决问题：Z-score 的均值/标准差受极值影响，在 5000 只股票截面上
    个别财务异常股会压缩大多数股票的分差，导致区分度不足。

    缺失值处理（v1.24.0）：缺 key 或值为 None（dividend/dcf/cyclical 数据
    不足时因子返回 None）不参与分布统计，归一化后统一填中性 50——与
    compute_weighted_score 的缺失兜底口径一致，避免缺值股被排到最低分位。

    Args:
        parts_list: 候选股因子 dict 列表

    Returns:
        归一化后的因子 dict 列表（顺序与输入对应）
    """
    if not parts_list:
        return parts_list
    # 单股时无 cross-sectional 信息可计算，跳过归一化
    if len(parts_list) < 2:
        return [dict(p) for p in parts_list]
    import statistics

    keys = get_factor_keys()  # 从注册表自动获取
    n = len(parts_list)
    use_quantile = n >= 30  # 大样本用分位数，小样本用 MAD

    # 缺失值（缺 key 或值为 None，如 dividend/dcf 数据不足时因子返回 None）
    # 不参与分布统计，归一化后填中性 50 —— 与 compute_weighted_score 的
    # "缺失因子按 50 处理"口径一致，避免缺值股被排到最低分位。
    factor_values = {k: [p[k] for p in parts_list if p.get(k) is not None] for k in keys}

    if use_quantile:
        # 分位数归一化：rank / (m+1) * 100，m 为该因子非缺失样本数
        # 使用平均排名处理 ties
        factor_ranks = {}
        for k in keys:
            pairs = [(i, p[k]) for i, p in enumerate(parts_list) if p.get(k) is not None]
            m = len(pairs)
            if m == 0:
                factor_ranks[k] = {}
                continue
            # 排序后建立 value -> rank 映射（ties 取平均排名）
            sorted_pairs = sorted(pairs, key=lambda x: x[1])
            ranks = {}
            i = 0
            while i < m:
                j = i
                # 找到所有相同值的索引
                while j + 1 < m and sorted_pairs[j + 1][1] == sorted_pairs[i][1]:
                    j += 1
                # 平均排名（1-based）
                avg_rank = (i + 1 + j + 1) / 2
                for idx in range(i, j + 1):
                    ranks[sorted_pairs[idx][0]] = avg_rank
                i = j + 1
            factor_ranks[k] = ranks

        out = []
        for idx, p in enumerate(parts_list):
            normed = dict(p)
            for k in keys:
                if idx in factor_ranks[k]:
                    # rank / (m+1) * 100 -> [0, 100] 范围
                    m = len(factor_ranks[k])
                    normed[k] = max(0.0, min(100.0, factor_ranks[k][idx] / (m + 1) * 100))
                else:
                    normed[k] = 50.0
            out.append(normed)
        return out

    else:
        # 小样本降级：MAD 标准化（仅基于非缺失值）
        factor_medians: Dict[str, float] = {k: statistics.median(vals) for k, vals in factor_values.items() if vals}
        factor_mads: Dict[str, Optional[float]] = {}
        for k in keys:
            vals = factor_values[k]
            if not vals:
                factor_mads[k] = None
                continue
            med = factor_medians[k]
            mad = statistics.median([abs(v - med) for v in vals])
            factor_mads[k] = mad if mad > 0 else 1.0

        out = []
        for p in parts_list:
            normed = dict(p)
            for k in keys:
                x = p.get(k)
                factor_mad = factor_mads[k]
                if x is None or factor_mad is None:
                    # 缺失或该因子全截面缺失：中性 50
                    normed[k] = 50.0
                    continue
                # MAD 标准化：50 + (x - median) / (1.4826 * MAD) * 15
                z = (x - factor_medians[k]) / (1.4826 * factor_mad)
                normed[k] = max(0.0, min(100.0, 50 + z * 15))
            out.append(normed)
        return out


def compute_weighted_score_with_norm(
    parts_list: List[Dict[str, float]], strategy: str, decorrelate: bool = False
) -> List[float]:
    """对批量因子做归一化后加权求和。

    Args:
        parts_list: 候选股因子 dict 列表
        strategy: 策略名
        decorrelate: 是否启用残差化去相关（默认关闭，减少高共线性因子对
                     打分的过度影响）。仅在样本 >= 3 时生效。

    Returns:
        每只股票的加权得分列表（与输入顺序对应）
    """
    if not parts_list:
        return []
    # 可选残差化去相关（在归一化前执行，消除共线性）
    if decorrelate:
        from strategies.factors.registry import decorrelate_factors

        parts_list = decorrelate_factors(parts_list)
    normed = normalize_factors_batch(parts_list)
    return [compute_weighted_score(p, strategy) for p in normed]


def _factor_out(parts: dict, key: str):
    """因子输出值：缺失（key 不存在或值为 None）保留 None。

    不能用 parts.get(key, 50) 把缺失伪装成 50——50 是**原始值空间**的中性值，
    在分位数归一化里会被当作真实值参与排名（缺值股被排到 50 对应分位而非中性位）。
    保留 None 才能让 normalize_factors_batch 识别为缺失并填中性分位 50。
    """
    v = parts.get(key)
    return None if v is None else round(v, 1)


def attach_sentiment_reference(parts: dict, code: str) -> None:
    """给 parts 补情绪参考值（v1.26 阶段 1）：权重 0 不影响评分，只作参考列。

    此前情绪因子权重为 0 被 compute_factor_parts 跳过，归一化层又按注册表
    全键把缺失填成中性 50——`--show-sentiment` 恒显 50.0 常量列（零信息，
    CHANGELOG 声称的"参考列"实际不存在）。sentiment_score 只读本地快照
    文件（无网络请求）；快照缺失/不在池/异常时保持缺失（None → 渲染 "-"）。
    """
    try:
        from strategies.factors.sentiment import sentiment_score

        parts["sentiment"] = sentiment_score(code)
    except Exception as e:
        log_silent_fallback("screening_service.attach_sentiment_reference", e)
        logger.debug("情绪参考值计算失败 %s: %s", code, e)


def build_result_row(ctx: ResultRowContext):
    """装配标准化结果 dict。"""
    code = ctx.code
    quote_dict = ctx.quote_dict
    fin = ctx.fin
    features = ctx.features
    industry = ctx.industry
    total = ctx.total
    parts = ctx.parts
    rejected = ctx.rejected
    bd = board_type(code)
    row = {
        "code": code,
        "name": quote_dict.get("name", ""),
        "board": bd,
        "industry": industry,
        "score": round(total, 1),
        "price": quote_dict.get("price"),
        "change_pct": quote_dict.get("change_pct"),
        "pe": quote_dict.get("pe"),
        "pb": quote_dict.get("pb"),
        # roe/net_profit_yoy 缺数据时为 None，UI 渲染会显示 "-"
        "roe": fin.get("roe") if fin.get("roe") is not None else "-",
        "profit_growth": (fin.get("net_profit_yoy") if fin.get("net_profit_yoy") is not None else "-"),
        "ret20": round(features.get("ret20", 0), 1),
        "trend": ("上升" if features.get("trend", 0) > 0 else "下降" if features.get("trend", 0) < 0 else "震荡"),
        "rsi": features.get("rsi", 50),
        "rsi_zone": (features.get("rsi_data") or {}).get("zone"),
        "macd_signal": features.get("macd_signal", 0),
        "vol_price": ScreeningService._vol_price_signal_desc(features.get("vol_price_signal", 0)),
        "rejected": rejected,
        # P1（2026-11-27 审查 §4.9）：软警告（财务过期降级的 EPS<0/商誉/质押等）
        # 必须随入选行输出，缺省为 [] 而非 None，消费方无需额外守卫。
        "warnings": list(ctx.warnings or []),
    }
    # 固定展示的 7 个因子（缺失保留 None）
    for key in ("quality", "valuation", "momentum", "liquidity", "volatility", "dividend", "chip"):
        row[key] = _factor_out(parts, key)
    # 其余因子（event/analyst/cyclical 等）也必须带出：它们在策略里有权重，
    # 此前被 build_result_row 丢弃后由调用方 r.get(k, 0) 预填 0，在分位归一化里
    # 被排到最低分位——因子真实区分度被抹平。
    for key, value in parts.items():
        if key not in row:
            row[key] = _factor_out(parts, key)
    return row


# ---------- re-export：保持原有公开 API 导入路径不变 ----------

# 数据 helpers（向后兼容：测试通过 ss.prefetch_* 访问）
from data.helpers import (  # noqa: E402, F401
    prefetch_finance_all,
    prefetch_kline_all,
    fetch_batch_dicts,
)

from business.universe_loader import (  # noqa: E402
    DATA_DIR,
    _BOARD_KEY_MAP,
    load_full_market_universe,
    load_universe,
    pre_screen_quotes,
    apply_portfolio_constraints,
)

from business.screening_pipeline import (  # noqa: E402
    analyze_code,
    analyze_code_phase1,
    run_screening,
)

__all__ = [
    "ScreeningService",
    "AnalyzeContext",
    "ResultRowContext",
    "DATA_DIR",
    "compute_features",
    "compute_factor_parts",
    "compute_weighted_score",
    "normalize_factors_batch",
    "compute_weighted_score_with_norm",
    "build_result_row",
    "analyze_code",
    "analyze_code_phase1",
    "load_universe",
    "load_full_market_universe",
    "pre_screen_quotes",
    "apply_portfolio_constraints",
    "run_screening",
]

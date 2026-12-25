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
import os
import time
from concurrent.futures import TimeoutError as FuturesTimeoutError
from concurrent.futures import as_completed
from datetime import date, timedelta
from typing import TYPE_CHECKING, List, Dict, Any, Optional

from common import (
    board_type,
    board_exact_limit_pct,
    get_shared_executor,
    normalize_finance_code,
    normalize_quote_code,
    to_float,
)
from common.exceptions import DataNotReadyError, ValidationError
from common.industry_taxonomy import canonical_industry
from common.validators import validate_code
from data import get_quotes, get_kline, get_finance
from data.dividend import enrich_finance_with_dividend
from data.helpers import (
    fetch_finance_first,
)
from classifier import infer_industry
from strategies import (
    chip_score_static,
    get_strategy,
    strategy_exists,
)
from strategies.factors.chip import chip_cache_only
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


# ═══════════════════════════════════════════════════════════════
# 收盘后跑批：要求日 K 末根为当日收盘 bar（require_date 接线）
# ═══════════════════════════════════════════════════════════════
#
# 背景（docs/code-review-2026-11-30.md §15.5-2 / reports/audit-data.md P2-7）：
# 日 K 缓存 TTL 1 小时。14:00 跑批写进缓存的当日**半根** bar，15:05 跑批仍命中
# → 收盘价/最高低/成交量缺最后 60 分钟（含 14:57–15:00 集合竞价），却被当完整
# 日 K 打分/回测。数据层 `data.get_kline` 已支持 ``require_date``（命中缓存但末根
# 不符 → 穿透重拉；重拉仍不符 → 抛 ``DataNotReadyError`` 且**不写缓存**），但
# 生产调用方为 0。本模块把该能力接到 screener 的批量/单票取数入口：
#
#   - 触发条件：北京时间当日为交易日且 >= 15:00（收盘后），且取**日 K**（scale=240）；
#   - 盘中（<15:00）/ 非交易日 / 分钟级 K 线不传该参数，行为与修复前完全一致；
#   - 未就绪：有界退避重试（默认 2 次，环境变量可配）后仍失败 → 剔除该票并计入
#     data_warnings（不得静默用旧 bar，也不得让整批崩溃）。
#
# 重试预算（§16.5-5 第五轮，2026-12-01）：15:00–15:30 数据源刷盘/缓存刷新存在
# 分钟级延迟，第四轮的"重试 1 次 / 固定 0.5s"对慢源偏短。改为可配置：
#   - ``STOCK_KLINE_REQUIRE_DATE_RETRIES``：首次失败后**再重试的次数**，默认 2
#     （总尝试 {1 次首次 + 2 次重试} = 3 次）；
#   - ``STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY``：首次退避秒数，默认 1.0，之后按 ×2
#     指数退避（1s → 2s）。选指数而非线性：慢源刷新本质是"等上游缓存/刷盘窗口"，
#     重试次数少时总等待仍可控，而越往后越可能已刷出，避免固定频率密集打源；
#   - 总等待**硬上限** 10s（``_REQUIRE_DATE_RETRY_TOTAL_WAIT_CAP``）：退避累计触及
#     上限即停止重试并抛 ``DataNotReadyError``，保证整批耗时有界（默认参数总等待
#     仅 3s，远低于上限）；重试次数也夹到 ≤20 次，防环境变量误配成无限重试；
#   - 测试可注入 0 延迟（``...RETRY_DELAY=0``）避免真实 sleep。
_MARKET_CLOSE_MINUTE = 15 * 60  # 北京时间 15:00 收盘（与 data.is_trading_hours 同口径）
_REQUIRE_DATE_RETRIES_ENV = "STOCK_KLINE_REQUIRE_DATE_RETRIES"
_REQUIRE_DATE_RETRIES_DEFAULT = 2  # 首次失败后再重试 2 次（总尝试 3 次）
_REQUIRE_DATE_RETRIES_MAX = 20  # 环境变量上限：防误配成无限重试
_REQUIRE_DATE_RETRY_DELAY_ENV = "STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY"
_REQUIRE_DATE_RETRY_DELAY_DEFAULT = 1.0
_REQUIRE_DATE_RETRY_BACKOFF_FACTOR = 2.0
_REQUIRE_DATE_RETRY_TOTAL_WAIT_CAP = 10.0  # 退避累计硬上限（秒）
_KLINE_BATCH_TIMEOUT_S = 60  # 与 data.helpers.prefetch_kline_all 的默认超时一致


def after_close_require_date(scale: int = 240) -> str | None:
    """收盘后跑批时要求日 K 末根为**当日**，返回当日日期（'YYYY-MM-DD'）。

    判定口径（与 data 层收盘穿透同一时区/边界）：
    - ``scale != 240``（分钟级/其它周期）→ None（半根语义只针对日 K）；
    - 北京时间 < 15:00（盘中）→ None（保持旧行为，不要求当日 bar）；
    - 非交易日（周末/节假日）→ None（今天没有可要求的收盘 bar）；
    - 否则返回北京当日日期，供 ``get_kline(require_date=...)`` 使用。

    Returns:
        'YYYY-MM-DD' 或 None（None = 不传 require_date）
    """
    if scale != 240:
        return None
    from dev.clock import market_now

    now = market_now()
    if now.hour * 60 + now.minute < _MARKET_CLOSE_MINUTE:
        return None
    from data.config import is_trading_day

    if not is_trading_day(now.date()):
        return None
    return now.date().isoformat()


def _require_date_retry_attempts() -> int:
    """未就绪重试的**总尝试次数**（首次 + 可配置重试次数，默认 3）。

    ``STOCK_KLINE_REQUIRE_DATE_RETRIES`` 未设/非法 → 默认 2 次重试；负值按 0 处理，
    超过 ``_REQUIRE_DATE_RETRIES_MAX`` 夹到上限（防环境变量误配无限重试）。
    """
    retries = _REQUIRE_DATE_RETRIES_DEFAULT
    raw = os.environ.get(_REQUIRE_DATE_RETRIES_ENV)
    if raw is not None:
        try:
            retries = int(raw)
        except (TypeError, ValueError):
            retries = _REQUIRE_DATE_RETRIES_DEFAULT
    retries = max(0, min(retries, _REQUIRE_DATE_RETRIES_MAX))
    return retries + 1


def _require_date_retry_delay() -> float:
    """首次未就绪重试的退避秒数（环境变量可配，测试置 0 避免等待）。"""
    raw = os.environ.get(_REQUIRE_DATE_RETRY_DELAY_ENV)
    if raw is None:
        return _REQUIRE_DATE_RETRY_DELAY_DEFAULT
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return _REQUIRE_DATE_RETRY_DELAY_DEFAULT


def _require_date_retry_wait(attempt: int, waited: float) -> float | None:
    """第 ``attempt`` 次失败后应等待的秒数（×2 指数退避，受总等待上限约束）。

    Args:
        attempt: 已失败的尝试序号（从 1 开始）。
        waited: 本票此前已累计等待秒数。

    Returns:
        应 sleep 的秒数；``None`` = 总等待预算已耗尽，应停止重试并抛出。
        预算内但环境变量把基础退避配成 0 时返回 0.0（可继续重试、不 sleep）。
    """
    remaining = _REQUIRE_DATE_RETRY_TOTAL_WAIT_CAP - waited
    if remaining <= 0:
        return None
    delay = _require_date_retry_delay() * (_REQUIRE_DATE_RETRY_BACKOFF_FACTOR ** (attempt - 1))
    return min(delay, remaining)


def _default_kline_getter():
    """返回当前生效的 K 线取数函数。

    函数内延迟从 ``data`` 动态取（而非模块顶层绑定），与 ``data.helpers``
    旧实现一致——既有测试通过 monkeypatch ``data.get_kline`` 注入 fixture 的
    行为不受影响；engine 等上层则显式传入自己可被 patch 的 re-export 点。
    """
    from data import get_kline as _data_get_kline

    return _data_get_kline


def _call_get_kline(getter, code: str, *, scale: int, datalen: int, require_date: str | None):
    """调用 K 线取数函数；仅在需要时传 ``require_date`` 实参。

    Args:
        getter: K 线取数函数（生产为 ``data.get_kline``；测试注入 mock）。
            显式传入而非直接引用模块全局，便于上层（engine）沿用自己可被
            monkeypatch 的 ``get_kline`` re-export 点。

    注入的取数器若只接受旧签名（``(code, scale, datalen)``），窄匹配
    ``unexpected keyword argument 'require_date'`` 后退化为旧调用——避免把
    "取数器未接线"误报成取数失败（生产 ``data.get_kline`` 已支持该参数）。
    """
    if require_date is None:
        return getter(code, scale=scale, datalen=datalen)
    try:
        return getter(code, scale=scale, datalen=datalen, require_date=require_date)
    except TypeError as exc:
        if "require_date" not in str(exc):
            raise
        logger.debug("K线取数器不支持 require_date，按旧口径调用: %s", code)
        return getter(code, scale=scale, datalen=datalen)


def fetch_kline_after_close(
    code: str,
    *,
    scale: int = 240,
    datalen: int = 240,
    require_date: str | None = None,
    getter=None,
) -> list:
    """单票取 K 线：收盘后要求末根为当日收盘 bar，未就绪时有界指数退避重试。

    重试预算见模块顶部说明：``STOCK_KLINE_REQUIRE_DATE_RETRIES``（默认 2 次重试）
    + ``STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY``（首次退避默认 1.0s，×2 递增），
    退避累计上限 10s。抛出的 ``DataNotReadyError.details`` 会带上实际
    ``attempts`` / ``retries``，供批量入口在 data_warnings 里如实披露重试次数。

    Args:
        code: 股票代码
        scale: K 线周期（仅 240 触发 require_date）
        datalen: 数据长度
        require_date: 显式要求末根日期；None 时按 :func:`after_close_require_date` 判定
        getter: 取数函数（默认动态取 ``data.get_kline``，兼容既有 monkeypatch）

    Returns:
        KlineBar 列表（与 ``get_kline`` 一致）

    Raises:
        DataNotReadyError: 重试后数据源仍未刷新到 require_date（调用方应剔除该票）
    """
    if getter is None:
        getter = _default_kline_getter()
    if require_date is None:
        require_date = after_close_require_date(scale)
    if require_date is None:
        # 盘中/非交易日/非日K：与修复前完全一致（单次调用，不校验末根）
        return _call_get_kline(getter, code, scale=scale, datalen=datalen, require_date=None)

    attempts = _require_date_retry_attempts()
    waited = 0.0
    last_exc: Optional[DataNotReadyError] = None
    last_attempt = 0
    for attempt in range(1, attempts + 1):
        last_attempt = attempt
        try:
            return _call_get_kline(getter, code, scale=scale, datalen=datalen, require_date=require_date)
        except DataNotReadyError as exc:
            last_exc = exc
            if attempt >= attempts:
                break
            delay = _require_date_retry_wait(attempt, waited)
            if delay is None:
                # 总等待预算耗尽：停止重试（保持总耗时有界），立即按未就绪抛出。
                logger.warning(
                    "收盘后日K未就绪：退避累计已达 %.1fs 上限，停止重试（第 %d/%d 次）: %s",
                    _REQUIRE_DATE_RETRY_TOTAL_WAIT_CAP,
                    attempt,
                    attempts,
                    exc,
                )
                break
            waited += delay
            logger.warning(
                "收盘后日K未就绪（第 %d/%d 次，%.1fs 后重试）: %s",
                attempt,
                attempts,
                delay,
                exc,
            )
            if delay > 0:
                time.sleep(delay)
    assert last_exc is not None  # 循环只在捕获 DataNotReadyError 后 break
    # 实际重试次数回填到异常：批量剔除告警用真实值，而不是配置值（预算上限
    # 可能提前终止重试；外部直接调用也能从 details 读到）。
    last_exc.details["attempts"] = last_attempt
    last_exc.details["retries"] = max(0, last_attempt - 1)
    raise last_exc


def _require_date_retry_label(attempts_by_code: Dict[str, int]) -> str:
    """剔除告警中的重试次数文案（以实际尝试次数为准，如实披露）。

    优先用 ``DataNotReadyError.details["attempts"]`` 回填的真实尝试次数；异常由
    外部手工构造（无 attempts）时回退到当前配置次数。不同票次数不一致时给区间。
    """
    actual = [max(0, n - 1) for n in attempts_by_code.values() if n]
    if not actual:
        return f"已重试 {_require_date_retry_attempts() - 1} 次"
    if len(set(actual)) == 1:
        return f"已重试 {actual[0]} 次"
    return f"已重试 {min(actual)}–{max(actual)} 次"


# ═══════════════════════════════════════════════════════════════
# 未就绪标的语义分类：stale（数据源未刷新）vs invalid（无效/长期停牌/退市）
# ═══════════════════════════════════════════════════════════════
#
# 背景（docs/code-review-2026-11-30.md §18.5-4，2026-12-01 第七轮）：
# 收盘后被 require_date 剔除的标的混了两类完全不同的原因——
#   - ``stale``（数据源未刷新）：末根是最近的交易日（如昨天，或今天盘中半根），
#     数据源刷盘/缓存还没跟上，重试或稍后重跑即可恢复；
#   - ``invalid``（标的无效/长期停牌/退市）：末根为空或停在很久以前，再重试也
#     不会出现当日收盘 bar，属于标的问题而非数据源问题。
# 第六轮只报 ``not_ready_count`` 一个笼统数字，把"长期停牌/退市"混进"数据源
# 未刷新"，既误导数据源健康度判断，也让报告无法解释剔除原因。本模块按末根
# 日期距要求日期的**交易日**差分类，供 screener / backtest 披露层分开计数。
#
# 阈值口径（``_NOT_READY_STALE_MAX_TRADING_DAYS``）：
# - 用**交易日**而非日历日：A 股约 242 个交易日/年，120 个交易日 ≈ 6 个自然月，
#   与沪深交易所"连续停牌超过 6 个月"的长期停牌口径一致；日历日会把春节/国庆
#   长假算进距离，长假后首次跑批时容易把只是"节前停牌几天"的票误判为长期停牌。
# - 交易日历复用 ``data.config.is_trading_day``（同一 ``data/a_share_holidays.json``
#   节假日表，与 ``after_close_require_date`` 同一口径）；该表当前只覆盖 2025–2026
#   年，覆盖不到的年份 ``is_trading_day`` 退化为"仅剔除周末"，此时距离只会被
#   **高估**（更早判成 invalid），方向偏保守，不会把长期停牌误报成未刷新。
# - 阈值取严格大于：恰好 120 个交易日仍算 stale，第 121 个交易日才判 invalid。
_NOT_READY_KIND_STALE = "stale"
_NOT_READY_KIND_INVALID = "invalid"
_NOT_READY_STALE_MAX_TRADING_DAYS = 120


def _parse_iso_date(value: Any) -> Optional[date]:
    """解析 'YYYY-MM-DD'（容忍带时间后缀）；空/非法返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _trading_days_between(start: date, end: date) -> int:
    """统计 ``(start, end]`` 区间的 A 股交易日数（``start >= end`` → 0）。

    节假日表缺失/未覆盖的年份 ``is_trading_day`` 退化为"仅剔除周末"（距离偏大、
    偏保守），与 :func:`after_close_require_date` 的交易日口径一致。
    """
    if start >= end:
        return 0
    from data.config import is_trading_day

    days = 0
    cur = start
    while cur < end:
        cur += timedelta(days=1)
        if is_trading_day(cur):
            days += 1
    return days


def classify_not_ready(actual_date: Optional[str], require_date: Optional[str] = None) -> str:
    """把收盘后未就绪标的分类为 ``stale`` / ``invalid``（口径见上方说明）。

    Args:
        actual_date: 数据源实际末根日期（``DataNotReadyError.details["actual_date"]``）。
            空/非法 → ``invalid``（连末根都没有，重试无意义）。
        require_date: 本批要求末根日期；None/非法 → 用北京时间今天作参考日。

    Returns:
        ``"invalid"``（标的无效/长期停牌/退市）或 ``"stale"``（数据源未刷新）。
    """
    actual = _parse_iso_date(actual_date)
    if actual is None:
        return _NOT_READY_KIND_INVALID
    reference = _parse_iso_date(require_date)
    if reference is None:
        from dev.clock import market_now

        reference = market_now().date()
    if _trading_days_between(actual, reference) > _NOT_READY_STALE_MAX_TRADING_DAYS:
        return _NOT_READY_KIND_INVALID
    return _NOT_READY_KIND_STALE


def not_ready_kind_from_error(exc: DataNotReadyError) -> tuple[str, str]:
    """从 ``DataNotReadyError.details`` 取 ``(kind, actual_date)``，供批量入口分类。

    ``actual_date`` 原样返回（空则空串），便于告警/披露如实展示数据源末根。
    """
    details = getattr(exc, "details", None) or {}
    actual = details.get("actual_date")
    kind = classify_not_ready(actual, details.get("require_date"))
    return kind, str(actual or "")


def split_not_ready_kinds(kinds: Dict[str, str]) -> tuple[List[str], List[str]]:
    """把 ``{code: kind}`` 拆成排序后的 ``(stale_codes, invalid_codes)``。"""
    stale = sorted(code for code, kind in kinds.items() if kind == _NOT_READY_KIND_STALE)
    invalid = sorted(code for code, kind in kinds.items() if kind == _NOT_READY_KIND_INVALID)
    return stale, invalid


def _code_preview(codes: List[str], limit: int = 5) -> str:
    """代码列表的告警预览（最多 ``limit`` 只，超出加"等"）。"""
    ordered = sorted(codes)
    preview = ", ".join(ordered[:limit])
    return f"{preview} 等" if len(ordered) > limit else preview


def format_not_ready_warning(
    require_date: str,
    total: int,
    stale_codes: List[str],
    invalid_codes: List[str],
    attempts_by_code: Optional[Dict[str, int]] = None,
    *,
    extra_note: str = "",
) -> str:
    """组装收盘后未就绪剔除告警：stale / invalid 分开写，不再笼统"被剔除"。

    - stale 段：``未刷新 N/M 只（已重试 k 次[，退避累计≤10s]；codes）``；
    - invalid 段：``无效或长期停牌 K/M 只（末根超 120 个交易日；codes）``。

    Args:
        require_date: 本批要求末根日期（写进告警前缀）。
        total: 本批标的数（分母）。
        stale_codes / invalid_codes: 分类后的代码列表；空列表则省略该段。
        attempts_by_code: 逐票实际尝试次数（交给 ``_require_date_retry_label``）。
        extra_note: 追加到 stale 段括号内的说明（screening 用"退避累计≤Ns"）。

    Returns:
        单行人类可读告警；两类都为空时返回空串（调用方不应写入告警）。
    """
    clauses: List[str] = []
    if stale_codes:
        retry_label = _require_date_retry_label(attempts_by_code or {})
        note = f"{retry_label}，{extra_note}" if extra_note else retry_label
        clauses.append(f"未刷新 {len(stale_codes)}/{total} 只（{note}；{_code_preview(stale_codes)}）")
    if invalid_codes:
        clauses.append(
            f"无效或长期停牌 {len(invalid_codes)}/{total} 只"
            f"（末根超 {_NOT_READY_STALE_MAX_TRADING_DAYS} 个交易日；{_code_preview(invalid_codes)}）"
        )
    if not clauses:
        return ""
    return f"K线未刷新到收盘数据（要求末根 {require_date}）: " + "；".join(clauses)


def prefetch_kline_after_close(
    codes: List[str],
    scale: int = 240,
    datalen: int = 240,
    timeout: int = _KLINE_BATCH_TIMEOUT_S,
) -> tuple[Dict[str, list], List[str], List[str]]:
    """批量预拉 K 线；收盘后对日 K 附加 require_date 并剔除未就绪标的。

    Returns:
        (kline_cache, data_warnings, not_ready_codes)
        - ``kline_cache``: ``{normalized_code: bars}``。收盘后 ``DataNotReadyError``
          的标的**不出现**在结果中（不得用旧/盘中 bar 顶替）；其它取数失败沿用
          旧行为（仅记日志、不返回，数据缺失由下游按缺失口径处理）。
        - ``data_warnings``: 人类可读告警。收盘后未就绪按语义分段披露（§18.5-4）：
          ``未刷新 N/M 只（已重试 k 次…）`` 与 ``无效或长期停牌 K/M 只（末根超 120
          个交易日…）`` 分开计数，不再笼统写"N 只被剔除"。
          盘中/非交易日恒为 ``[]``（行为与 ``data.helpers.prefetch_kline_all`` 一致）。
        - ``not_ready_codes``: 收盘后未就绪的标的（stale + invalid 全量，供调用方
          从当批结果中剔除；盘中/非交易日恒为 ``[]``）。语义分类仅体现在
          ``data_warnings`` 文案中（返回值形状保持不变，避免破坏调用方解包）。
    """
    normalized: List[str] = []
    for code in codes:
        ncode = normalize_quote_code(code)
        if ncode not in normalized:
            normalized.append(ncode)
    if not normalized:
        return {}, [], []

    require_date = after_close_require_date(scale)
    if require_date is None:
        # 盘中/非交易日：不校验末根，但取数失败/超时必须显式返回，不得静默当成功
        getter = _default_kline_getter()
        ex = get_shared_executor()
        cache: Dict[str, list] = {}
        failed_today: Dict[str, str] = {}
        futures = {
            ex.submit(
                _call_get_kline,
                getter,
                code,
                scale=scale,
                datalen=datalen,
                require_date=None,
            ): code
            for code in normalized
        }
        pending = set(futures)
        try:
            for future in as_completed(futures, timeout=timeout):
                pending.discard(future)
                code = futures[future]
                try:
                    cache[code] = future.result()
                except Exception as exc:  # noqa: BLE001 - 单票失败不拖垮整批
                    failed_today[code] = str(exc)
                    logger.warning("[screener:kline] %s 获取失败: %s", code, exc)
        except FuturesTimeoutError:
            for future in pending:
                future.cancel()
                failed_today[futures[future]] = "取数超时"
            logger.warning("[screener:kline] 超时，未完成标的剔除 (%d/%d)", len(pending), len(normalized))
        warnings = []
        if failed_today:
            warnings.append(f"K线取数失败: {len(failed_today)}/{len(normalized)} 只被剔除")
        return cache, warnings, sorted(failed_today)

    results: Dict[str, list] = {}
    not_ready: Dict[str, str] = {}
    not_ready_kinds: Dict[str, str] = {}
    not_ready_attempts: Dict[str, int] = {}
    failed: Dict[str, str] = {}
    getter = _default_kline_getter()
    ex = get_shared_executor()
    futures = {
        ex.submit(
            fetch_kline_after_close,
            ncode,
            scale=scale,
            datalen=datalen,
            require_date=require_date,
            getter=getter,
        ): ncode
        for ncode in normalized
    }
    pending = set(futures)
    try:
        for future in as_completed(futures, timeout=timeout):
            pending.discard(future)
            code = futures[future]
            try:
                results[code] = future.result()
            except DataNotReadyError as exc:
                not_ready[code] = str(exc)
                details = getattr(exc, "details", None) or {}
                # §18.5-4：区分 stale（数据源未刷新）/ invalid（无效/长期停牌/退市）
                not_ready_kinds[code] = not_ready_kind_from_error(exc)[0]
                try:
                    not_ready_attempts[code] = int(details.get("attempts") or 0)
                except (TypeError, ValueError):
                    not_ready_attempts[code] = 0
                logger.warning("K线未刷新到收盘数据，剔除: %s", exc)
            except Exception as exc:  # noqa: BLE001 - 单票失败不得拖垮整批
                failed[code] = str(exc)
                logger.warning("[screener:kline] %s 获取失败: %s", code, exc)
    except FuturesTimeoutError:
        for future in pending:
            future.cancel()
            failed[futures[future]] = "取数超时"
        logger.warning("[screener:kline] 超时，未完成标的剔除 (%d/%d)", len(pending), len(normalized))

    data_warnings: List[str] = []
    if not_ready:
        stale_codes, invalid_codes = split_not_ready_kinds(not_ready_kinds)
        warning = format_not_ready_warning(
            require_date,
            len(normalized),
            stale_codes,
            invalid_codes,
            not_ready_attempts,
            extra_note=f"退避累计≤{_REQUIRE_DATE_RETRY_TOTAL_WAIT_CAP:.0f}s",
        )
        if warning:
            data_warnings.append(warning)
    if failed:
        data_warnings.append(f"K线取数失败: {len(failed)}/{len(normalized)} 只被剔除")
    excluded_codes = sorted(set(not_ready) | set(failed))
    return results, data_warnings, excluded_codes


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
    # 事件因子需逐票调用外部事件接口（每股最多 6 类），批量粗排时先跳过，
    # 排序后由 enrich_deferred_event_scores 对短名单补齐（见 screening_pipeline）。
    include_event: bool = True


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
    # 申万一级近似行业（行业中性化/基准口径）；缺省由 build_result_row 兜底计算
    industry_standard: str = ""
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
        # 2026-11-30 review §15.5-2：单票入口同样接线 require_date——收盘后跑批
        # 不接受盘中半根日 K 当收盘数据。未就绪时按"技术指标缺失"处理（有界重试后
        # 仍失败 → bars=[]，返回中性默认值），不抛异常打断调用方。
        try:
            bars = fetch_kline_after_close(code, scale=240, datalen=240, getter=_default_kline_getter())
        except DataNotReadyError as exc:
            logger.warning("单票日K未刷新到收盘数据，技术指标按缺失处理: %s", exc)
            bars = []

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
        # 2026-11-30 review §15.5-2：最近一次批量取数的数据未就绪告警
        # （收盘后日 K 未刷新而被剔除的标的），供调用方透出；默认裸 list 契约
        # 不变，第六轮起可通过 screen(envelope=True) 随信封一并透出。
        self.last_data_warnings: List[str] = []

    def screen(
        self,
        codes: List[str],
        strategy: str = "balanced",
        filters: Optional[Dict[str, Any]] = None,
        envelope: bool = False,
        normalize: bool = True,
        industry_neutral: bool = False,
        regime=None,
    ) -> List[Dict[str, Any]] | Dict[str, Any]:
        """
        选股筛选。

        Args:
            codes: 股票代码列表
            strategy: 策略名称
            filters: 筛选条件
            envelope: 可选信封（第六轮，§17.5-4）。默认 False 保持旧契约**裸
                list** 不变；True 时返回 ``{rows, data_quality, data_warnings}``，
                判级复用 ``common.data_quality``（与 screener CLI 同一实现），
                空结果/全失败按 CLI 的 ``no_data`` 语义落 ``data_quality.status=
                failed``（见 :meth:`_screen_envelope`）。
            normalize: 是否对 >=3 只有效结果做截面因子归一化并重算 score
                （默认 True，与 CLI 管线 `_apply_factor_normalization` 同口径；
                False 保留 raw 因子加权分，供需要原始分的调用方使用）。
            industry_neutral: 归一化时是否按行业分组排名（小行业回退全样本）。
            regime: 可选市场状态枚举；传入时与 CLI 一样应用 regime overlay。

        Returns:
            筛选结果列表（envelope=False）或信封 dict（envelope=True）
        """
        filters = filters or {}
        # 每次调用重置告警：避免上一次批量取数的未就绪告警泄漏到本次信封。
        self.last_data_warnings = []
        self.last_not_ready_codes = []
        from strategies.factors.registry import get_factor_failures, reset_factor_monitor

        reset_factor_monitor()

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
            results: List[Dict[str, Any]] = []
            return self._screen_envelope(results, normalized_codes) if envelope else results

        # 获取行情数据
        quotes = get_quotes(normalized_codes)
        # quote.code 是纯数字（如 "600519"），normalized_codes 带 sh/sz 前缀
        # 用 normalize_quote_code 做反向映射，保证 lookup 命中
        quote_map = {normalize_quote_code(q.code): q for q in quotes}

        # 没有报价的标的无法参与筛选，无需再为它们请求财务和 K 线。
        with_quotes = [c for c in normalized_codes if c in quote_map]
        if not with_quotes:
            return self._screen_envelope([], normalized_codes) if envelope else []
        fin_cache = self._prefetch_finance(with_quotes)
        for code in with_quotes:
            records = fin_cache.get(code) or []
            quote = quote_map.get(code)
            if records and quote is not None:
                qd = quote.to_dict() if hasattr(quote, "to_dict") else quote
                raw_fin = records[0] if isinstance(records[0], dict) else {}
                enriched = enrich_finance_with_dividend(
                    code,
                    qd if isinstance(qd, dict) else {},
                    raw_fin,
                    allow_network=False,
                )
                if enriched is not raw_fin:
                    fin_cache[code] = [enriched, *records[1:]]
        kline_cache = self._prefetch_kline(with_quotes)
        excluded_not_ready = set(getattr(self, "last_not_ready_codes", []) or [])
        analyzed_codes = [c for c in with_quotes if c not in excluded_not_ready]
        finance_missing = sum(1 for c in with_quotes if not (fin_cache.get(c) or []))
        kline_missing = sum(1 for c in with_quotes if not (kline_cache.get(c) or []))
        domain_coverage = {
            "kline": (kline_missing, len(with_quotes)),
            "finance": (finance_missing, len(with_quotes)),
        }

        # 分析每只股票
        results = []
        for code in analyzed_codes:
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
                        kline_bars=kline_cache.get(code, []),
                    )
                )
                if stock_result:
                    results.append(stock_result)
            except Exception as e:
                logger.warning(f"分析失败 {code}: {e}")
                continue

        # 与 CLI 管线同口径：>=3 只有效候选先做截面归一化再排序
        if normalize:
            apply_factor_normalization(
                results,
                strategy,
                regime=regime,
                industry_neutral=industry_neutral,
            )

        # 排序
        results.sort(key=lambda r: r.get("score", 0), reverse=True)

        if envelope:
            return self._screen_envelope(
                results,
                [c for c in normalized_codes if c not in excluded_not_ready],
                domain_coverage=domain_coverage,
                factor_failures=get_factor_failures(),
            )
        return results

    def _screen_envelope(
        self,
        rows: List[Dict[str, Any]],
        requested_codes: List[str],
        *,
        domain_coverage: dict | None = None,
        factor_failures: dict | None = None,
    ) -> Dict[str, Any]:
        """把 screen() 结果包成 ``{rows, data_quality, data_warnings}`` 信封。

        第六轮（docs/code-review-2026-11-30.md §17.5-4）：旧 API 返回裸 list，
        消费方无法区分"跑完了没选到"与"取数全失败/股票池无效"（与 P1-21 同类
        假绿问题）。本方法**不改变默认契约**（``screen(envelope=False)`` 仍返回
        裸 list），只在显式要求时给出可机读信封：

        - ``data_quality``：复用 ``common.data_quality.envelope_rows``（与
          screener CLI 的 ``_json_payload_for_rows`` 同一判级实现）。传入请求侧
          代码后，"全部标的未返回"判 ``failed``、"部分缺失"判 ``degraded``、
          正常判 ``ok``，并带 ``conclusions_allowed`` 供下游收紧结论强度。
        - ``data_warnings``：本次批量取数的收盘后未就绪告警（
          ``self.last_data_warnings``）；盘中/非交易日为空列表。
        - 空结果/全失败：screener CLI 对空结果走 ``emit_error(..., code="no_data")``
          且非 0 退出，**不得输出 ok 假绿**；本方法不能退出进程，因此把同一语义
          落在 ``data_quality.status=failed`` / ``conclusions_allowed=False``
          上（rows 保持空列表，不伪造行）。

        Args:
            rows: ``screen()`` 产出的结果行（含被硬过滤的 rejected 行）。
            requested_codes: 本次请求的归一化代码（用于行级缺失判级）。

        Returns:
            ``{"rows": [...], "data_quality": {...}, "data_warnings": [...]}``
        """
        from common import data_quality as dq

        warnings = list(self.last_data_warnings)
        payload = dq.envelope_rows(
            rows,
            codes=requested_codes or None,
            requested_count=len(requested_codes) or None,
            domain_coverage=domain_coverage,
            factor_failures=factor_failures,
        )
        data_quality = payload["data_quality"]
        if not rows:
            # CLI 语义：空结果 = no_data（emit_error 非 0 退出），不得判 ok。
            data_quality["status"] = dq.STATUS_FAILED
            data_quality["conclusions_allowed"] = False
        return {"rows": payload["rows"], "data_quality": data_quality, "data_warnings": warnings}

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
        """预获取K线数据（并行）。

        2026-11-30 review §15.5-2 / audit-data P2-7：收盘后（交易日 >=15:00）
        对日 K 要求末根为当日收盘 bar；未刷新标的经有界重试后剔除，并记入
        ``self.last_data_warnings``（不得把盘中半根当收盘数据静默喂给打分）。
        盘中/非交易日行为与修复前完全一致。
        """
        kline_cache, warnings, not_ready_codes = prefetch_kline_after_close(codes, scale=scale, datalen=datalen)
        self.last_data_warnings = list(warnings)
        self.last_not_ready_codes = list(not_ready_codes or [])
        for message in warnings:
            logger.warning("%s", message)
        return kline_cache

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
        industry_standard = canonical_industry(industry, quote_dict.get("name", ""), ctx.code)

        # 硬过滤
        rejected, filter_warnings = self._hard_filter(quote_dict, fin, ctx.filters, code=ctx.code)
        if rejected:
            # 被硬过滤剔除的标的同样保留行情元信息（price/pe/pb 等）：
            # 此前返回精简 dict 没有 price，data_quality 会把"已剔除但报价有效"
            # 误判为"缺报价"并把整次筛选降为 degraded / conclusions_allowed=false。
            return {
                "code": ctx.code,
                "name": quote_dict.get("name", ""),
                "board": board_type(ctx.code),
                "industry": industry,
                "industry_standard": industry_standard,
                "price": quote_dict.get("price"),
                "change_pct": quote_dict.get("change_pct"),
                "pe": quote_dict.get("pe"),
                "pb": quote_dict.get("pb"),
                "score": 0,
                "rejected": rejected,
                "warnings": filter_warnings,
            }

        # 计算因子得分（传入策略权重，跳过权重为 0 的因子）
        features = self._compute_features(ctx.code, ctx.kline_bars)
        strategy_weights = get_strategy(ctx.strategy)
        if not ctx.include_event:
            # 事件因子延后到短名单补齐：此处权重置 0 使 compute_all_factors 跳过
            # event_score（避免逐票网络请求）；compute_weighted_score 仍用原策略权重，
            # 缺失的 event 自动按中性 50 计入，不影响量纲。
            strategy_weights = {**strategy_weights, "event": 0.0}
        # P0-1：选股阶段禁止 chip 因子逐股触网，仅读本地缓存；高速缓存缺失按中性 50 参与。
        with chip_cache_only():
            parts = compute_factor_parts(fin, quote_dict, features, industry, weights=strategy_weights)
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
                        industry_standard=industry_standard,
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
                industry_standard=industry_standard,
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

        市值语义（§16.5-1 第五轮）：``total_cap`` 缺失（None / ``missing_fields``
        声明 / 最小源 0 占位）时**不按市值过滤**，只在 warnings 写
        "市值缺失，跳过市值硬过滤"；不会把"未知"误报成"市值<X亿(过小)"。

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

        # 市值缺失语义（§16.5-1 第五轮，2026-12-01）：``Quote.to_dict()`` 对缺失
        # total_cap 输出 None + ``missing_fields``。修复前直接 ``to_float`` 得 0，
        # 0 会命中"退市风险"与"最低市值"两条判定并打印"市值<..."文案，把"未知"
        # 误报成"市值过小"。现在显式区分：缺失 = 未知，**不参与任何市值判定**。
        total_cap_raw = quote.get("total_cap")
        declared = quote.get("missing_fields")
        declared_missing = declared if isinstance(declared, (list, tuple, set, frozenset, dict, str)) else ()
        total_cap_missing = (
            total_cap_raw is None
            or (isinstance(total_cap_raw, str) and total_cap_raw.strip() in ("", "-"))
            or "total_cap" in declared_missing
            # 最小数据源（如 THS K 线端点）的 0 是占位而非真实市值
            or (bool(quote.get("is_minimal")) and to_float(total_cap_raw) == 0)
        )

        # 退市风险：市值过小（提高阈值，注册制后退市常态化）；市值缺失不判定
        min_survival_cap = _min_survival_cap(bd)
        if not total_cap_missing and 0 < to_float(total_cap_raw) < min_survival_cap:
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

        # 亏损过滤：
        # - --exclude-loss 显式开启时剔除 EPS<=0（含微利/盈亏平衡）；
        # - filter_loss 仅作为兼容旧调用方的可选过滤（默认关闭，与 SKILL/strategies 文档一致）。
        # (#2) 财务数据过期时降级为软警告，避免基于过时 EPS 误伤
        exclude_loss = bool(filters.get("exclude_loss"))
        filter_loss = filters.get("filter_loss", False)
        if exclude_loss and eps <= 0:
            if fin_stale:
                warnings.append("EPS<=0(财务数据过期降级)")
            else:
                reasons.append("EPS<=0")
        elif filter_loss and eps < 0 and not exclude_loss:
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

        # 板块差异化阈值：先取 limits.yaml 的板块实际阈值，再应用 board_relax
        # （板块/主题模式默认放宽 0.7×；--board-strict 使用完整阈值）。
        # 旧实现把 relax 写在 _limit 的 default 表达式里，YAML 存在时永远不生效。
        base_min_amount = filters.get("min_amount", 5000)
        base_min_cap = filters.get("min_cap", 40)
        board_relax = filters.get("board_relax", False)
        relax = 0.7 if board_relax else 1.0
        _default_min_amount = {
            "主板": base_min_amount,
            "创业板": base_min_amount * 0.7,
            "科创板": base_min_amount * 0.7,
            "北交所": base_min_amount * 1.5,
        }
        _default_min_cap = {
            "主板": base_min_cap,
            "创业板": base_min_cap * 0.6,
            "科创板": base_min_cap * 0.6,
            "北交所": base_min_cap * 0.4,
        }
        board_min_amount = {
            "主板": base_min_amount,
            **{
                board: float(_limit(f"min_amount.{board}", int(_default_min_amount[board]))) * relax
                for board in ("创业板", "科创板", "北交所")
            },
        }
        board_min_cap = {
            "主板": base_min_cap,
            **{
                board: float(_limit(f"min_total_cap.{board}", int(_default_min_cap[board]))) * relax
                for board in ("创业板", "科创板", "北交所")
            },
        }
        min_amt = board_min_amount.get(bd, base_min_amount * relax)
        min_cap = board_min_cap.get(bd, base_min_cap * relax)

        if to_float(quote.get("amount")) / 10000 < min_amt:
            label = f"成交额<{min_amt:.0f}万"
            if bd != "主板":
                label += f"({bd}阈值)"
            reasons.append(label)
        if min_cap > 0:
            if total_cap_missing:
                # 未知 ≠ 过小：不做市值硬过滤，但在 warnings 如实披露被跳过的判定，
                # 不得复用"市值<X亿"文案（否则"未知"被误报成"小市值"）。
                warnings.append("市值缺失，跳过市值硬过滤")
            elif to_float(total_cap_raw) < min_cap:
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
#   quality / valuation / liquidity（event 需外部网络请求，延后到 Phase 2）
# Phase 2（精准评分）：在 Phase 1 Top N×3 上补 K 线依赖因子 + 事件因子
#   momentum / volatility / dividend / event
PHASE1_FACTORS = ("quality", "valuation", "liquidity", "chip")
PHASE2_FACTORS = ("momentum", "volatility", "dividend", "event")


def compute_phase1_parts(
    fin,
    quote_dict,
    industry: str,
    weights=None,
    include_chip: bool = True,
) -> dict:
    """Phase 1：算 quality/valuation/liquidity/chip（不依赖 K 线）。

    适用于全市场 5000 只初筛，3-5 秒内完成。
    chip 使用静态评分（仅股东户数变化率，零网络开销）。

    event 因子虽不依赖 K 线，但 ``event_score`` 每只股票会触发多类外部事件
    接口请求，放进 Phase 1 会把"轻量粗筛"变成 N×6 次网络调用；因此 Phase 1
    不计算事件分（缺失按中性 50 参与加权），Phase 2 对入围短名单再计算真实值。
    ``include_chip=False``（``--no-chip``）时不请求筹码缓存，按中性 50 占位，
    与 ``ScreeningService._analyze_stock`` 的 no_chip 语义保持一致。

    Args:
        weights: 策略权重 dict。传入时权重为 0 的因子跳过计算。
        include_chip: 是否计算筹码因子（False 时按中性 50 占位）。
    """
    code = quote_dict.get("code", "")
    parts = compute_phase_factors(
        1,
        fin,
        quote_dict,
        {},
        industry,
        code,
        weights=weights,
        exclude={"event"},
    )
    chip_weighted = weights is None or weights.get("chip", 0) != 0
    if chip_weighted:
        if include_chip:
            # Phase 1 chip 只读本地缓存，零网络开销；缓存缺失返回中性 50
            with chip_cache_only():
                parts["chip"] = chip_score_static(code)
        else:
            parts["chip"] = 50.0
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


def _rank_percentiles(pairs: list[tuple[int, float]]) -> dict[int, float]:
    """截面分位数：rank / (m+1) × 100，同值取平均排名（ties）。"""
    m = len(pairs)
    if m == 0:
        return {}
    sorted_pairs = sorted(pairs, key=lambda x: x[1])
    ranks: dict[int, float] = {}
    i = 0
    while i < m:
        j = i
        while j + 1 < m and sorted_pairs[j + 1][1] == sorted_pairs[i][1]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2
        for idx in range(i, j + 1):
            ranks[sorted_pairs[idx][0]] = avg_rank
        i = j + 1
    return {idx: max(0.0, min(100.0, rank / (m + 1) * 100)) for idx, rank in ranks.items()}


def _normalize_global(parts_list: List[Dict[str, Any]], keys: List[str]) -> List[Dict[str, Any]]:
    """全样本截面归一化（原有行为）：大样本分位数，小样本 MAD。"""
    import statistics

    n = len(parts_list)
    use_quantile = n >= 30

    # 缺失值（缺 key 或值为 None）不参与分布统计，归一化后填中性 50 —— 与
    # compute_weighted_score 的"缺失因子按 50 处理"口径一致，避免缺值股被排到最低分位。
    factor_values = {k: [p[k] for p in parts_list if p.get(k) is not None] for k in keys}

    if use_quantile:
        factor_ranks = {}
        for k in keys:
            pairs = [(i, p[k]) for i, p in enumerate(parts_list) if p.get(k) is not None]
            factor_ranks[k] = _rank_percentiles(pairs)

        out = []
        for idx, p in enumerate(parts_list):
            normed = dict(p)
            for k in keys:
                normed[k] = factor_ranks[k].get(idx, 50.0)
            out.append(normed)
        return out

    # 小样本降级：MAD 标准化（仅基于非缺失值）
    factor_medians: Dict[str, float] = {k: statistics.median(vals) for k, vals in factor_values.items() if vals}
    factor_scales: Dict[str, Optional[float]] = {}
    for k in keys:
        vals = factor_values[k]
        if not vals:
            factor_scales[k] = None
            continue
        med = factor_medians[k]
        abs_devs = [abs(v - med) for v in vals]
        mad = statistics.median(abs_devs)
        if mad > 0:
            factor_scales[k] = 1.4826 * mad
        else:
            # 半数以上样本同值导致 MAD=0 时，退化为 MeanAD 或标准差，避免硬设 1.0 极端放大微小分差
            mean_ad = sum(abs_devs) / len(abs_devs)
            if mean_ad > 0:
                factor_scales[k] = 1.2533 * mean_ad
            else:
                # 全截面完全相等，无区分度 → 统一中性 50
                factor_scales[k] = 0.0

    out = []
    for p in parts_list:
        normed = dict(p)
        for k in keys:
            x = p.get(k)
            scale = factor_scales[k]
            if x is None or scale is None or scale <= 0:
                # 缺失或该因子全截面无方差：中性 50
                normed[k] = 50.0
                continue
            # MAD/MeanAD 标准化：50 + (x - median) / scale * 15
            z = (x - factor_medians[k]) / scale
            normed[k] = max(0.0, min(100.0, 50 + z * 15))
        out.append(normed)
    return out


def normalize_factors_batch(
    parts_list: List[Dict[str, Any]],
    industries: Optional[List[str]] = None,
    min_group_size: int = 5,
    raw_keys: tuple[str, ...] = (),
) -> List[Dict[str, Any]]:
    """对一批股票因子做 cross-sectional 分位数归一化。

    v2.x (#8) 全量替换为分位数归一化：
    - 大样本（>=30）：将每个因子的原始值在全截面上排百分位，直接映射到 [0, 100]
      此方法不依赖分布假设，保证各因子评分在截面上均匀分散，最大化区分度
    - 小样本（<30）：降级回 MAD（中位数绝对离差）标准化
      MAD = median(|x - median|)，稳健不受极值影响
      normed = 50 + (x - median) / (1.4826 * MAD) * 15

    解决问题：Z-score 的均值/标准差受极值影响，在 5000 只股票截面上
    个别财务异常股会压缩大多数股票的分差，导致区分度不足。

    行业中性化（可选，参考 Barra/Qlib 的行业中性因子实践）：
    传入 ``industries`` 时，对样本数 >= ``min_group_size`` 的行业内重新做分位
    排名，使因子区分度反映"同业相对强弱"而非"哪个行业整体得分高"；小行业
    （样本不足）回退全样本结果，缺失因子仍保持中性 50。默认不传时与旧行为一致。

    缺失值处理（v1.24.0）：缺 key 或值为 None（dividend/dcf/cyclical 数据
    不足时因子返回 None）不参与分布统计，归一化后统一填中性 50——与
    compute_weighted_score 的缺失兜底口径一致，避免缺值股被排到最低分位。

    Args:
        parts_list: 候选股因子 dict 列表
        industries: 可选，与 parts_list 等长的行业标签列表（用于行业内中性化）
        min_group_size: 行业内有效样本数下限，低于该值的行业回退全样本
        raw_keys: 不参与截面分位归一化、保留原始值的因子键（如 event 叠加层）

    Returns:
        归一化后的因子 dict 列表（顺序与输入对应）
    """
    if not parts_list:
        return parts_list
    # 单股时无 cross-sectional 信息可计算，跳过归一化
    if len(parts_list) < 2:
        return [dict(p) for p in parts_list]
    raw = set(raw_keys)
    keys = [k for k in get_factor_keys() if k not in raw]  # 从注册表自动获取
    out = _normalize_global(parts_list, keys)
    for enriched, original in zip(out, parts_list):
        for k in raw:
            if k in original:
                enriched[k] = original.get(k)

    if not industries or len(industries) != len(parts_list) or min_group_size < 2:
        return out
    groups: dict[str, list[int]] = {}
    for idx, industry in enumerate(industries):
        groups.setdefault(str(industry or "默认"), []).append(idx)
    for idxs in groups.values():
        if len(idxs) < min_group_size:
            continue
        for k in keys:
            pairs = []
            for i in idxs:
                value = parts_list[i].get(k)
                if isinstance(value, (int, float)):
                    pairs.append((i, float(value)))
            # 文档口径是“行业内有效样本 <min_group_size 回退全样本”，
            # 必须按每个因子的非缺失样本数判断，而非行业成员总数。
            if len(pairs) < min_group_size:
                continue
            local_scores = _rank_percentiles(pairs)
            for i, score in local_scores.items():
                out[i][k] = score
    return out


def apply_factor_normalization(
    rows: List[Dict[str, Any]],
    strategy: str,
    regime=None,
    industry_neutral: bool = False,
) -> None:
    """对候选行做批量因子归一化并重算 score（就地修改 rows）。

    与 CLI 管线共用同一实现：``run_screening`` 与 ``ScreeningService.screen``
    都经由此函数，避免程序化入口与 CLI 排名口径分叉。
    ``industry_neutral=True`` 时按行业分组排名（优先用申万一级近似
    ``industry_standard``，缺失时回退 ``industry``；小行业回退全样本）。
    """
    valid_rows = [r for r in rows if not r.get("rejected")]
    if len(valid_rows) < 3:
        return
    # 情绪是参考列（0-100 绝对分，权重恒 0），不做分位归一化——归一化会把
    # "绝对情绪强度"变成"截面分位"，且让缺失值误填成中性 50（此前
    # --show-sentiment 恒显 50.0 常量列，零信息）。
    keys = [k for k in get_factor_keys() if k != "sentiment"]
    # 缺失因子必须保持缺失（None），不能预填 0：
    # 预填 0 会让缺值股在分位数归一化中被排到该因子最低分位，
    # 正是 v1.24.0 要修掉的"缺值当 0"缺陷——修复在归一化层做了，
    # 但调用方预填后让该修复在生产路径上不可达。
    parts_list: List[Dict[str, Any]] = [{k: r.get(k) for k in keys} for r in valid_rows]
    industries = (
        [str(r.get("industry_standard") or r.get("industry") or "综合") for r in valid_rows]
        if industry_neutral
        else None
    )
    # event 作为短名单延迟叠加层保留 0-100 原始分，不做分位归一化：
    # 与单阶段 enrich_deferred_event_scores 的 (event-50)*event_weight 口径对齐；
    # 若参与分位排名，两阶段/单阶段及输出列语义会不一致。
    # （调用方/测试 monkeypatch normalize_factors_batch 时仍使用旧签名。）
    normed = normalize_factors_batch(parts_list, industries=industries)
    for row, n_raw, original in zip(valid_rows, normed, parts_list):
        n: Dict[str, Any] = dict(n_raw)
        if "event" in keys:
            raw_event = original.get("event")
            # 缺失事件按中性 50 保留（与归一化缺失口径一致）；已有真实事件分
            # 保持 0-100 原始值，不做分位排名。
            n["event"] = 50.0 if raw_event is None else raw_event
        for k in keys:
            value = n.get(k)
            row[k] = None if value is None else round(value, 1)
        row["score"] = round(compute_weighted_score(n, strategy, regime=regime), 1)


def enrich_deferred_event_scores(
    rows: List[Dict[str, Any]],
    strategy: str,
    shortlist_size: int,
    event_scorer=None,
    regime=None,
) -> List[Dict[str, Any]]:
    """对粗筛短名单补齐事件因子分并重算总分（就地修改 rows）。

    设计动机（投资/工程权衡）：``event_score`` 每只股票会触发最多 6 类外部事件
    接口请求，但策略权重仅 0.05。单阶段默认路径若对全部候选逐票请求，会让
    "轻量选股"退化为 N×6 次网络调用；改为：
      1. 主体因子先把全候选池粗排（event 缺失按中性 50 计入）；
      2. 只对排名前 ``shortlist_size`` 的有效候选补齐真实事件分；
      3. 在既有总分上叠加 ``(event - 50) × event_weight``，事件分作为 0-100
         绝对重叠层（短名单内不再做全样本分位排名，避免假装拥有全截面分布）。

    事件取数失败/返回 None 时保持中性 50 不变，不阻断主流程；非短名单候选
    保持原得分。返回原 rows（调用方随后统一排序/截断）。
    """
    valid = [r for r in rows if isinstance(r, dict) and not r.get("rejected")]
    if not valid:
        return rows
    strategy_weights = get_strategy(strategy)
    if regime is not None:
        from strategies.regime import compute_overlay_weights

        strategy_weights = compute_overlay_weights(strategy_weights, regime)
    event_weight = float(strategy_weights.get("event", 0.0) or 0.0)
    if event_weight <= 0:
        return rows
    # 仅对包含因子评分的真实候选行生效；跳过测试/合成占位行（无因子列）
    scored = [r for r in valid if any(k in r for k in ("quality", "valuation", "momentum", "liquidity"))]
    if not scored:
        return rows
    scored.sort(key=lambda r: float(r.get("score", 0.0) or 0.0), reverse=True)
    limit = max(int(shortlist_size or 0), 0)
    shortlist = scored[:limit] if limit else scored
    if not shortlist:
        return rows

    if event_scorer is None:
        from strategies.factors.event import event_score as event_scorer

    from strategies.factors.registry import record_factor_attempt, record_factor_failure

    def _safe_score(code: str):
        record_factor_attempt("event")
        try:
            value = event_scorer(code)
            if value is None:
                record_factor_failure("event", code, ValueError("empty event score"))
                return None
            value = float(value)
            if value != value:  # NaN → 缺失
                record_factor_failure("event", code, ValueError("NaN event score"))
                return None
            return value
        except Exception as exc:  # noqa: BLE001 - 单票事件取数失败不阻断整批
            log_silent_fallback("business.screening_service.enrich_deferred_event_scores", exc)
            record_factor_failure("event", code, exc)
            return None

    codes = list(dict.fromkeys(str(r.get("code")) for r in shortlist if r.get("code")))
    if not codes:
        return rows
    from common import parallel_fetch_dict

    event_scores = parallel_fetch_dict(codes, _safe_score, timeout=60, label="screener:event")
    for row in shortlist:
        value = event_scores.get(str(row.get("code")))
        if value is None:
            continue
        row["event"] = round(float(value), 1)
        base_score = float(row.get("score", 0.0) or 0.0)
        row["score"] = round(base_score + (float(value) - 50.0) * event_weight, 1)
    return rows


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

        parts_list = decorrelate_factors(parts_list, weights=get_strategy(strategy))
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
    industry_standard = ctx.industry_standard or canonical_industry(industry, quote_dict.get("name", ""), code)
    total = ctx.total
    parts = ctx.parts
    rejected = ctx.rejected
    bd = board_type(code)
    row = {
        "code": code,
        "name": quote_dict.get("name", ""),
        "board": bd,
        "industry": industry,
        "industry_standard": industry_standard,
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

if TYPE_CHECKING:
    from business.screening_pipeline import analyze_code, analyze_code_phase1, run_screening


def __getattr__(name: str):
    # 编排层依赖此模块。仅在旧调用方取这三个导出时加载编排层，避免反向导入。
    if name in ("analyze_code", "analyze_code_phase1", "run_screening"):
        from business import screening_pipeline

        return getattr(screening_pipeline, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ScreeningService",
    "AnalyzeContext",
    "ResultRowContext",
    "DATA_DIR",
    "after_close_require_date",
    "fetch_kline_after_close",
    "prefetch_kline_after_close",
    "classify_not_ready",
    "not_ready_kind_from_error",
    "split_not_ready_kinds",
    "format_not_ready_warning",
    "compute_features",
    "compute_factor_parts",
    "compute_weighted_score",
    "normalize_factors_batch",
    "apply_factor_normalization",
    "enrich_deferred_event_scores",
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

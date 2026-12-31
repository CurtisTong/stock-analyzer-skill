"""
专家校准数据管理。

实现 experts/decide.md §六.2 设计的校准机制：
- 记录 debate 预测（record_prediction）
- 验证历史预测（verify_predictions）
- 计算校准因子（compute_calibration_factor）

数据持久化在项目根目录 data/expert_calibration.json。

校准阈值说明（v2.2.0 起显式文档化）：
- 涨跌判定阈值默认 5.0%（A 股经验值）——超过 5% 视为预测"命中"，
  阈值可在 `scoring.yaml` 的 `calibration.calibration_threshold_pct` 字段覆盖。
- 校准因子范围 [-1, 1]：正值 = 专家实际胜率 > 自身评估，负值 = 反之。
- 无校准数据时 8 位 active 专家 rates=[0.5]*8（legacy 8 人不参与校准），均值 0.5，CV=0，factor=0（保持中性）。
"""

import json
import logging
import math
import os
import statistics
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from experts.types import ALL_DIRECTIONS, BEARISH_DIRECTIONS, BULLISH_DIRECTIONS, NEUTRAL_DIRECTION

try:
    import fcntl

    _HAS_FCNTL = True
except ImportError:
    _HAS_FCNTL = False

# 项目根目录 data/
# experts/calibration.py 只有 2 层深（experts/ -> 仓库根），
# 用 parent.parent 定位仓库根；parent.parent.parent 会多退一级，
# 把校准数据写到仓库外的同级目录（沙箱内会 PermissionError）。
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CALIBRATION_FILE = _PROJECT_ROOT / "data" / "expert_calibration.json"

# v1.24.0：胜率卡片最小样本数。events 低于该值时胜率显示"样本不足"而非百分比，
# 防止小样本胜率（如 3 战 3 胜 = 100%）被过度解读（对标 ai-hedge-fund scorecard 口径）。
MIN_CALIBRATION_SAMPLES = 10

# review 2026-12-19（P0-2/P0-4）：经验贝叶斯收缩先验强度。
# 样本越少，胜率越向 0.5 收缩；公式不再使用跨专家 CV 惩罚（会误伤专业化分工）。
CALIBRATION_PRIOR_STRENGTH = 20
CALIBRATION_SCHEMA_VERSION = "calibration_v2"

# v1.24.0：按专家角色分桶的验证窗口（自然日），替换统一 30 天窗。
# 用错误时间窗评价专家会让长线视角被短窗噪声误伤（价值机构 30 天胜率无意义），
# 也会给短线视角发放过长免责期。口径对标 ai-hedge-fund 的 per-analyst horizon。
# 长线价值/趋势 120 交易日 ≈ 180 自然日；行业景气/风险预算 60 交易日 ≈ 90；
# 短线题材/情绪/动量 5-10 交易日 ≈ 14 自然日。
EXPERT_HORIZON_DAYS = {
    "lynch": 180,
    "soros": 180,
    "value_institution": 180,
    "sector_specialist": 90,
    "risk_manager": 90,
    "topic_leader": 14,
    "emotion_tech": 14,
    "momentum_trader": 14,
}
# 未知专家名（含 legacy 旧记录回放）回退 30 天，与旧行为一致
DEFAULT_HORIZON_DAYS = 30

# v1.24.0 反思记忆：每位专家滚动保留的教训条数（对标 TradingAgents-CN
# 分层反思——只存"为什么错"的结构化教训，debate 注入近 2 条）
MAX_LESSONS = 5
LESSON_INJECT_LIMIT = 2


def _expert_horizon(name: str) -> int:
    """单个专家的验证窗口（自然日）。"""
    return EXPERT_HORIZON_DAYS.get(name, DEFAULT_HORIZON_DAYS)


def direction_matches(direction: str, actual_direction: str) -> bool:
    """判断方向判断是否与实际走势一致。

    覆盖 7 级方向标签（含"谨慎看多"/"谨慎看空"——vote_engine 的冲突解决
    路径会产出这两个标签，漏掉会让谨慎方向的预测永远记为失败）。

    Args:
        direction: 预测方向标签
        actual_direction: 实际方向（上涨/下跌/横盘）

    Returns:
        是否一致
    """
    if direction in BULLISH_DIRECTIONS:
        return actual_direction == "上涨"
    if direction in BEARISH_DIRECTIONS:
        return actual_direction == "下跌"
    if direction == NEUTRAL_DIRECTION:
        return actual_direction == "横盘"
    return False


def _directional_return(ret: float, expert_direction: str) -> float:
    """按专家方向调整收益符号（slugging 赔率口径）。

    看空专家"赢"意味着股价下跌（原始收益为负）。若直接用带符号收益，
    看空专家的赔率会是负数（实测 -1.60），语义完全错乱。
    此处统一折算为"相对专家方向的收益"：看多取原值，看空取相反数。
    """
    if expert_direction in BEARISH_DIRECTIONS:
        return -ret
    return ret


def _lesson_cause_tags(expert_name: str, direction: str, actual: str) -> list[str]:
    """规则式错误标签（review P1-3）：比自由文本更利于统计重复模式。"""
    from experts.registry import EXPERT_REGISTRY

    group = ""
    try:
        from experts.registry import _ensure_loaded

        _ensure_loaded()
        profile = EXPERT_REGISTRY.get(expert_name)
        if profile is not None:
            group = getattr(profile, "group", "")
    except Exception as e:
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("experts.calibration.expert_group", e)
        pass
    if direction == NEUTRAL_DIRECTION:
        return ["neutral_missed_trend", "volatility_condition"]
    bullish = direction in BULLISH_DIRECTIONS
    tags = []
    if bullish and actual in ("下跌", "横盘"):
        tags.append("bullish_missed")
        tags.append("signal_decay" if group == "short_term" else "thesis_lag")
    elif not bullish and actual in ("上涨", "横盘"):
        tags.append("bearish_missed")
        tags.append("premature_short" if group == "short_term" else "negative_weight_overestimated")
    else:
        tags.append("direction_mismatch")
    return tags


def _lesson_improvement(expert_name: str, direction: str, actual: str, score: float) -> str:
    """由错误形态生成改进提示（规则式，无 LLM 依赖）。

    按专家所在组（长线/短线）区分措辞：长线错误多为"证伪时滞"，
    短线错误多为"信号衰减过快"，中性错误多为"缺波动率条件"。
    """
    from experts.registry import EXPERT_REGISTRY

    group = ""
    profile = EXPERT_REGISTRY.get(expert_name)
    if profile is not None:
        group = getattr(profile, "group", "")

    if direction == "中性":
        return "中性判断错过单边行情：横盘结论需要波动率/量能条件支撑，条件不足时降为观望并缩短复核周期"

    bullish = direction in BULLISH_DIRECTIONS
    went_down = actual in ("下跌", "横盘")
    if bullish and went_down:
        if group == "short_term":
            return "题材/情绪信号在该窗口内衰减：提高入场门槛（量能/封板质量确认）或缩短持有预期"
        return "低估证伪时滞：检查逻辑兑现所需窗口是否超过自身 horizon，或补充更硬的证伪条件"
    if not bullish and not went_down:
        if group == "short_term":
            return "看空过早：强势标的的趋势惯性超出预期，需等待量价破坏信号再行动"
        return "高估了负面因素权重：重新核验估值/基本面证据是否被短期动量压制"
    return "方向与实际不符：复核打分依据中权重最高的证据项是否仍然成立"


# legacy 专家名 -> 合并后的 active 专家名。
# 校准数据历史上按 legacy 名记录（buffett/duan_yongping 等），但这些专家
# 已合并进 active 专家（value_institution/emotion_tech/topic_leader）。
# 迁移时将 legacy 记录的 events/correct 合并到对应的 active 记录。
_CALIBRATION_LEGACY_TO_MERGED = {
    "buffett": "value_institution",
    "duan_yongping": "value_institution",
    "chaogu_yangjia": "emotion_tech",
    "zuoshou_xinyi": "emotion_tech",
    "xu_xiang": "topic_leader",
    "zhao_laoge": "topic_leader",
}


def _get_all_expert_names() -> list:
    """从注册表动态获取全部专家名（16 份：8 active + 8 legacy）。"""
    from experts.registry import EXPERT_REGISTRY, _ensure_loaded

    _ensure_loaded()  # EXPERT_REGISTRY 为惰性加载，直接 import 时为空
    return list(EXPERT_REGISTRY.keys())


def _threshold_bucket(days: int) -> str:
    """把验证窗口天数映射到阈值分桶（与 get_expert_profile 的 short/mid/long 对齐）。"""
    if days <= 30:
        return "short"
    if days <= 90:
        return "medium"
    return "long"


def _get_calibration_config() -> dict:
    """读取 scoring.yaml 的 calibration 段；不可用时返回空 dict（不阻断）。"""
    try:
        from config.loader import ConfigLoader

        cfg = ConfigLoader.load("scoring.yaml")
        section = cfg.get("calibration", {})
        return section if isinstance(section, dict) else {}
    except (KeyError, ValueError, TypeError, ImportError, ModuleNotFoundError) as e:
        # （v1.26.0）白名单补 ImportError：config.loader 位于 scripts/ 下，
        # experts 包对它有隐式 sys.path 依赖——路径未就绪时抛 ModuleNotFoundError。
        logging.getLogger(__name__).debug("校准配置加载失败，使用默认值: %s", e)
        return {}


def _get_calibration_threshold(horizon_days: int | None = None) -> float:
    """从 scoring.yaml 读取校准阈值（v1.7.1 起可配置；review 2026-12-19 P0-1 支持按窗口分桶）。

    Args:
        horizon_days: 验证窗口自然日数；None 时返回兜底阈值（保持旧调用兼容）。

    Returns:
        涨跌判定阈值（%），默认 5.0。
    """
    cal_cfg = _get_calibration_config()
    try:
        if horizon_days is not None:
            thresholds = cal_cfg.get("calibration_thresholds_pct")
            if isinstance(thresholds, dict):
                bucket = _threshold_bucket(horizon_days)
                value = thresholds.get(bucket, thresholds.get("mid" if bucket == "medium" else bucket))
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    if math.isfinite(float(value)) and float(value) >= 0:
                        return float(value)
        return float(cal_cfg.get("calibration_threshold_pct", 5.0))
    except (KeyError, ValueError, TypeError) as e:
        logging.getLogger(__name__).debug("校准阈值配置无效，使用默认 5.0%%: %s", e)
        return 5.0


def _threshold_for_window(days: int) -> float:
    """按窗口取阈值；兼容测试/旧调用对无参 `_get_calibration_threshold` 的 monkeypatch。"""
    try:
        return _get_calibration_threshold(days)
    except TypeError:
        return _get_calibration_threshold()


def _benchmark_config() -> tuple[bool, str]:
    """返回 (是否启用基准超额收益, 基准代码)。"""
    cal_cfg = _get_calibration_config()
    enabled = cal_cfg.get("benchmark_enabled", False)
    code = cal_cfg.get("benchmark_code", "sh000300")
    return (bool(enabled), str(code) if code else "sh000300")


def _calibration_prior_strength() -> float:
    cal_cfg = _get_calibration_config()
    value = cal_cfg.get("calibration_prior_strength", CALIBRATION_PRIOR_STRENGTH)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)) and value > 0:
        return float(value)
    return float(CALIBRATION_PRIOR_STRENGTH)


def wilson_interval(correct: int, events: int, z: float = 1.96) -> tuple[float, float] | None:
    """二项比例 Wilson 95% 置信区间（返回 0-1 比例）；无样本返回 None。"""
    if not isinstance(correct, (int, float)) or not isinstance(events, (int, float)):
        return None
    if events <= 0 or correct < 0 or correct > events:
        return None
    p = correct / events
    denom = 1.0 + z * z / events
    mid = (p + z * z / (2.0 * events)) / denom
    half = z * math.sqrt(p * (1.0 - p) / events + z * z / (4.0 * events * events)) / denom
    return max(0.0, mid - half), min(1.0, mid + half)


def _bar_adjust(bar: object) -> str | None:
    """从 KlineBar / dict 取复权口径，缺字段返回 None（兼容旧 fixture）。"""
    if isinstance(bar, dict):
        value = bar.get("adjust")
    else:
        value = getattr(bar, "adjust", None)
    return value if isinstance(value, str) else None


def _empty_data() -> dict:
    """空校准数据：仅 8 位 active 专家占位（legacy 不参与校准）。"""
    from experts.registry import EXPERT_REGISTRY, _ensure_loaded

    _ensure_loaded()
    return {
        "predictions": [],
        "experts": {
            name: {"events": 0, "correct": 0, "last_updated": None} for name, p in EXPERT_REGISTRY.items() if p.active
        },
    }


def _migrate_synthetic_experts(data: dict) -> dict:
    """把合成（回测初始化）的胜率统计与真实结算统计分开（幂等）。

    **问题**：校准库可用 `calibration_backfill.py` 从回测结论初始化，
    写入的 experts[].events/correct 是**回测合成的胜率**，不是真实预测的
    结算结果。二者若混在同一字段里，真实样本结算后无法区分——因子计算
    会把合成胜率与真实胜率一起算，生产 short_term=-0.5722 就是这样一个
    合成产物（来自 60 天回测），它让每次 debate 的信心被扣最多 5.7 分。

    **迁移**：合成来源的库首次加载时，把现有 events/correct 移到
    `synthetic_events`/`synthetic_correct`，events/correct 归零——
    之后 verify 的真实结算只累加 events/correct，因子计算自然只看到
    真实样本。

    幂等：以 `synthetic_events` 字段是否存在为标记。
    """
    if not is_synthetic_calibration(data):
        return data
    for rec in (data.get("experts") or {}).values():
        if not isinstance(rec, dict):
            continue
        if "synthetic_events" in rec:
            continue  # 已迁移
        rec["synthetic_events"] = rec.get("events", 0)
        rec["synthetic_correct"] = rec.get("correct", 0)
        rec["events"] = 0
        rec["correct"] = 0
    return data


def _migrate_legacy_experts(data: dict) -> dict:
    """将 legacy 专家名记录合并到对应的 active 专家名（幂等）。

    校准数据历史上按 legacy 名（buffett/duan_yongping/chaogu_yangjia/
    zuoshou_xinyi/xu_xiang/zhao_laoge）记录，但这些专家已合并进 active 专家
    （value_institution/emotion_tech/topic_leader）。record_prediction 现在写
    active 名，verify_predictions 用 `expert_name in data["experts"]` 过滤，
    若不迁移则新预测的专家校准数据永远不更新（静默数据丢失）。

    合并规则：events/correct 相加，last_updated 取较新者。迁移后删除 legacy 键，
    并写入 ``_migrated`` 标志避免重复迁移。
    """
    if data.get("_migrated"):
        return data

    experts = data.get("experts", {})
    grouped: dict[str, list[dict]] = {}
    for legacy_name, active_name in _CALIBRATION_LEGACY_TO_MERGED.items():
        legacy = experts.pop(legacy_name, None)
        if isinstance(legacy, dict):
            grouped.setdefault(active_name, []).append(legacy)

    counter_fields = (
        "events",
        "correct",
        "slug_win_sum",
        "slug_win_n",
        "slug_loss_sum",
        "slug_loss_n",
        "direction_return_sum",
        "direction_return_n",
        "synthetic_events",
        "synthetic_correct",
    )
    for active_name, legacy_recs in grouped.items():
        # review P2：同一 active 的多个 legacy 子专家往往在同一条预测上同时打分，
        # 直接相加会重复计数同一结果。取贡献最大的一个 legacy 记录作为代表，
        # 并合并教训列表与最新时间，避免虚增样本。
        representative = max(
            legacy_recs,
            key=lambda rec: (int(rec.get("events", 0) or 0), int(rec.get("correct", 0) or 0)),
        )
        active = experts.get(active_name)
        if active is None:
            active = dict(representative)
            active["lessons"] = []
            experts[active_name] = active
        else:
            for field in counter_fields:
                value = representative.get(field, 0)
                if value:
                    active[field] = active.get(field, 0) + value
            lu_active = active.get("last_updated") or ""
            lu_legacy = representative.get("last_updated") or ""
            active["last_updated"] = max(lu_active, lu_legacy)
        lessons = []
        seen = set()
        for rec in [active, *legacy_recs]:
            for item in rec.get("lessons") or []:
                marker = json.dumps(item, ensure_ascii=False, sort_keys=True)
                if marker not in seen:
                    seen.add(marker)
                    lessons.append(item)
        lessons.sort(key=lambda item: str(item.get("date", "")))
        if lessons:
            active["lessons"] = lessons[-MAX_LESSONS:]

    data["experts"] = experts
    data["_migrated"] = True
    return data


def _ensure_active_experts(data: dict) -> dict:
    """只保留 active 专家条目，并为缺失的 active 专家补齐占位（events=0/correct=0）。

    v1.23.1 修复：迁移只处理 legacy 名 → active 名，从未跑过 legacy 的
    active 专家（sector_specialist/risk_manager/momentum_trader）不会自然
    长出条目；而 verify_predictions 用 `expert_name in data["experts"]`
    过滤，缺条目 ⇒ 校准数据对这些专家**永远不更新**（闭环失效）。

    同时把 legacy 占位条目清掉——legacy 8 人已合并迁移（_migrate_legacy_experts
    会删除其键），不参与 debate，也不应出现在校准库/胜率卡片中。

    补齐后：debate 胜率卡片可渲染全部 8 位 active 专家（无历史显示
    "样本不足"而非缺行），到期验证也能给这 3 位专家累计数据。
    """
    from experts.registry import EXPERT_REGISTRY, _ensure_loaded

    _ensure_loaded()  # EXPERT_REGISTRY 为惰性加载，直接 import 时为空
    active_names = {n for n, p in EXPERT_REGISTRY.items() if p.active}
    experts = {n: r for n, r in data.get("experts", {}).items() if n in active_names}
    for name in active_names:
        experts.setdefault(name, {"events": 0, "correct": 0, "last_updated": None})
    data["experts"] = experts
    return data


def _load(strict: bool = False) -> dict:
    """读取校准数据。

    Args:
        strict: True 表示这是**写路径**（record/verify），文件损坏时抛错中止，
            防止后续 _save() 用空结构覆盖历史；False 表示只读路径（报告/因子），
            损坏时降级为空数据并告警，不阻断调用方。
    """
    if _CALIBRATION_FILE.exists():
        try:
            raw = _CALIBRATION_FILE.read_text(encoding="utf-8")
        except OSError:
            if strict:
                raise
            return _empty_data()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            # （v1.26.0）文件损坏时不得静默返回空数据——后续任何一次 _save()
            # 都会用空结构覆盖原文件，历史永久丢失且无告警。现在：
            # 只读查询仅告警，写路径才备份并中止。
            if not strict:
                logging.getLogger(__name__).error("校准文件损坏（%s），请人工修复后重试", e)
                return _empty_data()
            backup = _CALIBRATION_FILE.with_suffix(f".corrupted-{datetime.now().strftime('%Y%m%d%H%M%S')}.json")
            try:
                backup.write_text(raw, encoding="utf-8")
                backup_desc = str(backup)
            except OSError:
                backup_desc = "(备份失败)"  # 备份失败不掩盖原始错误
            logger = logging.getLogger(__name__)
            logger.error(
                "校准文件损坏（%s），已备份至 %s；请人工修复后重试",
                e,
                backup_desc,
            )
            raise ValueError(f"校准文件损坏，已中止写操作以防覆盖历史: {_CALIBRATION_FILE}") from e
        return _ensure_active_experts(_migrate_synthetic_experts(_migrate_legacy_experts(data)))
    return _empty_data()


def _save(data: dict, assume_locked: bool = False) -> None:
    """原子写入校准文件。

    Args:
        data: 校准数据
        assume_locked: 调用方已通过 `_calibration_lock()` 持锁。
            必须为 True，否则**同进程不同 fd 对同一 lock 文件 flock EX 会
            阻塞死锁**（flock 锁的是 open file description）。
    """
    _CALIBRATION_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock_path = _CALIBRATION_FILE.with_suffix(".json.lock")
    lock_fd = None
    try:
        if _HAS_FCNTL and not assume_locked:
            lock_fd = open(lock_path, "w")
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        fd, tmp = tempfile.mkstemp(dir=_CALIBRATION_FILE.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, _CALIBRATION_FILE)
        except (OSError, TypeError, ValueError) as e:
            logging.getLogger(__name__).debug("校准文件写入失败: %s", e)
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    finally:
        if lock_fd is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            lock_fd.close()


@contextmanager
def _calibration_lock():
    """校准库的跨进程排他锁，覆盖整个 read-modify-write。

    （v1.26.0）原实现只在 `_save` 内部加锁——锁只覆盖"写"这一瞬，
    "读 → 改 → 写"整体不是原子的：两个进程并发时都读到旧数据，
    各自改完各自写，后写者覆盖先写者（丢更新）。现在锁覆盖整个事务。

    用法：
        with _calibration_lock():
            data = _load(strict=True)
            ... 修改 data ...
            _save(data, assume_locked=True)
    """
    _CALIBRATION_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = _CALIBRATION_FILE.with_suffix(".json.lock")
    lock_fd = None
    try:
        if _HAS_FCNTL:
            lock_fd = open(lock_path, "w")
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        yield
    finally:
        if lock_fd is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            lock_fd.close()


def _normalize_expert_scores(expert_scores: Dict[str, float]) -> Dict[str, float]:
    """将 expert_scores 的键从 legacy 名归一化为 active 名。

    输入可能含 legacy 名（buffett/duan_yongping 等，来自 CLI 或旧版 debate），
    归一化后统一为 active 名，确保 verify_predictions 的 ``in`` 检查能匹配
    data["experts"]（后者经 _migrate_legacy_experts 也为 active 名）。
    同一 active 名多次映射时取较高分（反映较乐观的专家观点）。
    """
    normalized: Dict[str, float] = {}
    for name, score in expert_scores.items():
        active_name = _CALIBRATION_LEGACY_TO_MERGED.get(name, name)
        if active_name in normalized:
            normalized[active_name] = max(normalized[active_name], score)
        else:
            normalized[active_name] = score
    return normalized


def get_kline_return(stock_code: str, start_date: str, end_date: str) -> float:
    """获取股票在 [start_date, end_date] 区间的收益率%（v2.4.3 引入）。

    作为 verify_predictions 的 get_price_fn 回调实现。基于日线 K 线数据，
    按日期匹配起止日的收盘价计算收益率。匹配不到精确日时取最近的交易日。

    Args:
        stock_code: 股票代码（sh600989 / sz000807）
        start_date: 起始日期（YYYY-MM-DD）
        end_date: 结束日期（YYYY-MM-DD）

    Returns:
        收益率百分比（如 12.5 表示 +12.5%）。数据不可得时抛 ValueError。

    Raises:
        ValueError: K 线数据获取失败或起止日均无匹配
    """
    try:
        from data import get_kline  # type: ignore[attr-defined]
    except ImportError as e:
        raise ValueError(f"无法导入 data.get_kline: {e}") from e

    # 取足够长的日线覆盖 start_date 到 end_date。
    # （v1.26.0）：原实现固定 datalen=120（≈168 自然日），而长线专家的
    # horizon 是 180 自然日（≈130 交易日）——K 线覆盖不到窗口起点，
    # "取 >= start_date 的第一个交易日"会落到 13 天之后，窗口被静默缩短，
    # 长线专家的正确/错误判定双向失真（生产 long factor=-0.2886 由此而来）。
    # 现在按实际区间长度换算所需交易日数并留出冗余。
    start = datetime.strptime(start_date, "%Y-%m-%d")
    end = datetime.strptime(end_date, "%Y-%m-%d")
    span_days = (end - start).days
    if span_days <= 0:
        raise ValueError("验证到期日必须晚于预测日")
    # 日线接口从当前向前取，补结算旧窗口时也要覆盖预测日。
    lookback = max(span_days, (datetime.now() - start).days)
    required_bars = max(120, int(lookback / 7 * 5 * 1.15) + 30)
    # review P1-5：必须优先要求前复权（qfq），降级到不复权源会因除权除息失真。
    try:
        bars = get_kline(stock_code, scale=240, datalen=required_bars, adjust="qfq", strict_adjust=False)
    except TypeError as exc:
        if "adjust" not in str(exc) and "keyword" not in str(exc):
            raise
        # 兼容旧测试/旧调用的简化 get_kline(code, scale, datalen) 签名。
        bars = get_kline(stock_code, scale=240, datalen=required_bars)
    if not bars:
        raise ValueError(f"获取 {stock_code} K 线数据为空")
    actual_adjust = _bar_adjust(bars[0]) if bars else None
    if actual_adjust in ("none", ""):
        logging.getLogger(__name__).warning(
            "校准取价未取得前复权数据（%s adjust=%r），收益率可能受除权除息影响",
            stock_code,
            actual_adjust,
        )

    # 按日期索引收盘价
    by_day = {}
    for bar in bars:
        day = getattr(bar, "day", None) or bar.get("day")
        close = getattr(bar, "close", None)
        if close is None:
            close = bar.get("close")
        if day and close is not None:
            by_day[day] = float(close)

    if not by_day:
        raise ValueError(f"{stock_code} K 线数据无有效 day/close 字段")

    # 只取窗口内行情。按交易日历核实两端，防止用过期收盘价提前结算。
    from data.config import is_trading_day

    while start < end and not is_trading_day(start.date()):
        start += timedelta(days=1)
    while end > start and not is_trading_day(end.date()):
        end -= timedelta(days=1)
    if start >= end:
        raise ValueError(f"{stock_code} 验证窗口缺少两个交易日")
    first, last = start.date().isoformat(), end.date().isoformat()
    if first not in by_day or last not in by_day:
        raise ValueError(f"{stock_code} K 线覆盖不足，需核实 {first} 与 {last} 的收盘价")
    start_close, end_close = by_day[first], by_day[last]
    if not all(math.isfinite(price) and price > 0 for price in (start_close, end_close)):
        raise ValueError(f"{stock_code} 在 [{start_date}, {end_date}] 区间无有效价格")

    return (end_close / start_close - 1) * 100


def get_benchmark_return(stock_code: str, start_date: str, end_date: str) -> float:
    """基准指数区间收益率%（用于超额收益口径；review P0-1）。"""
    _enabled, benchmark_code = _benchmark_config()
    return get_kline_return(benchmark_code, start_date, end_date)


def benchmark_verification_enabled() -> bool:
    enabled, code = _benchmark_config()
    return bool(enabled and code)


def calibration_weights_allowed() -> bool:
    """校准因子/分组权重是否允许影响默认决策（review P1-6）。

    config 默认 `weights_enabled: auto`：只有系统概率记分样本达标且
    Brier Skill Score > 0 时才开启；显式 true/false 可覆盖。
    """
    setting = _get_calibration_config().get("weights_enabled", "auto")
    if setting is True or str(setting).strip().lower() == "true":
        return True
    if setting is False or str(setting).strip().lower() == "false":
        return False
    card = compute_system_scorecard()
    return bool(
        card.get("status") == "ok"
        and isinstance(card.get("brier_skill_score"), (int, float))
        and card["brier_skill_score"] > 0
    )


_MARKET_LABELS = {
    "bull": "牛市",
    "bear": "熊市",
    "sideways": "震荡",
    "panic": "冰点",
    "euphoria": "亢奋",
    "defensive": "防御型",
}
INVESTMENT_HORIZONS = ("short", "medium", "long")


def market_label(state: object) -> str | None:
    """兼容 market_anchor 的英文枚举和 detector 的中文标签，缺数据不推断。"""
    if not isinstance(state, str):
        return None
    state = state.strip().lower()
    return state if state in _MARKET_LABELS.values() else _MARKET_LABELS.get(state)


_OUTCOME_KEYS = ("up", "down", "flat")
_OUTCOME_KEY_ALIASES = {
    "up": "up",
    "上涨": "up",
    "down": "down",
    "下跌": "down",
    "flat": "flat",
    "横盘": "flat",
}


def _normalize_probabilities(probabilities: dict | None) -> dict[str, float] | None:
    """校验并归一化三分类概率（键可为 up/down/flat 或 上涨/下跌/横盘）。"""
    if probabilities is None:
        return None
    if not isinstance(probabilities, dict):
        raise ValueError("probabilities 必须是字典")
    out: dict[str, float] = {}
    for key, value in probabilities.items():
        mapped = _OUTCOME_KEY_ALIASES.get(str(key).strip())
        if mapped is None:
            raise ValueError(f"probabilities 含未知结果键: {key}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError(f"probabilities[{key}] 必须为有限数值")
        if float(value) < 0:
            raise ValueError(f"probabilities[{key}] 不能为负")
        out[mapped] = float(value)
    if set(out) != set(_OUTCOME_KEYS):
        raise ValueError("probabilities 必须同时包含上涨/下跌/横盘三类")
    total = sum(out.values())
    if total <= 0:
        raise ValueError("probabilities 之和必须大于 0")
    return {key: round(out[key] / total, 6) for key in _OUTCOME_KEYS}


def _direction_probabilities(direction: str, confidence: float | None) -> dict[str, float] | None:
    """由方向+信心指数生成单调、方向一致的三分类概率（review P0-3 / B3 修复）。

    B3 修复：旧实现直接令 ``p = confidence / 100``，当低信心（如 5.1 或 0.7）时，
    所预测方向的概率（0.01）远低于另外两个反方向（各 0.495），导致「强烈看空」
    落库为 ``down=0.01, up=0.495, flat=0.495`` 的概率倒挂。
    现改为保序映射到 ``[1/3, 0.99]``：
    - ``confidence = 0`` → 均匀分布 ``(1/3, 1/3, 1/3)``（无把握但不反向押注）；
    - ``confidence = 100`` → 目标方向 ``0.99``、其余两类各 ``0.005``；
    - 目标方向概率恒 ≥ 其余两类，且三类之和恒为 1.0。
    """
    if confidence is None or isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return None
    if not math.isfinite(float(confidence)):
        return None
    c = max(0.0, min(100.0, float(confidence))) / 100.0
    base = 1.0 / 3.0
    p = base + c * (0.99 - base)
    rest = round((1.0 - p) / 2.0, 6)
    main_p = round(1.0 - 2.0 * rest, 6)
    if direction in BULLISH_DIRECTIONS:
        return {"up": main_p, "flat": rest, "down": rest}
    if direction in BEARISH_DIRECTIONS:
        return {"down": main_p, "flat": rest, "up": rest}
    if direction == NEUTRAL_DIRECTION:
        return {"flat": main_p, "up": rest, "down": rest}
    return None


def _validate_prediction_payload(direction: str, expert_scores: Dict[str, float]) -> Dict[str, float]:
    """校验方向与评分数值，避免脏数据在 verify 阶段中断整轮结算（review P2）。"""
    if direction not in ALL_DIRECTIONS:
        raise ValueError(f"未知预测方向: {direction}")
    if not isinstance(expert_scores, dict) or not expert_scores:
        raise ValueError("expert_scores 必须是非空字典")
    clean: Dict[str, float] = {}
    for name, score in expert_scores.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("专家名必须是非空字符串")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)):
            raise ValueError(f"专家 {name} 的评分必须为有限数值")
        clean[name] = float(score)
    return clean


def record_prediction(
    stock_code: str,
    expert_scores: Dict[str, float],
    direction: str,
    composite_score: float = 0.0,
    verify_days: int = 30,
    timestamp: Optional[str] = None,
    *,
    market_state: str | None = None,
    horizon: str | None = None,
    confidence: float | None = None,
    probabilities: dict | None = None,
    abstained_experts: list[str] | None = None,
    rubric_version: str | None = None,
    model_version: str | None = None,
) -> str:
    """记录一次 debate 预测。

    同日同股在首次结算前以最后一次 debate 为准，已有结算时保留当时的预测和结果。

    Args:
        stock_code: 股票代码（如 sh600989）
        expert_scores: {expert_name: score} 各专家评分
        direction: 最终方向（强烈看多/看多/中性/看空/强烈看空）
        composite_score: 调整后综合分
        verify_days: 多少天后验证（默认30）
        timestamp: ISO 格式时间戳，默认 now
        market_state: 预测当时的市场标签，缺失留空
        horizon: 投资期限，与每位专家的验证窗口独立

    Returns:
        预测记录 ID
    """
    ts = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    date = ts[:10]
    verify_after = (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=verify_days)).strftime("%Y-%m-%d")
    direction = str(direction).strip()
    expert_scores = _validate_prediction_payload(direction, expert_scores)
    composite_score = float(composite_score) if not isinstance(composite_score, bool) else 0.0
    if not math.isfinite(composite_score):
        raise ValueError("composite_score 必须为有限数值")

    pred_id = f"pred_{date.replace('-', '')}_{stock_code}"
    context = {
        "market_state": market_label(market_state),
        "horizon": horizon if horizon in INVESTMENT_HORIZONS else None,
        "source": "debate" if timestamp is None else "historical",
    }
    prob_vector = _normalize_probabilities(probabilities) or _direction_probabilities(direction, confidence)
    meta_fields = {
        "schema_version": CALIBRATION_SCHEMA_VERSION,
        "confidence": (
            round(float(confidence), 2)
            if isinstance(confidence, (int, float))
            and not isinstance(confidence, bool)
            and math.isfinite(float(confidence))
            else None
        ),
        "probabilities": prob_vector,
        "abstained_experts": sorted({str(n) for n in (abstained_experts or []) if isinstance(n, str)}),
        "rubric_version": rubric_version or os.environ.get("EXPERT_RUBRIC_VERSION") or None,
        "model_version": model_version or os.environ.get("EXPERT_MODEL_VERSION") or None,
    }

    # 归一化 expert_scores 键为 active 名（legacy 名 -> merged active 名）
    expert_scores = _normalize_expert_scores(expert_scores)

    # v1.24.0 horizon 分桶：每位专家按自己的验证窗口算到期日；
    # 顶层 verify_after 取所有专家中最短窗口（最早到期日），保持旧字段语义可用
    expert_horizons = {
        name: (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=_expert_horizon(name))).strftime("%Y-%m-%d")
        for name in expert_scores
    }
    if expert_horizons:
        verify_after = min(verify_after, min(expert_horizons.values()))

    # （v1.26.0）整个"读 → 改 → 写"在跨进程排他锁内完成——原实现只锁写，
    # 并发时后写者会覆盖先写者（丢更新）。
    with _calibration_lock():
        data = _load(strict=True)

        # 旧版 ID 格式可能不同，按同日同股一起去重。
        for prev in data["predictions"]:
            if prev.get("id") != pred_id and (prev.get("stock"), prev.get("date")) != (stock_code, date):
                continue
            pred_id = prev.get("id") or pred_id
            # 结算已计入胜率，重放导入不能改写原始判断或通过删掉再加回专家重复计数。
            if prev.get("verified") or prev.get("settled_experts") or prev.get("window_results"):
                return pred_id
            # review P1-2：未结算前的同日覆盖保留旧版本审计，避免无痕改写。
            superseded = prev.setdefault("superseded", [])
            superseded.append(
                {
                    "revision": prev.get("revision", 1),
                    "direction": prev.get("direction"),
                    "composite_score": prev.get("composite_score"),
                    "expert_scores": prev.get("expert_scores"),
                    "confidence": prev.get("confidence"),
                    "probabilities": prev.get("probabilities"),
                    "market_state": prev.get("market_state"),
                    "horizon": prev.get("horizon"),
                    "abstained_experts": prev.get("abstained_experts"),
                }
            )
            del superseded[:-10]
            prev["revision"] = int(prev.get("revision", 1)) + 1
            prev["id"] = pred_id
            prev.update(context)
            prev.update(meta_fields)
            prev["expert_scores"] = expert_scores
            prev["direction"] = direction
            prev["composite_score"] = composite_score
            prev["verify_after"] = verify_after
            prev["expert_horizons"] = expert_horizons
            prev.pop("marked_experts", None)
            _save(data, assume_locked=True)
            return pred_id

        record = {
            **context,
            **meta_fields,
            "id": pred_id,
            "stock": stock_code,
            "date": date,
            "direction": direction,
            "composite_score": composite_score,
            "expert_scores": expert_scores,
            "revision": 1,
            "superseded": [],
            "verified": False,
            "verify_after": verify_after,
            "expert_horizons": expert_horizons,
            "settled_experts": [],
            "window_results": {},
            "actual_window_end": None,
            "actual_return": None,
            "actual_direction": None,
        }
        data["predictions"].append(record)
        _save(data, assume_locked=True)
        return pred_id


def _prediction_correct(direction: str | None, actual_direction: str | None) -> bool | None:
    """旧记录方向缺失时无法判定对错。"""
    if direction not in ALL_DIRECTIONS or actual_direction not in ("上涨", "下跌", "横盘"):
        return None
    return direction_matches(direction, actual_direction)


def _prediction_horizons(pred: dict) -> dict:
    """只使用记录内的到期日，旧版单窗口记录沿用 verify_after。"""
    if pred.get("expert_horizons"):
        return pred["expert_horizons"]
    return {name: pred.get("verify_after") for name in pred.get("expert_scores") or {}}


def _due_experts(horizons: dict, pending: set, today: str) -> list[str]:
    return sorted(name for name in pending if horizons.get(name) and horizons[name] <= today)


def verify_predictions(
    days: int = 30,
    get_price_fn=None,
    mark_only: bool = False,
    get_benchmark_fn=None,
) -> Dict[str, Any]:
    """验证到期的历史预测（v1.24.0 起按专家 horizon 分桶结算）。

    每位专家按自己的验证窗口（EXPERT_HORIZON_DAYS）独立到期独立结算：
    一条预测里短线专家（14 天）先结算，长线专家（180 天）到期后补结算。
    全部专家结算完毕才置 ``verified=True``。旧记录无 ``expert_horizons``
    字段时沿用顶层 ``verify_after`` 一次性结算，行为与旧版一致。

    Args:
        days: 兼容参数（旧签名保留，实际窗口以记录内 expert_horizons 为准）
        get_price_fn: 可选的获取股票收益率函数。
            签名: get_price_fn(stock_code, start_date, end_date) -> float (收益率%)
            为 None 时跳过实际收益率计算。
        mark_only: 仅标记到期但不获取价格（无网络环境用）。
            注意：mark_only=True 不更新校准数据（events/correct 不变），
            且**不**把专家标记为已结算——只记入 marked_experts 供提示。
            （v1.26.0 修正）原实现把 mark_only 也加入 settled，导致后续
            带 get_price_fn 的验证会跳过这些专家，样本永久无法结算。

    Returns:
        {"verified": int, "updated_experts": int, "skipped": int, "details": [...]}
    """
    # （v1.26.0）整个"读 → 改 → 写"在跨进程排他锁内完成——原实现只锁写，
    # 并发 verify 时后写者会覆盖先写者（丢更新）。
    with _calibration_lock():
        result = _verify_predictions_locked(
            days=days,
            get_price_fn=get_price_fn,
            mark_only=mark_only,
            get_benchmark_fn=get_benchmark_fn,
        )
    return result


def _verify_predictions_locked(
    days: int = 30,
    get_price_fn=None,
    mark_only: bool = False,
    get_benchmark_fn=None,
) -> Dict[str, Any]:
    """verify_predictions 的实现体（调用方须已持有 _calibration_lock）。"""
    data = _load(strict=True)
    today = datetime.now().strftime("%Y-%m-%d")
    verified_count = 0
    skipped_count = 0
    updated = 0
    details = []

    from experts import direction_from_score

    for pred in data["predictions"]:
        if pred.get("verified"):
            continue

        horizons = _prediction_horizons(pred)
        expert_scores = pred.get("expert_scores") or {}
        settled = set(pred.get("settled_experts") or [])
        marked = set(pred.get("marked_experts") or [])
        pending = set(expert_scores) - settled
        due = _due_experts(horizons, pending - marked if mark_only else pending, today)
        if not due:
            continue

        # 每个到期日只取价一次。失败和仅标记的窗口不生成结果，留待下次验证。
        windows = {}
        pred_direction = pred.get("direction", "")
        if get_price_fn is not None and not mark_only:
            for window_end in sorted({horizons[n] for n in due}):
                try:
                    actual_return = get_price_fn(pred["stock"], pred["date"], window_end)
                    if isinstance(actual_return, bool) or not math.isfinite(actual_return):
                        raise ValueError("实际收益率无效")
                    window_days = max(
                        0,
                        (datetime.strptime(window_end, "%Y-%m-%d") - datetime.strptime(pred["date"], "%Y-%m-%d")).days,
                    )
                    threshold = _threshold_for_window(window_days)
                    benchmark_return = None
                    if get_benchmark_fn is not None:
                        try:
                            bench = get_benchmark_fn(pred["stock"], pred["date"], window_end)
                            if isinstance(bench, bool) or not math.isfinite(bench):
                                raise ValueError("基准收益率无效")
                            benchmark_return = float(bench)
                        except (KeyError, ValueError, TypeError, OSError) as e:
                            logging.getLogger(__name__).debug(
                                "获取 %s 基准收益率失败，回退绝对收益: %s", pred["stock"], e
                            )
                            benchmark_return = None
                    scored_return = actual_return - benchmark_return if benchmark_return is not None else actual_return
                    if scored_return > threshold:
                        actual_direction = "上涨"
                    elif scored_return < -threshold:
                        actual_direction = "下跌"
                    else:
                        actual_direction = "横盘"
                    windows[window_end] = {
                        "actual_return": actual_return,
                        "actual_direction": actual_direction,
                        "correct": _prediction_correct(pred_direction, actual_direction),
                        "experts": {},
                    }
                    # 附加口径放在窗口字典之外，保持 window_results 历史结构兼容。
                    pred.setdefault("window_thresholds", {})[window_end] = round(threshold, 4)
                    pred.setdefault("window_scored_returns", {})[window_end] = round(float(scored_return), 4)
                    if benchmark_return is not None:
                        pred.setdefault("window_benchmark_returns", {})[window_end] = round(benchmark_return, 4)
                except (KeyError, ValueError, TypeError) as e:
                    logging.getLogger(__name__).debug("获取 %s 实际收益率失败: %s", pred["stock"], e)

        if not mark_only and not windows:
            # 本轮到期专家的价格全部获取失败：跳过等待下次验证（v2.4.3 语义）
            skipped_count += 1
            details.append(
                {
                    "id": pred.get("id"),
                    "stock": pred["stock"],
                    "direction": pred.get("direction", ""),
                    "actual_return": None,
                    "actual_direction": None,
                    "correct": None,
                    "skipped": True,
                }
            )
            continue

        newly_settled = []
        for expert_name in due:
            window = windows.get(horizons[expert_name])
            if window is None:
                if mark_only:
                    marked.add(expert_name)
                continue

            actual_direction = window["actual_direction"]
            expert_direction = direction_from_score(expert_scores[expert_name])
            is_correct = direction_matches(expert_direction, actual_direction)
            window["experts"][expert_name] = {
                "score": expert_scores[expert_name],
                "direction": expert_direction,
                "correct": is_correct,
            }
            settled.add(expert_name)
            newly_settled.append(expert_name)
            marked.discard(expert_name)
            if expert_name not in data["experts"]:
                continue
            # （v1.26.0）残缺条目兜底：老数据/手工编辑可能缺 events 键，
            # 直接 += 会抛 KeyError 中断**整轮 verify**（_save 不执行，
            # 所有专家零进度）。改为从 0 起算。
            rec = data["experts"][expert_name]
            rec["events"] = rec.get("events", 0) + 1
            updated += 1
            direction_return = _directional_return(window["actual_return"], expert_direction)
            if is_correct:
                rec["correct"] = rec.get("correct", 0) + 1
                # v1.24.0 slugging 口径（ai-hedge-fund scorecard）：
                # 赢时结算的平均收益，仅统计方向性判断（中性正确不进入赔率）
                if expert_direction != NEUTRAL_DIRECTION:
                    rec["slug_win_sum"] = rec.get("slug_win_sum", 0.0) + direction_return
                    rec["slug_win_n"] = rec.get("slug_win_n", 0) + 1
            else:
                # v1.24.0 反思记忆：错误结算生成结构化教训（滚动保留 MAX_LESSONS 条）
                cause_tags = _lesson_cause_tags(expert_name, expert_direction, actual_direction)
                existing_lessons = rec.get("lessons") or []
                recurrence = 1 + sum(
                    1 for item in existing_lessons if set(item.get("cause_tags") or []) & set(cause_tags)
                )
                lesson = {
                    "date": pred.get("date", ""),
                    "stock": pred.get("stock", ""),
                    "direction": expert_direction,
                    "score": expert_scores[expert_name],
                    "actual_direction": actual_direction,
                    "actual_return": window["actual_return"],
                    "window_days": _expert_horizon(expert_name),
                    "horizon_bucket": _threshold_bucket(_expert_horizon(expert_name)),
                    "cause_tags": cause_tags,
                    "recurrence": recurrence,
                    "lesson": (
                        f"预测{expert_direction}({expert_scores[expert_name]:.0f}分)"
                        f"但{_expert_horizon(expert_name)}日窗口实际{actual_direction}"
                        f"（{window['actual_return']:+.1f}%）"
                    ),
                    "improvement": _lesson_improvement(
                        expert_name, expert_direction, actual_direction, expert_scores[expert_name]
                    ),
                }
                lessons = rec.setdefault("lessons", [])
                lessons.append(lesson)
                del lessons[:-MAX_LESSONS]
                # slugging 输侧统计：输时结算的平均收益（方向性判断）。
                # review P1-4：只有方向性收益为负才算"输侧收益"——小幅反向/横盘
                # （+2% 被 ±阈值判错）计入会让 |loss_avg| 变小，赔率虚高。
                if expert_direction != NEUTRAL_DIRECTION and direction_return < 0:
                    rec["slug_loss_sum"] = rec.get("slug_loss_sum", 0.0) + direction_return
                    rec["slug_loss_n"] = rec.get("slug_loss_n", 0) + 1
            if expert_direction != NEUTRAL_DIRECTION:
                rec["direction_return_sum"] = rec.get("direction_return_sum", 0.0) + direction_return
                rec["direction_return_n"] = rec.get("direction_return_n", 0) + 1
                prev_adverse = rec.get("max_adverse_return")
                rec["max_adverse_return"] = (
                    direction_return if prev_adverse is None else min(float(prev_adverse), direction_return)
                )
            rec["last_updated"] = today

        # 保留原有摘要口径，分轮结算时只从本轮取价成功的窗口选取。
        main_window = pred.get("verify_after")
        if main_window not in windows:
            main_window = min(windows, default=None)
        main = windows.get(main_window, {})
        if windows:
            pred.setdefault("window_results", {}).update(windows)
            # 取价可能晚于窗口截止日。另存实际入账日，保持原有复盘明细结构。
            pred.setdefault("window_settled_on", {}).update(dict.fromkeys(windows, today))
        fully_settled = set(expert_scores) <= settled
        if fully_settled:
            pred["verified"] = True
            pred["actual_window_end"] = main_window
            pred["actual_return"] = main["actual_return"]
            pred["actual_direction"] = main["actual_direction"]
            verified_count += 1

        pred["settled_experts"] = sorted(settled)
        if marked:
            pred["marked_experts"] = sorted(marked)
        else:
            pred.pop("marked_experts", None)
        details.append(
            {
                "id": pred.get("id"),
                "stock": pred["stock"],
                "direction": pred_direction,
                "actual_return": main.get("actual_return"),
                "actual_direction": main.get("actual_direction"),
                "correct": main.get("correct"),
                "settled_experts": newly_settled,
                "fully_settled": fully_settled,
            }
        )

    if len(details) > skipped_count:
        _save(data, assume_locked=True)
    return {
        "verified": verified_count,
        "updated_experts": updated,
        "skipped": skipped_count,
        "details": details,
    }


def get_calibration() -> Dict[str, dict]:
    """返回每位专家的校准数据。"""
    data = _load()
    return data.get("experts", {})


# 合成数据来源标记前缀——回测初始化生成的校准库不是真实预测样本
_SYNTHETIC_SOURCE_PREFIXES = ("backtest", "synthetic", "seed")


def is_synthetic_calibration(data: Optional[dict] = None) -> bool:
    """判断当前校准库是否为合成（回测初始化）数据。

    **为什么需要区分**：校准库可用 `calibration_backfill.py import` 从
    回测结论初始化（当前 `_meta.source = "backtest_2026-06-16"`），
    其中的 events/correct 是**回测合成的胜率**，不是真实预测的结算结果。
    若把它当真实样本参与因子计算，就会用合成胜率去校准真实决策——
    生产值 short_term=-0.5722（来自 60 天回测）就是这样一个合成产物，
    它让每次 debate 的信心指数被扣最多 5.7 分。

    Args:
        data: 已加载的校准数据；None 时内部加载

    Returns:
        True 表示数据源是合成/回测初始化
    """
    if data is None:
        data = _load()
    source = str((data.get("_meta") or {}).get("source", "")).strip().lower()
    return any(source.startswith(prefix) for prefix in _SYNTHETIC_SOURCE_PREFIXES)


def _prediction_is_synthetic(row: dict) -> bool:
    """判断单条预测（或窗口）是否带合成标记；兼容 dict/list 的 _meta/source/synthetic。"""
    if not isinstance(row, dict):
        return True
    meta = row.get("_meta") or {}
    if (
        not isinstance(meta, dict)
        or bool(row.get("synthetic") or row.get("is_synthetic") or meta.get("synthetic"))
        or is_synthetic_calibration(row)
        or is_synthetic_calibration({"_meta": {"source": row.get("source")}})
    ):
        return True
    return False


def _pending_due_summary(pred: dict, today: str | None = None) -> str:
    """按专家列出尚未结算且已到期/最早到期的验证日期（review P1-5）。"""
    horizons = _prediction_horizons(pred)
    settled = set(pred.get("settled_experts") or [])
    pending = [(name, end) for name, end in horizons.items() if name not in settled and end]
    if not pending:
        return str(pred.get("verify_after") or "日期未记录")
    pending.sort(key=lambda item: (str(item[1]), str(item[0])))
    dated = [f"{name}:{end}({'已到期' if today and str(end) <= today else '待验证'})" for name, end in pending[:3]]
    more = f" 等{len(pending)}位" if len(pending) > 3 else ""
    return f"最早 {pending[0][1]}（{'，'.join(dated)}{more}）"


def normalize_history_stock(code: str) -> str:
    """统一历史存储中的裸码与带前缀代码，保留沪深同号证券的区分。"""
    import re

    code = code.strip().lower() if isinstance(code, str) else ""
    if not re.fullmatch(r"(?:sh|sz|bj)?[0-9]{6}", code):
        raise ValueError("股票代码应为六位数字，可带 sh、sz 或 bj 前缀")
    if len(code) == 8:
        return code
    if code.startswith(("43", "83", "87", "88", "92")):
        return "bj" + code
    return ("sh" if code.startswith(("6", "5")) else "sz") + code


def read_calibration_snapshot() -> dict:
    """复盘只读原始记录及来源，不触发迁移或损坏备份。读取失败须与无历史区分。"""
    try:
        data = json.loads(_CALIBRATION_FILE.read_text(encoding="utf-8"))
        rows = data["predictions"]
        if not isinstance(rows, list) or not all(isinstance(p, dict) for p in rows):
            raise ValueError
    except FileNotFoundError:
        return {"predictions": []}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("本地校准文件损坏，无法核对预测历史") from exc
    return data


def read_prediction_snapshot() -> list[dict]:
    return read_calibration_snapshot()["predictions"]


def get_prediction_history(stock_code: str, limit: int | None = None) -> list[dict]:
    """只读查询个股预测，按预测日期从新到旧返回，limit 为可选正整数。

    pending_experts 包含所有未结算专家，due_experts 仅含其中已到期者。
    window_results 以到期日为键，仅展示实际保存的结果。旧记录的顶层收益
    可能来自不同轮次，不能据此反推窗口、专家对错或当时的评分。
    """
    stock = normalize_history_stock(stock_code)
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("limit 必须为正整数")

    predictions = []
    for row in read_prediction_snapshot():
        try:
            code = normalize_history_stock(row.get("stock", ""))
        except ValueError:
            continue  # 兼容旧库的非 A 股和无标的记录
        if code == stock:
            predictions.append(row)
    predictions.sort(key=lambda p: p.get("date") or "", reverse=True)
    today = datetime.now().strftime("%Y-%m-%d")
    history = []
    for pred in predictions[:limit]:
        verified = bool(pred.get("verified"))
        scores = pred.get("expert_scores") or {}
        settled = set(pred.get("settled_experts") or [])
        pending = set() if verified else set(scores) - settled
        history.append(
            {
                "id": pred.get("id"),
                "stock": pred["stock"],
                "date": pred.get("date"),
                "direction": pred.get("direction"),
                "composite_score": pred.get("composite_score"),
                "expert_scores": scores,
                "verified": verified,
                "verify_after": pred.get("verify_after"),
                "expert_horizons": pred.get("expert_horizons") or {},
                "settled_experts": sorted(settled),
                "marked_experts": sorted(pending.intersection(pred.get("marked_experts") or [])),
                "pending_experts": sorted(pending),
                "due_experts": _due_experts(_prediction_horizons(pred), pending, today),
                "actual_return": pred.get("actual_return"),
                "actual_direction": pred.get("actual_direction"),
                "actual_window_end": pred.get("actual_window_end"),
                "correct": _prediction_correct(pred.get("direction"), pred.get("actual_direction")),
                "window_results": dict(sorted((pred.get("window_results") or {}).items())),
            }
        )
    return history


def get_pending_predictions() -> List[dict]:
    """返回到期待结算的预测记录。

    v1.24.0 分桶语义：任一专家的验证窗口已到且尚未结算即算 pending
    （一条预测可能短线组已结算、长线组仍待结算）。旧记录沿用 verify_after。
    """
    data = _load()
    today = datetime.now().strftime("%Y-%m-%d")
    pending = []
    for p in data.get("predictions", []):
        if p.get("verified"):
            continue
        horizons = p.get("expert_horizons") or {}
        settled = set(p.get("settled_experts", []))
        if horizons:
            due_exists = any(end <= today and name not in settled for name, end in horizons.items())
        else:
            due_exists = p.get("verify_after", "") <= today
        if due_exists:
            pending.append(p)
    return pending


def _calibration_factor_from_rates(rates: list[float]) -> float:
    """旧版校准因子公式（仅保留作兼容/对照；生产路径改用计数收缩公式）。

    修正（v2.4.3 后）：
        校准因子 = (mean_rate - 0.5) × 2 × (1 - min(cv, 0.5))
    mean_rate=0.5（无信息）时恒为 0——不因离散度产生负惩罚；
    mean_rate=1.0 且 cv=0 时取 1.0（完全可信），mean_rate=0.0 时取 -0.5。
    """
    if not rates:
        return 0.0
    mean_rate = statistics.mean(rates)
    if mean_rate > 0:
        cv = statistics.stdev(rates) / mean_rate if len(rates) > 1 else 0
    else:
        cv = 1.0
    factor = (mean_rate - 0.5) * 2 * (1 - min(cv, 0.5))
    return max(-1.0, min(1.0, factor))


def _shrunk_rate(correct: int, events: int, prior_mean: float = 0.5, prior_strength: float | None = None) -> float:
    """经验贝叶斯收缩胜率：样本越少越接近 prior_mean（review P0-2/P0-4）。"""
    strength = _calibration_prior_strength() if prior_strength is None else float(prior_strength)
    events = max(0, int(events))
    correct = max(0, min(int(correct), events))
    if events + strength <= 0:
        return prior_mean
    return (correct + prior_mean * strength) / (events + strength)


def _calibration_factor_from_counts(
    counts: list[tuple[int, int]],
    prior_strength: float | None = None,
) -> float:
    """由 (correct, events) 列表算对称收缩因子 ∈ [-1, 1]。

    去掉旧公式的跨专家 CV 惩罚（会惩罚专长差异），改为每个专家先向 0.5 做
    Beta 收缩再取均值；样本不足由调用方以 (0, 0) 表示（收缩后=0.5）。
    """
    if not counts:
        return 0.0
    strength = _calibration_prior_strength() if prior_strength is None else float(prior_strength)
    rates = [_shrunk_rate(c, n, 0.5, strength) if n > 0 else 0.5 for c, n in counts]
    mean_rate = statistics.mean(rates)
    return max(-1.0, min(1.0, (mean_rate - 0.5) * 2.0))


def _slugging_from_rec(rec: dict) -> float | None:
    """slugging 赔率 = 赢时平均收益 / |输时平均收益|（ai-hedge-fund scorecard）。

    赢/输均为方向性判断（中性正确/错误不进入赔率统计）。
    双侧样本齐全（win_n>0 且 loss_n>0）才返回，否则 None。
    """
    win_n = rec.get("slug_win_n", 0)
    loss_n = rec.get("slug_loss_n", 0)
    if win_n == 0 or loss_n == 0:
        return None
    win_avg = rec.get("slug_win_sum", 0.0) / win_n
    loss_avg = rec.get("slug_loss_sum", 0.0) / loss_n
    if abs(loss_avg) < 1e-9:
        return None
    slug = win_avg / abs(loss_avg)
    return round(slug, 2)


def compute_calibration_factor() -> float:
    """计算校准因子（review 2026-12-19 起改用对称经验贝叶斯收缩公式）。

    因子 = clip((mean(shrunk_rates) - 0.5) × 2, -1, 1)，其中
    shrunk_rate = (correct + 0.5 × prior) / (events + prior)。
    去掉旧公式的跨专家 CV 惩罚（会惩罚专业化分工），且正负对称。
    无历史数据时返回 0.0；样本不足（< MIN_CALIBRATION_SAMPLES）的专家按 0.5 中性。
    """
    from experts.registry import EXPERT_REGISTRY

    data = _load()
    experts = data.get("experts", {})
    counts: list[tuple[int, int]] = []
    active_names = [n for n, p in EXPERT_REGISTRY.items() if p.active]
    real_events = 0
    for name in active_names:
        rec = experts.get(name, {})
        events = rec.get("events", 0)
        correct = rec.get("correct", 0)
        real_events += events
        if events >= MIN_CALIBRATION_SAMPLES:
            counts.append((correct, events))
        else:
            counts.append((0, 0))

    if real_events == 0:
        return 0.0  # 尚无真实结算样本，不做校准

    return _calibration_factor_from_counts(counts)


def get_calibration_report() -> str:
    """生成校准报告（人类可读文本）。"""
    experts = get_calibration()
    factor = compute_calibration_factor()

    lines = ["## 专家校准报告", ""]
    lines.append(f"校准因子: {factor:+.3f} (范围 [-1, 1])")
    # （v1.26.0）标注数据来源：合成（回测初始化）数据的胜率不参与校准，
    # 报告里必须能看出因子为何为 0，避免误读为"无历史数据"。
    source = str((_load().get("_meta") or {}).get("source", "") or "unknown")
    if is_synthetic_calibration():
        lines.append(f"数据来源: {source}（**合成数据，校准因子不生效**）")
    else:
        lines.append(f"数据来源: {source}")
    lines.append("")
    # v1.24.0 赔率列：slugging = 赢时平均收益 / |输时平均收益|（>1 说明赢比输大）
    lines.append("| 专家 | 事件数 | 正确数 | 校准率（95%区间） | 赔率(slugging) | 合成样本 |")
    lines.append("|------|--------|--------|-------------------|----------------|---------|")

    for name in _get_all_expert_names():
        rec = experts.get(name, {})
        events = rec.get("events", 0)
        correct = rec.get("correct", 0)
        # 与胜率卡片同口径：样本数低于 MIN_CALIBRATION_SAMPLES 不渲染百分比
        if events >= MIN_CALIBRATION_SAMPLES and events > 0:
            interval = wilson_interval(correct, events)
            ci = f"（95%区间 {interval[0]:.0%}-{interval[1]:.0%}）" if interval else ""
            rate = f"{correct/events:.1%}{ci}"
        elif events > 0:
            rate = f"样本不足 (n={events})"
        else:
            rate = "无数据"
        slug = _slugging_from_rec(rec)
        slug_str = (
            f"赢{rec.get('slug_win_n', 0)}输{rec.get('slug_loss_n', 0)} · {slug:.2f}"
            if slug is not None and events >= MIN_CALIBRATION_SAMPLES
            else "样本不足"
        )
        # 合成样本单列（不参与校准，仅供追溯）
        synth = rec.get("synthetic_events", 0)
        synth_str = f"{synth} 笔" if synth else "-"
        lines.append(f"| {name} | {events} | {correct} | {rate} | {slug_str} | {synth_str} |")

    pending = get_pending_predictions()
    if pending:
        today = datetime.now().strftime("%Y-%m-%d")
        lines.append("")
        lines.append(f"### 待验证预测 ({len(pending)} 条)")
        for p in pending[:10]:
            lines.append(f"- {p['stock']} ({p['date']}) → {p['direction']} " f"({_pending_due_summary(p, today)})")

    return "\n".join(lines)


def compute_group_calibration(group: str) -> float:
    """计算指定组的校准因子（与 compute_calibration_factor 同一收缩公式）。"""
    from experts.registry import EXPERT_REGISTRY

    data = _load()
    experts = data.get("experts", {})
    counts: list[tuple[int, int]] = []
    real_events = 0
    for name, profile in EXPERT_REGISTRY.items():
        if not profile.active or profile.group != group:
            continue
        rec = experts.get(name, {})
        events = rec.get("events", 0)
        correct = rec.get("correct", 0)
        real_events += events
        if events >= MIN_CALIBRATION_SAMPLES:
            counts.append((correct, events))
        else:
            counts.append((0, 0))

    if real_events == 0:
        return 0.0
    if not counts:
        return 0.0
    return _calibration_factor_from_counts(counts)


def get_lessons(limit: int | None = None) -> Dict[str, list]:
    """获取各专家的反思教训（供 debate 打分环节注入，v1.25）。

    v1.24.0 落地了反思记忆，但教训只被 decide.py 在**投票后**挂到结果里
    渲染——从未进入打分环节。真正的回流需要打分前就能取到教训：
    SKILL.md Step 4 在逐位专家打分前调用本函数（或 `calibration.py lessons`），
    把该专家的近几条错误教训注入其打分上下文。

    Args:
        limit: 每位专家最多返回的教训条数（None = 全部保留的）

    Returns:
        {expert_name: [lesson dict, ...]}（仅含**有教训**的专家）
    """
    calibration = get_calibration()
    out: Dict[str, list] = {}
    for name, rec in calibration.items():
        lessons = rec.get("lessons") or []
        if not lessons:
            continue
        picked = lessons[-limit:] if limit else lessons
        if picked:
            out[name] = list(picked)
    return out


def get_expert_profile(min_samples: int = MIN_CALIBRATION_SAMPLES) -> dict:
    """按专家汇总**真实已结算**的预测明细，用于绩效归因与压力测试（只读）。

    只读取 `_load()`（非 strict），不使用校准库顶层的 events/correct——
    那可能是回测初始化写入的合成胜率。样本来自 predictions[].window_results：
    每条窗口的 key 是结算日，值内的 experts{name: {score, direction, correct}}
    是该专家当时的判断与结果；预测日取记录的 date。

    分组口径：
    - overall：该专家全部已结算样本；
    - by_horizon：按结算日 - 预测日（自然日）分 short(<=30) / mid(31-90) / long(>90)；
    - by_direction：按专家当时的 direction 标签分组。
    只有 correct 是严格的 True/False 才计入样本（脏数据不参与统计）。
    某分组样本数 < min_samples 时 hit_rate_pct=None 且 status="insufficient"，
    不把"样本不足"当成 0% 胜率。

    Args:
        min_samples: 分组胜率的最小样本数，默认 10（与胜率卡片口径一致）

    Returns:
        {"synthetic": bool, "min_samples": int, "experts": {...}, "note": str}
        experts 为空 dict 表示没有可用的真实结算明细。
    """
    data = _load()
    required = max(0, int(min_samples))
    records: Dict[str, Dict[str, Any]] = {}
    legacy_missing = 0
    malformed = 0
    synthetic = is_synthetic_calibration(data)
    synthetic_skipped = 0

    def bump(bucket: Dict[str, int], correct: bool) -> None:
        bucket["events"] += 1
        bucket["correct"] += int(correct)

    def finalize(bucket: Dict[str, int]) -> dict:
        events = bucket["events"]
        correct = bucket["correct"]
        if events == 0 or events < required:
            return {
                "events": events,
                "correct": correct,
                "hit_rate_pct": None,
                "status": "insufficient",
            }
        return {
            "events": events,
            "correct": correct,
            "hit_rate_pct": round(correct * 100.0 / events, 1),
            "status": "ok",
        }

    def interval_for(bucket: Dict[str, int]) -> dict:
        events = bucket["events"]
        if events < required or events <= 0:
            return {"low_pct": None, "high_pct": None}
        interval = wilson_interval(bucket["correct"], events)
        if interval is None:
            return {"low_pct": None, "high_pct": None}
        return {"low_pct": round(interval[0] * 100.0, 1), "high_pct": round(interval[1] * 100.0, 1)}

    for pred in data.get("predictions") or []:
        if not isinstance(pred, dict):
            continue
        # review P1-5：合成（回测初始化/重放）数据不得进入真实绩效归因。
        if synthetic or _prediction_is_synthetic(pred):
            synthetic_skipped += 1
            continue
        # 旧记录没有按窗口保存明细，无法还原每位专家的结算，单独说明。
        if "window_results" not in pred or pred.get("window_results") is None:
            legacy_missing += 1
            continue
        windows = pred["window_results"]
        if not isinstance(windows, dict):
            malformed += 1
            continue
        try:
            pred_day = datetime.strptime(str(pred.get("date", ""))[:10], "%Y-%m-%d")
        except (TypeError, ValueError):
            malformed += 1
            continue

        for window_end, window in windows.items():
            if not isinstance(window, dict):
                malformed += 1
                continue
            if _prediction_is_synthetic(window):
                synthetic_skipped += 1
                continue
            try:
                settled_day = datetime.strptime(str(window_end)[:10], "%Y-%m-%d")
            except (TypeError, ValueError):
                malformed += 1
                continue
            horizon_days = (settled_day - pred_day).days
            if horizon_days < 0:
                malformed += 1
                continue
            if horizon_days <= 30:
                horizon = "short"
            elif horizon_days <= 90:
                horizon = "mid"
            else:
                horizon = "long"

            window_experts = window.get("experts")
            if not isinstance(window_experts, dict):
                continue
            for name, detail in window_experts.items():
                if not isinstance(detail, dict):
                    continue
                correct = detail.get("correct")
                if not isinstance(correct, bool):
                    continue
                # 只统计有严格布尔结果的样本，避免 None/1/"true" 污染胜率。
                profile = records.setdefault(
                    name,
                    {
                        "overall": {"events": 0, "correct": 0},
                        "by_horizon": {
                            "short": {"events": 0, "correct": 0},
                            "mid": {"events": 0, "correct": 0},
                            "long": {"events": 0, "correct": 0},
                        },
                        "by_direction": {},
                    },
                )
                bump(profile["overall"], correct)
                bump(profile["by_horizon"][horizon], correct)
                direction = detail.get("direction")
                if isinstance(direction, str) and direction.strip():
                    bucket = profile["by_direction"].setdefault(direction.strip(), {"events": 0, "correct": 0})
                    bump(bucket, correct)

    experts: Dict[str, dict] = {}
    for name in sorted(records):
        profile = records[name]
        experts[name] = {
            "overall": finalize(profile["overall"]),
            "by_horizon": {horizon: finalize(profile["by_horizon"][horizon]) for horizon in ("short", "mid", "long")},
            "by_direction": {
                direction: finalize(bucket) for direction, bucket in sorted(profile["by_direction"].items())
            },
            "intervals": {
                "overall": interval_for(profile["overall"]),
                "by_horizon": {
                    horizon: interval_for(profile["by_horizon"][horizon]) for horizon in ("short", "mid", "long")
                },
            },
        }

    notes = []
    if synthetic:
        notes.append("校准库来自回测初始化，不是真实预测结算（synthetic），已从统计中排除")
    elif synthetic_skipped:
        notes.append(f"{synthetic_skipped} 条合成/标记为回测的预测或窗口未计入")
    if legacy_missing:
        notes.append(f"{legacy_missing} 条旧记录缺少 window_results 明细，未计入")
    if malformed:
        notes.append(f"{malformed} 处结算明细格式异常，未计入")

    return {
        "synthetic": synthetic,
        "min_samples": required,
        "experts": experts,
        "note": "；".join(notes),
    }


def compute_system_scorecard(min_samples: int | None = None) -> dict:
    """系统级概率记分（review P0-3）：Brier / LogLoss / 可靠性分桶 / 基准对照。

    只统计真实预测（排除回测初始化/重放）；只使用窗口级 actual_direction 与
    prediction.probabilities（或 direction+confidence 推导的概率）。
    没有概率字段的旧记录只计入方向命中率，不参与 Brier/LogLoss。
    """
    data = _load()
    cal_cfg = _get_calibration_config()
    required = (
        int(cal_cfg.get("scorecard_min_samples", MIN_CALIBRATION_SAMPLES)) if min_samples is None else int(min_samples)
    )
    required = max(0, required)
    rows = []
    outcome_counts = {"up": 0, "down": 0, "flat": 0}
    prob_rows = []
    for pred in data.get("predictions") or []:
        if not isinstance(pred, dict) or _prediction_is_synthetic(pred):
            continue
        windows = pred.get("window_results")
        if not isinstance(windows, dict):
            continue
        direction = pred.get("direction")
        base_probs = _normalize_probabilities(pred.get("probabilities")) if pred.get("probabilities") else None
        if base_probs is None and isinstance(direction, str) and direction in ALL_DIRECTIONS:
            base_probs = _direction_probabilities(direction, pred.get("confidence"))
        for end, window in windows.items():
            if not isinstance(window, dict) or _prediction_is_synthetic(window):
                continue
            actual = window.get("actual_direction")
            key = _OUTCOME_KEY_ALIASES.get(actual) if isinstance(actual, str) else None
            if key not in _OUTCOME_KEYS:
                continue
            try:
                window_days = max(
                    0,
                    (
                        datetime.strptime(str(end)[:10], "%Y-%m-%d")
                        - datetime.strptime(str(pred.get("date"))[:10], "%Y-%m-%d")
                    ).days,
                )
            except (TypeError, ValueError):
                window_days = 0
            horizon = _threshold_bucket(window_days)
            correct = window.get("correct")
            rows.append((horizon, key, correct))
            outcome_counts[key] += 1
            if base_probs is not None and direction in ALL_DIRECTIONS:
                brier = sum((base_probs[k] - (1.0 if k == key else 0.0)) ** 2 for k in _OUTCOME_KEYS)
                log_loss = -math.log(max(base_probs[key], 1e-12))
                predicted_key = (
                    "up" if direction in BULLISH_DIRECTIONS else ("down" if direction in BEARISH_DIRECTIONS else "flat")
                )
                prob_rows.append((horizon, base_probs[predicted_key], predicted_key == key, brier, log_loss))

    def summarize(subset_rows, subset_probs):
        n = len(subset_rows)
        directional = [bool(r[2]) for r in subset_rows if r[2] is not None]
        hits = sum(directional)
        out = {
            "samples": n,
            "direction_samples": len(directional),
            "hit_rate_pct": round(100.0 * hits / len(directional), 1) if directional else None,
            "status": "ok" if len(directional) >= required and required > 0 else "insufficient",
        }
        if subset_probs:
            out.update(
                {
                    "probability_samples": len(subset_probs),
                    "brier": round(sum(p[3] for p in subset_probs) / len(subset_probs), 4),
                    "log_loss": round(sum(p[4] for p in subset_probs) / len(subset_probs), 4),
                }
            )
        return out

    overall = summarize(rows, prob_rows)
    by_horizon = {
        horizon: summarize([r for r in rows if r[0] == horizon], [p for p in prob_rows if p[0] == horizon])
        for horizon in ("short", "medium", "long")
    }
    n_total = len(rows)
    baselines = {}
    if n_total:
        baselines = {
            "actual_distribution": {k: round(v / n_total, 4) for k, v in outcome_counts.items()},
            "always_up_hit_rate_pct": round(100.0 * outcome_counts["up"] / n_total, 1),
            "always_down_hit_rate_pct": round(100.0 * outcome_counts["down"] / n_total, 1),
            "always_flat_hit_rate_pct": round(100.0 * outcome_counts["flat"] / n_total, 1),
            "majority_hit_rate_pct": round(100.0 * max(outcome_counts.values()) / n_total, 1),
        }
    if prob_rows:
        brier_mean = sum(p[3] for p in prob_rows) / len(prob_rows)
        # 三分类均匀先验参考：Brier=2/3，log_loss=ln(3)
        brier_ref = 2.0 / 3.0
        overall["brier_baseline_uniform"] = round(brier_ref, 4)
        overall["brier_skill_score"] = round(1.0 - brier_mean / brier_ref, 4)
        overall["log_loss_baseline_uniform"] = round(math.log(3.0), 4)
        bins = [(0, 50), (50, 60), (60, 70), (70, 80), (80, 90), (90, 100)]
        reliability = []
        for low, high in bins:
            members = [p for p in prob_rows if low <= p[1] * 100 < high or (high == 100 and p[1] * 100 >= 100)]
            if not members:
                continue
            reliability.append(
                {
                    "range": f"{low}-{high}%",
                    "samples": len(members),
                    "avg_confidence_pct": round(100.0 * sum(p[1] for p in members) / len(members), 1),
                    "actual_hit_rate_pct": round(100.0 * sum(1 for p in members if p[2]) / len(members), 1),
                }
            )
        overall["reliability_bins"] = reliability

    return {
        **overall,
        "min_samples": required,
        "by_horizon": by_horizon,
        "baselines": baselines,
        "note": "系统级校准记分；样本不足时仅展示事实，不调整权重。历史表现不构成投资建议。",
    }


def get_recording_coverage() -> dict:
    """记录完整性/弃权覆盖审计（review P1-2），只读。"""
    data = _load()
    preds = [p for p in (data.get("predictions") or []) if isinstance(p, dict) and not _prediction_is_synthetic(p)]
    verified = sum(1 for p in preds if p.get("verified"))
    revisions = sum(max(0, int(p.get("revision", 1) or 1) - 1) for p in preds)
    abstentions = sum(len(p.get("abstained_experts") or []) for p in preds)
    total_expert_votes = sum(len(p.get("expert_scores") or {}) for p in preds)
    total_slots = total_expert_votes + abstentions
    return {
        "predictions": len(preds),
        "verified": verified,
        "unverified": len(preds) - verified,
        "expert_votes": total_expert_votes,
        "abstentions": abstentions,
        "abstention_rate_pct": round(100.0 * abstentions / total_slots, 1) if total_slots else None,
        "revisions": revisions,
    }


__all__ = [
    "record_prediction",
    "verify_predictions",
    "get_calibration",
    "get_prediction_history",
    "get_pending_predictions",
    "compute_calibration_factor",
    "compute_group_calibration",
    "get_kline_return",
    "get_calibration_report",
    "get_lessons",
    "get_expert_profile",
    "compute_system_scorecard",
    "get_recording_coverage",
    "get_benchmark_return",
    "benchmark_verification_enabled",
    "wilson_interval",
    "direction_matches",
    "MIN_CALIBRATION_SAMPLES",
    "CALIBRATION_PRIOR_STRENGTH",
    "CALIBRATION_SCHEMA_VERSION",
    "EXPERT_HORIZON_DAYS",
    "DEFAULT_HORIZON_DAYS",
]

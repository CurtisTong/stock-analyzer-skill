"""决策输出格式化。"""

import logging
import re
from datetime import datetime

from experts import direction_from_score
from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)


def _top_dims(dim_scores: dict, n: int = 3) -> str:
    """取贡献最大的 N 个维度（依据字段），如 "基本面 82 · 估值 41"。"""
    items = [(k, v) for k, v in (dim_scores or {}).items() if isinstance(v, (int, float))]
    items.sort(key=lambda kv: kv[1], reverse=True)
    return " · ".join(f"{k} {v:.0f}" for k, v in items[:n])


def _collect_provenance(result: dict) -> list:
    """汇总本轮评分的数据源与时间戳（可复核性的最后一环）。

    结构化入参通常不含 provenance（build_stock_data 只挑数值），此时明确
    标注"未标注"而不是留空——空着会被误读成"无数据源问题"。
    """
    stock = result.get("stock_data") or {}
    meta = result.get("raw_meta") or {}
    out = []

    quote_raw = meta.get("quote")
    quote = quote_raw[0] if isinstance(quote_raw, list) and quote_raw else {}
    if isinstance(quote, dict) and quote.get("source"):
        stamp = quote.get("fetch_time") or ""
        out.append(f"行情 {quote['source']}" + (f" @ {stamp}" if stamp else ""))

    fin = meta.get("finance_raw")
    fin_src = ""
    if isinstance(fin, dict):
        records = next(iter(fin.values()), None)
        if isinstance(records, list) and records and isinstance(records[0], dict):
            fin_src = records[0].get("source") or ""
    if fin_src:
        out.append(f"财务 {fin_src}")

    market = stock.get("market_features") or {}
    if market.get("_degraded"):
        reason = market.get("_degraded_reason") or "涨停/涨跌家数不可用"
        out.append(f"⚠️ 市场宽度降级（{reason}），相关维度按数据缺失计")

    if not out:
        out.append("数据源未标注（结构化入参未携带 provenance）")
    out.append(f"评分时间 {result.get('as_of') or datetime.now().strftime('%Y-%m-%d %H:%M')}")
    return out


# AI 判断边界声明：所有圆桌输出强制尾部注入，避免散户误把 AI 建议当真
RISK_DISCLAIMER = (
    "⚠️ 本结果由 AI 辅助生成，仅供参考，不构成投资建议。" "过往表现不代表未来收益，市场有风险，决策需谨慎。"
)

# 模型有效边界声明：承认结构性局限，防止低分被误读为"反向指标"
# （呼应 SKILL.md 发言规则禁用"反向指标"论述）
_MODEL_LIMITATION_NOTE = (
    "📌 模型边界：本体系对强周期资产的盈利能力评估存在结构性局限，"
    '其低分仅代表"不符合本体系投资标准"，不代表对未来价格走势的任何预测。'
)

# 禁用表述：LLM 推理越界时最常出现的"反向"论述，检测到则标记警告
# （代码层防御：即使 LLM 忽略 SKILL.md 发言规则，也能在渲染时拦截）
_FORBIDDEN_PHRASES = (
    "反向加分",
    "反向指标",
    "反向参考",
    "该分数可作为反向",
    "作为反向",
)

# reason 缺数据引用检测：核心理由应引用触发评分矩阵分支的具体数值
# 匹配任意数字（含百分号、小数），如 "PE 35倍"、"ROE 18%"、"分位 85%"
_HAS_DATA_TOKEN = re.compile(r"\d+(?:\.\d+)?")

# ═══════════════════════════════════════════════════════════════
# 合规措辞改写（v1.26.0）
# 权威源：skills/_shared/references/guardrails.md §三、
# skills/_shared/references/output-template.md（禁用措辞对照表）。
# experts 层原先直出"减仓/清仓/止损位"，LLM 直出即踩合规红线。
# ═══════════════════════════════════════════════════════════════

# (禁用词, 替代词)——按出现顺序逐个替换，长词优先
_COMPLIANCE_REPLACEMENTS = (
    ("建议买入", "观察偏多"),
    ("建议卖出", "观察偏空"),
    ("建议加仓", "观察增配"),
    ("建议减仓", "观察降配"),
    ("建议清仓", "观察观望"),
    ("减仓", "降低敞口"),
    ("清仓", "退出观察"),
    ("加仓", "增配"),
    ("买入", "观察偏多"),
    ("卖出", "观察偏空"),
    ("止损位", "观察下沿"),
    ("止盈位", "观察上沿"),
    ("止损价", "观察下沿价"),
    ("目标价", "观察上沿"),
    ("强烈推荐", "综合研判"),
    ("强推", "综合研判"),
)

# 表格单元格转义：竖线会破坏 markdown 表格结构，换行会把一行拆成两行
_MAX_REASON_LEN = 300


def _escape_table_cell(text: str) -> str:
    """转义 markdown 表格单元格内容。

    reason 来自 LLM 推理，最易出现竖线（`|`）与换行——不转义会把
    4 列的专家评分表撑成 7 列，或把一行截断成两行。
    """
    if text is None:
        return ""
    text = str(text)
    text = text.replace("\\", "\\\\").replace("|", "\\|")
    # 换行压平为空格（表格单元格不能跨行）
    text = re.sub(r"\r\n|\r|\n", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > _MAX_REASON_LEN:
        text = text[:_MAX_REASON_LEN] + "…"
    return text


def _apply_compliance(text: str) -> str:
    """把禁用措辞替换为合规替代词。

    仅替换措辞，不改变语义方向与数值（如"减仓50%" → "降低敞口50%"）。
    """
    if not text:
        return text
    for forbidden, replacement in _COMPLIANCE_REPLACEMENTS:
        if forbidden in text:
            text = text.replace(forbidden, replacement)
    return text


def _append_disclaimer(lines: list) -> None:
    """在 lines 末尾注入 RISK_DISCLAIMER + 模型边界声明。"""
    lines.append("")
    lines.append("---")
    lines.append(RISK_DISCLAIMER)
    lines.append(_MODEL_LIMITATION_NOTE)


def _validate_reason(reason: str) -> str:
    """校验专家核心理由的数据基础性，返回可能带警告标记的 reason。

    发言规则（SKILL.md Step 4）要求 reason 引用触发评分矩阵分支的具体数据值。
    此函数在渲染层做防御性兜底：
    - 检测禁用表述（"反向加分"/"反向指标"等），标记警告
    - 检测缺失数据引用（reason 无任何数字），标记警告
    - 合规改写：禁用措辞替换为合规替代词
    - 表格转义：竖线转义、换行压平、长度截断

    警告标记在转义/改写之后追加，避免标记自身被转义破坏。
    """
    if not reason or reason == "-":
        return reason
    text = _apply_compliance(str(reason))
    text = _escape_table_cell(text)
    for phrase in _FORBIDDEN_PHRASES:
        if phrase in text:
            return f'{text} ⚠含禁用表述"{phrase}"'
    if not _HAS_DATA_TOKEN.search(text):
        return f"{text} ⚠理由缺数据引用"
    return text


def format_debate_output(result: dict) -> str:
    """格式化 debate 输出（decide.md §四 格式）。"""
    lines = []

    lines.append("## 专家圆桌投票结果")
    lines.append(
        f"**市场状态**: {result['market_state']} | "
        f"**长线权重**: {result['long_weight']:.0%} | "
        f"**短线权重**: {result['short_weight']:.0%}"
    )
    lines.append("")

    # 评分表
    lines.append("| 专家 | 评分 | 方向 | 核心理由 |")
    lines.append("|------|------|------|----------|")
    for r in result.get("expert_results", []):
        name = r.get("display_name", r.get("name", "?"))
        score = r.get("score")
        # 弃权票 score=None（不参与投票基数），不能套阈值映射
        score_display = "弃权" if score is None else score
        direction = r.get("direction") or (direction_from_score(score) if score is not None else "弃权")
        reason = _validate_reason(r.get("reason", "-"))
        lines.append(f"| {name} | {score_display} | {direction} | {reason} |")

    lines.append("")

    # 证据链：每张票挂"依据字段"，整轮挂数据源与时间戳。
    # 定位上卖点是"可复核"——只给分数不给依据，等于让人无条件相信模型。
    lines.append("### 🔍 证据链")
    lines.append("")
    for r in result.get("expert_results", []):
        label = r.get("display_name", r.get("name", "?"))
        dims = _top_dims(r.get("dim_scores") or {})
        if r.get("abstain"):
            lines.append(f"- **{label}**: 弃权（{r.get('abstain_reason') or '数据不足'}）")
        else:
            lines.append(f"- **{label}** {r.get('score')} 分 ← {dims or '维度分缺失，按中性处理'}")
    for item in _collect_provenance(result):
        lines.append(f"- {item}")
    lines.append("")

    # 分组汇总
    lines.append("## 分组汇总")
    lv = result["long_votes"]
    sv = result["short_votes"]
    lines.append(f"- 长线组平均: {result['long_avg']}分 | " f"看多{lv['bull']}票 / 看空{lv['bear']}票")
    lines.append(f"- 短线组平均: {result['short_avg']}分 | " f"看多{sv['bull']}票 / 看空{sv['bear']}票")
    lines.append(f"- 调整后综合分: {result['composite_score']}/100")
    lines.append(f"- **最终方向: {result['direction']}**")
    lines.append(f"- 信心指数: {result['confidence']}/100")
    lines.append("")

    # 风险提示
    if result.get("risk_notes"):
        lines.append("## 风险提示")
        for note in result["risk_notes"]:
            lines.append(f"- {_apply_compliance(str(note))}")
        lines.append("")

    # 仓位建议（合规改写：禁用"止损位/减仓/清仓"等投资建议措辞）
    pos = result.get("position", {})
    lines.append("## 仓位建议")
    recommendation = _apply_compliance(str(pos.get("recommendation", "-")))
    lines.append(f"- 参考仓位: {pos.get('position_pct', 0)}% ({recommendation})")
    lines.append(f"- 观察下沿: {_apply_compliance(str(pos.get('stop_loss', '-')))}")
    lines.append(f"- 分步建仓: {_apply_compliance(str(pos.get('steps', '-')))}")

    # 特殊备注
    if result.get("notes"):
        lines.append("")
        lines.append("### 特殊规则触发")
        for note in result["notes"]:
            lines.append(f"- {note}")

    # v1.24.0 反思记忆段：本轮专家在最近结算中的错误教训（run_debate 注入）
    lessons = result.get("_lessons") or {}
    if lessons:
        lines.append("")
        lines.append("### 🧠 上轮教训（近 2 条错误结算）")
        for name, items in lessons.items():
            for item in items:
                imp = item.get("improvement", "")
                lines.append(f"- **{name}**: {item.get('lesson', '')}")
                if imp:
                    lines.append(f"  ↳ {imp}")

    # 校准胜率卡片
    try:
        from experts.calibration import (
            MIN_CALIBRATION_SAMPLES,
            _slugging_from_rec,
            get_calibration,
            get_pending_predictions,
            compute_calibration_factor,
            compute_group_calibration,
        )
        from experts.registry import EXPERT_REGISTRY, _ensure_loaded

        calibration = get_calibration()
        # 只渲染 active 专家（v1.23.1：校准库补齐 16 个占位条目后，
        # 必须按 active 过滤——legacy 8 人不参与 debate，不显示在卡片）
        _ensure_loaded()
        active_names = {n for n, p in EXPERT_REGISTRY.items() if p.active}
        card_items = [(n, r) for n, r in calibration.items() if n in active_names]
        has_data = any(v.get("events", 0) > 0 for _, v in card_items)
        if has_data:
            lines.append("")
            lines.append("## 📊 专家校准胜率")
            lines.append("")
            lines.append("| 专家 | 事件数 | 正确数 | 胜率 | 赔率 |")
            lines.append("|------|--------|--------|------|------|")
            for name, rec in card_items:
                events = rec.get("events", 0)
                correct = rec.get("correct", 0)
                # v1.24.0：events < MIN_CALIBRATION_SAMPLES 显示"样本不足"，
                # 小样本胜率不渲染百分比（每个数字必须带样本数下限）
                if events >= MIN_CALIBRATION_SAMPLES and events > 0:
                    from experts.calibration import wilson_interval

                    ci = wilson_interval(correct, events)
                    ci_text = f"（95%区间 {ci[0]:.0%}-{ci[1]:.0%}）" if ci else ""
                    rate = f"{correct/events:.0%}{ci_text}"
                elif events > 0:
                    rate = "样本不足"
                else:
                    rate = "无历史"
                # v1.24.0 赔率（slugging）：赢时均收益/|输时均收益|，双侧齐全才显示。
                # 每个比率都必须带样本数下限——否则同一行会出现"样本不足 | 1.50"
                # 这种自相矛盾（赔率同样是小样本估计）。
                slug = _slugging_from_rec(rec)
                if slug is None:
                    slug_str = "样本不足"
                elif events < MIN_CALIBRATION_SAMPLES:
                    slug_str = "样本不足"
                else:
                    win_n = rec.get("slug_win_n", 0)
                    loss_n = rec.get("slug_loss_n", 0)
                    slug_str = f"{slug:.2f}（赢{win_n}输{loss_n}）"
                lines.append(f"| {name} | {events} | {correct} | {rate} | {slug_str} |")

            # v2.4.3：校准因子（全局 + 分组）
            global_factor = compute_calibration_factor()
            long_cal = compute_group_calibration("long_term")
            short_cal = compute_group_calibration("short_term")
            lines.append("")
            lines.append(f"**校准因子**: 全局 {global_factor:+.3f} | " f"长线 {long_cal:+.3f} | 短线 {short_cal:+.3f}")
            if short_cal < 0:
                lines.append(f"  ⚠ 短线组校准为负（历史准确率低），信心扣 {short_cal * 10:+.1f} 分")

            # v1.24.0：未结算预测数与胜率样本分离显示，避免误把"待结算"当"未验证失败"
            pending = get_pending_predictions()
            if pending:
                lines.append(f"  ℹ 另有 {len(pending)} 条预测到期待结算（未结算，不计入胜率）")
    except Exception as e:
        log_silent_fallback("formatter.format_debate_output", e)
        logger.debug("校准数据不可用，跳过胜率卡片: %s", e)

    _append_disclaimer(lines)
    return "\n".join(lines)


def format_debate_card(result: dict) -> str:
    """格式化专家投票卡片（简洁版）。

    输出示例：
    ┌─────────────────────────────────────────────┐
    │  专家投票结果                                 │
    ├─────────────────────────────────────────────┤
    │  ██████████████████████░░░░░░  75% 买入 (6)  │
    │  ████████░░░░░░░░░░░░░░░░░░░░  12.5% 持有 (1)│
    │  ████████░░░░░░░░░░░░░░░░░░░░  12.5% 卖出 (1)│
    ├─────────────────────────────────────────────┤
    │  综合建议：买入 | 信心：78%                    │
    │  核心分歧：索罗斯看空宏观风险                   │
    └─────────────────────────────────────────────┘
    """
    expert_results = result.get("expert_results", [])
    total = len(expert_results)
    if total == 0:
        return "暂无专家投票数据"

    # 统计投票
    buy_count = sum(1 for r in expert_results if r.get("score", 0) >= 60)
    hold_count = sum(1 for r in expert_results if 40 <= r.get("score", 0) < 60)
    sell_count = sum(1 for r in expert_results if r.get("score", 0) < 40)

    buy_pct = buy_count / total * 100
    hold_pct = hold_count / total * 100
    sell_pct = sell_count / total * 100

    # 生成进度条（30 字符宽）
    bar_width = 30
    buy_bar = "█" * int(buy_pct / 100 * bar_width)
    hold_bar = "█" * int(hold_pct / 100 * bar_width)
    sell_bar = "█" * int(sell_pct / 100 * bar_width)

    # 填充到固定宽度
    buy_bar = buy_bar.ljust(bar_width, "░")
    hold_bar = hold_bar.ljust(bar_width, "░")
    sell_bar = sell_bar.ljust(bar_width, "░")

    # 找出分歧点
    dissent = _find_dissent(expert_results)

    # 综合建议
    direction = result.get("direction", "中性")
    confidence = result.get("confidence", 50)

    # 构建卡片
    card = f"""┌─────────────────────────────────────────────┐
│  专家投票结果                                 │
├─────────────────────────────────────────────┤
│  {buy_bar}  {buy_pct:5.1f}% 买入 ({buy_count})  │
│  {hold_bar}  {hold_pct:5.1f}% 持有 ({hold_count})│
│  {sell_bar}  {sell_pct:5.1f}% 卖出 ({sell_count})│
├─────────────────────────────────────────────┤
│  综合建议：{direction} | 信心：{confidence:.0f}%                    │
│  核心分歧：{dissent}                         │
└─────────────────────────────────────────────┘"""

    return card


def _find_dissent(expert_results: list) -> str:
    """找出分歧点。"""
    if not expert_results:
        return "无数据"

    # 找出看空的专家
    dissenters = [r for r in expert_results if r.get("score", 0) < 40]
    if not dissenters:
        return "无分歧"

    # 找出看多的专家
    supporters = [r for r in expert_results if r.get("score", 0) >= 60]
    if not supporters:
        return "一致看空"

    # 提取分歧原因
    names = [r.get("display_name", r.get("name", "?")) for r in dissenters]
    reasons = [r.get("reason", "看空") for r in dissenters]

    # 截断原因（保留前 20 字符）并做合规改写
    reason_short = _apply_compliance(reasons[0])[:20] if reasons else "看空"

    return f"{','.join(names)}看空：{reason_short}"


def format_debate_brief(result: dict) -> str:
    """格式化 debate 简要输出——仅方向+信心+仓位+核心分歧，适合快速决策。

    v2.4.0 新增：解决 debate 模式信息过载问题（8 人逐一评分 >2000 字），
    brief 模式仅输出约 200 字核心结论。
    """
    lines = []

    direction = result.get("direction", "中性")
    confidence = result.get("confidence", 50)
    composite = result.get("composite_score", 50)

    dir_emoji = {
        "强烈看多": "🟢",
        "看多": "🟢",
        "谨慎看多": "🟡",
        "中性": "🟡",
        "谨慎看空": "🔴",
        "看空": "🔴",
        "强烈看空": "🔴",
    }.get(direction, "🟡")

    lines.append(f"## {dir_emoji} 圆桌结论：{direction}")
    lines.append(f"综合分 {composite}/100 | 信心指数 {confidence}/100")
    lines.append("")

    pos = result.get("position", {})
    if pos.get("position_pct", 0) > 0:
        stop_label = _apply_compliance(str(pos.get("stop_loss", "-")))
        lines.append(f"📌 参考仓位 {pos['position_pct']}% | 观察下沿 {stop_label}")
    else:
        lines.append("📌 倾向观望，暂不开仓")

    risk_notes = result.get("risk_notes", [])
    if risk_notes:
        lines.append(f"⚠️ 看空方：{_apply_compliance(str(risk_notes[0]))}")

    notes = result.get("notes", [])
    if notes:
        lines.append(f"📋 {notes[0]}")

    _append_disclaimer(lines)
    return "\n".join(lines)


def format_group_output(result: dict) -> str:
    """格式化单组模式输出（decide.md §七.4）。"""
    group_name = "长线模式" if result["group"] == "long_term" else "短线模式"
    lines = []

    lines.append(f"## 专家圆桌投票结果（{group_name}）")
    lines.append("")

    lines.append("| 专家 | 评分 | 方向 | 核心理由 |")
    lines.append("|------|------|------|----------|")
    for r in result.get("expert_results", []):
        name = r.get("display_name", r.get("name", "?"))
        score = r.get("score")
        if score is None or r.get("abstain"):
            lines.append(f"| {name} | - | 弃权 | {r.get('abstain_reason') or '数据不足'} |")
            continue
        direction = r.get("direction") or direction_from_score(score)
        reason = _validate_reason(r.get("reason", "-"))
        lines.append(f"| {name} | {score} | {direction} | {reason} |")

    lines.append("")
    lines.append("## 组内汇总")
    v = result["votes"]
    lines.append(f"- 弃权人数: {result.get('abstained', 0)}")
    for note in result.get("notes", []):
        lines.append(f"- {_apply_compliance(str(note))}")
    lines.append(f"- 平均分: {result['avg_score']}/100 | 看多{v['bull']}票 / 看空{v['bear']}票")
    lines.append(f"- **最终方向: {result['direction']}**")
    lines.append(f"- 信心指数: {result['confidence']}/100")
    lines.append("")

    if result.get("risk_notes"):
        lines.append("## 风险提示")
        for note in result["risk_notes"]:
            lines.append(f"- {_apply_compliance(str(note))}")
        lines.append("")

    pos = result.get("position", {})
    lines.append("## 仓位建议")
    lines.append(f"- 参考仓位: {pos.get('position_pct', 0)}%")
    lines.append(f"- 观察下沿: {_apply_compliance(str(pos.get('stop_loss', '-')))}")

    _append_disclaimer(lines)
    return "\n".join(lines)

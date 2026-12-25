"""回测结果 ASCII 可视化。

提供终端内的收益曲线、回撤图等文本图表。
"""


def render_return_curve(
    returns: list[float],
    width: int = 60,
    height: int = 15,
    title: str = "累计收益曲线",
) -> str:
    """渲染累计收益曲线 ASCII 图。

    Args:
        returns: 各期收益率列表（百分比，如 [1.5, -0.3, 2.1]）
        width: 图表宽度（字符数）
        height: 图表高度（行数）
        title: 图表标题

    Returns:
        ASCII 图表字符串
    """
    if not returns:
        return "(无收益数据)"

    # 计算累计收益
    cumulative = [0.0]
    for r in returns:
        cumulative.append(cumulative[-1] + r)

    min_val = min(cumulative)
    max_val = max(cumulative)
    val_range = max_val - min_val if max_val != min_val else 1

    # 归一化到 [0, height-1]
    def normalize(val):
        return int((val - min_val) / val_range * (height - 1))

    # 构建画布
    canvas = [[" " for _ in range(width)] for _ in range(height)]

    # 填充曲线
    step = max(1, len(cumulative) // width)
    for x in range(min(width, len(cumulative))):
        idx = min(x * step, len(cumulative) - 1)
        y = normalize(cumulative[idx])
        canvas[y][x] = "█"

    # 添加零线
    zero_y = normalize(0)
    if 0 <= zero_y < height:
        for x in range(width):
            if canvas[zero_y][x] == " ":
                canvas[zero_y][x] = "─"

    # 渲染
    lines = [f"  {title}"]
    lines.append("  " + "─" * (width + 2))

    for y in range(height - 1, -1, -1):
        val = min_val + (y / (height - 1)) * val_range if height > 1 else min_val
        label = f"{val:+6.1f}%"
        row = "".join(canvas[y])
        lines.append(f"  {label} │{row}│")

    lines.append("  " + " " * 7 + "└" + "─" * width + "┘")

    # X 轴标签
    if len(returns) > 0:
        x_labels = f"  {'':7}  第1期{'':>{width - 8}}第{len(returns)}期"
        lines.append(x_labels)

    return "\n".join(lines)


def render_drawdown_chart(
    returns: list[float],
    width: int = 60,
    height: int = 8,
    is_daily: bool = False,
) -> str:
    """渲染回撤图 ASCII。

    Args:
        returns: 收益率列表。is_daily=True 时为**日收益率（小数）**，
            否则为**各期收益率（百分比）**。
        width: 图表宽度
        height: 图表高度
        is_daily: 输入是否为日收益率（小数形式）

    Returns:
        ASCII 回撤图字符串

    注：v1.27.0 起 CLI 的回撤图改用日收益序列渲染，与标题"最大回撤"
    （metrics.run_backtest 的 max_drawdown_pct，同为日收益口径）保持一致——
    原先图用期收益、标题用日收益，两个数值不同会让用户误判。
    """
    if not returns:
        return "(无收益数据)"

    # 计算回撤序列
    cumulative = [1.0]
    for r in returns:
        cumulative.append(cumulative[-1] * (1 + (r if is_daily else r / 100)))

    peak = cumulative[0]
    drawdowns = []
    for val in cumulative:
        if val > peak:
            peak = val
        dd = (peak - val) / peak * 100
        drawdowns.append(dd)

    max_dd = max(drawdowns) if drawdowns else 0

    # 归一化到 [0, height-1]
    def normalize(dd):
        return int(dd / max_dd * (height - 1)) if max_dd > 0 else 0

    # 构建画布
    canvas = [[" " for _ in range(width)] for _ in range(height)]

    step = max(1, len(drawdowns) // width)
    for x in range(min(width, len(drawdowns))):
        idx = min(x * step, len(drawdowns) - 1)
        y = normalize(drawdowns[idx])
        canvas[y][x] = "▓"

    # 渲染
    lines = ["  回撤图"]
    lines.append("  " + "─" * (width + 2))

    for y in range(height - 1, -1, -1):
        dd_val = (y / (height - 1)) * max_dd if height > 1 else 0
        label = f"-{dd_val:5.1f}%"
        row = "".join(canvas[y])
        lines.append(f"  {label} │{row}│")

    lines.append("  " + " " * 7 + "└" + "─" * width + "┘")
    lines.append(f"  最大回撤: {max_dd:.2f}%" + ("（日收益口径）" if is_daily else "（期收益口径）"))

    return "\n".join(lines)


def render_backtest_summary(report: dict) -> str:
    """渲染回测摘要文本。

    Args:
        report: run_backtest 返回的报告 dict

    Returns:
        格式化的回测摘要
    """
    if "error" in report:
        return f"❌ 回测失败: {report['error']}"

    lines = []
    strategy = report.get("strategy", "未知")
    lines.append(f"{'━' * 40}")
    lines.append(f"📊 回测报告: {strategy}")
    lines.append(f"{'━' * 40}")

    # 标注 regime + overlay 应用情况（避免策略语义被静默改变）
    regime_label = report.get("regime_label")
    if regime_label:
        lines.append(f"  ⚡ 市场状态: {regime_label}（已应用 overlay）")
    overlay_disabled = report.get("no_overlay", False)
    if overlay_disabled:
        lines.append("  ⚙️ regime overlay 已禁用（使用固定权重）")
    if regime_label or overlay_disabled:
        lines.append(f"{'─' * 40}")

    # 核心指标
    total_ret = report.get("total_return_pct", 0)
    win_rate = report.get("win_rate_pct", 0)
    sharpe = report.get("sharpe_ratio", 0)
    max_dd = report.get("max_drawdown_pct", 0)

    ret_icon = "🟢" if total_ret >= 0 else "🔴"
    lines.append(f"  {ret_icon} 累计收益: {total_ret:+.2f}%")
    lines.append(f"  📈 胜率: {win_rate:.1f}%")
    lines.append(f"  📉 最大回撤: {max_dd:.2f}%")
    lines.append(f"  ⚖ 夏普比率: {sharpe:.2f}")

    # 补充指标
    calmar = report.get("calmar_ratio", 0)
    pl_ratio = report.get("profit_loss_ratio")
    total_trades = report.get("total_trades", 0)
    lines.append(f"  🎯 卡玛比率: {calmar:.2f}")
    lines.append(f"  💰 盈亏比: {pl_ratio:.2f}" if isinstance(pl_ratio, (int, float)) else "  💰 盈亏比: N/A")
    lines.append(f"  🔄 总交易: {total_trades} 笔")

    # 收益曲线
    returns = report.get("round_details", [{}])[0].get("returns", []) if report.get("round_details") else []
    if not returns:
        returns = [report.get("avg_return_pct", 0)] * report.get("rounds", 1)

    lines.append("")
    lines.append(render_return_curve(returns, width=50, height=10))

    lines.append(f"\n{'━' * 40}")
    return "\n".join(lines)

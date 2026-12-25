"""笔的构建（标准链式构建）。

P0-3 修复（2026-11-30 深度审查 §5）：原实现用"相邻分型滑窗 + 跳过"，
遇到间隔 < 2 的分型对时 `i += 1` 从该对第二个分型继续配对，导致：
- 上一笔终点与下一笔起点错位（首尾不相接）；
- 方向可能连续相同（同向相邻）；
- 没有任何"笔必须交替且首尾相接"的性质校验。

现改为标准链式构建：维护 anchor 分型，扫描后续分型
- 同型分型：若更极端（顶更高 / 底更低）则延伸 anchor（若 anchor 已是上一笔
  终点，同步更新上一笔端点，保持首尾相接）；
- 异型分型且 idx 差 >= 2（至少 1 根独立 K 线）才收盘成笔，anchor 移到该分型；
- 其余情况（异型但间隔不足）继续向后扫描，不移动 anchor。

由此输出满足不变量：方向严格交替、相邻笔 end_idx == next.start_idx、
每笔 idx 差 >= 2、笔方向与端点类型一致（底→顶 = up，顶→底 = down）。
"""

from .fenxing import chan_fenxing


def _make_bi(start_fx, end_fx):
    """由首尾分型构造一笔（字段与历史输出保持一致）。"""
    direction = "up" if start_fx["type"] == "底" else "down"
    return {
        "start": start_fx,
        "end": end_fx,
        "direction": direction,
        "high": round(max(start_fx["bar"]["high"], end_fx["bar"]["high"]), 3),
        "low": round(min(start_fx["bar"]["low"], end_fx["bar"]["low"]), 3),
        "start_idx": start_fx["idx"],
        "end_idx": end_fx["idx"],
    }


def _is_more_extreme(fx, anchor):
    """同型分型是否比 anchor 更极端：顶更高 / 底更低。"""
    if fx["type"] == "顶":
        return fx["bar"]["high"] > anchor["bar"]["high"]
    return fx["bar"]["low"] < anchor["bar"]["low"]


def _extend_last_bi_end(bi, end_fx):
    """anchor 延伸且已是上一笔终点时，同步更新该笔端点与高低极值。"""
    bi["end"] = end_fx
    bi["end_idx"] = end_fx["idx"]
    bi["high"] = round(max(bi["start"]["bar"]["high"], end_fx["bar"]["high"]), 3)
    bi["low"] = round(min(bi["start"]["bar"]["low"], end_fx["bar"]["low"]), 3)


def chan_bi(merged_bars, *, min_gap: int = 2):
    """
    从合并K线构建笔（标准链式构建）。

    Args:
        merged_bars: chan_merge_inclusions 的输出（含 high/low/idx 等字段）。
        min_gap: 顶底分型中心索引最小间隔（默认 2 保持历史契约兼容；
            传 3 = 缠论新笔不共用 K 线；传 4 = 老笔至少 1 根独立 K 线）。

    Returns:
        笔列表（按时间升序），每笔含 start/end/direction/high/low/start_idx/end_idx。
        满足：方向严格交替、相邻笔首尾相接、每笔 idx 差 >= min_gap、
        笔方向与端点分型类型一致。
    """
    fenxing_list = chan_fenxing(merged_bars)
    bi_list = []

    if not fenxing_list:
        return bi_list

    anchor = fenxing_list[0]
    for fx in fenxing_list[1:]:
        if fx["type"] == anchor["type"]:
            # 同型：更极端则延伸 anchor（顶更高 / 底更低），否则忽略该分型
            if _is_more_extreme(fx, anchor):
                anchor = fx
                if bi_list:
                    # anchor 是上一笔终点：延伸它并同步更新上一笔端点，
                    # 否则下一笔会从新 anchor 起笔，破坏 end_idx == next.start_idx。
                    _extend_last_bi_end(bi_list[-1], fx)
        elif fx["idx"] - anchor["idx"] >= min_gap:
            # 校验端点高低方向合法性（上升笔顶高 > 底低，下降笔底低 < 顶高）
            valid_dir = (
                (anchor["type"] == "底" and fx["bar"]["high"] > anchor["bar"]["low"])
                or (anchor["type"] == "顶" and fx["bar"]["low"] < anchor["bar"]["high"])
            )
            if valid_dir:
                bi_list.append(_make_bi(anchor, fx))
                anchor = fx
        # 异型但间隔不足或高低不合法：继续向后扫描，不移动 anchor（避免错位/同向）

    return bi_list

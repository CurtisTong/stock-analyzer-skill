"""akshare A 股历史行情接口兼容层。

akshare 1.20.70 起将 ``stock_zh_a_hist`` 改名为 ``stock_zh_a_hist_em``，
旧名已移除。调用方若直接用旧名，抛出的 AttributeError 会被静默降级逻辑
吞掉，导致优先级 1 的数据源完全失效且无感知。本模块统一解析接口名：
优先新名，缺失时回退旧名，两者皆无时抛出带升级提示的 AttributeError。

关键约束：**模块导入期不 import akshare**。akshare 在本项目是可选依赖，
延迟到解析时导入，未安装时仍可安全 import 本模块（由调用方判断降级）。
"""

from __future__ import annotations

# 新名优先；旧名仅用于向后兼容旧版 akshare。
NEW_NAME = "stock_zh_a_hist_em"
OLD_NAME = "stock_zh_a_hist"


def _get_module(ak_module=None):
    """取 akshare 模块：显式注入优先，否则延迟导入（保持可选依赖语义）。"""
    if ak_module is not None:
        return ak_module
    import akshare as ak  # 延迟导入：不要在模块导入期强制加载可选依赖

    return ak


def resolve_stock_zh_a_hist_name(ak_module=None) -> str:
    """返回 A 股历史行情接口的实际可用名（新名优先，旧名兜底）。

    Args:
        ak_module: 可选，显式传入的 akshare 模块对象（便于测试注入 fake）；
            None 时延迟 import akshare。

    Raises:
        AttributeError: 新旧两个接口名都不存在，消息中给出升级提示。
    """
    ak = _get_module(ak_module)
    for name in (NEW_NAME, OLD_NAME):
        if getattr(ak, name, None) is not None:
            return name
    raise AttributeError(
        f"akshare 缺少 A 股历史行情接口：{NEW_NAME!r} 与 {OLD_NAME!r} 均不存在；"
        f"请升级 akshare（pip install -U akshare，>= 1.20.70 提供 {NEW_NAME}）"
    )


def get_stock_zh_a_hist(ak_module=None):
    """解析 A 股历史行情函数：优先 ``stock_zh_a_hist_em``，回退 ``stock_zh_a_hist``。

    Args:
        ak_module: 可选，显式传入的 akshare 模块对象（便于测试注入 fake，
            或复用调用方已导入的模块）；None 时延迟 import akshare。

    Raises:
        AttributeError: 两个接口名都不存在时，附带清晰的升级提示。
    """
    ak = _get_module(ak_module)
    return getattr(ak, resolve_stock_zh_a_hist_name(ak))


__all__ = [
    "NEW_NAME",
    "OLD_NAME",
    "get_stock_zh_a_hist",
    "resolve_stock_zh_a_hist_name",
]

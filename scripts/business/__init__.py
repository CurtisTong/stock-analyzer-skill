"""业务层公共入口，按需导入，独立查询不加载选股和综合分析。"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .screening_service import ScreeningService
    from .stock_analysis import StockAnalysisService, analyze

__all__ = ["StockAnalysisService", "analyze", "ScreeningService"]


def __getattr__(name: str):
    if name == "ScreeningService":
        from .screening_service import ScreeningService

        return ScreeningService
    if name in ("StockAnalysisService", "analyze"):
        from . import stock_analysis

        return getattr(stock_analysis, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

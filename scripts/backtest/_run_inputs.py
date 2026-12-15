"""一次批量回测内共享只读输入。缓存仅由调度线程读写，工作线程仍走原取数路径。"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


@dataclass
class _Inputs:
    raw: dict[tuple, Any] = field(default_factory=dict)
    indicators: dict[tuple, dict] = field(default_factory=dict)
    incomplete_batches: int = 0
    freeze_missing: bool = False
    missing: set[tuple] = field(default_factory=set)


_current: ContextVar[_Inputs | None] = ContextVar("backtest_inputs", default=None)


@contextmanager
def reuse_inputs(*, freeze_missing: bool = False) -> Iterator[None]:
    """每次调用独立。训练选参时连缺项也固定，避免不同候选遇到不同原始样本。"""
    token = _current.set(_Inputs(freeze_missing=freeze_missing))
    try:
        yield
    finally:
        _current.reset(token)


def incomplete_batches() -> int:
    """部分标的缺失也可能生成有效收益。此时不复用试验摘要，以便下次重取缺项。"""
    inputs = _current.get()
    return inputs.incomplete_batches if inputs else 0


def fetch_many(group, codes: list, load: Callable, valid: Callable = bool) -> dict:
    """只派发缺项。失败和空结果原样交给本次调用方，下次仍可取数。"""
    inputs = _current.get()
    if inputs is None:
        return load(codes)
    hits = {code: inputs.raw[group, code] for code in codes if (group, code) in inputs.raw}
    missing = [code for code in codes if code not in hits and (group, code) not in inputs.missing]
    if missing:
        try:
            fetched = load(missing)
            if inputs.freeze_missing:
                inputs.missing.update((group, code) for code in missing if code not in fetched)
            for code, value in fetched.items():
                if inputs.freeze_missing or valid(value):
                    inputs.raw[group, code] = value
        finally:
            if any((group, code) not in inputs.raw for code in missing):
                inputs.incomplete_batches += 1
        hits.update(fetched)
    return hits


@dataclass(frozen=True)
class KlineRequest:
    """原始取数口径。评估日期在取数之后截断，不能用长序列替代短请求。"""

    getter: Callable
    datalen: int
    scale: int = 240
    require_date: str | None = None
    adjust: str = ""
    strict_adjust: bool = False

    def fetch(self, codes: list, load: Callable) -> dict:
        def valid(bars):
            return (
                bool(bars)
                and (not self.require_date or bars[-1].day == self.require_date)
                and (not self.adjust or getattr(bars[-1], "adjust", "") == self.adjust)
            )

        return fetch_many(self, codes, load, valid)

    def indicators(self, code: str, bars: list, i: int, compute: Callable) -> dict:
        # 同一份原始日线仅过滤无效收盘价、截去右端。同一决策位置对应相同的历史前缀。
        inputs = _current.get()
        if inputs is None or (self, code) not in inputs.raw:
            return compute(bars[:i])
        key = (self, code, i, bars[i].day, compute)
        if key not in inputs.indicators:
            features = compute(bars[:i])
            # 指标内含完整收盘价序列，大池长窗口只复用前一批，避免历史前缀无限累积。
            if not features or len(inputs.indicators) >= 8192:
                return features
            inputs.indicators[key] = features
        # momentum_score 会写入缺失标记，过滤和评分不能污染下一个策略。
        return deepcopy(inputs.indicators[key])


def index_bars(getter: Callable, code: str, datalen: int) -> list:
    """指数和业绩基准仅在使用相同取数器、相同深度时共享日线。"""
    request = KlineRequest(getter, datalen)
    return request.fetch([code], lambda _: {code: getter(code, scale=request.scale, datalen=datalen)})[code]

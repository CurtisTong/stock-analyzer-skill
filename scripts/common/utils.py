"""工具函数：代码转换、类型转换、并发执行。"""

import atexit
import concurrent.futures
import json
import os
import re
import statistics
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from common.exceptions import DataError

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PACKAGE_ROOT / "data"


# ---------- 代码转换 ----------


def split_codes(arg: str) -> list[str]:
    """支持逗号分隔或文件路径（@file）。"""
    if arg.startswith("@"):
        file_path = Path(arg[1:]).resolve()
        # P2 #6(4.1): 旧实现用 str.startswith 判前缀，兄弟目录 data_backup/ 也
        # 以 data/ 开头，可绕过白名单读取任意文件。改用 Path.is_relative_to()
        # 按路径分量判定，确保文件确实位于 DATA_DIR 之内。
        if not file_path.is_relative_to(DATA_DIR.resolve()):
            raise ValueError(f"文件路径不在允许范围内: {arg[1:]}")
        if not file_path.exists():
            raise FileNotFoundError(f"文件不存在: {arg[1:]}")
        return [line.strip() for line in file_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [c.strip() for c in arg.split(",") if c.strip()]


def plain_code(code: str) -> str:
    """返回 6 位证券代码。"""
    c = code.strip().lower()
    # 后缀容错：600989.SH / 000001.SZ / 430047.BJ（code-prefix.md 声称的写法）
    if "." in c:
        stem, _, suffix = c.partition(".")
        if suffix in ("sh", "sz", "bj"):
            c = stem
    if c.startswith(("sh", "sz", "bj")):
        c = c[2:]
    return c.upper()


def infer_exchange(code: str) -> str:
    """按 A 股代码段推断交易所前缀。

    以 6 位数字代码段为依据推断交易所；``002/003`` 为深市主板号段
    （原中小板，非指数号段）可强制判定 sz；``000xxx`` 沪深二义
    （上证指数 000xxx 与深市主板 000xxx 重合），此时回退信任入参前缀，
    不强行判定。仅当数字段无二义（60/68/51/56/58->sh，
    30/15/16/18->sz，002/003->sz，43/83/87/88/92->bj）或入参无前缀时才按数字段定。

    跨市场代码（us:/hk:）返回空字符串，由调用方按原样保留。
    """
    c = code.strip().lower()
    # 跨市场代码（us:/hk:）不属于 A 股交易所
    if c.startswith(("us:", "hk:")):
        return ""
    plain = plain_code(code)
    # 无二义数字段：按数字段为权威依据推断交易所
    if plain.startswith(("60", "68", "51", "56", "58")):
        return "sh"
    if plain.startswith(("30", "15", "16", "18")):
        return "sz"
    if plain.startswith(("001", "002", "003")):
        return "sz"  # 深市主板号段（001 为新增段），非指数号段，强制纠正误冠 sh
    if plain.startswith(("43", "83", "87", "88", "92")):
        return "bj"
    # 000xxx 沪深二义（上证指数 000xxx 与深市主板 000xxx 重合）
    # 回退信任入参前缀，避免把 sh000001 误判为深市
    if c.startswith(("sh", "sz", "bj")):
        return c[:2]
    # 无前缀且二义 -> 默认深市（深市主板 000xxx 数量远多于上证指数）
    if plain.startswith("000"):
        return "sz"
    return ""


def normalize_quote_code(code: str) -> str:
    """归一化为腾讯/新浪使用的小写交易所前缀代码。

    A 股代码归一化为 sh/sz/bj + 6 位数字；跨市场代码（us:/hk:）原样小写返回，
    交由 yfinance 等数据源自行解析。
    """
    c = code.strip().lower()
    # 跨市场代码原样保留（仅小写化）
    if c.startswith(("us:", "hk:")):
        return c
    plain = plain_code(code)
    market = infer_exchange(code)
    return f"{market}{plain}" if market else code.strip().lower()


def normalize_finance_code(code: str) -> str:
    """归一化为东财财务接口使用的大写交易所前缀代码。"""
    q = normalize_quote_code(code)
    return q[:2].upper() + q[2:] if len(q) >= 8 else q.upper()


def to_secid(code: str) -> str:
    """转换为东方财富 secid 格式（如 1.600519, 0.000858, 0.430047）。"""
    c = code.strip().lower()
    if c.startswith("sh"):
        return f"1.{c[2:]}"
    if c.startswith("sz"):
        return f"0.{c[2:]}"
    if c.startswith("bj"):
        return f"0.{c[2:]}"
    plain = plain_code(c)
    if plain.startswith(("60", "68", "51", "56", "58")):
        return f"1.{plain}"
    return f"0.{plain}"


def board_type(code: str) -> str:
    """粗分 A 股板块，用于风险提示和涨跌幅判断。"""
    c = plain_code(code)
    if is_etf(code):
        return "ETF"
    if c.startswith("688"):
        return "科创板"
    if c.startswith(("300", "301")):
        return "创业板"
    if c.startswith(("43", "83", "87", "88", "92")):
        return "北交所"
    if c.startswith(("60", "00")):
        return "主板"
    return "其他"


def is_etf(code: str) -> bool:
    """判断是否为 ETF 代码。
    上交所 ETF: 51xxxx, 56xxxx, 58xxxx
    深交所 ETF: 15xxxx, 16xxxx, 18xxxx
    """
    c = plain_code(code)
    return c.startswith(("51", "56", "58", "15", "16", "18"))


# ---------- 类型转换 ----------


def batchify(items: list[str], size: int = 15) -> list[list[str]]:
    """将列表按 size 分批。腾讯单次 ≤15。"""
    return [items[i : i + size] for i in range(0, len(items), size)]


def to_float(value: object, default: float = 0.0) -> float:
    """安全转浮点数，空值/异常返回默认值。"""
    try:
        if value in (None, "", "-"):
            return default
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return default


def to_int(value: object, default: int = 0) -> int:
    """安全转整数，空值/异常返回默认值。"""
    try:
        if value in (None, "", "-"):
            return default
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return default


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    """将值限制在 [low, high] 区间。"""
    return max(low, min(high, value))


def compute_volume_ratio(volumes: list[float], recent_window: int = 5, base_window: int = 10) -> float:
    """计算量比（最近 N 日平均 / 基础 N 日平均）。

    base_window 包含 recent_window，语义为"最近 N 日放量程度"，
    与 detect_market_state 原始逻辑一致。
    """
    if len(volumes) < base_window:
        return 1.0
    recent_vol = statistics.mean(volumes[-recent_window:])
    base_vol = statistics.mean(volumes[-base_window:])
    return recent_vol / base_vol if base_vol > 0 else 1.0


def compute_optimal_workers(item_count: int = 0) -> int:
    """动态计算最优工作线程数。"""
    cpu_count = os.cpu_count() or 4
    if item_count > 0:
        return min(max(item_count // 10, 4), cpu_count * 2)
    return min(cpu_count * 2, 32)


# ---------- 数据单位归一化 ----------
# 统一规范：volume=股, amount=元, total_cap/circulating_cap=亿


def normalize_volume(raw: int | str | None, source: str, code: str = "") -> int:
    """将不同数据源的成交量归一化为股。

    腾讯/东财/efinance/akshare/tushare/pytdx/ths/xueqiu: 手 -> 股 (×100)
    新浪/baostock/yfinance: 股 (原值)

    例外（2026-08-05 实测确认）：腾讯 ifzq 对科创板(688/689)返回的 volume 单位
    是"股"而非"手"，主板/创业板仍是"手"。东财全市场均为"手"。
    参考：https://zhuanlan.zhihu.com/p/2067944129309446823

    pytdx/xueqiu 单位注记（2026-08-31 审查）：按 TDX 协议与雪球 API 惯例
    vol/volume 均为"手"，×100 正确。本机无法实测（TDX 服务器网络被拦、
    xueqiu API 需认证），若线上降级到这两个源时发现量级异常，需先复核此假设。
    """
    v = to_int(raw)
    if source == "tencent" and code:
        plain = plain_code(code)
        if plain.startswith(("688", "689")):
            return v  # 科创板：腾讯返回单位已是"股"
    if source in (
        "tencent",
        "eastmoney",
        "efinance",
        "akshare",
        "tushare",
        "pytdx",
        "ths",
        "xueqiu",
    ):
        return v * 100
    return v


def normalize_amount(raw: object, source: str) -> float:
    """将不同数据源的成交额归一化为元。
    腾讯: 万元 -> 元 (×10000)
    tushare: 千元 -> 元 (×1000)
    东财/efinance/akshare/新浪/ths/xueqiu/baostock/yfinance: 元 (原值)
    """
    v = to_float(raw)
    if source == "tencent":
        return v * 10000
    if source == "tushare":
        return v * 1000
    return v


# ---------- 原子文件写入 ----------


def atomic_write_json(path: str | Path, obj: Any, indent: int = 2) -> None:
    """原子写入 JSON 文件（tempfile + os.replace），避免崩溃时文件损坏。

    写入流程：先写临时文件，确保完整后用 os.replace 原子替换目标文件。
    os.replace 在同一文件系统内是原子的，崩溃时要么是旧文件、要么是新文件，
    不会出现截断的中间状态。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=indent)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ---------- 错误处理 ----------


def err(msg: str) -> None:
    """抛出 DataError 异常（替代原来的 sys.exit）。"""
    print(f"❌ {msg}", file=sys.stderr)
    raise DataError(msg, {"source": "common.err"})


# ---------- 并发 ----------

# 模块级共享线程池（惰性初始化，统一使用 DataConfig.max_workers）
_shared_executor = None
_shared_executor_lock = __import__("threading").Lock()


def get_shared_executor() -> ThreadPoolExecutor:
    """获取共享线程池，线程安全的惰性初始化。

    线程池大小统一使用 DataConfig.max_workers 配置（默认 cpu_count*2，范围 8-32）。
    所有调用方共享同一个线程池实例，避免重复创建/销毁。

    Returns:
        ThreadPoolExecutor 实例（不会被 shutdown，由进程退出时自动清理）
    """
    global _shared_executor
    if _shared_executor is not None:
        return _shared_executor
    with _shared_executor_lock:
        if _shared_executor is None:
            from data.config import get_config

            _shared_executor = ThreadPoolExecutor(max_workers=get_config().max_workers)
            # 防御：测试隔离场景下 _shared_executor 可能被置 None，
            # 进程退出时 atexit 回调需安全跳过
            atexit.register(lambda: (_shared_executor.shutdown(wait=False) if _shared_executor is not None else None))
    return _shared_executor


def parallel_map(
    fn: Callable[[str], Any],
    items: list[str],
    timeout: int = 30,
) -> dict[str, Any]:
    """并发执行 fn(item)，返回 {item: result} 字典。

    超时时返回已完成的部分结果，而非抛出异常丢失所有结果。
    RateLimitError 始终向上抛出。

    Args:
        fn: 处理函数，接收单个 item 字符串
        items: 待处理的 item 列表
        timeout: 总超时秒数（默认 30）

    Returns:
        {item: result} 字典，失败的 item 值为 None
    """
    import logging
    from concurrent.futures import Future
    from common.exceptions import RateLimitError

    logger = logging.getLogger(__name__)
    results: dict[str, Any] = {}
    ex = get_shared_executor()
    futures: dict[Future[object], str] = {ex.submit(fn, item): item for item in items}
    try:
        for future in as_completed(futures, timeout=timeout):
            item = futures[future]
            try:
                results[item] = future.result()
            except RateLimitError:
                raise
            except (SystemExit, KeyboardInterrupt):
                raise
            except Exception as e:
                logger.warning("parallel_map 任务失败: %s -> %s", item, e)
                results[item] = None
    except concurrent.futures.TimeoutError:
        logger.warning("parallel_map 超时，返回部分结果 (%d/%d)", len(results), len(items))
        for future in futures:
            future.cancel()
    return results


def parallel_fetch_dict(
    items: list[str],
    fetch_fn: Callable[[str], Any],
    timeout: int = 60,
    label: str = "",
) -> dict[str, Any]:
    """通用并行获取，返回 {item: result} 字典。

    与 parallel_map 类似，但更适合批量预获取场景：
    - 失败的 item 不会出现在结果中（而非设为 None）
    - 支持自定义 label 用于日志标识

    Args:
        items: 待获取的 item 列表
        fetch_fn: 获取函数，接收单个 item，返回结果
        timeout: 总超时秒数（默认 60）
        label: 日志标识（如 "kline", "finance"）

    Returns:
        {item: result} 字典，仅包含成功获取的 item
    """
    import logging
    from common.exceptions import RateLimitError

    logger = logging.getLogger(__name__)
    results: dict[str, Any] = {}
    ex = get_shared_executor()
    futures = {ex.submit(fetch_fn, item): item for item in items}
    try:
        for future in as_completed(futures, timeout=timeout):
            item = futures[future]
            try:
                results[item] = future.result()
            except RateLimitError:
                raise
            except Exception as e:
                logger.warning("[%s] %s 获取失败: %s", label or "parallel", item, e)
    except concurrent.futures.TimeoutError:
        logger.warning(
            "[%s] 超时，返回部分结果 (%d/%d)",
            label or "parallel",
            len(results),
            len(items),
        )
        for future in futures:
            future.cancel()
    return results


def board_limit_pct(board: str) -> float:
    """获取板块涨跌停宽松阈值（%），用于"接近涨跌停"预警。

    返回值比实际涨跌停限制低 0.5%（如主板 9.5% 而非 10%），
    适合预警场景。如需精确涨跌停价，请使用 board_exact_limit_pct()。
    """
    _DEFAULTS = {
        "主板": 9.5,  # 实际 10%，减 0.5% 作为预警宽松阈值
        "创业板": 19.5,  # 实际 20%，减 0.5%
        "科创板": 19.5,  # 实际 20%，减 0.5%
        "北交所": 29.5,  # 实际 30%，减 0.5%
    }
    return _DEFAULTS.get(board, 9.5)


def board_exact_limit_pct(board: str) -> float:
    """获取板块精确涨跌停限制（%）。"""
    _EXACT = {
        "主板": 10.0,
        "创业板": 20.0,
        "科创板": 20.0,
        "北交所": 30.0,
    }
    return _EXACT.get(board, 10.0)


def strip_prefix(code: str) -> str:
    """去除 sh/sz/bj 前缀（大小写无关），支持多前缀（如 shsh600519）。"""
    return re.sub(r"^(?:sh|sz|bj|SH|SZ|BJ)+", "", code)


__all__ = [
    "PACKAGE_ROOT",
    "DATA_DIR",
    "split_codes",
    "plain_code",
    "infer_exchange",
    "normalize_quote_code",
    "normalize_finance_code",
    "to_secid",
    "board_type",
    "batchify",
    "to_float",
    "to_int",
    "clamp",
    "compute_volume_ratio",
    "compute_optimal_workers",
    "normalize_volume",
    "normalize_amount",
    "err",
    "parallel_map",
    "parallel_fetch_dict",
    "get_shared_executor",
    "board_limit_pct",
]

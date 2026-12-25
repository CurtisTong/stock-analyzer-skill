"""Baostock K 线数据源（需要 baostock 包）。

模块级一次性 login/logout，避免每次 fetch 都握手。
"""

import atexit
import contextlib
import logging
import sys
import threading
import time


from common import BaseFetcher, NOT_HANDLED, plain_code
from common.fetcher_base import _NotHandled
from common.exceptions import (
    HTTPStatusError,
    NetworkError,
    ParseError,
    RateLimitError,
)

logger = logging.getLogger(__name__)

try:
    import baostock as bs

    HAS_BAOSTOCK = True
except ImportError:
    HAS_BAOSTOCK = False

# 模块级登录锁，确保只 login 一次
_bs_login_lock = threading.Lock()
_bs_logged_in = False

# baostock IP 限流专项。
# baostock 匿名登录按 IP 限流，触发后封 IP（非账号），几小时到 24 小时恢复。
# 不同于 429（RateLimiter 处理），IP 封禁表现为连接超时/错误，需主动退避。
# 参考: https://zhuanlan.zhihu.com/p/2067944129309446823 第二节
_IP_BAN_FAILURE_THRESHOLD = 3  # 连续失败 N 次判定疑似 IP 封禁
_IP_BAN_BACKOFF_SECONDS = 60  # 主动退避秒数（避免持续冲击被封 IP）
# review 3.1-P1-10：退避改为按时间节流——距上次退避不足 N 分钟不再 sleep。
# 旧实现连续失败达阈值后每次失败都 sleep 60s（次数不封顶），全市场 3323 只
# 可拖到数十小时并撞 screener 1800s watchdog。剩余失败交给 manager 熔断器收敛。
_IP_BAN_BACKOFF_INTERVAL_SECONDS = 300  # 5 分钟内最多 sleep 一次
_consecutive_failures = 0
# 「从未退避」哨兵：不能用 0.0——time.monotonic() 是自开机计的 uptime，新启动主机
# （CI runner / 刚重启的机器）uptime < 节流间隔时 `now - 0.0 >= 300` 恒假，首次退避
# 会被静默跳过（2026-12-04 CI 三版本稳定假红同时暴露的生产缺陷）。
_last_backoff_ts = float("-inf")  # 上次实际退避的 monotonic 时间戳；-inf = 从未退避
_failure_lock = threading.Lock()


def _ensure_logged_in():
    """确保 baostock 已登录（线程安全，双检锁防止并发重复 login）。

    login 失败时抛 RuntimeError，由调用方捕获（不再静默继续用未登录状态发请求）。
    """
    global _bs_logged_in
    # 快速路径：已登录则直接返回（锁外读，GIL 兜底可见性）
    if _bs_logged_in:
        return
    with _bs_login_lock:
        if _bs_logged_in:  # 双检锁：防止并发重复 login
            return
        try:
            # JSON 纯度契约（2026-12-02 第十轮实测）：baostock 包在 login/logout
            # 时直接 print("login success!") / print("logout failed!") 到 **stdout**。
            # 一旦某次 K 线取数回落到 baostock，`multi_stock_backtest -j` 等
            # "stdout 只能是 JSON" 的 CLI 会解析失败（实测首行 `login success!`）。
            # 这里把包内打印重定向到 stderr：日志仍可见，但不污染机器可读输出。
            with contextlib.redirect_stdout(sys.stderr):
                lg = bs.login()
            if lg.error_code != "0":
                raise RuntimeError(f"baostock login 失败: {lg.error_msg}")
            _bs_logged_in = True
        except (NetworkError, RateLimitError, HTTPStatusError, ParseError):
            raise  # 网络/限速/解析异常向上抛，触发熔断和退避
        except Exception as e:
            raise RuntimeError(f"baostock login 异常: {e}") from e


def _logout():
    """进程退出时 logout。"""
    global _bs_logged_in
    if _bs_logged_in:
        try:
            # 同上：baostock 的 logout 也会 print 到 stdout（JSON 纯度契约）。
            with contextlib.redirect_stdout(sys.stderr):
                bs.logout()
        except (NetworkError, RateLimitError, HTTPStatusError, ParseError):
            raise  # 网络/限速/解析异常向上抛，触发熔断和退避
        except Exception as e:
            logger.debug("baostock logout 失败: %s", e)
        _bs_logged_in = False


if HAS_BAOSTOCK:
    atexit.register(_logout)


class BaostockKlineFetcher(BaseFetcher):
    """Baostock K 线数据源 (优先级 1) - 需要安装 baostock 包。"""

    def __init__(self):
        super().__init__("baostock_kline", priority=1)

    def fetch(self, code: str, **kwargs) -> list | None | _NotHandled:
        scale = kwargs.get("scale", 240)
        datalen = int(kwargs.get("datalen", 30) or 30)

        if scale != 240:
            return None  # baostock 只支持日线

        # baostock 格式: sh.600989 / sz.000858
        plain = plain_code(code).zfill(6)
        # baostock 不覆盖北交所（BSE：43/83/87/88/92/920 开头），
        # 直接返回 NOT_HANDLED 交给 tencent/akshare 等源，避免发必失败请求污染熔断器。
        # 此判断在 HAS_BAOSTOCK 之前：不覆盖北交所是数据源能力问题，与包是否安装无关。
        if plain.startswith(("43", "83", "87", "88", "92", "920")):
            return NOT_HANDLED

        if not HAS_BAOSTOCK:
            return None

        if plain.startswith(("60", "68", "51", "56", "58")):
            bs_code = f"sh.{plain}"
        else:
            bs_code = f"sz.{plain}"

        try:
            from datetime import datetime, timedelta

            _ensure_logged_in()
            end_dt = datetime.now()
            # 估算足够覆盖 datalen 个交易日的自然日窗口（节假日冗余 2x+20 天）
            start_dt = end_dt - timedelta(days=max(int(datalen) * 2 + 20, 60))
            # baostock 底层共享进程级单 TCP Socket，非线程安全，必须串行化查询
            with _bs_login_lock:
                rs = bs.query_history_k_data_plus(
                    bs_code,
                    "date,open,high,low,close,volume",
                    start_date=start_dt.strftime("%Y-%m-%d"),
                    end_date=end_dt.strftime("%Y-%m-%d"),
                    frequency="d",
                    adjustflag="2",
                )
                if rs.error_code != "0":
                    return None
                result = []
                while rs.next():
                    row = rs.get_row_data()
                    if len(row) >= 6:
                        result.append(
                            {
                                "day": row[0],
                                "open": row[1],
                                "high": row[2],
                                "low": row[3],
                                "close": row[4],
                                "volume": row[5],
                                "adjust": "qfq",
                                "source": "baostock",
                            }
                        )
            if datalen and len(result) > datalen:
                result = result[-datalen:]
            if result:
                _record_success()
            return result if result else None
        except (NetworkError, RateLimitError, HTTPStatusError, ParseError):
            _record_failure()
            raise  # 网络/限速/解析异常向上抛，触发熔断和退避
        except Exception as e:
            _record_failure()
            logger.debug("baostock_kline 获取失败 %s: %s", code, e)
            return None


def _record_failure() -> None:
    """记录 baostock 连续失败，按时间节流退避（review 3.1-P1-10）。

    baostock IP 封禁后旧 IP 几小时才恢复，持续请求只会加重封禁。
    达阈值后 sleep _IP_BAN_BACKOFF_SECONDS，但 5 分钟内最多退避一次：
    避免 fetch 热路径每次失败都阻塞 60s，其余失败由 manager 的熔断器收敛。
    """
    global _consecutive_failures, _last_backoff_ts
    with _failure_lock:
        _consecutive_failures += 1
        count = _consecutive_failures
        now = time.monotonic()
        should_backoff = (
            count >= _IP_BAN_FAILURE_THRESHOLD and now - _last_backoff_ts >= _IP_BAN_BACKOFF_INTERVAL_SECONDS
        )
        if should_backoff:
            # 锁内更新时间戳，避免并发失败同时判定"该退避"而集体 sleep
            _last_backoff_ts = now
    if should_backoff:
        logger.warning(
            "baostock 连续失败 %d 次，疑似 IP 封禁，主动退避 %ds " "（换网络/热点可立即解封，旧 IP 几小时恢复）",
            count,
            _IP_BAN_BACKOFF_SECONDS,
        )
        time.sleep(_IP_BAN_BACKOFF_SECONDS)
    elif count >= _IP_BAN_FAILURE_THRESHOLD:
        logger.debug("baostock 连续失败 %d 次，退避窗口内跳过 sleep（时间节流）", count)


def _record_success() -> None:
    """成功时重置连续失败计数。"""
    global _consecutive_failures
    with _failure_lock:
        _consecutive_failures = 0


def get_baostock_ip_risk() -> dict:
    """供 health.py 调用，返回 baostock IP 封禁风险状态。"""
    with _failure_lock:
        count = _consecutive_failures
    return {
        "consecutive_failures": count,
        "ip_ban_suspected": count >= _IP_BAN_FAILURE_THRESHOLD,
        "threshold": _IP_BAN_FAILURE_THRESHOLD,
    }

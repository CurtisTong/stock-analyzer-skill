"""HTTP 客户端：GET 请求、重试、编码转换、连接池复用。

优先使用 requests（可选依赖，连接池复用 + 自动编码），
缺失时降级为 http.client（stdlib）。

2026-11-21 code review：
- P1-4：响应超限截断时丢弃连接，不把带残留字节的 socket 还池；
- P2 #4：requests Session 改为 thread-local（不再声称进程级共享线程安全）；
- P2 #5：max_retries 透传并据此构造 Retry，两条路径语义一致。
"""

import http.client
import logging
import random
import socket
import threading
import time
import urllib.parse

logger = logging.getLogger(__name__)

# 尝试导入 requests（可选依赖）
try:
    import requests as _requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    _HAS_REQUESTS = True
except ImportError:
    _HAS_REQUESTS = False

from common.exceptions import RateLimitError, NetworkError, HTTPStatusError
from common.exceptions.silent_fallback import log_silent_fallback

# ---------- HTTP 配置（data_source.yaml → http.*） ----------
# 此前 http.user_agent / http.max_redirects / http.read_timeout 是死配置；
# 统一在此读取并应用：Session 头部/重定向上限 + http_get 默认读超时。
_HTTP_CONFIG_DEFAULTS = {
    "user_agent": "stock-analyzer-skill/1.0",
    "max_redirects": 5,
    "read_timeout": 10,
}


def _load_http_config() -> dict:
    """读取 data_source.yaml 的 http 配置，非法值退回默认（不阻断取数）。"""
    cfg = dict(_HTTP_CONFIG_DEFAULTS)
    try:
        from config.loader import ConfigLoader

        raw = ConfigLoader.load("data_source.yaml").get("http", {})
        if isinstance(raw, dict):
            ua = raw.get("user_agent")
            if isinstance(ua, str) and ua.strip():
                cfg["user_agent"] = ua.strip()
            for key in ("max_redirects", "read_timeout"):
                raw_value = raw.get(key)
                if raw_value is None:
                    continue
                try:
                    value = int(raw_value)
                except (TypeError, ValueError):
                    continue
                if value > 0:
                    cfg[key] = value
    except Exception as e:
        log_silent_fallback("http._load_http_config", e)
        logger.debug("读取 http 配置失败，使用默认值: %s", e)
    return cfg


def _resolve_timeout(timeout: int | None) -> int:
    """调用方未显式传 timeout 时消费 http.read_timeout。"""
    if timeout is not None:
        return timeout
    return int(_load_http_config()["read_timeout"])


# ---------- requests 连接池（可选） ----------
# P2 #4(4.1): 进程级共享 Session 不保证线程安全（screener 用线程池并发）。
# 改为 **thread-local Session**：每个工作线程持有自己的连接池，互不共享可变状态。
# P2 #5(4.1): 同一线程内不同 fetcher 的 max_retries 不同，按 max_retries 分桶，
# 据此构造 urllib3 Retry，不再硬编码 total=3。
_thread_local = threading.local()


def _get_session(max_retries: int = 3):
    """获取**当前线程私有**的 requests Session（连接池复用）。

    注意：这里不再声称 Session 是"线程安全的进程级单例"——requests.Session
    官方文档只说"一般可以共享，但不是严格线程安全"。本项目线程池里的线程
    长期存活，thread-local 既保留了连接复用，又消除了跨线程状态污染。

    Args:
        max_retries: 总尝试次数（与 stdlib 路径 max_retries 语义一致），
            据此设置 urllib3 Retry(total=max_retries-1)。
    """
    sessions = getattr(_thread_local, "sessions", None)
    if sessions is None:
        sessions = {}
        _thread_local.sessions = sessions
    session = sessions.get(max_retries)
    if session is not None:
        return session

    http_cfg = _load_http_config()
    session = _requests.Session()
    # 限制重定向次数（YAML http.max_redirects，默认 5），防止循环攻击
    session.max_redirects = int(http_cfg["max_redirects"])
    # max_retries 语义 = 总尝试次数；urllib3 total = 重试次数（首尝试之外）
    retry = Retry(
        total=max(0, max_retries - 1),
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504],
    )
    adapter = HTTPAdapter(
        max_retries=retry,
        pool_connections=MAX_POOL_SIZE,
        pool_maxsize=MAX_POOL_SIZE,
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({"User-Agent": str(http_cfg["user_agent"])})
    sessions[max_retries] = session
    return session


USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "stock-analyzer-skill/1.0",
]

MAX_POOL_SIZE = 32
MAX_RESPONSE_SIZE = 50 * 1024 * 1024  # 50MB，防止 OOM

# ---------- 连接池（keep-alive 复用） ----------

_connection_pool: dict[str, list[tuple[http.client.HTTPConnection, float]]] = {}
_pool_lock = threading.Lock()


def _parse_url(url: str) -> tuple[str, str, str, int, str]:
    """一次性解析 URL，返回 (key, scheme, host, port, path_query)。"""
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme or "https"
    # P3: scheme 白名单，防御 file:// 等非 HTTP(S) scheme（SSRF 防御纵深）
    if scheme not in ("http", "https"):
        raise ValueError(f"不支持的 URL scheme: {scheme}（仅允许 http/https）")
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    key = f"{scheme}://{host}:{port}"
    return key, scheme, host, port, path


def _create_connection(scheme: str, host: str, port: int, timeout: int = 10) -> http.client.HTTPConnection:
    """创建新连接。"""
    if scheme == "https":
        return http.client.HTTPSConnection(host, port=port, timeout=timeout)
    return http.client.HTTPConnection(host, port=port, timeout=timeout)


_CONN_IDLE_TIMEOUT = 60  # 空闲连接过期时间（秒）


def _get_connection(key: str, scheme: str, host: str, port: int, timeout: int = 10) -> http.client.HTTPConnection:
    """从连接池获取或创建连接（线程安全，同一 host 可复用多个连接）。
    空闲超过 _CONN_IDLE_TIMEOUT 秒的连接会被丢弃。
    """
    now = time.time()
    with _pool_lock:
        conns = _connection_pool.get(key, [])
        while conns:
            conn, ts = conns.pop()
            # 丢弃过期或失效连接
            if now - ts > _CONN_IDLE_TIMEOUT:
                try:
                    conn.close()
                except OSError as e:
                    logger.debug("关闭连接失败: %s", e)
                continue
            if hasattr(conn, "sock") and conn.sock is not None:
                conn.timeout = timeout
                try:
                    conn.sock.settimeout(timeout)
                except OSError:
                    pass
                return conn
    return _create_connection(scheme, host, port, timeout)


def _return_connection(key: str, conn: http.client.HTTPConnection) -> None:
    """将连接归还到连接池，池满时 close。同一 host 保留多个连接。"""
    with _pool_lock:
        conns = _connection_pool.get(key)
        entry = (conn, time.time())
        if conns is None:
            _connection_pool[key] = [entry]
        elif len(conns) < MAX_POOL_SIZE:
            conns.append(entry)
        else:
            try:
                conn.close()
            except OSError as e:
                logger.debug("关闭溢出连接失败: %s", e)


class _ResponseTooLarge(Exception):
    """P1-4(3.1): 内部信号——响应体超限，socket 残留未读字节。

    携带已经读到的截断内容；上层必须**丢弃/关闭**该连接而不是归还连接池，
    否则下次复用会把残留旧字节当成新响应解析，产生随机错乱数据。
    """

    def __init__(self, truncated: bytes):
        super().__init__("response too large")
        self.truncated = truncated


def _parse_retry_after(value: str | None) -> int | None:
    """解析 RFC 9110 Retry-After 头（支持秒数或 HTTP-date），非法值返回 None。"""
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        return max(0, int(float(raw)))
    except ValueError:
        pass
    try:
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = int((dt - datetime.now(timezone.utc)).total_seconds())
        return max(0, delta)
    except (TypeError, ValueError, OverflowError):
        return None


def _do_request(
    conn: http.client.HTTPConnection,
    url: str,
    path_query: str,
    headers: dict[str, str],
    timeout: int,
) -> bytes:
    """执行一次 HTTP GET，返回响应体。处理非 2xx 状态码。"""
    conn.request("GET", path_query, headers=headers)
    resp = conn.getresponse()
    status = resp.status

    if status == 429:
        retry_after_header = resp.getheader("Retry-After")
        try:
            resp.read()
        except OSError as e:
            logger.debug("读取 429 响应体失败: %s", e)
        raise RateLimitError(
            url,
            retry_after=_parse_retry_after(retry_after_header),
        )

    if status >= 400:
        try:
            body = resp.read()
        except OSError as e:
            logger.debug("读取 HTTP %d 响应体失败: %s", status, e)
            body = b""
        # P2-H2(common): 4xx 业务错误抛 HTTPStatusError（DataError 子类），
        # 让 DataFetcherManager 能区分业务错误（不熔断）与网络故障（熔断），
        # 避免 404 被当作数据源故障误触发熔断。
        raise HTTPStatusError(url, status, body.decode("utf-8", "replace") if body else "")

    # 分块读取响应体，限制最大大小防止 OOM
    chunks = []
    total_size = 0
    while True:
        chunk = resp.read(8192)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > MAX_RESPONSE_SIZE:
            # P1-4(3.1): 旧实现 break 后未排空 socket 就把连接还池，
            # 残留旧字节会被下次请求当新响应解析（随机错乱数据）。
            # 改为抛内部信号，由 _http_get_internal 关闭/丢弃该连接；
            # 仍把已读取内容返回给调用方，保持截断语义不变。
            logger.warning("响应体超过 %dMB 限制，截断并丢弃连接: %s", MAX_RESPONSE_SIZE // 1048576, url)
            raise _ResponseTooLarge(b"".join(chunks))
        chunks.append(chunk)
    return b"".join(chunks)


def _invalidate_connection(url: str, conn: http.client.HTTPConnection) -> None:
    """关闭失效连接。"""
    try:
        conn.close()
    except OSError as e:
        logger.debug("关闭失效连接失败: %s", e)


def _http_get_internal(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 10,
    max_retries: int = 3,
) -> bytes:
    """内部 GET 实现：指数退避重试，连接池复用。429 立即抛出不重试。"""
    req_headers = {"User-Agent": random.choice(USER_AGENTS)}
    if headers:
        req_headers.update(headers)
    last_err = None
    conn = None
    # 一次性解析 URL，避免重复 urlparse
    key, scheme, host, port, path_query = _parse_url(url)

    for attempt in range(max_retries):
        try:
            if conn is None:
                conn = _get_connection(key, scheme, host, port, timeout)
            try:
                result = _do_request(conn, url, path_query, req_headers, timeout)
            except _ResponseTooLarge as e:
                # P1-4(3.1): 截断响应的 socket 里还有未读字节，绝不能回池复用
                _invalidate_connection(url, conn)
                conn = None
                return e.truncated
            except (RateLimitError, HTTPStatusError):
                # 业务/限速错误：响应已读/连接状态不可假定干净，关闭而不是把
                # 半读连接遗弃（旧实现既未回池也未显式关闭，频繁 4xx/429 泄漏连接）
                _invalidate_connection(url, conn)
                conn = None
                raise
            _return_connection(key, conn)
            return result
        except RateLimitError:
            raise
        except (
            http.client.HTTPException,
            socket.error,
            OSError,
            ConnectionResetError,
            BrokenPipeError,
        ) as e:
            last_err = e
            if conn is not None:
                _invalidate_connection(url, conn)
                conn = None
            if attempt < max_retries - 1:
                delay = min(1.0 * (2**attempt), 8.0)
                jitter = random.uniform(0, delay * 0.5)
                time.sleep(delay + jitter)

    raise NetworkError(url, str(last_err), max_retries)


def _http_get_requests(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 10,
    max_retries: int = 3,
) -> bytes:
    """requests 版本的 GET 请求（线程私有连接池 + 自动编码）。

    跟随重定向（上限取 data_source.yaml http.max_redirects）。
    P2 #5(4.1): max_retries 透传到 Session 的 urllib3 Retry，不再硬编码 total=3。
    """
    session = _get_session(max_retries)
    req_headers = {}
    if headers:
        req_headers.update(headers)

    resp = session.get(url, headers=req_headers, timeout=timeout, allow_redirects=True, stream=True)
    try:
        if resp.status_code == 429:
            retry_after = resp.headers.get("Retry-After")
            raise RateLimitError(url, retry_after=_parse_retry_after(retry_after))

        resp.raise_for_status()

        # 流式分块读取响应体并限制最大大小，防止超大响应 OOM
        if hasattr(resp, "iter_content"):
            chunks = []
            total_size = 0
            for chunk in resp.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                total_size += len(chunk)
                if total_size > MAX_RESPONSE_SIZE:
                    logger.warning("响应体超过 %dMB 限制，截断: %s", MAX_RESPONSE_SIZE // 1048576, url)
                    remain = MAX_RESPONSE_SIZE - (total_size - len(chunk))
                    if remain > 0:
                        chunks.append(chunk[:remain])
                    break
                chunks.append(chunk)
            return b"".join(chunks)

        content = resp.content
        if len(content) > MAX_RESPONSE_SIZE:
            logger.warning("响应体超过 %dMB 限制，截断: %s", MAX_RESPONSE_SIZE // 1048576, url)
            return content[:MAX_RESPONSE_SIZE]
        return content
    finally:
        if hasattr(resp, "close"):
            try:
                resp.close()
            except Exception:
                pass


def http_get(url: str, timeout: int | None = None, max_retries: int = 3) -> bytes:
    """GET 请求，指数退避重试，连接池复用。429 立即抛出不重试。

    优先使用 requests（可选依赖），缺失时降级为 http.client。
    4xx 业务错误不降级，直接抛出。
    timeout 未显式传入时使用 data_source.yaml http.read_timeout。

    P2 #5(4.1): max_retries 在两条路径都生效——requests 路径据此构造 Retry，
    stdlib 路径（requests 缺失时）也用同一个值。requests 已耗尽重试后仅做
    1 次 stdlib 兜底，避免重试次数叠加形成超时风暴。
    """
    timeout = _resolve_timeout(timeout)
    if _HAS_REQUESTS:
        try:
            return _http_get_requests(url, timeout=timeout, max_retries=max_retries)
        except RateLimitError:
            raise
        except _requests.RequestException as e:
            # P2-H2(common): 4xx 业务错误转 HTTPStatusError，与 http.client 路径统一，
            # 让 manager 能区分业务错误（不熔断）与网络故障（熔断）
            resp = e.response
            if resp is not None and resp.status_code is not None:
                status = resp.status_code
                if 400 <= status < 500:
                    raise HTTPStatusError(
                        url,
                        status,
                        (resp.text or "")[:200],
                    )
            logger.debug("requests 请求失败，降级到 http.client: %s", e)
        # requests 路径已按 max_retries 重试；stdlib 仅最后一次兜底，避免叠加
        return _http_get_internal(url, headers=None, timeout=timeout, max_retries=1)
    # requests 缺失（如 CI）：stdlib 路径直接消费 max_retries，YAML retry 调优生效
    return _http_get_internal(url, headers=None, timeout=timeout, max_retries=max_retries)


def http_get_with_headers(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int | None = None,
    max_retries: int = 3,
) -> bytes:
    """带自定义 headers 的 GET 请求（用于新浪等需要 Referer 的源）。

    timeout 未显式传入时使用 data_source.yaml http.read_timeout。
    P2 #5(4.1): 与 http_get 一致透传 max_retries；线程私有 Session（#4）。
    """
    timeout = _resolve_timeout(timeout)
    if _HAS_REQUESTS:
        try:
            return _http_get_requests(url, headers=headers, timeout=timeout, max_retries=max_retries)
        except RateLimitError:
            raise
        except _requests.RequestException as e:
            # 4xx 业务错误转 HTTPStatusError（同 http_get）
            resp = e.response
            if resp is not None and resp.status_code is not None:
                status = resp.status_code
                if 400 <= status < 500:
                    raise HTTPStatusError(
                        url,
                        status,
                        (resp.text or "")[:200],
                    )
            logger.debug("requests 请求失败，降级到 http.client: %s", e)
        # requests 路径已按 max_retries 重试；stdlib 仅最后一次兜底
        return _http_get_internal(url, headers=headers, timeout=timeout, max_retries=1)
    # requests 缺失（如 CI）：stdlib 路径直接消费 max_retries
    return _http_get_internal(url, headers=headers, timeout=timeout, max_retries=max_retries)


def decode_gbk(data: bytes) -> str:
    """自动检测编码解码：先尝试 UTF-8，失败回退 GBK。

    GBK decode 失败替换为 U+FFFD 时记录 warning，便于定位乱码源。
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        decoded = data.decode("gbk", errors="replace")
        if "\ufffd" in decoded:
            logger.warning(
                "GBK decode 含替换字符（U+FFFD），data len=%d，可能存在编码错误",
                len(data),
            )
        return decoded


__all__ = [
    "USER_AGENTS",
    "MAX_POOL_SIZE",
    "http_get",
    "http_get_with_headers",
    "decode_gbk",
]

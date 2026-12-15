"""
持仓录入 Web 服务主应用模块。

监听 127.0.0.1:8765，提供：
- GET  /                  浏览器表单页（内联 HTML + vanilla JS）
- GET  /api/health        健康检查
- GET  /api/positions     列出全部持仓 + 自选
- GET  /api/positions/<c> 查询单只
- POST /api/positions     8 个 action 的统一入口
- GET  /favicon.ico       204

启动：
    python3 scripts/portfolio_web.py [--host 127.0.0.1] [--port 8765]
"""

import argparse
import hashlib
import hmac
import html
import json
import logging
import re
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as _ThreadingHTTPServer
from typing import Optional, cast
from urllib.parse import parse_qs, urlparse

from .. import PortfolioManager
from .dispatch import dispatch
from .templates import INDEX_HTML_TEMPLATE
from .utils import (
    _collect_code_name_map,
    _ensure_token,
    _err,
    _format_notify,
    _get_notifier,
    _get_pm,
    _log_lock,
    _notify_async,
    _ok,
    _reset_pm_for_tests,
    _server_start,
    MAX_BODY_BYTES,
    loads_json,
)

__all__ = ["make_server", "Handler", "VERSION"]

logger = logging.getLogger(__name__)

VERSION = "2.0.0"

# 模块级状态
_data_file = None
_virtual_mode = False

# 跨域白名单：只接受 127.0.0.1 / localhost 来源的请求（防 CSRF / 跨站攻击）
# 空 Origin 头（如 curl）放行；带 Origin 但不在白名单则 403。
# 白名单由 make_server 按实际绑定端口重建——硬编码 8765 会让自定义端口
# （--port 9000）下页面同源提交全部 403（2026-11-02 skill 审查 P1）。
# 公网绑定（host 0.0.0.0）时置 None：Origin 不再作为屏障，
# 所有端点仍强制 Bearer token（纵深防御不变）。
_ALLOWED_ORIGINS: Optional[frozenset] = frozenset(
    (
        "http://127.0.0.1:8765",
        "http://localhost:8765",
        "https://127.0.0.1:8765",
        "https://localhost:8765",
    )
)


def _rebuild_allowed_origins(host: str, port: int) -> None:
    """按实际绑定地址/端口重建 Origin 白名单。"""
    global _ALLOWED_ORIGINS
    if host == "0.0.0.0":
        _ALLOWED_ORIGINS = None
        return
    _ALLOWED_ORIGINS = frozenset(
        f"{scheme}://{host_name}:{port}" for scheme in ("http", "https") for host_name in ("127.0.0.1", "localhost")
    )


# 滑动窗口限流：每个鉴权主体每秒最多 N 个请求；超出返回 429
# 默认 100 req/s：覆盖浏览器并发 (6-8) + 一次性脚本测试 (15-30)；模块级可被测试改写
# review P3：限流必须在鉴权**之后**执行并按 token 分桶——原实现按单一
# 127.0.0.1 IP 计数且先于鉴权，无效 token 可灌满窗口让合法页面 429。
_RATE_LIMIT_REQUESTS = 100
_RATE_LIMIT_WINDOW = 1.0  # 秒
_rate_limit_lock = threading.Lock()
_rate_limit_history: dict[str, list[float]] = {}  # 鉴权主体 -> list[timestamp]


# 2026-11-30 review B-1/B-2：安全响应头与 token 脱敏。
# token 等价于持仓读写权限（见 _authorize），不得进入 stderr 请求日志 / stdout URL。
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
    ),
}

_TOKEN_RE = re.compile(r"(token=)([^&\s\"']+)")


def _mask_token(text: str) -> str:
    """把文本中的 token 查询参数脱敏为前缀形式（保留可排查性，不泄露完整值）。"""
    if not text:
        return text

    def _repl(m: "re.Match[str]") -> str:
        value = m.group(2)
        return f"{m.group(1)}{value[:4]}…" if len(value) > 4 else f"{m.group(1)}***"

    return _TOKEN_RE.sub(_repl, text)


class ThreadingHTTPServer(_ThreadingHTTPServer):
    portfolio: PortfolioManager


class Handler(BaseHTTPRequestHandler):
    """HTTP 请求处理器。"""

    server: ThreadingHTTPServer
    server_version = f"PortfolioWeb/{VERSION}"
    sys_version = ""

    def log_message(self, format, *args):
        """抑制默认 stderr 日志（token 必须脱敏）。"""
        with _log_lock:
            message = _mask_token(format % args)
            sys.stderr.write(f"[{datetime.now().strftime('%H:%M:%S')}] {self.address_string()} {message}\n")
            sys.stderr.flush()

    def _write(
        self,
        status: int,
        body: bytes,
        content_type: str = "application/json; charset=utf-8",
    ):
        """写入响应。"""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        for header, value in _SECURITY_HEADERS.items():
            self.send_header(header, value)
        try:
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # 客户端已断开，忽略

    def _write_json(self, status: int, payload: dict):
        """写入 JSON 响应。"""
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._write(status, body)

    def _read_body(self) -> bytes:
        """读取请求体。"""
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > MAX_BODY_BYTES:
            raise ValueError(f"body too large: {length} > {MAX_BODY_BYTES}")
        return self.rfile.read(length)

    def _send_method_not_allowed(self, allowed: str):
        """发送 405 响应。"""
        self._write_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            _err("method_not_allowed", 405, f"allowed: {allowed}"),
        )

    def _check_origin(self) -> bool:
        """校验 Origin 头：拒绝非本机来源（防 CSRF / 跨站攻击）。

        空 Origin 头不直接放行——对公开端点（health/favicon）放行，
        其余路径需验证 Authorization Bearer token 是否有效（支持 curl
        等非浏览器客户端），无则拒绝。
        """
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            # 无 Origin 头：非浏览器请求（curl / 脚本）
            path = urlparse(self.path).path.rstrip("/") or "/"
            if path in ("/api/health", "/favicon.ico"):
                return True  # 公开端点免认证
            return self._check_auth()
        if _ALLOWED_ORIGINS is not None and origin not in _ALLOWED_ORIGINS:
            self._write_json(
                HTTPStatus.FORBIDDEN,
                _err("forbidden_origin", 403, f"origin {origin!r} not in allowlist"),
            )
            return False
        return True

    def _rate_limit_key(self) -> str:
        """鉴权主体分桶（review P3）：Bearer token > URL token > 客户端 IP。

        用 hash 而非明文 token 作 key，避免 token 常驻内存字典；公开端点
        （health/favicon）没有身份时退回 IP，仍受同一窗口约束。
        """
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer ") and auth[7:].strip():
            digest = hashlib.sha256(auth[7:].strip().encode("utf-8")).hexdigest()[:32]
            return f"token:{digest}"
        qs = parse_qs(urlparse(self.path).query)
        url_token = (qs.get("token") or [""])[0].strip()
        if url_token:
            digest = hashlib.sha256(url_token.encode("utf-8")).hexdigest()[:32]
            return f"token:{digest}"
        client_ip = self.client_address[0] if self.client_address else "unknown"
        return f"ip:{client_ip}"

    def _check_rate_limit(self) -> bool:
        """按鉴权主体的滑动窗口限流：每秒最多 _RATE_LIMIT_REQUESTS 个请求。"""
        key = self._rate_limit_key()
        now = time.time()
        with _rate_limit_lock:
            history = _rate_limit_history.setdefault(key, [])
            # 清理窗口外的旧记录
            cutoff = now - _RATE_LIMIT_WINDOW
            history[:] = [t for t in history if t > cutoff]
            if len(history) >= _RATE_LIMIT_REQUESTS:
                self._write_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    _err(
                        "rate_limited",
                        429,
                        f"max {_RATE_LIMIT_REQUESTS} req/{_RATE_LIMIT_WINDOW}s per principal",
                    ),
                )
                return False
            history.append(now)
            return True

    @classmethod
    def reset_rate_limit_for_tests(cls) -> None:
        """测试辅助：清空限流历史（让高并发测试不受限流影响）。"""
        with _rate_limit_lock:
            _rate_limit_history.clear()

    def _check_auth(self) -> bool:
        """校验 Authorization: Bearer <token>（API）或 URL ?token=<token>（仅页面导航）。"""
        token = _ensure_token()
        # 优先检查 Authorization 头（API 调用，常量时间比较防时序攻击）
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), token):
            return True
        # 回退检查 URL query parameter（仅限页面导航，不用于 API）
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/":
            qs = parse_qs(urlparse(self.path).query)
            token_qs = qs.get("token")
            url_token = token_qs[0] if token_qs else None
            if url_token and hmac.compare_digest(url_token.strip(), token):
                return True
        self._write_json(
            HTTPStatus.UNAUTHORIZED,
            _err("unauthorized", 401, "missing or invalid Bearer token"),
        )
        return False

    def do_GET(self):
        """处理 GET 请求。review P3：先鉴权再限流。"""
        if not self._check_origin():
            return
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path not in ("/api/health", "/favicon.ico") and not self._check_auth():
            return
        if not self._check_rate_limit():
            return
        try:
            if path == "/" or path == "":
                self._serve_index()
            elif path == "/api/health":
                self._serve_health()
            elif path == "/api/positions":
                self._serve_list()
            elif path == "/api/trades":
                self._serve_trades()
            elif path.startswith("/api/positions/"):
                self._serve_get_one(path[len("/api/positions/") :])
            elif path == "/favicon.ico":
                self._write(HTTPStatus.NO_CONTENT, b"", "image/x-icon")
            else:
                self._write_json(HTTPStatus.NOT_FOUND, _err("not_found", 404, path))
        except Exception as e:
            self._write_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                _err("internal_error", 500, f"{type(e).__name__}: {e}"),
            )

    def do_HEAD(self):
        """处理 HEAD 请求。review P3：先鉴权再限流。"""
        if not self._check_origin():
            return
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path not in ("/api/health", "/favicon.ico") and not self._check_auth():
            return
        if not self._check_rate_limit():
            return
        if path in (
            "/",
            "/api/health",
            "/api/positions",
            "/favicon.ico",
        ) or path.startswith("/api/positions/"):
            self._write(HTTPStatus.OK, b"", "application/json; charset=utf-8")
        else:
            self._write(HTTPStatus.NOT_FOUND, b"", "application/json; charset=utf-8")

    def do_POST(self):
        """处理 POST 请求。review P3：先鉴权再限流（无效 token 不占配额）。"""
        if not self._check_origin():
            return
        if not self._check_auth():
            return
        if not self._check_rate_limit():
            return
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path != "/api/positions":
            self._write_json(HTTPStatus.NOT_FOUND, _err("not_found", 404, path))
            return

        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._write_json(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                _err(
                    "unsupported_media_type",
                    415,
                    "Content-Type must be application/json",
                ),
            )
            return

        try:
            raw = self._read_body()
            # review P1-26：parse_constant 拒绝 NaN/Infinity——默认 json.loads
            # 接受它们，非有限数绕过所有数值校验并写出非法 JSON / 污染盈亏。
            body = loads_json(raw.decode("utf-8")) if raw else {}
        except ValueError as e:
            self._write_json(HTTPStatus.BAD_REQUEST, _err("invalid_json", 400, str(e)))
            return

        try:
            from .utils import _lock

            with _lock:
                pm = self.server.portfolio
                if body.get("action") == "reduce_position" and body.get("code"):
                    p = pm.get_position(body["code"])
                    if p:
                        body["_name"] = p.get("name") or body["code"]
                result = dispatch(pm, body)
        except Exception as e:
            self._write_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                _err("internal_error", 500, f"{type(e).__name__}: {e}"),
            )
            return

        status = HTTPStatus.OK if result.get("ok") else self._status_from_error(result)
        self._write_json(status, result)

        if result.get("ok") and body.get("action") and not pm.is_virtual:
            title, body_text = _format_notify(body["action"], result, body)
            # 稳定去重 key：剔除动态数量/价格，保留 action+code
            throttle_key = f"portfolio_web:{body['action']}:{body.get('code', '')}"
            _notify_async(title, body_text, throttle_key=throttle_key)

    def _status_from_error(self, result: dict) -> HTTPStatus:
        """从错误结果中提取 HTTP 状态码。"""
        code = result.get("code") or 400
        try:
            return HTTPStatus(code)
        except ValueError:
            return HTTPStatus.BAD_REQUEST

    def _serve_health(self):
        """健康检查。"""
        from .utils import _lock

        with _lock:
            pm = self.server.portfolio
            is_example = pm.is_example
        from .utils import _notify_enabled

        nm = _get_notifier() if not pm.is_virtual else None
        payload = {
            "ok": True,
            "version": VERSION,
            "uptime_sec": round(time.time() - _server_start, 1),
            "example": is_example,
            "virtual": pm.is_virtual,
            "notify": {
                "enabled": _notify_enabled and not pm.is_virtual,
                "channels": nm.get_active_channels() if nm else [],
            },
        }
        self._write_json(HTTPStatus.OK, payload)

    def _serve_index(self):
        """首页。"""
        pairs = _collect_code_name_map(self.server.portfolio)
        datalist = "\n".join(
            (
                f'<option value="{html.escape(c)}">{html.escape(c)} — {html.escape(n)}</option>'
                if n
                else f'<option value="{html.escape(c)}"></option>'
            )
            for c, n in pairs
        )
        page = INDEX_HTML_TEMPLATE.replace("__DATALIST__", datalist).replace("__VERSION__", VERSION)
        body = page.encode("utf-8")
        self._write(HTTPStatus.OK, body, "text/html; charset=utf-8")

    def _serve_list(self):
        """列表接口（附带实时行情）。"""
        from .utils import _lock

        with _lock:
            pm = self.server.portfolio
            data = pm.to_dict()
            summary = pm.summary()

        positions = data.get("positions", [])
        watchlist = data.get("watchlist", [])

        # 批量获取实时行情
        all_codes = [p["code"] for p in positions] + [w["code"] for w in watchlist]
        quote_map = {}
        if all_codes:
            try:
                from data import get_quotes

                quotes = get_quotes(all_codes, use_cache=True)
                quote_map = {q.code: q for q in quotes if q}
            except Exception as e:
                logger.debug("行情获取失败: %s", e)

        # 为持仓附加行情数据（用浅拷贝避免修改 pm._data 内部状态污染持久化）
        enriched_positions = []
        for p in positions:
            p = dict(p)  # 浅拷贝：防止写回 portfolio.json
            q = quote_map.get(p["code"])
            if q:
                p["current_price"] = round(q.price, 3) if q.price else None
                p["change_pct"] = round(q.change_pct, 2) if q.change_pct else None
                cost = p.get("cost", 0)
                qty = p.get("quantity", 0)
                if q.price and cost and qty:
                    p["market_value"] = round(q.price * qty, 2)
                    p["profit_pct"] = round((q.price - cost) / cost * 100, 2) if cost else 0
                    p["profit_amount"] = round((q.price - cost) * qty, 2)
                else:
                    p["market_value"] = None
                    p["profit_pct"] = None
                    p["profit_amount"] = None
            else:
                p["current_price"] = None
                p["change_pct"] = None
                p["market_value"] = None
                p["profit_pct"] = None
                p["profit_amount"] = None
            enriched_positions.append(p)

        # 为自选附加行情数据（同理浅拷贝）
        enriched_watchlist = []
        for w in watchlist:
            w = dict(w)
            q = quote_map.get(w["code"])
            if q:
                w["current_price"] = round(q.price, 3) if q.price else None
                w["change_pct"] = round(q.change_pct, 2) if q.change_pct else None
                tb = w.get("target_buy", 0)
                ts = w.get("target_sell", 0)
                if q.price and tb:
                    w["buy_gap_pct"] = round((q.price - tb) / tb * 100, 2)
                else:
                    w["buy_gap_pct"] = None
                if q.price and ts:
                    w["sell_gap_pct"] = round((q.price - ts) / ts * 100, 2)
                else:
                    w["sell_gap_pct"] = None
            else:
                w["current_price"] = None
                w["change_pct"] = None
                w["buy_gap_pct"] = None
                w["sell_gap_pct"] = None
            enriched_watchlist.append(w)

        payload = {
            "ok": True,
            "data": {
                "positions": enriched_positions,
                "watchlist": enriched_watchlist,
                "summary": summary,
                "virtual": pm.is_virtual,
            },
        }
        self._write_json(HTTPStatus.OK, payload)

    def _serve_get_one(self, code: str):
        """查询单只。"""
        if not code:
            self._write_json(HTTPStatus.NOT_FOUND, _err("not_found", 404, "empty code"))
            return
        from .utils import _lock
        from common.exceptions import ValidationError

        try:
            with _lock:
                pm = self.server.portfolio
                pos = pm.get_position(code)
                watch = pm.get_watch(code)
        except ValidationError:
            self._write_json(HTTPStatus.NOT_FOUND, _err("not_found", 404, code))
            return
        if pos is None and watch is None:
            self._write_json(HTTPStatus.NOT_FOUND, _err("not_found", 404, code))
            return
        data = {"position": pos, "watch": watch}
        self._write_json(HTTPStatus.OK, _ok(data))

    def _serve_trades(self):
        """交易日志接口。"""
        try:
            tl = self.server.portfolio.trade_log()
            history = tl.query(limit=50)
            stats = tl.stats()
            payload = {
                "ok": True,
                "data": {
                    "history": history,
                    "stats": stats,
                },
            }
            self._write_json(HTTPStatus.OK, payload)
        except Exception as e:
            logger.debug("TradeLog 查询失败: %s", e)
            self._write_json(
                HTTPStatus.OK,
                {"ok": True, "data": {"history": [], "stats": {}}},
            )

    def do_PUT(self):
        self._send_method_not_allowed("GET, POST")

    def do_DELETE(self):
        self._send_method_not_allowed("GET, POST")

    def do_PATCH(self):
        self._send_method_not_allowed("GET, POST")


def make_server(host: str, port: int, data_file: Optional[str] = None, virtual: bool = False) -> ThreadingHTTPServer:
    """构造 ThreadingHTTPServer 实例（不启动）。"""
    import portfolio.web.utils as utils

    utils._data_file = data_file
    utils._virtual_mode = virtual
    _reset_pm_for_tests()
    _rebuild_allowed_origins(host, port)
    ThreadingHTTPServer.allow_reuse_address = True
    # 每个服务固定账户，后续启动其他端口不会切换已有请求的读写目标。
    pm = _get_pm()
    server = ThreadingHTTPServer((host, port), Handler)
    server.portfolio = pm
    return server


def main():
    """主入口。"""

    parser = argparse.ArgumentParser(
        description="持仓录入 Web 服务（仅本机，零依赖 stdlib http.server）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument(
        "--data-file",
        default=None,
        help="portfolio.json 路径（默认 scripts/data/portfolio.json）",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        default=False,
        help="启动后不自动打开浏览器（默认自动打开）",
    )
    parser.add_argument(
        "--notify",
        action="store_true",
        default=True,
        help="启用持仓变更推送（默认开启，自动读取 notification.yaml）",
    )
    parser.add_argument("--no-notify", dest="notify", action="store_false", help="禁用持仓变更推送")
    parser.add_argument(
        "--allow-public-bind",
        action="store_true",
        help="允许绑定到 0.0.0.0（默认拒绝）",
    )
    parser.add_argument(
        "--virtual",
        action="store_true",
        default=False,
        help="启动虚拟持仓模式（模拟盘）",
    )
    args = parser.parse_args()

    if args.host == "0.0.0.0" and not args.allow_public_bind:
        print("ERROR: 绑定 0.0.0.0 需显式 --allow-public-bind 参数", file=sys.stderr)
        sys.exit(1)

    try:
        server = make_server(args.host, args.port, args.data_file, virtual=args.virtual)
    except OSError as e:
        print(f"ERROR: 无法启动 ({args.host}:{args.port}): {e}", file=sys.stderr)
        print(f"提示: 用 `lsof -i:{args.port}` 查看占用进程", file=sys.stderr)
        sys.exit(1)

    bound_host, bound_port = cast("tuple[str, int]", server.server_address)
    token = _ensure_token()
    mode_label = "虚拟持仓（模拟盘）" if server.portfolio.is_virtual else "实盘持仓"
    is_public = args.host == "0.0.0.0"
    # 公网绑定时不在 stdout 打印完整 token（HTTP 明文可被同网段嗅探），
    # 仅提示访问方式与 token 文件位置；本机绑定可带 token 便于直接打开。
    if is_public:
        print(
            f"Portfolio Web 启动（公网模式）: http://{bound_host}:{bound_port}/",
            flush=True,
        )
        print(
            "  ⚠️ 公网绑定: 请经反代 TLS 暴露，否则 token 明文传输有被嗅探风险",
            flush=True,
        )
    else:
        # 2026-11-30 review B-1：stdout 只打印脱敏 URL（完整 token 见 token 文件/浏览器已自动打开）
        print(
            f"Portfolio Web 启动: http://{bound_host}:{bound_port}/?token={token[:8]}…",
            flush=True,
        )
    print(f"  模式: {mode_label}", flush=True)
    # token 不再 stdout 明文打印，避免进入容器/系统日志；完整 token 写入 ~/.config/stock-analyzer/portfolio_web.token (chmod 0o600)
    print(
        f"  Token: {token[:8]}…（完整 token 见 ~/.config/stock-analyzer/portfolio_web.token）",
        flush=True,
    )
    print(f"  数据文件: {server.portfolio.data_path}", flush=True)

    if not args.no_open:
        url = f"http://{bound_host}:{bound_port}/?token={token}"
        masked_url = f"http://{bound_host}:{bound_port}/?token={token[:8]}…"
        try:
            webbrowser.open(url)
            print(f"  浏览器已打开: {masked_url}（URL 已脱敏）", flush=True)
        except Exception:
            print(f"  浏览器打开失败，请手动访问: {masked_url}", flush=True)

    import portfolio.web.utils as _utils

    _utils._notify_enabled = args.notify and not server.portfolio.is_virtual
    if _utils._notify_enabled:
        nm = _get_notifier()
        if nm:
            channels = nm.get_active_channels()
            print(f"  通知推送: ✅ 已接入 ({', '.join(channels)})", flush=True)
        else:
            print(
                "  通知推送: ⚠ 未配置通道（编辑 scripts/config/notification.yaml 开启）",
                flush=True,
            )
    else:
        print("  通知推送: ❌ 已禁用", flush=True)

    print("  停止: Ctrl-C", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down…", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

"""portfolio-web token 脱敏与安全响应头回归（2026-11-30 review B-1/B-2）。

背景：token 等价于持仓读写权限。修复前：
- `log_message` 把完整 requestline（含 `?token=`）写入 stderr；
- 本地模式 stdout 打印含完整 token 的 URL；
- 响应缺少 CSP / X-Frame-Options / Nosniff / Referrer-Policy。
"""

from __future__ import annotations

import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import portfolio.web.app as app
import portfolio.web.utils as web_utils


class TestMaskToken:
    def test_masks_query_token(self):
        masked = app._mask_token("GET /?token=abcdef123456&x=1 HTTP/1.1")
        assert "abcdef123456" not in masked
        assert "token=abcd…" in masked
        assert "x=1" in masked

    def test_short_token_fully_masked(self):
        assert "abc" not in app._mask_token("?token=abc")

    def test_plain_text_untouched(self):
        assert app._mask_token("GET /api/health HTTP/1.1") == "GET /api/health HTTP/1.1"

    def test_log_message_masks_stderr(self, capsys):
        handler = app.Handler.__new__(app.Handler)
        handler.client_address = ("127.0.0.1", 12345)
        handler.log_message('"%s" %s', "GET /?token=supersecret999 HTTP/1.1", "200 -")
        err = capsys.readouterr().err
        assert "supersecret999" not in err
        assert "token=supe…" in err


class TestSecurityHeaders:
    def _setup(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(web_utils, "_TOKEN_DIR", tmp_path)
        monkeypatch.setattr(web_utils, "_TOKEN_FILE", tmp_path / "portfolio_web.token")
        monkeypatch.setattr(web_utils, "_token", None)
        data_file = tmp_path / "portfolio.json"
        data_file.write_text('{"version":2,"positions":[],"watchlist":[]}', encoding="utf-8")
        server = app.make_server("127.0.0.1", 0, data_file=str(data_file))
        port = server.server_address[1]
        app._rebuild_allowed_origins("127.0.0.1", port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, port

    def test_response_has_security_headers(self, tmp_path, monkeypatch):
        server, port = self._setup(tmp_path, monkeypatch)
        try:
            try:
                resp = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10)
                headers = resp.headers
            except urllib.error.HTTPError as e:  # 401/403 也必须带安全头
                headers = e.headers
            assert headers.get("X-Content-Type-Options") == "nosniff"
            assert headers.get("X-Frame-Options") == "DENY"
            assert headers.get("Referrer-Policy") == "no-referrer"
            assert "frame-ancestors 'none'" in (headers.get("Content-Security-Policy") or "")
        finally:
            server.shutdown()

    def test_security_header_set_is_complete(self):
        for name in (
            "X-Content-Type-Options",
            "X-Frame-Options",
            "Referrer-Policy",
            "Content-Security-Policy",
        ):
            assert name in app._SECURITY_HEADERS

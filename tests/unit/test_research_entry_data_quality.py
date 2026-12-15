"""research 入口（announcements / events）的数据完整性信封（P0-4b）。

口径：这两个入口没有"行情域"概念，只有"取数是否失败"：
- 取到数据 → ok
- 空结果但没报错 → **ok**（真没公告/事件，不是降级）
- 全部失败 → failed，类别缺失 → partial，分页不完整 → degraded，均禁止下结论

全部 monkeypatch，不连网。
"""

from __future__ import annotations

import json
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

import announcements
import data.event as event
import fetchers
from common import circuit_breaker, rate_limiter
from common.exceptions import RateLimitError
from fetchers.event import eastmoney_event, performance_forecast
import events
from common import data_quality as dq


class TestAnnouncementsEnvelope:
    def test_ok_with_items(self, monkeypatch):
        monkeypatch.setattr(announcements, "cache_get", lambda *a, **k: None)
        monkeypatch.setattr(announcements, "cache_set", lambda *a, **k: None)
        monkeypatch.setattr(
            announcements,
            "http_get",
            lambda *a, **k: '{"data": {"list": [{"title": "分红公告"}]}}',
        )
        data = announcements.fetch_announcements("sh600519", use_cache=False)
        payload = announcements._data_quality_payload(data)
        assert payload["data_quality"]["status"] == "ok"
        assert payload["data_quality"]["conclusions_allowed"] is True
        assert payload["rows"][0]["title"] == "分红公告"

    def test_empty_is_ok_not_degraded(self, monkeypatch):
        monkeypatch.setattr(announcements, "cache_get", lambda *a, **k: None)
        monkeypatch.setattr(announcements, "cache_set", lambda *a, **k: None)
        monkeypatch.setattr(announcements, "http_get", lambda *a, **k: '{"data": {"list": []}}')
        data = announcements.fetch_announcements("sh600519", use_cache=False)
        payload = announcements._data_quality_payload(data)
        assert data == []
        assert payload["data_quality"]["status"] == "ok"

    def test_json_decode_error_is_failed(self, monkeypatch):
        monkeypatch.setattr(announcements, "cache_get", lambda *a, **k: None)
        monkeypatch.setattr(announcements, "cache_set", lambda *a, **k: None)
        monkeypatch.setattr(announcements, "http_get", lambda *a, **k: "<html>not json</html>")
        data = announcements.fetch_announcements("sh600519", use_cache=False)
        payload = announcements._data_quality_payload(data)
        assert payload["data_quality"]["status"] == "failed"
        assert payload["data_quality"]["missing_domains"] == ["announcement"]
        assert payload["data_quality"]["conclusions_allowed"] is False
        header = dq.render_header(payload["data_quality"])
        assert "⚠️" in header


def _page(rows=(), pages=1):
    return json.dumps({"success": True, "result": {"pages": pages, "data": rows}})


class TestEventsEnvelope:
    @pytest.fixture(autouse=True)
    def offline(self, monkeypatch):
        """隔离单例，仅替换 HTTP 响应，保留实际的注册、限流、熔断、解析和聚合路径。"""
        monkeypatch.setattr(event._registry, "_cache", None)
        monkeypatch.setattr(event, "_code_has_quote", lambda code: True)
        monkeypatch.setattr(fetchers, "_fetcher_cache", {})
        monkeypatch.setattr(circuit_breaker, "_circuit_breakers", {})
        limiter = rate_limiter.RateLimiter()
        monkeypatch.setattr(rate_limiter, "get_rate_limiter", lambda: limiter)
        self.responses = {}
        self.calls = []

        def offline_get(url, **kwargs):
            query = parse_qs(urlsplit(url).query)
            key = (query["reportName"][0], int(query["pageNumber"][0]))
            self.calls.append(key)
            response = self.responses.get(key, _page())
            if isinstance(response, Exception):
                raise response
            return response

        monkeypatch.setattr(eastmoney_event, "http_get", offline_get)
        monkeypatch.setattr(performance_forecast, "http_get", offline_get)

    def _run(self, monkeypatch, capsys, *args, expected_exit=0):
        monkeypatch.setattr(sys, "argv", ["events.py", "sh600519", *args])
        if expected_exit:
            with pytest.raises(SystemExit) as exc:
                events.main()
            assert exc.value.code == expected_exit
        else:
            events.main()
        return capsys.readouterr().out

    def test_all_empty(self, monkeypatch, capsys):
        result = json.loads(self._run(monkeypatch, capsys, "-j"))
        assert len(set(self.calls)) == 6
        assert len(result["event_status"]) == 6
        assert all(info == {"status": "empty"} for info in result["event_status"].values())
        assert result["data_quality"]["status"] == "ok"
        assert result["data_quality"]["conclusions_allowed"] is True
        assert result["summary"] == "近 30 日无重大事件"
        text = self._run(monkeypatch, capsys)
        assert "数据完整性：ok 6/6" in text.splitlines()[0]
        assert text.count("无重大事件") == 1

    def test_failed_then_open_then_recovered(self, monkeypatch, capsys):
        sources = event._registry.get_all()
        for source in sources:
            source.circuit_breaker.failure_threshold = 1
        reports = [
            "RPT_PUBLIC_OP_NEWDATE",
            "RPT_LIFT_STAGE",
            "RPT_SHAREBONUS_DET",
            "RPT_SHARE_HOLDER_INCREASE",
            "RPT_PUNISH_DETAIL",
            "RPT_PUBLIC_OP_PREDICT",
        ]
        self.responses = {(report, 1): ConnectionError("离线") for report in reports}
        result = json.loads(self._run(monkeypatch, capsys, "-j", "--json-envelope", expected_exit=1))
        assert result["error_code"] == "no_data"
        assert result["data_quality"]["status"] == "failed"
        assert result["data_quality"]["conclusions_allowed"] is False
        assert len(result["data_quality"]["missing_domains"]) == 6
        assert "无重大事件" not in result["events"]["summary"]
        assert all(info["reason"] == "fetch_failed" for info in result["events"]["event_status"].values())
        self.responses.clear()
        text = self._run(monkeypatch, capsys, expected_exit=1)
        assert "failed 0/6" in text.splitlines()[0]
        assert "熔断" in text and "无重大事件" not in text
        assert len(self.calls) == 6
        for source in sources:
            source.circuit_breaker.reset()
        assert "无重大事件" in self._run(monkeypatch, capsys)

    def test_provider_backoff(self, monkeypatch, capsys):
        rate_limiter.get_rate_limiter().mark_429("eastmoney")
        text = self._run(monkeypatch, capsys, expected_exit=1)
        assert not self.calls
        assert "限流" in text.splitlines()[0] and "无重大事件" not in text

    @pytest.mark.parametrize(
        "bad",
        [
            "<html>",
            "{}",
            '{"success":false,"result":{"data":[]}}',
            '{"result":{"count":1,"data":[]}}',
            '{"success":true,"result":{"data":null}}',
            _page([{}]),
            _page([], 2),
        ],
    )
    def test_parse_failure_is_not_empty(self, monkeypatch, capsys, bad):
        self.responses[("RPT_PUBLIC_OP_PREDICT", 1)] = bad
        result = json.loads(self._run(monkeypatch, capsys, "-j"))
        assert result["event_status"]["forecast"] == {"status": "failed", "reason": "parse_error"}
        assert result["data_quality"]["status"] == "partial"
        assert result["data_quality"]["conclusions_allowed"] is False
        assert "无重大事件" not in result["summary"]
        text = self._run(monkeypatch, capsys)
        assert "partial 5/6" in text.splitlines()[0]
        assert "业绩预告（解析失败）" in text and "无重大事件" not in text

    @pytest.mark.parametrize(
        "bad,reason",
        [
            ("garbage", "parse_error"),
            (_page([], 2), "parse_error"),
            (ConnectionError(), "fetch_failed"),
            (RateLimitError("offline"), "rate_limited"),
        ],
    )
    def test_partial_page_preserves_items(self, monkeypatch, capsys, bad, reason):
        self.responses[("RPT_PUBLIC_OP_PREDICT", 1)] = _page([{"SECURITY_CODE": "600519", "FORECASTTYPE": "预亏"}], 2)
        self.responses[("RPT_PUBLIC_OP_PREDICT", 2)] = bad
        result = json.loads(self._run(monkeypatch, capsys, "-j", "--json-envelope"))
        assert result["events"]["forecast"][0]["forecast_type"] == "loss"
        assert result["events"]["event_status"]["forecast"] == {"status": "partial", "reason": reason}
        assert "预亏" in result["events"]["summary"] and "数据不完整" in result["events"]["summary"]
        assert result["data_quality"]["status"] == "degraded"
        assert result["data_quality"]["conclusions_allowed"] is False
        breaker = circuit_breaker.get_circuit_breaker("performance_forecast")
        assert breaker.failure_count == (0 if reason == "rate_limited" else 1)

    def test_truncated_empty_after_filter(self, monkeypatch, capsys):
        monkeypatch.setattr(eastmoney_event, "MAX_PAGES", 1)
        self.responses[("RPT_PUBLIC_OP_NEWDATE", 1)] = _page([{"SECURITY_CODE": "000001"}], 2)
        text = self._run(monkeypatch, capsys)
        assert "degraded" in text.splitlines()[0]
        assert "分页截断" in text.splitlines()[0] and "无重大事件" not in text
        assert len(self.calls) == 6

    def test_count_mismatch_keeps_known_events(self, monkeypatch, capsys):
        page = {"count": 2, "data": [{"SECURITY_CODE": "600519", "OP_DATE": "2026-08-02"}]}
        self.responses[("RPT_PUBLIC_OP_NEWDATE", 1)] = json.dumps({"success": True, "result": page})
        result = json.loads(self._run(monkeypatch, capsys, "-j"))
        assert result["earnings"][0]["disclosure_date"] == "2026-08-02"
        assert result["event_status"]["earnings"] == {"status": "partial", "reason": "parse_error"}
        assert result["data_quality"]["conclusions_allowed"] is False

    def test_mixed_failures_keep_known_events(self, monkeypatch, capsys):
        self.responses[("RPT_LIFT_STAGE", 1)] = "invalid"
        self.responses[("RPT_PUNISH_DETAIL", 1)] = _page([{"SECURITY_CODE": "600519", "PUNISH_DATE": "2026-08-02"}])
        result = json.loads(self._run(monkeypatch, capsys, "-j"))
        assert result["data_quality"]["missing_domains"] == ["lockup"]
        assert result["violation"][0]["punish_date"] == "2026-08-02"
        assert "2026-08-02" in result["summary"] and "解禁（解析失败）" in result["summary"]

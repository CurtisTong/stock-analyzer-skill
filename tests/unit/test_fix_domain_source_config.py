"""P1 回归（2026-11-27 review §4.4）：data_source.yaml 对 8 个非 manager 数据域生效。

修复前：``get_flow_manager`` / ``get_lhb_manager`` / ``get_event_manager`` /
``get_chip_manager`` / ``get_block_trade_manager`` / ``get_limit_up_manager`` /
``get_ipo_manager`` / ``get_cb_manager`` **全仓零调用方**，这些域的生产入口是
``get_xxx_fetchers()`` 取裸列表 + ``fetch_with_breaker`` —— 配置里的
priority/timeout/retry/enabled **从未生效**（实测 limit_up fetcher retry=3 而
YAML 写 2、flow sina priority=8 而 YAML 写 3、``enabled: false`` 关不掉）。

修复方式：让工厂函数在返回前复用 ``DataFetcherManager._apply_source_config``
的现成逻辑。因此本文件**从生产工厂取 fetcher 断言**，不手工 new manager
（审查明确指出"自己手工构造 manager 才断言生效"正是当初的假绿来源）。
"""

from __future__ import annotations

import copy

import pytest

# (数据域, YAML 配置节)
DOMAIN_SECTIONS = [
    ("flow", "flow_sources"),
    ("lhb", "lhb_sources"),
    ("event", "event_sources"),
    ("chip", "chip_sources"),
    ("block_trade", "block_trade_sources"),
    ("limit_up", "limit_up_sources"),
    ("ipo", "ipo_sources"),
    ("cb", "cb_sources"),
]


def _yaml_section(section: str) -> dict:
    from config.loader import ConfigLoader

    return ConfigLoader.load("data_source.yaml").get(section, {}) or {}


@pytest.mark.parametrize(("domain", "section"), DOMAIN_SECTIONS)
def test_domain_factory_applies_yaml_config(domain, section):
    """生产工厂返回的 fetcher 必须已按 YAML 覆盖 priority/timeout/retry。"""
    from fetchers import get_fetchers_by_domain

    cfg = _yaml_section(section)
    assert cfg, f"{section} 配置缺失"
    fetchers = get_fetchers_by_domain(domain)
    assert fetchers, f"{domain} 域未加载任何 fetcher"

    checked = 0
    for fetcher in fetchers:
        provider_cfg = cfg.get(fetcher.provider)
        if not provider_cfg:
            continue
        checked += 1
        assert fetcher.priority == provider_cfg["priority"], f"{domain}.{fetcher.provider} priority"
        if "timeout" in provider_cfg:
            assert fetcher.timeout == provider_cfg["timeout"], f"{domain}.{fetcher.provider} timeout"
        if "retry" in provider_cfg:
            assert fetcher.retry == provider_cfg["retry"], f"{domain}.{fetcher.provider} retry"
    assert checked, f"{domain} 域没有任何 fetcher 匹配到 YAML provider 键（配置依旧失效）"


def test_limit_up_retry_matches_yaml_not_code_default():
    """审查实测点的直接回归：limit_up fetcher retry 必须是 YAML 的 2，不是代码默认 3。"""
    from fetchers import get_limit_up_fetchers

    retry = _yaml_section("limit_up_sources")["ths"]["retry"]
    fetcher = get_limit_up_fetchers()[0]
    assert retry == 2
    assert fetcher.retry == retry


def test_flow_sina_priority_matches_yaml_not_code_default():
    """审查实测点：flow 的 sina priority 必须是 YAML 的 3，不是代码默认 8。"""
    from fetchers import get_flow_fetchers

    expected = _yaml_section("flow_sources")["sina"]["priority"]
    sina = next(f for f in get_flow_fetchers() if f.provider == "sina")
    assert expected == 3
    assert sina.priority == expected


@pytest.mark.parametrize(("domain", "section"), DOMAIN_SECTIONS)
def test_domain_factory_consumes_config_changes(monkeypatch, domain, section):
    """配置改动（含 enabled: false）必须真的传到 fetcher —— 不再是死配置。"""
    import fetchers as fetchers_mod

    real_loader = fetchers_mod._load_source_config

    def fake_loader(sec):
        cfg = copy.deepcopy(real_loader(sec))
        if sec == section:
            for provider_cfg in cfg.values():
                if isinstance(provider_cfg, dict):
                    provider_cfg["priority"] = 77
                    provider_cfg["retry"] = 9
                    provider_cfg["timeout"] = 33
                    provider_cfg["enabled"] = False
        return cfg

    monkeypatch.setattr(fetchers_mod, "_load_source_config", fake_loader)
    # 清空工厂缓存，强制重新构造（生产路径首次调用时同样构造）
    monkeypatch.setattr(fetchers_mod, "_fetcher_cache", {})

    built = fetchers_mod.get_fetchers_by_domain(domain)
    assert built, f"{domain} 域未加载任何 fetcher"
    for fetcher in built:
        if fetcher.provider not in _yaml_section(section):
            continue
        assert (fetcher.priority, fetcher.retry, fetcher.timeout) == (77, 9, 33)
        assert fetcher.enabled is False, f"{domain}.{fetcher.provider} 的 enabled: false 必须生效"


def test_source_config_status_reports_domain_applied(monkeypatch):
    """配置是否生效的自查接口对这 8 个域必须为 True（生产路径不再"配置存在但未加载"）。"""
    import fetchers as fetchers_mod

    monkeypatch.setattr(fetchers_mod, "_fetcher_cache", {})
    fetchers_mod.get_flow_fetchers()
    assert fetchers_mod.is_source_config_applied("flow") is True

"""Local push switches never depend on the workstation's real recipient or env."""

import pytest

import app.config as config_module
from app.config import Config, ConfigError


@pytest.fixture
def local_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "BASE_DIR", tmp_path)
    for name in ("WECHAT_PUSH_ENABLED", "WECHAT_CHAT_ID", "DEVICE_AUTH_MODE"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "config.yaml"
    path.write_text("health:\n  wechat_push_enabled: false\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("raw,expected", [
    ("true", True), ("  TrUe  ", True), ("1", True),
    ("false", False), (" FALSE ", False), ("0", False),
])
@pytest.mark.parametrize("source", ["environment", "dotenv"])
def test_local_push_switch_overrides_yaml(local_config, monkeypatch, raw, expected, source):
    local_config.write_text(
        f"health:\n  wechat_push_enabled: {str(not expected).lower()}\n", encoding="utf-8"
    )
    monkeypatch.setenv("WECHAT_CHAT_ID", "synthetic-recipient")
    if source == "environment":
        monkeypatch.setenv("WECHAT_PUSH_ENABLED", raw)
    else:
        (local_config.parent / ".env").write_text(
            f'WECHAT_PUSH_ENABLED="{raw}"\n', encoding="utf-8"
        )
    assert Config(local_config).health_wechat_push_enabled is expected


def test_environment_push_switch_wins_over_dotenv(local_config, monkeypatch):
    (local_config.parent / ".env").write_text(
        "WECHAT_PUSH_ENABLED=true\n", encoding="utf-8"
    )
    monkeypatch.setenv("WECHAT_PUSH_ENABLED", "false")
    assert Config(local_config).health_wechat_push_enabled is False


@pytest.mark.parametrize("source", ["environment", "dotenv"])
@pytest.mark.parametrize("raw", ["", " ", "yes", "no", "2", "false-ish"])
def test_invalid_local_switch_is_rejected(local_config, monkeypatch, source, raw):
    if source == "environment":
        monkeypatch.setenv("WECHAT_PUSH_ENABLED", raw)
    else:
        (local_config.parent / ".env").write_text(
            f'WECHAT_PUSH_ENABLED="{raw}"\n', encoding="utf-8"
        )
    with pytest.raises(ConfigError, match="WECHAT_PUSH_ENABLED"):
        Config(local_config)


@pytest.mark.parametrize("raw", ['"false"', '"true"', "0", "1", "null"])
def test_yaml_switch_must_be_boolean(local_config, monkeypatch, raw):
    local_config.write_text(f"health:\n  wechat_push_enabled: {raw}\n", encoding="utf-8")
    monkeypatch.setenv("WECHAT_CHAT_ID", "synthetic-recipient")
    with pytest.raises(ConfigError, match="wechat_push_enabled"):
        Config(local_config)


def test_enabled_local_switch_requires_recipient(local_config, monkeypatch):
    monkeypatch.setenv("WECHAT_PUSH_ENABLED", "true")
    with pytest.raises(ConfigError, match="WECHAT_CHAT_ID"):
        Config(local_config)


def test_yaml_boolean_fallback(local_config, monkeypatch):
    assert Config(local_config).health_wechat_push_enabled is False
    local_config.write_text("health:\n  wechat_push_enabled: true\n", encoding="utf-8")
    monkeypatch.setenv("WECHAT_CHAT_ID", "synthetic-recipient")
    assert Config(local_config).health_wechat_push_enabled is True

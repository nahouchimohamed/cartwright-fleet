from pathlib import Path

import pytest

from cartwright.config import ConfigError, Settings, load_settings


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "cartwright.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults():
    settings = load_settings(env={})
    assert settings == Settings()
    assert settings.traffic.lookahead == 4
    assert settings.battery.low == 0.25
    assert settings.server.port == 8000


def test_file_overrides_defaults(tmp_path):
    path = write(tmp_path, "traffic:\n  lookahead: 6\nserver:\n  port: 9100\n")
    settings = load_settings(path, env={})
    assert settings.traffic.lookahead == 6
    assert settings.server.port == 9100
    assert settings.traffic.side_step_depth == 6


def test_environment_overrides_file(tmp_path):
    path = write(tmp_path, "traffic:\n  lookahead: 6\n")
    env = {"CARTWRIGHT_TRAFFIC__LOOKAHEAD": "8", "CARTWRIGHT_FLEET__TICK_S": "0.5"}
    settings = load_settings(path, env=env)
    assert settings.traffic.lookahead == 8
    assert settings.fleet.tick_s == 0.5


def test_environment_without_separator_is_ignored():
    settings = load_settings(env={"CARTWRIGHT_ROBOT_TOKEN": "secret", "PATH": "/bin"})
    assert settings == Settings()


def test_all_errors_are_reported_together(tmp_path):
    path = write(tmp_path, "traffic:\n  lookahead: 0\nserver:\n  port: 70000\nbogus: 1\n")
    with pytest.raises(ConfigError) as info:
        load_settings(path, env={})
    errors = info.value.errors
    assert len(errors) == 3
    assert any(e.startswith("traffic.lookahead") for e in errors)
    assert any(e.startswith("server.port") for e in errors)
    assert any(e.startswith("bogus") for e in errors)


def test_unknown_key_inside_section_is_rejected():
    with pytest.raises(ConfigError) as info:
        load_settings(env={"CARTWRIGHT_TRAFFIC__LOOKAHED": "4"})
    assert info.value.errors == ["traffic.lookahed: Extra inputs are not permitted"]


def test_resume_threshold_must_exceed_low():
    with pytest.raises(ConfigError) as info:
        load_settings(env={"CARTWRIGHT_BATTERY__LOW": "0.9", "CARTWRIGHT_BATTERY__RESUME": "0.5"})
    assert "resume must be greater than low" in info.value.errors[0]


def test_missing_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "nope.yaml", env={})


def test_top_level_must_be_a_mapping(tmp_path):
    with pytest.raises(ConfigError, match="mapping"):
        load_settings(write(tmp_path, "- a\n- b\n"), env={})


def test_empty_file_means_defaults(tmp_path):
    assert load_settings(write(tmp_path, ""), env={}) == Settings()

"""Database path resolution: unset anchors under ~/.howlbase, not the cwd.

A cwd-relative default made the served DB depend on the launch
directory (a ``python -m`` run from inside the package silently
looked at a different file than the uvicorn server). HOME is
monkeypatched so nothing touches the real ~/.howlbase.
"""

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("BARK_CLOUD_DATABASE_PATH", raising=False)
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()


def test_unset_anchors_under_howlbase() -> None:
    from bark_monitor_cloud import config

    settings = config.get_settings()
    expected = Path(os.environ["HOME"]) / ".howlbase" / "bark_monitor_cloud.db"
    assert settings.database_path == str(expected)
    assert expected.parent.is_dir()


def test_explicit_path_wins_and_tilde_expands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BARK_CLOUD_DATABASE_PATH", "~/data/x.db")
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    settings = config.get_settings()
    assert settings.database_path == str(tmp_path / "data" / "x.db")

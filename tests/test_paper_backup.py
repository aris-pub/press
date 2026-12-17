"""The nightly backup copies every paper file from Tigris to a bucket at Cloudflare R2.

Tigris must not hold the only copy of a paper. Papers never change after upload, so the
backup only adds files: it never deletes or replaces a file in R2.
"""

from pathlib import Path

import pytest
import yaml

from app.storage.memory import InMemoryStorage
from scripts.backup_papers import (
    REQUIRED_SETTINGS,
    BackupError,
    back_up,
    storages_from_environment,
)

ROOT = Path(__file__).resolve().parent.parent


class RecordingStorage(InMemoryStorage):
    """Remembers every write, and the content type sent with it."""

    def __init__(self) -> None:
        super().__init__()
        self.writes: list[tuple[str, str]] = []

    async def put(self, key, data, content_type="application/octet-stream"):
        self.writes.append((key, content_type))
        await super().put(key, data, content_type)


class CorruptingStorage(RecordingStorage):
    """Stores something other than what it was sent."""

    async def put(self, key, data, content_type="application/octet-stream"):
        await super().put(key, data[:-1], content_type)


class FailingStorage(RecordingStorage):
    async def put(self, key, data, content_type="application/octet-stream"):
        raise ConnectionError("R2 is unreachable")


async def _tigris(files: dict[str, bytes]) -> InMemoryStorage:
    storage = InMemoryStorage()
    for key, data in files.items():
        await storage.put(key, data)
    return storage


PAPER = {
    "scrolls/aaa/index.html": b"<html>paper a</html>",
    "scrolls/aaa/figs/plot.png": b"\x89PNG data",
    "scrolls/bbb/index.html": b"<html>paper b</html>",
}


async def test_copies_every_file_to_an_empty_backup():
    tigris, r2 = await _tigris(PAPER), RecordingStorage()

    result = await back_up(tigris, r2)

    for key, data in PAPER.items():
        assert await r2.get(key) == data
    assert sorted(result.copied) == sorted(PAPER)


async def test_copies_only_files_that_are_not_backed_up_yet():
    tigris, r2 = await _tigris(PAPER), RecordingStorage()
    await r2.put("scrolls/aaa/index.html", PAPER["scrolls/aaa/index.html"])
    r2.writes.clear()

    result = await back_up(tigris, r2)

    assert sorted(key for key, _ in r2.writes) == [
        "scrolls/aaa/figs/plot.png",
        "scrolls/bbb/index.html",
    ]
    assert sorted(result.copied) == ["scrolls/aaa/figs/plot.png", "scrolls/bbb/index.html"]


async def test_a_second_run_copies_nothing():
    tigris, r2 = await _tigris(PAPER), RecordingStorage()
    await back_up(tigris, r2)
    r2.writes.clear()

    result = await back_up(tigris, r2)

    assert r2.writes == []
    assert result.copied == []


async def test_keeps_a_backed_up_file_that_is_gone_from_tigris():
    tigris, r2 = await _tigris(PAPER), RecordingStorage()
    await r2.put("scrolls/old/index.html", b"<html>removed from tigris</html>")

    result = await back_up(tigris, r2)

    assert await r2.get("scrolls/old/index.html") == b"<html>removed from tigris</html>"
    assert result.missing_from_tigris == ["scrolls/old/index.html"]


async def test_never_replaces_a_backed_up_file():
    tigris, r2 = await _tigris(PAPER), RecordingStorage()
    await r2.put("scrolls/aaa/index.html", b"<html>as first uploaded</html>")

    await back_up(tigris, r2)

    assert await r2.get("scrolls/aaa/index.html") == b"<html>as first uploaded</html>"


async def test_never_deletes_from_the_backup():
    tigris, r2 = await _tigris(PAPER), RecordingStorage()
    await r2.put("scrolls/old/index.html", b"old")
    deleted = []

    async def record_delete(key):
        deleted.append(key)

    r2.delete = record_delete

    await back_up(tigris, r2)

    assert deleted == []


async def test_fails_when_a_copy_differs_from_the_file_in_tigris():
    tigris, r2 = await _tigris(PAPER), CorruptingStorage()

    with pytest.raises(BackupError, match="scrolls/"):
        await back_up(tigris, r2)


async def test_fails_when_a_file_cannot_be_written():
    tigris, r2 = await _tigris(PAPER), FailingStorage()

    with pytest.raises(ConnectionError):
        await back_up(tigris, r2)


@pytest.mark.parametrize(
    "key, content_type",
    [
        ("scrolls/aaa/index.html", "text/html"),
        ("scrolls/aaa/figs/plot.png", "image/png"),
        ("scrolls/aaa/style.css", "text/css"),
        ("scrolls/aaa/data.unknownext", "application/octet-stream"),
    ],
)
async def test_stores_each_file_with_its_content_type(key, content_type):
    tigris, r2 = await _tigris({key: b"x"}), RecordingStorage()

    await back_up(tigris, r2)

    assert r2.writes == [(key, content_type)]


def test_names_every_missing_setting_without_showing_any_value(monkeypatch, capsys):
    for name in REQUIRED_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "do-not-print-this")

    with pytest.raises(SystemExit) as stopped:
        storages_from_environment()

    message = str(stopped.value) + capsys.readouterr().out
    assert "R2_SECRET_ACCESS_KEY" not in message
    assert "do-not-print-this" not in message
    for name in REQUIRED_SETTINGS:
        if name != "R2_SECRET_ACCESS_KEY":
            assert name in message


def test_runs_every_night_with_the_settings_from_github_secrets():
    workflow = yaml.safe_load((ROOT / ".github/workflows/paper-backup.yml").read_text())
    # PyYAML reads the "on:" key as True.
    schedule = workflow[True]["schedule"]
    assert schedule and all(entry["cron"] for entry in schedule)

    steps = [step for job in workflow["jobs"].values() for step in job["steps"]]
    run = next(step for step in steps if "backup_papers" in step.get("run", ""))
    for name in REQUIRED_SETTINGS:
        assert run["env"][name] == "${{ secrets.%s }}" % name

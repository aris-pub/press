"""The nightly backup copies every paper file from Tigris to a bucket at Cloudflare R2.

Tigris must not hold the only copy of a paper. Papers never change after upload, so the
backup only adds files: it never deletes or replaces a file in R2.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess

from botocore.exceptions import ClientError, EndpointConnectionError
import pytest
import yaml

from app.storage.memory import InMemoryStorage
from scripts import backup_papers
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


# What a run prints. The repository is public, so anyone can read the log of a run, and
# Tigris also holds the files of uploads that were never published.


def _in_thread(function, *args):
    """Run in a thread of its own. asyncio.run clears the event loop of the thread it runs
    in, and other tests use the main thread's loop."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(function, *args).result()


@pytest.fixture
def run_backup(monkeypatch, capsys, tmp_path):
    def run(tigris_files, r2_files=None, r2=None, args=()):
        r2 = r2 or RecordingStorage()

        async def fill():
            for key, data in (r2_files or {}).items():
                await r2.put(key, data)
            return await _tigris(tigris_files)

        tigris = _in_thread(asyncio.run, fill())
        summary = tmp_path / "summary.md"
        summary.write_text("")
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
        monkeypatch.setattr(backup_papers, "storages_from_environment", lambda: (tigris, r2))
        failure = None
        try:
            _in_thread(backup_papers.main, list(args))
        except SystemExit as stopped:
            failure = stopped.code
        printed = capsys.readouterr()
        return failure, printed.out + printed.err + str(failure or ""), summary.read_text()

    return run


OLD = {"scrolls/old/smith-crispr-draft.html": b"old"}


def test_a_run_that_only_adds_files_succeeds_and_prints_the_count(run_backup):
    failure, log, summary = run_backup(PAPER)

    assert not failure
    assert "Copied 3 new files" in log
    assert "Copied 3 new files" in summary


def test_a_run_fails_when_a_backed_up_file_is_gone_from_tigris(run_backup):
    failure, log, summary = run_backup(PAPER, r2_files=OLD)

    assert failure
    assert "1 file" in log and "no longer in Tigris" in log
    assert "no longer in Tigris" in summary


def test_a_run_fails_when_the_tigris_bucket_is_empty(run_backup):
    failure, _, _ = run_backup({}, r2_files=PAPER)

    assert failure


def test_new_files_are_still_copied_when_another_file_is_gone(run_backup):
    r2 = RecordingStorage()

    failure, _, _ = run_backup(PAPER, r2_files=OLD, r2=r2)

    assert failure
    assert set(_in_thread(asyncio.run, r2.list_prefix(""))) == set(PAPER) | set(OLD)


def test_the_log_and_the_summary_never_name_a_file(run_backup):
    _, log, summary = run_backup(PAPER, r2_files=OLD)

    assert "scrolls/" not in log + summary
    assert "smith-crispr-draft" not in log + summary


def test_a_copy_that_differs_fails_the_run_without_naming_the_file(run_backup):
    failure, log, summary = run_backup(PAPER, r2=CorruptingStorage())

    assert failure
    assert "differs" in log
    assert "scrolls/" not in log + summary


class BrokenStorage(RecordingStorage):
    """Fails on every write, with the error that make_error returns for the file."""

    def __init__(self, make_error) -> None:
        super().__init__()
        self.make_error = make_error

    async def put(self, key, data, content_type="application/octet-stream"):
        raise self.make_error(key)


def _connection_lost(key):
    return EndpointConnectionError(endpoint_url=f"https://bucket.r2.example/{key}")


def _refused(key):
    return ClientError({"Error": {"Code": "AccessDenied", "Message": key}}, "PutObject")


@pytest.mark.parametrize(
    "make_error, reason",
    [
        (_connection_lost, "EndpointConnectionError"),
        (_refused, "AccessDenied"),
        (KeyError, "KeyError"),
    ],
)
def test_a_storage_error_fails_the_run_without_naming_the_file(run_backup, make_error, reason):
    failure, log, summary = run_backup(PAPER, r2=BrokenStorage(make_error))

    assert failure
    assert reason in log
    assert "scrolls/" not in log + summary


def test_a_storage_error_is_shown_in_full_on_request(run_backup):
    with pytest.raises(EndpointConnectionError, match="scrolls/aaa/figs/plot.png"):
        run_backup(PAPER, r2=BrokenStorage(_connection_lost), args=["--names"])


def test_names_are_printed_on_request_but_never_in_the_summary(run_backup):
    _, log, summary = run_backup(PAPER, r2_files=OLD, args=["--names"])

    assert "scrolls/aaa/figs/plot.png" in log
    assert "scrolls/old/smith-crispr-draft.html" in log
    assert "scrolls/" not in summary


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


def _workflow():
    return yaml.safe_load((ROOT / ".github/workflows/paper-backup.yml").read_text())


def _step(uses: str) -> dict:
    steps = [step for job in _workflow()["jobs"].values() for step in job["steps"]]
    return next(step for step in steps if step.get("uses", "").startswith(uses))


def test_the_workflow_does_not_ask_for_file_names():
    steps = _workflow()["jobs"]["back-up-papers"]["steps"]
    commands = [step["run"] for step in steps if "backup_papers.py" in step.get("run", "")]

    assert "uv run python scripts/backup_papers.py" in commands
    assert not any("backup_papers.py --names" in command for command in commands)


def test_two_runs_never_overlap():
    concurrency = _workflow()["concurrency"]

    assert concurrency["group"]
    # A run that is copying files is never stopped halfway.
    assert concurrency["cancel-in-progress"] is False


def test_checkout_does_not_keep_the_job_token():
    assert _step("actions/checkout")["with"]["persist-credentials"] is False


def test_the_uv_action_is_pinned_to_a_commit():
    assert re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", _step("astral-sh/setup-uv")["uses"])


# The email that a failed run sends. GitHub's own emails about failed runs go unread.


def _email_step() -> dict:
    steps = _workflow()["jobs"]["back-up-papers"]["steps"]
    return next(step for step in steps if "api.resend.com" in step.get("run", ""))


def _run_email_step(tmp_path, curl_exit_code=0):
    """Run the step's own shell script with a curl that records what it is given."""
    sent = tmp_path / "sent"
    curl = tmp_path / "curl"
    curl.write_text(f'#!/bin/sh\nprintf "%s\\0" "$@" > "{sent}"\nexit {curl_exit_code}\n')
    curl.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "RESEND_API_KEY": "re_test",
        "FROM_EMAIL": "noreply@press.example",
        "RUN_URL": "https://github.com/aris-pub/press/actions/runs/1",
    }
    done = subprocess.run(
        ["bash", "-e", "-c", _email_step()["run"]], env=env, capture_output=True, text=True
    )
    return done, sent.read_text().split("\0")


def test_only_a_failed_run_sends_the_email():
    steps = _workflow()["jobs"]["back-up-papers"]["steps"]

    assert _email_step()["if"] == "failure()"
    assert steps[-1] == _email_step()


def test_a_copy_that_hangs_counts_as_a_failure():
    # A job that runs out of time is cancelled, and a cancelled job sends no email. A step
    # that runs out of time fails.
    job = _workflow()["jobs"]["back-up-papers"]
    copy = next(step for step in job["steps"] if "backup_papers" in step.get("run", ""))

    assert copy["timeout-minutes"] < job["timeout-minutes"]


def test_the_email_goes_to_leo_and_links_to_the_run(tmp_path):
    done, arguments = _run_email_step(tmp_path)

    assert done.returncode == 0, done.stderr
    email = json.loads(arguments[arguments.index("--data") + 1])
    assert email["to"] == ["leo@leotrs.com"]
    assert email["from"] == "noreply@press.example"
    assert "backup" in email["subject"].lower()
    assert "https://github.com/aris-pub/press/actions/runs/1" in email["text"]
    assert "Authorization: Bearer re_test" in arguments


def test_an_email_that_resend_refuses_fails_the_step(tmp_path):
    done, arguments = _run_email_step(tmp_path, curl_exit_code=22)

    assert "--fail-with-body" in arguments
    assert done.returncode != 0


def test_the_email_step_gets_its_settings_from_github_secrets():
    env = _email_step()["env"]

    assert env["RESEND_API_KEY"] == "${{ secrets.RESEND_API_KEY }}"
    assert env["FROM_EMAIL"] == "${{ secrets.FROM_EMAIL }}"
    assert "github.run_id" in env["RUN_URL"]

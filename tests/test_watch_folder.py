"""Tests for folder watching: stability window, retries, CLI `watch` command."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from palimpsesto.cli.main import app
from palimpsesto.ingest import watch as watch_mod
from palimpsesto.ingest.watch import SUPPORTED_SUFFIXES, FileSignature, _scan_folder, watch_folder

VALID_FROM = date(2025, 1, 1)
VALID_TO = date(2025, 12, 31)


class _CM:
    """Async context manager yielding a throwaway session object."""

    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_exc: object) -> bool:
        return False


def _session_factory() -> _CM:
    return _CM()


async def _no_sleep(_seconds: float) -> None:
    return None


class _FakeSleep:
    """Recording sleep; optionally mutates state on chosen call numbers."""

    def __init__(self, on_call: Any = None) -> None:
        self.calls: list[float] = []
        self.on_call = on_call

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        if self.on_call is not None:
            self.on_call(len(self.calls))


def _install_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_once: tuple[str, ...] = (),
    fail_always: tuple[str, ...] = (),
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Install a recording IngestionPipeline fake; return (calls, attempts)."""
    calls: list[dict[str, Any]] = []
    attempts: dict[str, int] = {}

    class _FakePipeline:
        def __init__(self, session: Any) -> None:
            self.session = session

        async def ingest_document(self, **kwargs: Any) -> object:
            calls.append(kwargs)
            name = str(kwargs["file_path"].name)
            attempts[name] = attempts.get(name, 0) + 1
            if name in fail_always or (name in fail_once and attempts[name] == 1):
                raise RuntimeError(f"boom {name}")
            return object()

    monkeypatch.setattr(watch_mod, "IngestionPipeline", _FakePipeline)
    return calls, attempts


def _rewrite(path: Path, text: str) -> None:
    """Rewrite ``path`` with different content and a bumped mtime."""
    path.write_text(text, encoding="utf-8")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))


def _write(folder: Path, name: str, text: str = "# Doc\n\nBody.\n") -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def test_supported_suffixes_mirror_upload_allowlist() -> None:
    assert {".pdf", ".docx", ".md", ".txt", ".text", ".html", ".htm"} == SUPPORTED_SUFFIXES
    assert FileSignature(size=3, mtime_ns=4) == FileSignature(size=3, mtime_ns=4)
    with pytest.raises(AttributeError):
        sig = FileSignature(size=3, mtime_ns=4)
        sig.size = 9  # type: ignore[misc]


async def test_missing_folder_raises_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Watch folder not found"):
        await watch_folder(
            _session_factory, tmp_path / "missing", "Doc", VALID_FROM, sleep=_no_sleep
        )
    # A plain file is not a watchable folder either.
    plain = _write(tmp_path, "plain.md")
    with pytest.raises(ValueError, match="Watch folder not found"):
        await watch_folder(_session_factory, plain, "Doc", VALID_FROM, sleep=_no_sleep)


async def test_new_file_ingested_only_after_two_stable_polls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _attempts = _install_pipeline(monkeypatch)
    target = _write(tmp_path, "a.md")
    sleeper = _FakeSleep()
    result = await watch_folder(
        _session_factory,
        tmp_path,
        "Doc",
        VALID_FROM,
        VALID_TO,
        poll_interval=0.25,
        max_polls=2,
        sleep=sleeper,
    )
    assert result["polls"] == 2
    assert result["ingested"] == [str(target)]
    assert result["failed"] == []
    assert result["folder"] == str(tmp_path)
    assert result["title"] == "Doc"
    assert len(calls) == 1
    assert calls[0]["file_path"] == target
    assert calls[0]["title"] == "Doc"
    assert calls[0]["valid_from"] == VALID_FROM
    assert calls[0]["valid_to"] == VALID_TO
    assert calls[0]["source_uri"] == f"watch://{target}"
    # Slept between the two polls, never after the final one.
    assert sleeper.calls == [0.25]


async def test_unchanged_file_not_reingested_on_later_polls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _attempts = _install_pipeline(monkeypatch)
    target = _write(tmp_path, "a.md")
    sleeper = _FakeSleep()
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=4, sleep=sleeper
    )
    assert result["polls"] == 4
    assert result["ingested"] == [str(target)]
    assert len(calls) == 1
    assert len(sleeper.calls) == 3


async def test_modified_file_is_reingested(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls, _attempts = _install_pipeline(monkeypatch)
    target = _write(tmp_path, "a.md", "short\n")

    def _mutate_on_second_sleep(call_no: int) -> None:
        # Poll 2 ingests; the sleep after it rewrites the file, so polls
        # 3-4 see a new (then stable) signature and ingest it again.
        if call_no == 2:
            _rewrite(target, "a much longer body after the edit\n")

    sleeper = _FakeSleep(on_call=_mutate_on_second_sleep)
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=4, sleep=sleeper
    )
    assert len(calls) == 2
    # One entry per successful attempt, in attempt order.
    assert result["ingested"] == [str(target), str(target)]


async def test_unsupported_suffix_never_ingested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _attempts = _install_pipeline(monkeypatch)
    _write(tmp_path, "a.xyz", "nope\n")
    _write(tmp_path, "b.png", "nope\n")
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=3, sleep=_no_sleep
    )
    assert result["ingested"] == []
    assert result["failed"] == []
    assert calls == []


async def test_unstable_file_not_ingested_until_stable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _attempts = _install_pipeline(monkeypatch)
    target = _write(tmp_path, "a.md", "v1\n")

    def _mutate_on_first_sleep(call_no: int) -> None:
        if call_no == 1:
            _rewrite(target, "v2 still being written\n")

    # Poll 1 sees v1, the writer rewrites between polls, poll 2 sees a new
    # signature (stability counter resets) -> nothing ingested in 2 polls.
    sleeper = _FakeSleep(on_call=_mutate_on_first_sleep)
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=2, sleep=sleeper
    )
    assert result["ingested"] == []
    assert calls == []

    # The file has now settled: polls 3-4 (a fresh run) see it unchanged
    # twice and ingest it exactly once.
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=2, sleep=_no_sleep
    )
    assert result["ingested"] == [str(target)]
    assert len(calls) == 1


async def test_ingest_failure_recorded_and_retried_next_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, attempts = _install_pipeline(monkeypatch, fail_always=("a.md",))
    target = _write(tmp_path, "a.md")
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=3, sleep=_no_sleep
    )
    # Poll 1: pending. Polls 2 and 3: attempts (pending kept after failure).
    assert len(calls) == 2
    assert attempts == {"a.md": 2}
    assert result["ingested"] == []
    assert result["failed"] == [str(target), str(target)]


async def test_ingest_failure_then_success_clears_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _attempts = _install_pipeline(monkeypatch, fail_once=("a.md",))
    target = _write(tmp_path, "a.md")
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=4, sleep=_no_sleep
    )
    assert len(calls) == 2
    assert result["failed"] == [str(target)]
    assert result["ingested"] == [str(target)]


async def test_vanished_file_drops_pending_without_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _attempts = _install_pipeline(monkeypatch)
    target = _write(tmp_path, "a.md")

    def _delete_on_first_sleep(call_no: int) -> None:
        if call_no == 1:
            target.unlink()

    sleeper = _FakeSleep(on_call=_delete_on_first_sleep)
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=3, sleep=sleeper
    )
    assert result["polls"] == 3
    assert result["ingested"] == []
    assert result["failed"] == []
    assert calls == []


async def test_nested_subdir_file_discovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _attempts = _install_pipeline(monkeypatch)
    nested = tmp_path / "sub" / "deep"
    nested.mkdir(parents=True)
    deep = _write(nested, "doc.txt", "deep body\n")
    upper = _write(tmp_path, "UPPER.MD", "upper body\n")
    # A directory carrying a supported suffix must not be ingested.
    (tmp_path / "fake.md").mkdir()
    result = await watch_folder(
        _session_factory, tmp_path, "Doc", VALID_FROM, max_polls=2, sleep=_no_sleep
    )
    assert {call["file_path"] for call in calls} == {deep, upper}
    assert set(result["ingested"]) == {str(deep), str(upper)}


def test_scan_folder_skips_files_whose_stat_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = _write(tmp_path, "good.md", "good\n")
    _write(tmp_path, "broken.txt", "broken\n")
    expected = good.stat()
    original_stat = Path.stat

    def _flaky_stat(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == "broken.txt":
            raise OSError("vanished mid-scan")
        return original_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _flaky_stat)
    scanned = _scan_folder(tmp_path)
    assert list(scanned) == [good]
    assert scanned[good] == FileSignature(size=expected.st_size, mtime_ns=expected.st_mtime_ns)


def test_cli_watch_missing_folder_exits_1(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["watch", str(tmp_path / "missing"), "--doc", "Doc", "--valid-from", "2025-01-01"],
    )
    assert result.exit_code == 1
    assert "Watch folder not found" in result.stdout


def test_cli_watch_success_prints_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def _fake_watch_folder(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append((args, kwargs))
        return {
            "polls": 3,
            "ingested": ["/watched/a.md"],
            "failed": ["/watched/b.md"],
            "folder": str(tmp_path),
            "title": "Doc",
        }

    monkeypatch.setattr("palimpsesto.ingest.watch.watch_folder", _fake_watch_folder)
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "watch",
            str(tmp_path),
            "--doc",
            "Doc",
            "--valid-from",
            "2025-01-01",
            "--valid-to",
            "2025-12-31",
            "--interval",
            "0.5",
        ],
    )
    assert result.exit_code == 0, result.stdout
    assert "Watching:" in result.stdout
    assert "3 poll(s)" in result.stdout
    assert "1 ingested" in result.stdout
    assert "1 failed" in result.stdout
    assert "/watched/a.md" in result.stdout
    assert "/watched/b.md" in result.stdout
    assert len(seen) == 1
    args, kwargs = seen[0]
    assert callable(args[0])
    assert args[1] == tmp_path
    assert args[2] == "Doc"
    assert args[3] == VALID_FROM
    assert args[4] == VALID_TO
    assert kwargs == {"poll_interval": 0.5}

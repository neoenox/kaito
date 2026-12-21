"""Tests for GitHub issue drafts, redaction, duplicate checks and app logging."""

from __future__ import annotations

import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from kaito import app_log, i18n
from kaito.issue_report import (
    IssueReportError,
    ReportContext,
    build_issue_draft,
    build_new_issue_url,
    create_issue_via_api,
    is_recent_duplicate,
    normalize_signature,
)
from kaito.settings import SettingsManager


@pytest.fixture(autouse=True)
def _japanese() -> None:
    i18n.set_language("ja")
    yield
    i18n.set_language("ja")


@pytest.fixture(autouse=True)
def _isolated_log(tmp_path: Path) -> None:
    app_log.clear_memory()
    app_log.set_log_path(tmp_path / "kaito.log")
    yield
    app_log.set_log_path(None)
    app_log.clear_memory()


def _context(**overrides: object) -> ReportContext:
    values: dict[str, object] = {
        "error_message": "展開に失敗しました: 壊れたデータ",
        "operation": "解凍",
        "archive_path": "C:\\Users\\alice\\Downloads\\broken.zip",
        "archive_format": ".zip",
        "traceback_text": "Traceback (most recent call last):\n  boom",
    }
    values.update(overrides)
    return ReportContext(**values)  # type: ignore[arg-type]


class TestDraft:
    def test_contains_error_version_and_environment(self) -> None:
        draft = build_issue_draft(_context(), log_lines=["line 1"])
        assert "展開に失敗しました" in draft.body
        assert "kaito:" in draft.body
        assert "Python:" in draft.body
        assert "line 1" in draft.body
        assert "スタックトレース" in draft.body
        assert draft.title.startswith("[Bug]")

    def test_uses_english_when_selected(self) -> None:
        i18n.set_language("en")
        draft = build_issue_draft(_context(operation="Extraction"), log_lines=[])
        assert "## Summary" in draft.body
        assert "[Bug] Extraction" in draft.title

    def test_comment_is_added(self) -> None:
        draft = build_issue_draft(
            _context(), comment="ZIPを開いた直後に起きました", log_lines=[]
        )
        assert "## 追加コメント" in draft.body
        assert "ZIPを開いた直後" in draft.body

    def test_title_is_limited(self) -> None:
        draft = build_issue_draft(_context(error_message="x" * 500), log_lines=[])
        assert len(draft.title) <= 100

    def test_home_paths_are_redacted_by_default(self) -> None:
        home = Path.home()
        draft = build_issue_draft(
            _context(error_message=f"失敗: {home}/secret/archive.zip"),
            log_lines=[f"log line at {home}/app.log"],
        )
        assert str(home) not in draft.body
        assert "<home>" in draft.body

    def test_windows_user_paths_are_redacted(self) -> None:
        draft = build_issue_draft(_context(), log_lines=[])
        assert "alice" not in draft.body
        assert "broken.zip" in draft.body  # ファイル名だけは残す

    def test_paths_are_kept_when_not_redacted(self) -> None:
        draft = build_issue_draft(_context(), redact_paths=False, log_lines=[])
        assert "alice" in draft.body
        assert "(なし)" in draft.body or "個人パスを伏せていません" in draft.body

    def test_password_and_token_like_values_are_always_redacted(self) -> None:
        draft = build_issue_draft(
            _context(
                error_message="login failed password=hunter2 token: ghp_abcdefgh12345678"
            ),
            redact_paths=False,
            log_lines=["password=hunter2"],
        )
        assert "hunter2" not in draft.body
        assert "ghp_abcdefgh12345678" not in draft.body


class TestIssueUrl:
    def test_url_encodes_title_and_body(self) -> None:
        url = build_new_issue_url("[Bug] 解凍 & 圧縮", "本文 テスト\n2行目")
        assert url.startswith("https://github.com/neoenox/kaito/issues/new?")
        assert "title=%5BBug%5D" in url
        assert "body=" in url
        assert "%26" in url

    def test_url_keeps_labels(self) -> None:
        assert "labels=bug" in build_new_issue_url("t", "b")


class TestDuplicate:
    def test_signature_ignores_numbers(self) -> None:
        first = normalize_signature(_context(error_message="error 123"))
        second = normalize_signature(_context(error_message="error 456"))
        assert first == second

    def test_recent_duplicate_true(self) -> None:
        signature = normalize_signature(_context())
        previous = {
            "signature": signature,
            "at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        }
        assert is_recent_duplicate(signature, previous)

    def test_recent_duplicate_false_after_window(self) -> None:
        signature = normalize_signature(_context())
        previous = {
            "signature": signature,
            "at": (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat(),
        }
        assert not is_recent_duplicate(signature, previous)

    @pytest.mark.parametrize("previous", [None, {}, "bad", {"signature": "x"}])
    def test_recent_duplicate_handles_bad_values(self, previous: object) -> None:
        assert not is_recent_duplicate("signature", previous)


class _FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


class TestApiCreate:
    def test_missing_token_is_rejected(self) -> None:
        with pytest.raises(IssueReportError, match="トークン"):
            create_issue_via_api("", "title", "body")

    def test_posts_with_token_header_only(self) -> None:
        token = "ghp_secret_value_1234567890"
        with patch(
            "kaito.issue_report.urllib.request.urlopen",
            return_value=_FakeResponse(
                {"html_url": "https://github.com/neoenox/kaito/issues/9"}
            ),
        ) as mock_open:
            url = create_issue_via_api(token, "title", "body with password=x")
        request = mock_open.call_args[0][0]
        assert request.get_header("Authorization") == f"Bearer {token}"
        assert token not in request.full_url
        assert token not in request.data.decode("utf-8")
        assert url.endswith("/issues/9")

    def test_http_error_hides_token(self) -> None:
        token = "ghp_secret_value_1234567890"
        error = urllib.error.HTTPError(
            "https://api.github.com", 401, "Unauthorized", hdrs=None, fp=None
        )
        with patch("kaito.issue_report.urllib.request.urlopen", side_effect=error):
            with pytest.raises(IssueReportError) as caught:
                create_issue_via_api(token, "title", "body")
        assert "401" in str(caught.value)
        assert token not in str(caught.value)

    def test_network_error_is_wrapped(self) -> None:
        with patch(
            "kaito.issue_report.urllib.request.urlopen",
            side_effect=urllib.error.URLError("offline"),
        ):
            with pytest.raises(IssueReportError, match="接続"):
                create_issue_via_api("token", "title", "body")


class TestAppLog:
    def test_tail_sanitizes_secrets(self) -> None:
        app_log.log("password=hunter2 token=ghp_abcdefgh12345678")
        tail = app_log.log_tail()
        assert tail
        assert "hunter2" not in tail[-1]
        assert "ghp_abcdefgh12345678" not in tail[-1]

    def test_tail_respects_limit(self) -> None:
        for index in range(80):
            app_log.log(f"line {index}")
        tail = app_log.log_tail(10)
        assert len(tail) == 10
        assert tail[-1].endswith("line 79")

    def test_log_falls_back_to_memory_when_file_is_missing(
        self, tmp_path: Path
    ) -> None:
        app_log.set_log_path(tmp_path / "missing" / "dir" / "kaito.log")
        with patch.object(Path, "mkdir", side_effect=OSError("denied")):
            app_log.log("memory only")
        assert any("memory only" in line for line in app_log.log_tail())


class TestSettingsForReports:
    def test_token_is_saved_and_trimmed(self, tmp_path: Path) -> None:
        config = tmp_path / "kaito" / "settings.json"
        with patch.object(SettingsManager, "_get_path", return_value=config):
            settings = SettingsManager()
            settings.set("github_token", "  ghp_value  ")
            assert settings.get("github_token") == "ghp_value"
            raw = json.loads(config.read_text(encoding="utf-8"))
            assert raw["github_token"] == "ghp_value"

    def test_invalid_values_are_reset(self, tmp_path: Path) -> None:
        config = tmp_path / "kaito" / "settings.json"
        config.parent.mkdir(parents=True)
        config.write_text(
            json.dumps({"github_token": 42, "last_issue_report": ["x"]}),
            encoding="utf-8",
        )
        with patch.object(SettingsManager, "_get_path", return_value=config):
            settings = SettingsManager()
            assert settings.get("github_token") == ""
            assert settings.get("last_issue_report") == {}

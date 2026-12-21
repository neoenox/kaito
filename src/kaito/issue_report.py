"""Build GitHub issue drafts from user-visible errors.

The default flow opens GitHub's "new issue" page with the draft filled in, so
no GitHub token is needed. A token configured in settings can create the issue
through the API instead. Token values are never added to drafts, logs or
dialog text.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from kaito.app_log import log_tail
from kaito.i18n import tr
from kaito.version import __version__

REPO_OWNER = "neoenox"
REPO_NAME = "kaito"
NEW_ISSUE_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}/issues/new"
ISSUES_API_URL = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/issues"

MAX_TITLE_CHARS = 100
MAX_BODY_CHARS = 6000
MAX_LOG_LINES = 60
MAX_TRACEBACK_CHARS = 4000
DUPLICATE_WINDOW_HOURS = 24

_ABSOLUTE_PATH = re.compile(
    r"(?i)(?:[A-Za-z]:[\\/][^\s\"'<>|]*|"
    r"/(?:home|Users)/[^/\s\"'<>|]+(?:/[^\s\"'<>|]*)?|"
    r"\\\\[^\s\"'<>|]+)"
)
_PASSWORD_ASSIGNMENT = re.compile(r"(?i)\b(password|passwd|token|secret)\s*[:=]\s*\S+")
_TOKEN_LIKE = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_\S+)")


class IssueReportError(Exception):
    """A report could not be sent. The message never contains a token."""


@dataclass(frozen=True)
class ReportContext:
    """A user-visible error that can be reported."""

    error_message: str
    operation: str = ""
    archive_path: str = ""
    archive_format: str = ""
    traceback_text: str = ""


@dataclass(frozen=True)
class IssueDraft:
    """Title and markdown body for a new GitHub issue."""

    title: str
    body: str


def _sanitize_secrets(text: str) -> str:
    redacted = _TOKEN_LIKE.sub("***", str(text))
    return _PASSWORD_ASSIGNMENT.sub(lambda m: f"{m.group(1)}=***", redacted)


def _home_markers() -> list[str]:
    candidates = {
        str(Path.home()),
        str(Path.home()).replace("\\", "/"),
    }
    return sorted((c for c in candidates if len(c) > 2), key=len, reverse=True)


def _redact_paths(text: str) -> str:
    result = text
    for marker in _home_markers():
        result = re.sub(re.escape(marker), "<home>", result, flags=re.IGNORECASE)
    return _ABSOLUTE_PATH.sub("<path>", result)


def sanitize_text(text: str, *, redact_paths: bool) -> str:
    """Hide secrets always, and personal paths when requested."""
    result = _sanitize_secrets(text)
    if redact_paths:
        result = _redact_paths(result)
    return result


def archive_name(path_text: str) -> str:
    """Return only the file name, for both Windows and POSIX paths."""
    normalized = str(path_text).replace("\\", "/").rstrip("/")
    return normalized.rsplit("/", 1)[-1]


def _shorten(text: str, limit: int) -> str:
    flattened = " ".join(str(text).split())
    if len(flattened) <= limit:
        return flattened
    return flattened[: max(0, limit - 1)] + "…"


def normalize_signature(context: ReportContext) -> str:
    """Return a stable signature for light duplicate detection."""
    source = f"{context.operation}|{context.error_message}".lower()
    source = re.sub(r"\d+", "#", source)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def is_recent_duplicate(
    signature: str,
    previous: object,
    *,
    now: datetime | None = None,
    window_hours: int = DUPLICATE_WINDOW_HOURS,
) -> bool:
    """True when the same signature was reported inside the time window."""
    if not isinstance(previous, dict):
        return False
    if previous.get("signature") != signature:
        return False
    raw_time = previous.get("at")
    if not isinstance(raw_time, str):
        return False
    try:
        reported_at = datetime.fromisoformat(raw_time)
    except ValueError:
        return False
    if reported_at.tzinfo is None:
        reported_at = reported_at.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    return current - reported_at <= timedelta(hours=window_hours)


def duplicate_hours(signature: str, previous: object) -> int:
    """Hours since a matching report, or 0 when there is no match."""
    if not isinstance(previous, dict) or previous.get("signature") != signature:
        return 0
    raw_time = previous.get("at")
    if not isinstance(raw_time, str):
        return 0
    try:
        reported_at = datetime.fromisoformat(raw_time)
    except ValueError:
        return 0
    if reported_at.tzinfo is None:
        reported_at = reported_at.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - reported_at
    return max(1, int(delta.total_seconds() // 3600))


def build_issue_draft(
    context: ReportContext,
    *,
    comment: str = "",
    redact_paths: bool = True,
    log_lines: Sequence[str] | None = None,
) -> IssueDraft:
    """Build a localized issue draft. No token is ever included."""
    message = sanitize_text(context.error_message, redact_paths=redact_paths)
    operation = context.operation or tr("report.unknown")
    if redact_paths:
        archive_value = archive_name(context.archive_path)
    else:
        archive_value = context.archive_path

    title = tr("report.issue_title").format(
        op=_shorten(operation, 30), msg=_shorten(message, 60)
    )
    title = _shorten(title, MAX_TITLE_CHARS)

    lines: list[str] = [
        f"## {tr('report.section_summary')}",
        "",
        message or tr("report.none"),
        "",
    ]
    lines += [f"## {tr('report.section_operation')}", ""]
    operation_parts = [f"- {tr('report.value_operation')}: {operation}"]
    if archive_value:
        operation_parts.append(
            f"- {tr('report.value_archive')}: `{sanitize_text(archive_value, redact_paths=redact_paths)}`"
        )
    if context.archive_format:
        operation_parts.append(
            f"- {tr('report.value_format')}: `{context.archive_format}`"
        )
    lines += operation_parts + [""]

    lines += [f"## {tr('report.section_environment')}", ""]
    lines += [
        f"- kaito: {__version__}",
        f"- {tr('report.value_os')}: {platform.platform()}",
        f"- Python: {platform.python_version()} ({sys.platform})",
        "",
    ]

    cleaned_comment = sanitize_text(comment, redact_paths=redact_paths).strip()
    if cleaned_comment:
        lines += [f"## {tr('report.section_comment')}", "", cleaned_comment, ""]

    if context.traceback_text.strip():
        trace = sanitize_text(
            context.traceback_text[:MAX_TRACEBACK_CHARS], redact_paths=redact_paths
        )
        lines += [
            f"## {tr('report.section_traceback')}",
            "",
            "```text",
            trace,
            "```",
            "",
        ]

    tail = list(log_lines) if log_lines is not None else log_tail(MAX_LOG_LINES)
    tail = [
        sanitize_text(line, redact_paths=redact_paths) for line in tail[-MAX_LOG_LINES:]
    ]
    if tail:
        lines += [
            f"## {tr('report.section_log')}",
            "",
            "```text",
            "\n".join(tail),
            "```",
            "",
        ]

    note_key = "report.note_redacted" if redact_paths else "report.note_not_redacted"
    lines += [f"## {tr('report.section_privacy')}", "", tr(note_key)]

    body = "\n".join(lines)[:MAX_BODY_CHARS]
    return IssueDraft(title=title, body=body)


def build_new_issue_url(title: str, body: str) -> str:
    """Return a prefilled GitHub new-issue URL."""
    query = urllib.parse.urlencode(
        {
            "title": _shorten(title, MAX_TITLE_CHARS),
            "body": body[:MAX_BODY_CHARS],
            "labels": "bug",
        },
        quote_via=urllib.parse.quote,
    )
    return f"{NEW_ISSUE_URL}?{query}"


def create_issue_via_api(
    token: str, title: str, body: str, *, timeout: float = 15.0
) -> str:
    """Create an issue with the GitHub API and return its URL.

    The token is only sent in the Authorization header. It is not added to the
    issue, the URL or any error message.
    """
    secret = str(token or "").strip()
    if not secret:
        raise IssueReportError(tr("report.error_token_missing"))

    payload = json.dumps(
        {"title": _shorten(title, MAX_TITLE_CHARS), "body": body[:MAX_BODY_CHARS]},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        ISSUES_API_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {secret}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": f"kaito/{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data: Any = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise IssueReportError(tr("report.error_api").format(code=exc.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise IssueReportError(tr("report.error_network")) from None
    except ValueError:
        raise IssueReportError(tr("report.error_api").format(code="?")) from None

    if isinstance(data, dict) and isinstance(data.get("html_url"), str):
        return data["html_url"]
    return ""


def remember_report(settings: object, signature: str) -> None:
    """Store the signature of the last report in settings (best effort)."""
    setter = getattr(settings, "set", None)
    if setter is None:
        return
    setter(
        "last_issue_report",
        {"signature": signature, "at": datetime.now(timezone.utc).isoformat()},
    )

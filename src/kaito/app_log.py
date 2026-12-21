"""Best-effort application log kept in memory and on disk.

The log exists to give issue reports a useful tail. It must never contain
passwords or GitHub tokens, so every line is sanitized before storage.
"""

from __future__ import annotations

import re
from collections import deque
from datetime import datetime
from pathlib import Path

import platformdirs

_LOG_FILE_NAME = "kaito.log"
_MAX_MEMORY_LINES = 200
_MEMORY: deque[str] = deque(maxlen=_MAX_MEMORY_LINES)
_PATH_OVERRIDE: Path | None = None

_PASSWORD_ASSIGNMENT = re.compile(r"(?i)\b(password|passwd|token|secret)\s*[:=]\s*\S+")
_TOKEN_LIKE = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_\S+)")


def _sanitize(message: str) -> str:
    text = _TOKEN_LIKE.sub("***", str(message))
    text = _PASSWORD_ASSIGNMENT.sub(lambda m: f"{m.group(1)}=***", text)
    return text.replace("\r", " ").replace("\n", " ").strip()


def log_path() -> Path:
    """Return the log file location (tests can override it)."""
    if _PATH_OVERRIDE is not None:
        return _PATH_OVERRIDE
    return Path(platformdirs.user_log_dir("kaito")) / _LOG_FILE_NAME


def set_log_path(path: Path | None) -> None:
    """Point the log at another file, or back to the user log directory."""
    global _PATH_OVERRIDE
    _PATH_OVERRIDE = path


def log(message: str) -> None:
    """Append one sanitized, timestamped line. Never raises."""
    text = _sanitize(message)
    if not text:
        return
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {text}"
    _MEMORY.append(line)
    try:
        target = log_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
    except OSError:
        # The memory buffer still has the line; logging must not break the GUI.
        pass


def log_tail(max_lines: int = 60) -> list[str]:
    """Return the last log lines, from the file when it is readable."""
    if max_lines <= 0:
        return []
    try:
        lines = log_path().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return list(_MEMORY)[-max_lines:]
    if not lines:
        return list(_MEMORY)[-max_lines:]
    return lines[-max_lines:]


def clear_memory() -> None:
    """Clear the in-memory buffer (tests and one-shot diagnostics)."""
    _MEMORY.clear()

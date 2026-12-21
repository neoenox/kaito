"""
tests/test_gui_error_report.py
エラー表示（GitHub issue 報告）の安全策のテスト。

Windows CI では `_show_error()` が単体テスト用の未初期化 Tk オブジェクトで
RecursionError になっていた。tkinter の Tk は未知の属性を Tcl インタプリタへ
委譲するため、`getattr(self, "_report_btn")` が `self.tk` を要求して再帰する。
ここでは GUI を起動せずに同じ経路を通す。
"""

import sys
from unittest.mock import MagicMock

import pytest

from kaito.gui.unzip_app import UnzipApp


def _bare_app() -> UnzipApp:
    """`__init__` を呼ばない UnzipApp（実 Tk の getattr 挙動を持つ）。"""
    return UnzipApp.__new__(UnzipApp)


def _raise_callback_error() -> tuple[type[BaseException], BaseException, object]:
    try:
        raise RuntimeError("tk callback failed")
    except RuntimeError:
        exc, val, tb = sys.exc_info()
    assert exc is not None and tb is not None
    return exc, val, tb


class TestShowErrorSafety:
    def test_show_error_without_report_button(self) -> None:
        """_build_ui 前は _report_btn が無い。getattr ではなく __dict__ を読む。"""
        app = _bare_app()
        app._zip_path = None
        app._status_var = MagicMock()
        app._status_label = MagicMock()
        app._show_error("boom", operation="open")
        app._status_var.set.assert_called_once_with("boom")
        assert app._report_context.error_message == "boom"

    def test_show_error_shows_report_button_when_present(self) -> None:
        app = _bare_app()
        app._status_var = MagicMock()
        app._status_label = MagicMock()
        app._report_btn = MagicMock()
        app._show_error("boom")
        app._report_btn.grid.assert_called_once()

    def test_show_error_before_ui_is_built(self) -> None:
        app = _bare_app()
        app._show_error("boom")  # RecursionError にならない
        assert app._report_context.error_message == "boom"

    def test_on_report_issue_without_context_is_noop(self) -> None:
        app = _bare_app()
        app._on_report_issue()  # 例外を出さない

    def test_report_callback_exception_without_widgets(self) -> None:
        app = _bare_app()
        exc, val, tb = _raise_callback_error()
        app.report_callback_exception(exc, val, tb)
        assert "tk callback failed" in app._report_context.traceback_text

    def test_report_callback_exception_falls_back_to_stderr(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        app = _bare_app()

        def boom(*_args: object, **_kwargs: object) -> None:
            raise RecursionError("nope")

        app._show_error = boom  # type: ignore[method-assign]
        exc, val, tb = _raise_callback_error()
        app.report_callback_exception(exc, val, tb)  # 例外を外へ出さない
        assert "tk callback failed" in capsys.readouterr().err

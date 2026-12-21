"""Modal dialog that builds and sends a GitHub issue for an error.

The draft can be opened on GitHub's new-issue page, copied to the clipboard,
or created from the app when a GitHub token is configured. The token is read
from settings and is never shown or added to the draft.
"""

from __future__ import annotations

import webbrowser
from tkinter import messagebox

import customtkinter as ctk

from kaito.gui import theme
from kaito.i18n import tr
from kaito.issue_report import (
    IssueReportError,
    ReportContext,
    build_issue_draft,
    build_new_issue_url,
    create_issue_via_api,
    duplicate_hours,
    is_recent_duplicate,
    normalize_signature,
    remember_report,
)
from kaito.settings import SettingsManager


class IssueReportDialog(ctk.CTkToplevel):
    """Preview, edit, copy or submit a GitHub issue draft."""

    def __init__(
        self,
        parent: ctk.CTk,
        context: ReportContext,
        settings: SettingsManager,
    ) -> None:
        super().__init__(parent)
        self._context = context
        self._settings = settings
        self._signature = normalize_signature(context)
        self._is_dark = theme.is_dark()
        draft = build_issue_draft(context, redact_paths=True)

        self.title(tr("report.dialog_title"))
        self.geometry("640x760")
        self.minsize(560, 600)
        self.transient(parent)
        self.grab_set()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(9, weight=1)

        ctk.CTkLabel(
            self,
            text=tr("report.heading"),
            font=theme.font(20, "bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=24, pady=(20, 2), sticky="w")
        ctk.CTkLabel(
            self,
            text=tr("report.subtitle"),
            text_color=theme.SUBTEXT,
            anchor="w",
        ).grid(row=1, column=0, padx=24, pady=(0, 8), sticky="w")

        previous = settings.get("last_issue_report")
        if is_recent_duplicate(self._signature, previous):
            duplicate = ctk.CTkLabel(
                self,
                text=tr("report.duplicate").format(
                    hours=max(1, duplicate_hours(self._signature, previous))
                ),
                text_color=theme.pick(theme.TEXT_WARN, self._is_dark),
                anchor="w",
                justify="left",
                wraplength=580,
            )
            duplicate.grid(row=2, column=0, padx=24, pady=(0, 8), sticky="ew")

        ctk.CTkLabel(
            self, text=tr("report.title_label"), font=theme.font(13, "bold"), anchor="w"
        ).grid(row=3, column=0, padx=24, pady=(4, 2), sticky="w")
        self._title_var = ctk.StringVar(value=draft.title)
        ctk.CTkEntry(self, textvariable=self._title_var).grid(
            row=4, column=0, padx=24, pady=(0, 8), sticky="ew"
        )

        ctk.CTkLabel(
            self,
            text=tr("report.comment_label"),
            font=theme.font(13, "bold"),
            anchor="w",
        ).grid(row=5, column=0, padx=24, pady=(4, 2), sticky="w")
        comment_frame = ctk.CTkFrame(self, fg_color="transparent")
        comment_frame.grid(row=6, column=0, padx=24, pady=(0, 8), sticky="ew")
        comment_frame.grid_columnconfigure(0, weight=1)
        self._comment_var = ctk.StringVar()
        self._comment_entry = ctk.CTkEntry(
            comment_frame,
            textvariable=self._comment_var,
            placeholder_text=tr("report.comment_placeholder"),
        )
        self._comment_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
        self._comment_entry.bind("<Return>", lambda _event: self._on_add_comment())
        ctk.CTkButton(
            comment_frame,
            text=tr("report.add_comment"),
            width=120,
            corner_radius=8,
            command=self._on_add_comment,
        ).grid(row=0, column=1, sticky="e")

        self._redact_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            self,
            text=tr("report.redact"),
            variable=self._redact_var,
            font=theme.font(12),
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            command=self._rebuild_draft,
        ).grid(row=7, column=0, padx=24, pady=(0, 6), sticky="w")

        ctk.CTkLabel(
            self,
            text=tr("report.body_label"),
            font=theme.font(13, "bold"),
            anchor="w",
        ).grid(row=8, column=0, padx=24, pady=(2, 2), sticky="w")
        self._body_box = ctk.CTkTextbox(
            self,
            wrap="word",
            font=theme.ui_font(12),
            fg_color=theme.pick(theme.BG, self._is_dark),
            border_color=theme.pick(theme.BORDER, self._is_dark),
            border_width=1,
        )
        self._body_box.grid(row=9, column=0, padx=24, pady=(0, 8), sticky="nsew")
        self._body_box.insert("1.0", draft.body)

        self._status_var = ctk.StringVar(value="")
        self._status_label = ctk.CTkLabel(
            self,
            textvariable=self._status_var,
            anchor="w",
            justify="left",
            wraplength=580,
            font=theme.font(12),
            text_color=theme.pick(theme.SUBTEXT, self._is_dark),
        )
        self._status_label.grid(row=10, column=0, padx=24, pady=(0, 6), sticky="ew")

        token = self._token()
        if not token:
            ctk.CTkLabel(
                self,
                text=tr("report.api_hint"),
                text_color=theme.pick(theme.SUBTEXT, self._is_dark),
                anchor="w",
                justify="left",
                wraplength=580,
                font=theme.font(11),
            ).grid(row=11, column=0, padx=24, pady=(0, 4), sticky="ew")

        button_frame = ctk.CTkFrame(self, fg_color="transparent")
        button_frame.grid(row=12, column=0, padx=24, pady=(2, 18), sticky="e")
        ctk.CTkButton(
            button_frame,
            text=tr("report.close"),
            width=80,
            fg_color="transparent",
            border_width=1,
            border_color="gray65",
            corner_radius=8,
            command=self.destroy,
        ).grid(row=0, column=0, padx=(0, 6))
        ctk.CTkButton(
            button_frame,
            text=tr("report.copy"),
            width=150,
            fg_color="transparent",
            border_width=1,
            border_color="gray65",
            corner_radius=8,
            command=self._on_copy,
        ).grid(row=0, column=1, padx=6)
        if token:
            ctk.CTkButton(
                button_frame,
                text=tr("report.create_api"),
                width=140,
                fg_color="transparent",
                border_width=1,
                border_color="gray65",
                corner_radius=8,
                command=self._on_create_api,
            ).grid(row=0, column=2, padx=6)
        theme.primary_button(
            button_frame,
            tr("report.open_browser"),
            self._on_open_browser,
            width=150,
            height=36,
            font_size=13,
        ).grid(row=0, column=3, padx=(6, 0))

    def _token(self) -> str:
        value = self._settings.get("github_token", "")
        return value.strip() if isinstance(value, str) else ""

    def _current_title(self) -> str:
        return self._title_var.get().strip()

    def _current_body(self) -> str:
        return self._body_box.get("1.0", "end-1c")

    def _set_body(self, body: str) -> None:
        self._body_box.delete("1.0", "end")
        self._body_box.insert("1.0", body)

    def _rebuild_draft(self) -> None:
        draft = build_issue_draft(
            self._context,
            comment=self._comment_var.get(),
            redact_paths=bool(self._redact_var.get()),
        )
        self._set_body(draft.body)

    def _on_add_comment(self) -> None:
        self._rebuild_draft()
        self._status_var.set("")

    def _set_status(self, text: str, *, error: bool = False) -> None:
        self._status_var.set(text)
        color = theme.TEXT_ERROR if error else theme.TEXT_SUCCESS
        self._status_label.configure(text_color=theme.pick(color, self._is_dark))

    def _save_signature(self) -> None:
        try:
            remember_report(self._settings, self._signature)
        except Exception:  # settings failure must not block the report
            pass

    def _copy_to_clipboard(self) -> bool:
        try:
            self.clipboard_clear()
            self.clipboard_append(self._current_body())
            self.update()
            return True
        except Exception:
            return False

    def _on_copy(self) -> None:
        if self._copy_to_clipboard():
            self._set_status(tr("report.copied"))
        else:
            self._set_status(tr("report.copy_failed"), error=True)

    def _on_open_browser(self) -> None:
        url = build_new_issue_url(self._current_title(), self._current_body())
        try:
            opened = webbrowser.open(url)
        except Exception:
            opened = False
        if opened:
            self._save_signature()
            self._set_status(tr("report.opened"))
            return
        self._copy_to_clipboard()
        self._set_status(tr("report.browser_failed"), error=True)

    def _on_create_api(self) -> None:
        token = self._token()
        if not token:
            self._set_status(tr("report.error_token_missing"), error=True)
            return
        self._set_status(tr("report.api_creating"))
        self.update_idletasks()
        try:
            url = create_issue_via_api(
                token, self._current_title(), self._current_body()
            )
        except IssueReportError as exc:
            messagebox.showerror(tr("report.dialog_title"), str(exc), parent=self)
            self._set_status(str(exc), error=True)
            return
        self._save_signature()
        self._set_status(tr("report.api_created").format(url=url))
        if url:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        self.destroy()

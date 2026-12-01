"""Modal dialogs for `.zip` download, Vite server logs, HITL interrupts, and help."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.style import Style
from textual.widgets import Button, Input, Static

from frontend_tui.state import PreviewState


class ZipDownloadModal(ModalScreen[str | None]):
    """Prompt user for destination `.zip` path and confirm download."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, default_zip_path: Path, app_file_count: int) -> None:
        super().__init__()
        self._default_path = str(default_zip_path)
        self._file_count = app_file_count

    def compose(self) -> ComposeResult:
        subtitle = Content.assemble(
            ("Packages ", "#9ca3af"),
            (str(self._file_count), "bold #e5e7eb"),
            (" `/app/*` project files into a standard `.zip` archive.", "#9ca3af"),
        )
        with Vertical(classes="modal-dialog"):
            yield Static("[bold #f3f4f6]⬇ Download Project Archive (.zip)[/]", classes="modal-title")
            yield Static(subtitle, classes="modal-subtitle")
            yield Input(value=self._default_path, placeholder="/path/to/project.zip", id="zip-path-input")
            with Horizontal(classes="modal-actions"):
                yield Button("Download .zip", variant="primary", id="btn-confirm-zip")
                yield Button("Cancel (Esc)", id="btn-cancel-zip")

    def on_mount(self) -> None:
        self.query_one("#zip-path-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "zip-path-input" and event.value.strip():
            self.dismiss(event.value.strip())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-confirm-zip":
            val = self.query_one("#zip-path-input", Input).value.strip()
            if val:
                self.dismiss(val)
        elif event.button.id == "btn-cancel-zip":
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class PreviewLogsModal(ModalScreen[str | None]):
    """Display recent host Vite dev server logs and allow sending errors to AI."""

    BINDINGS = [Binding("escape", "close_modal", "Close")]

    def __init__(self, preview: PreviewState) -> None:
        super().__init__()
        self._preview = preview

    def compose(self) -> ComposeResult:
        p = self._preview
        log_lines = list(p.logs)
        if p.log_file and Path(p.log_file).is_file():
            try:
                log_lines = Path(p.log_file).read_text(encoding="utf-8").splitlines()[-120:]
            except OSError:
                pass

        if p.url:
            url_part: Content | tuple[str, str] = Content.styled(
                p.url,
                Style.parse("bold underline #60a5fa") + Style(link=p.url),
            )
        else:
            url_part = ("-", "bold #60a5fa")

        meta = Content.assemble(
            ("URL: ", "#9ca3af"),
            url_part,
            ("   Status: ", "#9ca3af"),
            p.status,
        )

        with Vertical(classes="modal-dialog modal-large"):
            yield Static("[bold #f3f4f6]🌐 Host Preview Server Logs[/]", classes="modal-title")
            yield Static(meta, classes="modal-subtitle")
            with VerticalScroll(classes="modal-scroll"):
                if log_lines:
                    yield Static("\n".join(log_lines), markup=False, classes="tool-pre")
                else:
                    yield Static(Content.styled("No Vite logs recorded yet.", "dim"), classes="tool-pre")
            with Horizontal(classes="modal-actions"):
                if p.last_error or p.status == "error":
                    yield Button("Ask AI to Fix", variant="warning", id="btn-logs-fix")
                yield Button("Close (Esc)", variant="primary", id="btn-logs-close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-logs-fix":
            err = self._preview.last_error or "\n".join(self._preview.logs[-25:])
            self.dismiss(err or "Preview server reported an error.")
        else:
            self.dismiss(None)

    def action_close_modal(self) -> None:
        self.dismiss(None)


class InterruptModal(ModalScreen[dict[str, Any] | None]):
    """Human-in-the-loop interrupt approval/rejection modal."""

    BINDINGS = [Binding("escape", "cancel", "Dismiss")]

    def __init__(self, interrupt_data: Any) -> None:
        super().__init__()
        self._interrupt_data = interrupt_data

    def compose(self) -> ComposeResult:
        try:
            formatted = json.dumps(self._interrupt_data, indent=2, default=str)
        except Exception:
            formatted = str(self._interrupt_data)

        with Vertical(classes="modal-dialog modal-large"):
            yield Static("[bold #fbbf24]⏸ Action Requires Review (Interrupt)[/]", classes="modal-title")
            with VerticalScroll(classes="modal-scroll"):
                yield Static(formatted[:2000], markup=False, classes="tool-pre")
            with Horizontal(classes="modal-actions"):
                yield Button("Approve", variant="success", id="btn-intr-approve")
                yield Button("Reject", variant="error", id="btn-intr-reject")
                yield Button("Mark Resolved", id="btn-intr-resolve")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-intr-approve":
            self.dismiss({"mode": "resume", "value": {"decisions": [{"type": "approve"}]}})
        elif bid == "btn-intr-reject":
            self.dismiss({"mode": "resume", "value": {"decisions": [{"type": "reject"}]}})
        elif bid == "btn-intr-resolve":
            self.dismiss({"mode": "resolve"})

    def action_cancel(self) -> None:
        self.dismiss(None)


class HelpModal(ModalScreen[None]):
    """Keyboard shortcuts & slash command reference."""

    BINDINGS = [
        Binding("escape", "close_help", "Close"),
        Binding("f1", "close_help", "Close"),
    ]

    HELP_TEXT = r"""[bold #a78bfa]Keyboard Shortcuts[/]
  [bold #e5e7eb]Enter[/]          Send message in chat input
  [bold #e5e7eb]Esc / Ctrl+X[/]   Stop / cancel active streaming run
  [bold #e5e7eb]Ctrl+E[/]         Download generated `/app/*` project as `.zip`
  [bold #e5e7eb]Ctrl+T[/]         Toggle collapsible Tasks right panel
  [bold #e5e7eb]Ctrl+N[/]         Start a new conversation thread
  [bold #e5e7eb]Ctrl+O[/]         Open live `http://localhost:300x` preview in browser
  [bold #e5e7eb]Ctrl+L[/]         Inspect host Vite preview server logs
  [bold #e5e7eb]F1[/]             Show / hide this help dialog
  [bold #e5e7eb]Ctrl+Q[/]         Quit TUI

[bold #34d399]Slash Commands[/]
  [bold #e5e7eb]/new[/]                   Start a fresh thread
  [bold #e5e7eb]/download \[path][/]      Download `.zip` archive (opens dialog if path omitted)
  [bold #e5e7eb]/tasks[/]                 Toggle collapsible Tasks panel
  [bold #e5e7eb]/preview[/]               Show current host preview URL & status
  [bold #e5e7eb]/preview open[/]          Open live preview URL in host browser
  [bold #e5e7eb]/preview logs[/]          Open host Vite server logs dialog
  [bold #e5e7eb]/preview stop[/]          Stop the running host preview server
  [bold #e5e7eb]/help[/]                  Open this help dialog
  [bold #e5e7eb]/quit[/]                  Exit TUI"""

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-dialog modal-large"):
            yield Static("[bold #f3f4f6]⌨ Shortcuts & Slash Commands[/]", classes="modal-title")
            with VerticalScroll(classes="modal-scroll"):
                yield Static(self.HELP_TEXT, classes="tool-pre")
            with Horizontal(classes="modal-actions"):
                yield Button("Close (Esc)", variant="primary", id="btn-help-close")

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.dismiss(None)

    def action_close_help(self) -> None:
        self.dismiss(None)

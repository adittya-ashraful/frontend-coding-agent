"""Persistent Host Preview Link Bar displaying `http://localhost:300x` and quick controls."""

from __future__ import annotations

import json
import os
import signal
import time
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.content import Content
from textual.message import Message
from textual.style import Style
from textual.widgets import Button, Static

from frontend_tui.state import PreviewState


def stop_preview_in_registry(thread_id: str | None, registry_file: Path) -> bool:
    """Stop a locally running host preview process recorded in `previews.json`."""
    if not thread_id or not registry_file.is_file():
        return False
    safe_tid = "".join(c if (c.isalnum() or c in "_-") else "_" for c in thread_id.strip())[:64] or "default"
    try:
        raw = json.loads(registry_file.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or safe_tid not in raw:
            return False
        entry = raw.pop(safe_tid)
        pid = int(entry.get("pid") or 0) if isinstance(entry, dict) else 0
        pgid = entry.get("pgid") if isinstance(entry, dict) else None

        stopped = False
        if pgid:
            try:
                os.killpg(int(pgid), signal.SIGTERM)
                stopped = True
            except OSError:
                pass
        elif pid > 0:
            try:
                os.kill(pid, signal.SIGTERM)
                stopped = True
            except OSError:
                pass

        if stopped and pid > 0:
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                    time.sleep(0.05)
                except OSError:
                    break

        tmp = registry_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(raw, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(registry_file)
        return stopped
    except Exception:
        return False


class HostPreviewBar(Horizontal):
    """Bottom bar displaying live `http://localhost:300x` link & preview actions."""

    class OpenRequested(Message):
        pass

    class CopyRequested(Message):
        pass

    class LogsRequested(Message):
        pass

    class StopRequested(Message):
        pass

    class AskFixRequested(Message):
        def __init__(self, error_text: str) -> None:
            super().__init__()
            self.error_text = error_text

    def __init__(self, **kwargs) -> None:
        super().__init__(classes="preview-bar hidden-bar", **kwargs)
        self._state = PreviewState()

    def compose(self) -> ComposeResult:
        yield Static("", id="preview-status-label")
        yield Button("Open (^O)", id="btn-preview-open", classes="preview-btn")
        yield Button("Copy URL", id="btn-preview-copy", classes="preview-btn")
        yield Button("Logs (^L)", id="btn-preview-logs", classes="preview-btn")
        yield Button("Ask AI to Fix", id="btn-preview-fix", classes="preview-btn fix-btn")
        yield Button("Stop", id="btn-preview-stop", classes="preview-btn stop-preview-btn")

    def on_mount(self) -> None:
        self._apply_state()

    @property
    def preview_state(self) -> PreviewState:
        return self._state

    def update_preview(self, state: PreviewState) -> None:
        self._state = state
        if self.is_mounted:
            self._apply_state()

    def _apply_state(self) -> None:
        st = self._state
        label = self.query_one("#preview-status-label", Static)
        btn_open = self.query_one("#btn-preview-open", Button)
        btn_copy = self.query_one("#btn-preview-copy", Button)
        btn_logs = self.query_one("#btn-preview-logs", Button)
        btn_fix = self.query_one("#btn-preview-fix", Button)
        btn_stop = self.query_one("#btn-preview-stop", Button)

        if st.status in ("idle", "stopped"):
            self.add_class("hidden-bar")
            return

        self.remove_class("hidden-bar")

        if st.status in ("syncing", "installing", "starting"):
            stage_map = {
                "syncing": "Syncing /app/* workspace to host...",
                "installing": "Installing npm dependencies on host...",
                "starting": f"Starting Vite dev server{f' on :{st.port}' if st.port else ''}...",
            }
            label.update(Content.styled(f"◐ {stage_map[st.status]}", "bold #fbbf24"))
            btn_open.display = False
            btn_copy.display = False
            btn_logs.display = False
            btn_fix.display = False
            btn_stop.display = False
            return

        if st.status == "running" and st.url:
            link_style = Style.parse("bold underline #60a5fa") + Style(link=st.url)
            parts: list[str | Content | tuple[str, str | Style]] = [
                ("● Live Preview: ", "bold #34d399"),
                Content.styled(st.url, link_style),
            ]
            if st.last_error:
                short_err = st.last_error.splitlines()[0][:48]
                parts.append((f"  ⚠ {short_err}", "bold #f87171"))
            label.update(Content.assemble(*parts))
            btn_open.display = True
            btn_copy.display = True
            btn_logs.display = True
            btn_fix.display = bool(st.last_error)
            btn_stop.display = True
            return

        # Error state
        err_lines = (st.last_error or "Preview server failed to start").splitlines()
        err_msg = (err_lines[0] if err_lines else "Preview server failed to start")[:70]
        label.update(
            Content.assemble(
                ("✗ Host Preview Error: ", "bold #f87171"),
                (err_msg, "#fca5a5"),
            )
        )
        btn_open.display = False
        btn_copy.display = False
        btn_logs.display = bool(st.logs)
        btn_fix.display = True
        btn_stop.display = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-preview-open":
            self.post_message(self.OpenRequested())
        elif bid == "btn-preview-copy":
            self.post_message(self.CopyRequested())
        elif bid == "btn-preview-logs":
            self.post_message(self.LogsRequested())
        elif bid == "btn-preview-stop":
            self.post_message(self.StopRequested())
        elif bid == "btn-preview-fix":
            err = self._state.last_error or "\n".join(self._state.logs[-20:])
            self.post_message(self.AskFixRequested(err))

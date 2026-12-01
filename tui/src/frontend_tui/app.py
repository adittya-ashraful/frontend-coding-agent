"""Main Textual Application for the DeepAgents Frontend Coding Agent TUI."""

from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import Any

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Click
from textual.notifications import SeverityLevel
from textual.widgets import Button, Footer, Input, Static

from frontend_tui.client import (
    CustomStreamEvent,
    LangGraphService,
    RunMetadataEvent,
    StreamErrorEvent,
    TokenChunkEvent,
    ValuesSnapshotEvent,
)
from frontend_tui.config import TUIConfig
from frontend_tui.state import (
    NormalizedMessage,
    PreviewState,
    TodoItem,
    count_app_files,
    extract_preview_from_messages,
    match_tool_calls_with_results,
    normalize_files,
    normalize_messages,
    normalize_todos,
    read_preview_registry,
)
from frontend_tui.widgets.message_widgets import AssistantBubble, ThinkingIndicator, UserBubble
from frontend_tui.widgets.modals import (
    HelpModal,
    InterruptModal,
    PreviewLogsModal,
    ZipDownloadModal,
)
from frontend_tui.widgets.preview_bar import HostPreviewBar, stop_preview_in_registry
from frontend_tui.widgets.tasks_panel import TasksRightPanel
from frontend_tui.widgets.tool_activity import ToolActivityGroupWidget
from frontend_tui.zip_export import export_project_zip, resolve_project_archive_name

WELCOME_BANNER = """[bold #f3f4f6]✦ Frontend Coding Agent (Terminal UI)[/]

Describe the React + TypeScript + Vite + Tailwind app you want to create or refine.
The agent will design, code, compile-check, and run the frontend on your host machine with a live [bold #34d399]http://localhost:300x[/] preview link.

[#9ca3af]Quick tips:[/]  [bold #e5e7eb]Ctrl+T[/] Toggle Tasks   •   [bold #e5e7eb]Ctrl+E[/] Download `.zip`   •   [bold #e5e7eb]Ctrl+N[/] New Thread   •   [bold #e5e7eb]F1[/] / [bold #e5e7eb]/help[/] Commands"""


class FrontendTUIApp(App[None]):
    """Streaming TUI with collapsible Tasks panel, `.zip` export, and Host Preview controls."""

    CSS_PATH = "styles.tcss"
    TITLE = "Frontend Coding Agent"

    BINDINGS = [
        Binding("ctrl+e", "download_zip", "Download ZIP", show=True, priority=True),
        Binding("ctrl+t", "toggle_tasks", "Tasks Panel", show=True, priority=True),
        Binding("ctrl+n", "new_thread", "New Thread", show=True, priority=True),
        Binding("ctrl+o", "open_preview", "Open Preview", show=False, priority=True),
        Binding("ctrl+l", "preview_logs", "Preview Logs", show=False, priority=True),
        Binding("ctrl+x", "stop_stream", "Stop Run", show=False, priority=True),
        Binding("escape", "stop_stream", "Stop Run", show=False),
        Binding("f1", "show_help", "Help", show=True, priority=True),
        Binding("ctrl+q", "quit", "Quit", show=True, priority=True),
    ]

    def __init__(
        self,
        config: TUIConfig | None = None,
        service: LangGraphService | Any | None = None,
    ) -> None:
        super().__init__()
        self.config = config or TUIConfig()
        self.service = service or LangGraphService(
            api_url=self.config.api_url,
            assistant_id=self.config.assistant_id,
            api_key=self.config.api_key,
        )

        self._active_thread_id: str | None = self.config.thread_id
        self._active_run_id: str | None = None
        self._is_loading: bool = False

        self._messages: list[NormalizedMessage] = []
        self._files: dict[str, str] = {}
        self._todos: list[TodoItem] = []
        self._preview_state: PreviewState = PreviewState()

        self._rendered_sig: str = ""
        self._live_msg_id: str | None = None
        self._live_msg_buffer: str = ""
        self._live_bubble: AssistantBubble | None = None
        self._thinking_widget: ThinkingIndicator | None = None
        self._shown_interrupt_key: str | None = None

    @property
    def active_thread_id(self) -> str | None:
        return self._active_thread_id

    @property
    def is_loading(self) -> bool:
        return self._is_loading

    def compose(self) -> ComposeResult:
        with Horizontal(id="top-bar"):
            yield Static("", id="brand-title")
            yield Button("Download ZIP (0) ^E", id="btn-download-zip", classes="top-btn", disabled=True)
            yield Button("Tasks (0) ^T", id="btn-toggle-tasks", classes="top-btn")
            yield Button("New ^N", id="btn-new-thread", classes="top-btn")

        with Horizontal(id="workspace"):
            with Vertical(id="chat-column"):
                with VerticalScroll(id="chat-scroll"):
                    yield Static(WELCOME_BANNER, id="empty-state")
                    yield Vertical(id="history-container")
                    yield Vertical(id="live-stream-box")
                yield Static("↓ New messages — click here to jump to bottom", id="new-messages-bar")
                yield HostPreviewBar(id="preview-bar")
                with Horizontal(id="input-bar"):
                    yield Input(
                        placeholder="What shall we create? (/help for commands)",
                        id="chat-input",
                    )
                    yield Button("Send ⏎", id="btn-send")
                    yield Button("■ Stop", id="btn-stop")
            yield TasksRightPanel(id="tasks-panel", initially_collapsed=False)

        yield Footer()

    async def on_mount(self) -> None:
        self._refresh_header()
        self.query_one("#chat-input", Input).focus()
        if self._active_thread_id:
            self._load_existing_thread(self._active_thread_id)
        else:
            self._init_new_thread(silent_on_error=True)

    @work(exclusive=False)
    async def _init_new_thread(self, *, silent_on_error: bool = False) -> None:
        try:
            tid = await self.service.create_thread()
            self._active_thread_id = tid
            self._refresh_header()
        except Exception as exc:
            if not silent_on_error:
                self.notify(
                    f"Could not connect to LangGraph at {self.config.api_url}: {exc}",
                    severity="error",
                )

    @work(exclusive=True, group="agent_stream")
    async def _load_existing_thread(self, thread_id: str) -> None:
        try:
            snap = await self.service.get_thread_values(thread_id)
            self._apply_values_snapshot(snap)
            reg_preview = read_preview_registry(thread_id, self.config.registry_file)
            if reg_preview:
                self._set_preview_state(reg_preview)
        except Exception as exc:
            self.notify(f"Failed to load thread {thread_id[:8]}: {exc}", severity="error")

    def _is_near_bottom(self) -> bool:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        return (scroll.max_scroll_y - scroll.scroll_y) <= 5

    def _auto_scroll_or_flag(self, *, force: bool = False) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        jump_bar = self.query_one("#new-messages-bar", Static)
        if force or self._is_near_bottom():
            scroll.scroll_end(animate=False)
            jump_bar.remove_class("visible-jump")
        else:
            jump_bar.add_class("visible-jump")

    def on_click(self, event: Click) -> None:
        if event.widget.id == "new-messages-bar":
            self._auto_scroll_or_flag(force=True)

    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: SeverityLevel = "information",
        timeout: float | None = None,
        markup: bool = False,
    ) -> None:
        """Default notifications to plain text (`markup=False`) so dynamic errors/URLs never crash."""
        super().notify(
            message,
            title=title,
            severity=severity,
            timeout=timeout,
            markup=markup,
        )

    def _refresh_header(self) -> None:
        brand = self.query_one("#brand-title", Static)
        zip_btn = self.query_one("#btn-download-zip", Button)
        tasks_btn = self.query_one("#btn-toggle-tasks", Button)
        send_btn = self.query_one("#btn-send", Button)
        stop_btn = self.query_one("#btn-stop", Button)

        status_part = (
            ("● Exploring", "bold #fbbf24")
            if self._is_loading
            else ("● Ready", "bold #34d399")
        )
        tid_text = (
            f"Thread: {self._active_thread_id[:8]}"
            if self._active_thread_id
            else "Thread: connecting..."
        )
        brand.update(
            Content.assemble(
                ("Frontend Coding Agent", "bold #f9fafb"),
                "   ",
                status_part,
                "   ",
                (tid_text, "#6b7280"),
            )
        )

        app_files = count_app_files(self._files)
        zip_btn.label = f"Download ZIP ({app_files}) ^E"
        zip_btn.disabled = app_files == 0

        incomplete = sum(1 for t in self._todos if t.status != "completed")
        tasks_btn.label = f"Tasks ({incomplete}) ^T"

        send_btn.display = not self._is_loading
        stop_btn.display = self._is_loading

    def _set_loading(self, loading: bool, thinking_text: str = "Exploring & planning...") -> None:
        self._is_loading = loading
        live_box = self.query_one("#live-stream-box", Vertical)

        if loading:
            if self._thinking_widget is None:
                self._thinking_widget = ThinkingIndicator(thinking_text)
                live_box.mount(self._thinking_widget)
            else:
                self._thinking_widget.set_label(thinking_text)
        else:
            self._active_run_id = None
            self._live_msg_id = None
            self._live_msg_buffer = ""
            self._live_bubble = None
            self._thinking_widget = None
            live_box.remove_children()

        self._refresh_header()

    def _set_preview_state(self, state: PreviewState) -> None:
        self._preview_state = state
        self.query_one("#preview-bar", HostPreviewBar).update_preview(state)

    def _messages_signature(self) -> str:
        parts = [f"{m.id}:{m.role}:{len(m.content)}:{len(m.tool_calls)}" for m in self._messages]
        parts.append(f"loading={self._is_loading}")
        return "|".join(parts)

    def _rebuild_history_widgets(self) -> None:
        empty_state = self.query_one("#empty-state", Static)
        empty_state.display = len(self._messages) == 0 and not self._is_loading

        sig = self._messages_signature()
        if sig == self._rendered_sig:
            return
        self._rendered_sig = sig

        container = self.query_one("#history-container", Vertical)
        container.remove_children()

        widgets_to_mount = []
        for idx, msg in enumerate(self._messages):
            if msg.role == "tool":
                continue
            if msg.role == "user":
                widgets_to_mount.append(UserBubble(msg.content))
            else:
                if msg.content.strip():
                    widgets_to_mount.append(AssistantBubble(msg.content))
                if msg.tool_calls:
                    activities = match_tool_calls_with_results(
                        self._messages,
                        idx,
                        is_streaming=self._is_loading,
                    )
                    if activities:
                        widgets_to_mount.append(ToolActivityGroupWidget(activities))

        if widgets_to_mount:
            container.mount(*widgets_to_mount)

    def _apply_values_snapshot(self, snap: ValuesSnapshotEvent) -> None:
        if snap.messages:
            self._messages = normalize_messages(snap.messages)
            # Clear live token bubble once that message ID lands in committed history
            committed_ids = {m.id for m in self._messages}
            if self._live_msg_id and self._live_msg_id in committed_ids and self._live_bubble is not None:
                self._live_bubble.remove()
                self._live_bubble = None
                self._live_msg_buffer = ""
                self._live_msg_id = None

        if snap.files:
            self._files = normalize_files(snap.files)

        if snap.todos is not None and (snap.todos or not self._todos):
            self._todos = normalize_todos(snap.todos)
            self.query_one("#tasks-panel", TasksRightPanel).update_todos(self._todos)

        msg_preview = extract_preview_from_messages(self._messages)
        if msg_preview is not None:
            self._set_preview_state(msg_preview)
        else:
            reg_preview = read_preview_registry(self._active_thread_id, self.config.registry_file)
            if reg_preview is not None:
                self._set_preview_state(reg_preview)

        self._rebuild_history_widgets()
        self._refresh_header()
        self._auto_scroll_or_flag()

        if snap.interrupt is not None:
            intr_key = str(snap.interrupt)
            if intr_key != self._shown_interrupt_key:
                self._shown_interrupt_key = intr_key
                self.push_screen(InterruptModal(snap.interrupt), self._on_interrupt_decision)

    def _handle_token_chunk(self, ev: TokenChunkEvent) -> None:
        # Sub-agent activity updates the thinking label rather than mixing into main bubble
        if ev.namespace:
            agent_label = ev.agent_name or "sub-agent"
            if ev.tool_call_name:
                self._update_thinking_label(f"Sub-agent ({agent_label}) calling {ev.tool_call_name}...")
            else:
                self._update_thinking_label(f"Sub-agent ({agent_label}) generating blueprint...")
            return

        if ev.tool_call_name:
            self._update_thinking_label(f"Running tool: {ev.tool_call_name}...")
            return

        if not ev.text_delta:
            return

        # Skip if this message is already in committed history
        if ev.message_id and any(m.id == ev.message_id for m in self._messages):
            return

        live_box = self.query_one("#live-stream-box", Vertical)
        if self._live_msg_id != ev.message_id or self._live_bubble is None:
            if self._live_bubble is not None:
                self._live_bubble.remove()
            self._live_msg_id = ev.message_id
            self._live_msg_buffer = ev.text_delta
            self._live_bubble = AssistantBubble(self._live_msg_buffer, streaming=True)
            if self._thinking_widget is not None:
                live_box.mount(self._live_bubble, before=self._thinking_widget)
            else:
                live_box.mount(self._live_bubble)
        else:
            self._live_msg_buffer += ev.text_delta
            self._live_bubble.update_content(self._live_msg_buffer)

        self._auto_scroll_or_flag()

    def _update_thinking_label(self, text: str) -> None:
        if self._thinking_widget is not None:
            self._thinking_widget.set_label(text)

    def _handle_custom_event(self, payload: dict[str, Any]) -> None:
        ev_type = payload.get("type")
        stage = str(payload.get("stage") or "")

        if ev_type == "build_status":
            if stage == "installing":
                self._update_thinking_label("Installing npm dependencies for build verification...")
            elif stage == "building":
                self._update_thinking_label("Compiling TypeScript & Vite production bundle...")

        elif ev_type == "preview_server":
            if stage in ("syncing", "installing", "starting"):
                self._set_preview_state(
                    PreviewState(
                        status=stage,  # type: ignore[arg-type]
                        port=payload.get("port"),
                        url=payload.get("url"),
                    )
                )
                self._update_thinking_label(f"Host preview server: {stage}...")
            elif stage == "ready":
                self._set_preview_state(
                    PreviewState(
                        status="running",
                        url=payload.get("url"),
                        port=payload.get("port"),
                    )
                )
            elif stage == "stopped":
                self._set_preview_state(PreviewState(status="stopped"))
            elif stage == "error":
                self._set_preview_state(
                    PreviewState(
                        status="error",
                        last_error=str(payload.get("error") or "Host preview failed"),
                    )
                )

    @work(exclusive=True, group="agent_stream")
    async def _send_and_stream(self, text: str) -> None:
        self._shown_interrupt_key = None
        # Optimistically append user message
        optimistic = NormalizedMessage(
            id=f"optimistic_{len(self._messages)}",
            role="user",
            content=text,
        )
        self._messages.append(optimistic)
        self._set_loading(True, "Exploring & planning...")
        self._rebuild_history_widgets()
        self._auto_scroll_or_flag(force=True)

        try:
            if not self._active_thread_id:
                self._active_thread_id = await self.service.create_thread()
                self._refresh_header()

            async for ev in self.service.stream_message(self._active_thread_id, text):
                if isinstance(ev, RunMetadataEvent):
                    self._active_run_id = ev.run_id
                elif isinstance(ev, TokenChunkEvent):
                    self._handle_token_chunk(ev)
                elif isinstance(ev, ValuesSnapshotEvent):
                    self._apply_values_snapshot(ev)
                elif isinstance(ev, CustomStreamEvent):
                    self._handle_custom_event(ev.payload)
                elif isinstance(ev, StreamErrorEvent):
                    self.notify(f"Stream error: {ev.message}", severity="error", timeout=8)
        except Exception as exc:
            self.notify(f"Error communicating with agent: {exc}", severity="error", timeout=8)
        finally:
            self._set_loading(False)
            self._rebuild_history_widgets()

    def _on_interrupt_decision(self, decision: dict[str, Any] | None) -> None:
        if not decision or not self._active_thread_id:
            return
        self._run_interrupt_followup(decision)

    @work(exclusive=True, group="agent_stream")
    async def _run_interrupt_followup(self, decision: dict[str, Any]) -> None:
        if not self._active_thread_id:
            return
        self._set_loading(True, "Resuming after review...")
        try:
            stream = (
                self.service.resolve_interrupt(self._active_thread_id)
                if decision.get("mode") == "resolve"
                else self.service.resume_interrupt(self._active_thread_id, decision.get("value"))
            )
            async for ev in stream:
                if isinstance(ev, RunMetadataEvent):
                    self._active_run_id = ev.run_id
                elif isinstance(ev, TokenChunkEvent):
                    self._handle_token_chunk(ev)
                elif isinstance(ev, ValuesSnapshotEvent):
                    self._apply_values_snapshot(ev)
                elif isinstance(ev, CustomStreamEvent):
                    self._handle_custom_event(ev.payload)
                elif isinstance(ev, StreamErrorEvent):
                    self.notify(f"Stream error: {ev.message}", severity="error")
        finally:
            self._set_loading(False)
            self._rebuild_history_widgets()

    # --- User Input, Buttons & Slash Commands ---

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "chat-input":
            return
        raw = event.value.strip()
        if not raw:
            return
        event.input.value = ""
        if raw.startswith("/"):
            if self._handle_slash_command(raw):
                return
        if self._is_loading:
            self.notify("Agent is currently working — press Esc or Stop first.", severity="warning")
            return
        self._send_and_stream(raw)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-send":
            inp = self.query_one("#chat-input", Input)
            raw = inp.value.strip()
            if raw:
                inp.value = ""
                if raw.startswith("/") and self._handle_slash_command(raw):
                    return
                if not self._is_loading:
                    self._send_and_stream(raw)
        elif bid == "btn-stop":
            self.action_stop_stream()
        elif bid == "btn-download-zip":
            self.action_download_zip()
        elif bid == "btn-toggle-tasks":
            self.action_toggle_tasks()
        elif bid == "btn-new-thread":
            self.action_new_thread()

    def _handle_slash_command(self, cmd_line: str) -> bool:
        parts = cmd_line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/help":
            self.action_show_help()
            return True
        if cmd in ("/quit", "/exit"):
            self.exit()
            return True
        if cmd == "/new":
            self.action_new_thread()
            return True
        if cmd == "/tasks":
            self.action_toggle_tasks()
            return True
        if cmd in ("/download", "/export"):
            if arg:
                self._perform_zip_export(arg)
            else:
                self.action_download_zip()
            return True
        if cmd == "/preview":
            sub = arg.lower()
            if sub == "open":
                self.action_open_preview()
            elif sub == "logs":
                self.action_preview_logs()
            elif sub == "stop":
                self.action_stop_preview()
            else:
                url = self._preview_state.url
                if url:
                    self.notify(f"Live Preview ({self._preview_state.status}): {url}")
                else:
                    self.notify(f"Host Preview status: {self._preview_state.status}")
            return True
        return False

    # --- Preview Bar Messages ---

    def on_host_preview_bar_open_requested(self, _msg: HostPreviewBar.OpenRequested) -> None:
        self.action_open_preview()

    def on_host_preview_bar_copy_requested(self, _msg: HostPreviewBar.CopyRequested) -> None:
        url = self._preview_state.url
        if url:
            self.copy_to_clipboard(url)
            self.notify(f"Copied preview URL: {url}")

    def on_host_preview_bar_logs_requested(self, _msg: HostPreviewBar.LogsRequested) -> None:
        self.action_preview_logs()

    def on_host_preview_bar_stop_requested(self, _msg: HostPreviewBar.StopRequested) -> None:
        self.action_stop_preview()

    def on_host_preview_bar_ask_fix_requested(self, msg: HostPreviewBar.AskFixRequested) -> None:
        self._send_fix_prompt(msg.error_text)

    def _send_fix_prompt(self, error_text: str) -> None:
        if self._is_loading:
            self.notify("Wait for the current run to finish or stop it first.", severity="warning")
            return
        prompt = (
            "The local host Vite preview server reported the following error:\n\n"
            f"```\n{error_text}\n```\n\n"
            "Please inspect the affected files under `/app/`, fix the issue, verify with `build_app()`, "
            "and update the live preview via `start_preview_server()`."
        )
        self._send_and_stream(prompt)

    # --- Keybinding Actions ---

    def action_toggle_tasks(self) -> None:
        panel = self.query_one("#tasks-panel", TasksRightPanel)
        panel.toggle_panel()

    def action_download_zip(self) -> None:
        app_count = count_app_files(self._files)
        if app_count == 0:
            self.notify("No `/app/*` files generated yet to download.", severity="warning")
            return
        fallback = f"frontend-{self._active_thread_id[:8]}" if self._active_thread_id else "frontend-app"
        slug = resolve_project_archive_name(self._files, fallback_name=fallback)
        default_zip = self.config.download_dir / f"{slug}.zip"
        self.push_screen(ZipDownloadModal(default_zip, app_count), self._on_zip_modal_confirmed)

    def _on_zip_modal_confirmed(self, target_path: str | None) -> None:
        if target_path:
            self._perform_zip_export(target_path)

    def _perform_zip_export(self, target_path: str | Path) -> None:
        try:
            fallback = f"frontend-{self._active_thread_id[:8]}" if self._active_thread_id else "frontend-app"
            res = export_project_zip(self._files, target_path, fallback_name=fallback)
            kb = max(1, round(res.total_bytes / 1024))
            self.notify(
                f"Downloaded {res.archive_name} ({res.file_count} files, {kb} KB) -> {res.archive_path}",
                timeout=7,
            )
        except Exception as exc:
            self.notify(f"ZIP export failed: {exc}", severity="error")

    def action_open_preview(self) -> None:
        url = self._preview_state.url
        if not url:
            self.notify("No active host preview URL yet.", severity="warning")
            return
        webbrowser.open(url)
        self.notify(f"Opened {url} in browser")

    def action_preview_logs(self) -> None:
        reg = read_preview_registry(self._active_thread_id, self.config.registry_file)
        state = reg if reg is not None else self._preview_state
        self.push_screen(PreviewLogsModal(state), self._on_logs_modal_closed)

    def _on_logs_modal_closed(self, fix_error: str | None) -> None:
        if fix_error:
            self._send_fix_prompt(fix_error)

    def action_stop_preview(self) -> None:
        stopped = stop_preview_in_registry(self._active_thread_id, self.config.registry_file)
        self._set_preview_state(PreviewState(status="stopped"))
        if stopped:
            self.notify("Stopped host preview server.")
        else:
            self.notify("Preview bar cleared.")

    def action_stop_stream(self) -> None:
        if not self._is_loading:
            return
        tid = self._active_thread_id
        rid = self._active_run_id
        self.workers.cancel_group(self, "agent_stream")
        self._set_loading(False)
        self._rebuild_history_widgets()
        if tid and rid:
            self._cancel_server_run(tid, rid)
        self.notify("Stopped active agent stream.", severity="warning")

    @work(exclusive=False)
    async def _cancel_server_run(self, thread_id: str, run_id: str) -> None:
        try:
            await self.service.cancel_run(thread_id, run_id)
        except Exception:
            pass

    def action_new_thread(self) -> None:
        if self._is_loading:
            self.action_stop_stream()
        self._active_thread_id = None
        self._messages = []
        self._files = {}
        self._todos = []
        self._rendered_sig = ""
        self._set_preview_state(PreviewState(status="idle"))
        self.query_one("#tasks-panel", TasksRightPanel).update_todos([])
        self.query_one("#history-container", Vertical).remove_children()
        self.query_one("#empty-state", Static).display = True
        self._refresh_header()
        self._init_new_thread(silent_on_error=False)
        self.notify("Started a new thread.")

    def action_show_help(self) -> None:
        self.push_screen(HelpModal())

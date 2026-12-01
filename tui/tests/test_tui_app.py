"""Async Textual Pilot UI tests for streaming chat, collapsible Tasks panel, preview bar, and ZIP download."""

from __future__ import annotations

import asyncio
import json
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

from textual.widgets import Button, Input

from frontend_tui.app import FrontendTUIApp
from frontend_tui.client import (
    CustomStreamEvent,
    RunMetadataEvent,
    StreamEventUnion,
    TokenChunkEvent,
    ValuesSnapshotEvent,
)
from frontend_tui.config import TUIConfig
from frontend_tui.widgets.modals import ZipDownloadModal
from frontend_tui.widgets.preview_bar import HostPreviewBar
from frontend_tui.widgets.tasks_panel import TasksRightPanel
from frontend_tui.widgets.tool_activity import ToolActivityCard


class FakeLangGraphService:
    """Deterministic async mock of `LangGraphService` for UI testing."""

    def __init__(self, *, slow: bool = False) -> None:
        self.slow = slow
        self.created_threads = 0
        self.cancelled_runs: list[tuple[str, str]] = []

    async def create_thread(self) -> str:
        self.created_threads += 1
        return f"thread-test-{self.created_threads:04d}"

    async def get_thread_values(self, _thread_id: str) -> ValuesSnapshotEvent:
        return ValuesSnapshotEvent()

    async def cancel_run(self, thread_id: str, run_id: str) -> None:
        self.cancelled_runs.append((thread_id, run_id))

    async def stream_message(self, thread_id: str, user_text: str) -> AsyncIterator[StreamEventUnion]:
        yield RunMetadataEvent(run_id="run-999", thread_id=thread_id)

        if self.slow:
            yield TokenChunkEvent(text_delta="Starting long task...", message_id="ai_slow")
            await asyncio.sleep(10.0)
            return

        yield TokenChunkEvent(text_delta="Designing ", message_id="ai_1")
        yield TokenChunkEvent(text_delta="your Pomodoro app...", message_id="ai_1")
        yield CustomStreamEvent(
            payload={"type": "preview_server", "stage": "starting", "port": 3000}
        )
        await asyncio.sleep(0.02)

        yield ValuesSnapshotEvent(
            messages=[
                {"id": "u_1", "type": "human", "content": user_text},
                {
                    "id": "ai_1",
                    "type": "ai",
                    "content": "Designing your Pomodoro app...",
                    "tool_calls": [
                        {
                            "id": "tc_design",
                            "name": "task",
                            "args": {"subagent_type": "designer", "description": "Create warm tactile palette"},
                        },
                        {
                            "id": "tc_build",
                            "name": "build_app",
                            "args": {},
                        },
                        {
                            "id": "tc_prev",
                            "name": "start_preview_server",
                            "args": {},
                        },
                    ],
                },
                {
                    "id": "t_design",
                    "type": "tool",
                    "name": "task",
                    "tool_call_id": "tc_design",
                    "content": "## Design Direction: Warm Studio",
                },
                {
                    "id": "t_build",
                    "type": "tool",
                    "name": "build_app",
                    "tool_call_id": "tc_build",
                    "content": json.dumps({"success": True, "errors": [], "warnings": []}),
                },
                {
                    "id": "t_prev",
                    "type": "tool",
                    "name": "start_preview_server",
                    "tool_call_id": "tc_prev",
                    "content": json.dumps(
                        {
                            "success": True,
                            "url": "http://localhost:3000",
                            "port": 3000,
                            "pid": 4242,
                        }
                    ),
                },
                {
                    "id": "ai_2",
                    "type": "ai",
                    "content": "Your Pomodoro app is live at **http://localhost:3000**!",
                },
            ],
            files={
                "/app/package.json": '{"name": "pomodoro-zen"}',
                "/app/src/App.tsx": "export function App() { return <div>25:00</div>; }",
            },
            todos=[
                {"id": "1", "content": "Establish design system", "status": "completed"},
                {"id": "2", "content": "Verify live preview", "status": "in_progress", "activeForm": "Serving on :3000"},
            ],
        )


async def test_tui_streams_chat_tools_tasks_preview_and_exports_zip(tmp_path: Path):
    cfg = TUIConfig(download_dir=tmp_path, registry_file=tmp_path / "previews.json")
    service = FakeLangGraphService()
    app = FrontendTUIApp(config=cfg, service=service)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()

        # Tasks right panel starts visible and toggles cleanly with Ctrl+T
        tasks_panel = app.query_one("#tasks-panel", TasksRightPanel)
        assert not tasks_panel.is_panel_collapsed
        await pilot.press("ctrl+t")
        await pilot.pause()
        assert tasks_panel.is_panel_collapsed
        await pilot.press("ctrl+t")
        await pilot.pause()
        assert not tasks_panel.is_panel_collapsed

        # Submit a prompt in chat input
        chat_input = app.query_one("#chat-input", Input)
        chat_input.value = "Build a minimalist pomodoro timer"
        await pilot.press("enter")

        # Wait for worker stream to finish
        for _ in range(30):
            await pilot.pause(0.03)
            if not app.is_loading and len(app.query(ToolActivityCard)) == 3:
                break

        # Verify 3 expandable tool cards mounted (designer task, build_app, start_preview_server)
        cards = list(app.query(ToolActivityCard))
        assert len(cards) == 3

        # Verify HostPreviewBar displays http://localhost:3000
        preview_bar = app.query_one("#preview-bar", HostPreviewBar)
        assert not preview_bar.has_class("hidden-bar")
        assert preview_bar.preview_state.url == "http://localhost:3000"

        # Verify Download ZIP button enabled with 2 files
        zip_btn = app.query_one("#btn-download-zip", Button)
        assert not zip_btn.disabled
        assert "(2)" in str(zip_btn.label)

        # Open ZipDownloadModal via Ctrl+E and confirm with Enter
        await pilot.press("ctrl+e")
        await pilot.pause()
        assert isinstance(app.screen, ZipDownloadModal)
        await pilot.press("enter")
        await pilot.pause()

        expected_zip = tmp_path / "pomodoro-zen.zip"
        assert expected_zip.is_file()
        with zipfile.ZipFile(expected_zip, "r") as zf:
            assert set(zf.namelist()) == {"package.json", "src/App.tsx"}


async def test_tui_stop_stream_cancels_active_run_and_new_thread_resets(tmp_path: Path):
    cfg = TUIConfig(download_dir=tmp_path, registry_file=tmp_path / "previews.json")
    service = FakeLangGraphService(slow=True)
    app = FrontendTUIApp(config=cfg, service=service)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        chat_input = app.query_one("#chat-input", Input)
        chat_input.value = "Build something slow"
        await pilot.press("enter")

        for _ in range(20):
            await pilot.pause(0.02)
            if app.is_loading:
                break
        assert app.is_loading

        # Press Escape to stop active run
        await pilot.press("escape")
        await pilot.pause(0.05)
        assert not app.is_loading
        assert ("thread-test-0001", "run-999") in service.cancelled_runs

        # Start new thread via Ctrl+N
        await pilot.press("ctrl+n")
        await pilot.pause(0.05)
        assert app.active_thread_id == "thread-test-0002"

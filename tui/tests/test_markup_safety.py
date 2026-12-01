"""Regression tests ensuring untrusted dynamic content never triggers Rich/Textual MarkupError."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from textual.widgets import Static

from frontend_tui.app import FrontendTUIApp
from frontend_tui.client import (
    CustomStreamEvent,
    RunMetadataEvent,
    StreamErrorEvent,
    StreamEventUnion,
    TokenChunkEvent,
    ValuesSnapshotEvent,
)
from frontend_tui.config import TUIConfig
from frontend_tui.state import PreviewState
from frontend_tui.widgets.message_widgets import UserBubble
from frontend_tui.widgets.modals import HelpModal, InterruptModal, PreviewLogsModal
from frontend_tui.widgets.preview_bar import HostPreviewBar
from frontend_tui.widgets.tasks_panel import TasksRightPanel
from frontend_tui.widgets.tool_activity import ToolActivityCard

REQUIRED_TEST_CASES = [
    "http://localhost:3000",
    "[http://localhost:3000]",
    "[/]",
    "[bold]Hello[/bold]",
    "Normal text",
    "path/to/[my-file].tsx",
    "Error: Expected markup value",
    "const url = 'http://localhost:3000';",
    "Markdown: **bold** and [link](https://example.com)",
]

ADVERSARIAL_CASES = [
    *REQUIRED_TEST_CASES,
    "path/to/[MyComponent].tsx",
    "[Vite] Internal server error in src/[Slug]/page.tsx",
    "[URL=http://localhost:3000]",
    "Expected markup value (found '://localhost:3000]http://localhost:3000[/]').",
    "truncated closing tag [/",
    "[$unknown_var] progress [50%]",
]


class AdversarialStreamService:
    """Streams adversarial markup-like payloads across tokens, tools, todos, preview, and errors."""

    def __init__(self, payload_text: str) -> None:
        self.payload_text = payload_text

    async def create_thread(self) -> str:
        return "[Thread]-01a2323f"

    async def get_thread_values(self, _thread_id: str) -> ValuesSnapshotEvent:
        return ValuesSnapshotEvent()

    async def cancel_run(self, _thread_id: str, _run_id: str) -> None:
        return None

    async def stream_message(self, thread_id: str, user_text: str) -> AsyncIterator[StreamEventUnion]:
        yield RunMetadataEvent(run_id="run-markup-test", thread_id=thread_id)
        # Stream chunks including split brackets & original error triggers
        yield TokenChunkEvent(text_delta="Streaming: ", message_id="ai_stream")
        yield TokenChunkEvent(text_delta=self.payload_text, message_id="ai_stream")
        yield TokenChunkEvent(
            text_delta="",
            namespace="tools:1",
            agent_name="[Designer]",
            tool_call_name=f"tool_{self.payload_text[:10]}",
        )
        yield CustomStreamEvent(
            payload={
                "type": "preview_server",
                "stage": "ready",
                "url": "http://localhost:3000",
                "port": 3000,
            }
        )
        yield ValuesSnapshotEvent(
            messages=[
                {"id": "u_1", "type": "human", "content": user_text},
                {
                    "id": "ai_stream",
                    "type": "ai",
                    "content": f"Response containing {self.payload_text}",
                    "tool_calls": [
                        {
                            "id": "tc_write",
                            "name": "write_file",
                            "args": {
                                "file_path": f"/app/src/[MyPage]/{self.payload_text[:12]}.tsx",
                                "content": "const x = arr[0]; // [/] [bold]Hello[/bold]\nconst u = 'http://localhost:3000';",
                            },
                        },
                        {
                            "id": "tc_build",
                            "name": "build_app",
                            "args": {},
                        },
                        {
                            "id": "tc_preview",
                            "name": "start_preview_server",
                            "args": {},
                        },
                        {
                            "id": "tc_generic",
                            "name": "grep",
                            "args": {"pattern": self.payload_text},
                        },
                    ],
                },
                {
                    "id": "t_write",
                    "type": "tool",
                    "name": "write_file",
                    "tool_call_id": "tc_write",
                    "content": f"Wrote file: {self.payload_text}",
                },
                {
                    "id": "t_build",
                    "type": "tool",
                    "name": "build_app",
                    "tool_call_id": "tc_build",
                    "content": json.dumps(
                        {
                            "success": False,
                            "errors": [self.payload_text, "[Vite] Rollup error [/]"],
                            "warnings": [f"Warn: {self.payload_text}"],
                            "build_output": f"Output line: {self.payload_text}",
                        }
                    ),
                },
                {
                    "id": "t_preview",
                    "type": "tool",
                    "name": "start_preview_server",
                    "tool_call_id": "tc_preview",
                    "content": json.dumps(
                        {
                            "success": True,
                            "url": "http://localhost:3000",
                            "port": 3000,
                            "pid": 1234,
                            "workspace_dir": "/tmp/[workspace]/app",
                            "errors": [self.payload_text],
                            "recent_logs": [f"[Vite] ready at http://localhost:3000 — {self.payload_text}"],
                        }
                    ),
                },
                {
                    "id": "t_generic",
                    "type": "tool",
                    "name": "grep",
                    "tool_call_id": "tc_generic",
                    "content": self.payload_text,
                },
            ],
            files={"/app/package.json": '{"name": "markup-safe-app"}'},
            todos=[
                {"id": "1", "content": self.payload_text, "status": "in_progress", "activeForm": self.payload_text},
                {"id": "2", "content": f"Pending {self.payload_text}", "status": "pending"},
                {"id": "3", "content": f"Done {self.payload_text}", "status": "completed"},
            ],
        )
        # Also emit a stream error containing the payload to verify toast notification safety
        yield StreamErrorEvent(message=f"Simulated error: {self.payload_text}")


@pytest.mark.parametrize("sample", ADVERSARIAL_CASES)
async def test_all_dynamic_surfaces_render_without_markup_error(sample: str, tmp_path: Path):
    cfg = TUIConfig(download_dir=tmp_path, registry_file=tmp_path / "previews.json")
    service = AdversarialStreamService(sample)
    app = FrontendTUIApp(config=cfg, service=service)

    async with app.run_test(size=(120, 42)) as pilot:
        await pilot.pause()

        # Trigger user prompt + full streaming cycle
        app._send_and_stream(sample)
        for _ in range(30):
            await pilot.pause(0.02)
            if not app.is_loading and len(app.query(ToolActivityCard)) == 4:
                break

        # 1. Verify UserBubble displays exact literal characters (no stripped tags, no double escaping)
        user_bubble = app.query_one(UserBubble)
        user_text_static = user_bubble.query_one(".user-bubble-text", Static)
        assert str(user_text_static._Static__content) == sample  # type: ignore[attr-defined]

        # 2. Expand every ToolActivityCard to ensure interior bodies render cleanly
        for card in app.query(ToolActivityCard):
            card.collapsed = False
        await pilot.pause()

        # 3. Verify TasksRightPanel contains literal square brackets when present in sample
        tasks_panel = app.query_one("#tasks-panel", TasksRightPanel)
        tasks_body = tasks_panel.query_one("#tasks-body", Static)
        rendered_tasks_plain = tasks_body._Static__content.plain  # type: ignore[attr-defined]
        assert sample in rendered_tasks_plain

        # 4. Direct toast notification with arbitrary error text must never raise MarkupError
        app.notify(sample, severity="error")
        await pilot.pause()


async def test_preview_bar_url_is_clickable_and_immune_to_original_markup_errors(tmp_path: Path):
    """Regression test for:
    1) `Expected markup value (found '://localhost:3000]')`
    2) `MarkupError: auto closing tag ('[/]') has nothing to close`
    """
    cfg = TUIConfig(download_dir=tmp_path, registry_file=tmp_path / "previews.json")
    app = FrontendTUIApp(config=cfg, service=AdversarialStreamService("ok"))

    async with app.run_test(size=(120, 35)) as pilot:
        await pilot.pause()
        preview_bar = app.query_one("#preview-bar", HostPreviewBar)

        # Running state with localhost URL + error containing [/]
        preview_bar.update_preview(
            PreviewState(
                status="running",
                url="http://localhost:3000",
                port=3000,
                logs=["[Vite] server started at http://localhost:3000", "warn [/] [MyFile].tsx"],
                last_error="Expected markup value (found '://localhost:3000]http://localhost:3000[/]')",
            )
        )
        await pilot.pause()

        label = preview_bar.query_one("#preview-status-label", Static)
        content = label._Static__content  # type: ignore[attr-defined]
        assert "http://localhost:3000" in content.plain

        # Verify clickable link metadata/style is preserved on the URL span
        links = [
            sp.style.link
            for sp in content.spans
            if hasattr(sp.style, "link") and sp.style.link
        ]
        assert "http://localhost:3000" in links

        # Open PreviewLogsModal, InterruptModal, and HelpModal to verify modal rendering
        app.push_screen(PreviewLogsModal(preview_bar.preview_state))
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()

        app.push_screen(InterruptModal({"file": "path/to/[MyFile].tsx", "tag": "[/]"}))
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()

        app.push_screen(HelpModal())
        await pilot.pause()
        help_body = app.screen.query_one(".modal-scroll Static", Static)
        # Ensure `/download [path]` renders literal `[path]` while preserving intentional UI markup
        assert "/download [path]" in str(help_body.render())
        await pilot.press("escape")
        await pilot.pause()

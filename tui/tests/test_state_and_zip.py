"""Unit tests for TUI state normalization, tool matching, and `.zip` archive export."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from frontend_tui.state import (
    count_app_files,
    extract_message_text,
    extract_preview_from_messages,
    match_tool_calls_with_results,
    normalize_files,
    normalize_messages,
    normalize_todos,
)
from frontend_tui.zip_export import export_project_zip, resolve_project_archive_name


def test_extract_message_text_handles_all_formats():
    assert extract_message_text("plain string") == "plain string"
    assert extract_message_text([{"type": "text", "text": "Hello "}, {"type": "text", "text": "world"}]) == "Hello world"
    assert extract_message_text({"type": "text", "text": "single block"}) == "single block"
    assert extract_message_text(None) == ""


def test_normalize_files_and_app_file_count():
    raw = {
        "/app/package.json": '{"name": "aurora-studio"}',
        "/app/src/App.tsx": {"content": ["export function App() {", "  return <main />;", "}"]},
        "/memory/context.md": "persistent note",
        "/skills/frontend-design/SKILL.md": "read-only skill",
    }
    norm = normalize_files(raw)
    assert count_app_files(norm) == 2
    assert "return <main />;" in norm["/app/src/App.tsx"]


def test_match_tool_calls_with_results_detects_build_and_preview_statuses():
    raw_msgs = [
        {"id": "u1", "type": "human", "content": "Build app"},
        {
            "id": "a1",
            "type": "ai",
            "content": "Working on it",
            "tool_calls": [
                {"id": "tc1", "name": "build_app", "args": {}},
                {"id": "tc2", "name": "start_preview_server", "args": {}},
            ],
        },
        {
            "id": "t1",
            "type": "tool",
            "name": "build_app",
            "tool_call_id": "tc1",
            "content": json.dumps({"success": False, "errors": ["TS2304: Cannot find name 'x'."]}),
        },
        {
            "id": "t2",
            "type": "tool",
            "name": "start_preview_server",
            "tool_call_id": "tc2",
            "content": json.dumps({"success": True, "url": "http://localhost:3000", "port": 3000}),
        },
    ]
    msgs = normalize_messages(raw_msgs)
    activities = match_tool_calls_with_results(msgs, 1)
    assert len(activities) == 2
    assert activities[0].status == "error"
    assert activities[1].status == "success"

    preview = extract_preview_from_messages(msgs)
    assert preview is not None
    assert preview.status == "running"
    assert preview.url == "http://localhost:3000"


def test_normalize_todos_preserves_status_and_active_form():
    todos = normalize_todos(
        [
            {"id": "1", "content": "Consult designer", "status": "completed"},
            {"id": "2", "content": "Implement UI", "status": "in_progress", "activeForm": "Writing App.tsx"},
        ]
    )
    assert len(todos) == 2
    assert todos[1].active_form == "Writing App.tsx"


def test_resolve_archive_name_and_export_zip(tmp_path: Path):
    files = {
        "/app/package.json": '{"name": "Coffee Roastery Studio"}',
        "/app/index.html": "<html><head><title>Ignored Fallback</title></head></html>",
        "/app/src/App.tsx": "export default function App() { return <h1>Roastery</h1>; }",
        "/memory/notes.md": "secret memory",
        "/skills/frontend-design/SKILL.md": "skill content",
        "/app/../../escape.txt": "blocked traversal",
    }

    slug = resolve_project_archive_name(files)
    assert slug == "coffee-roastery-studio"

    result = export_project_zip(files, tmp_path)
    assert result.archive_path == tmp_path / "coffee-roastery-studio.zip"
    assert result.file_count == 3
    assert result.archive_path.is_file()

    with zipfile.ZipFile(result.archive_path, "r") as zf:
        names = set(zf.namelist())
        assert names == {"package.json", "index.html", "src/App.tsx"}
        assert "Roastery" in zf.read("src/App.tsx").decode("utf-8")


def test_export_zip_raises_when_no_app_files(tmp_path: Path):
    with pytest.raises(ValueError, match="No `/app/\\*` workspace files"):
        export_project_zip({"/memory/context.md": "only memory"}, tmp_path)

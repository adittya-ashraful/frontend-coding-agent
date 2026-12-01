"""Normalized state models, tool-call result matching, and host preview state helpers."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

RoleType = Literal["user", "assistant", "tool"]
ToolStatusType = Literal["pending", "running", "success", "error"]
TodoStatusType = Literal["pending", "in_progress", "completed"]


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class NormalizedMessage:
    id: str
    role: RoleType
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None


@dataclass
class ToolActivity:
    tool_call: ToolCall
    status: ToolStatusType = "pending"
    result: str | None = None
    subagent_stream_text: str = ""


@dataclass
class TodoItem:
    id: str
    content: str
    status: TodoStatusType = "pending"
    active_form: str | None = None


@dataclass
class PreviewState:
    status: Literal["idle", "syncing", "installing", "starting", "running", "error", "stopped"] = "idle"
    url: str | None = None
    port: int | None = None
    pid: int | None = None
    workspace_dir: str | None = None
    log_file: str | None = None
    logs: list[str] = field(default_factory=list)
    last_error: str | None = None


def extract_message_text(content: Any) -> str:
    """Extract readable text from any LangChain/Anthropic/OpenAI content payload."""
    if isinstance(content, str):
        return content
    if content is None:
        return ""
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                btype = block.get("type", "text")
                if btype in ("text", "output_text") and isinstance(block.get("text"), str):
                    parts.append(block["text"])
        return "".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return str(content)


def normalize_message(raw: dict[str, Any], idx: int = 0) -> NormalizedMessage:
    """Convert raw LangGraph message dict into `NormalizedMessage`."""
    msg_type = str(raw.get("type") or "")
    raw_role = str(raw.get("role") or "")
    role: RoleType = "assistant"
    if msg_type == "human" or raw_role in ("user", "human"):
        role = "user"
    elif msg_type == "tool" or raw_role == "tool":
        role = "tool"

    tool_calls: list[ToolCall] = []
    raw_tcs = raw.get("tool_calls")
    if isinstance(raw_tcs, list):
        for tc_idx, tc in enumerate(raw_tcs):
            if not isinstance(tc, dict):
                continue
            tc_args = tc.get("args")
            if isinstance(tc_args, str):
                try:
                    tc_args = json.loads(tc_args)
                except Exception:
                    tc_args = {"raw": tc_args}
            if not isinstance(tc_args, dict):
                tc_args = {}
            tool_calls.append(
                ToolCall(
                    id=str(tc.get("id") or f"tc_{idx}_{tc_idx}"),
                    name=str(tc.get("name") or "tool"),
                    args=tc_args,
                )
            )

    return NormalizedMessage(
        id=str(raw.get("id") or f"msg_{idx}"),
        role=role,
        content=extract_message_text(raw.get("content")),
        tool_calls=tool_calls,
        tool_call_id=str(raw["tool_call_id"]) if raw.get("tool_call_id") else None,
        tool_name=str(raw["name"]) if raw.get("name") else None,
    )


def normalize_messages(raw_messages: list[Any]) -> list[NormalizedMessage]:
    out: list[NormalizedMessage] = []
    for idx, item in enumerate(raw_messages):
        if isinstance(item, dict):
            msg_type = item.get("type") or item.get("role")
            if msg_type == "system":
                continue
            out.append(normalize_message(item, idx))
    return out


def normalize_file_content(raw_content: Any) -> str:
    """Normalize LangGraph file entries (`str` | `{'content': str | list[str]}`)."""
    if isinstance(raw_content, str):
        return raw_content
    if raw_content is None:
        return ""
    if isinstance(raw_content, dict) and "content" in raw_content:
        inner = raw_content["content"]
        if isinstance(inner, list):
            return "\n".join(str(line) for line in inner)
        if isinstance(inner, str):
            return inner
        return str(inner or "")
    return str(raw_content)


def normalize_files(raw_files: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(raw_files, dict):
        return {}
    return {str(path): normalize_file_content(val) for path, val in raw_files.items()}


def count_app_files(files: dict[str, str]) -> int:
    """Count `/app/*` workspace files, excluding `/memory/*` and `/skills/*`."""
    return sum(
        1
        for p in files
        if not p.startswith(("/memory/", "memory/", "/skills/", "skills/"))
    )


def normalize_todos(raw_todos: list[Any] | None) -> list[TodoItem]:
    if not isinstance(raw_todos, list):
        return []
    items: list[TodoItem] = []
    for idx, t in enumerate(raw_todos):
        if not isinstance(t, dict):
            continue
        content = str(t.get("content") or t.get("task") or "").strip()
        if not content:
            continue
        raw_status = str(t.get("status") or ("completed" if t.get("completed") else "pending"))
        status: TodoStatusType = (
            raw_status if raw_status in ("pending", "in_progress", "completed") else "pending"  # type: ignore[assignment]
        )
        active_form = str(t["activeForm"]) if t.get("activeForm") else (
            str(t["active_form"]) if t.get("active_form") else None
        )
        items.append(
            TodoItem(
                id=str(t.get("id") or f"todo_{idx}"),
                content=content,
                status=status,
                active_form=active_form,
            )
        )
    return items


def _detect_tool_result_error(tool_name: str, content: str) -> bool:
    stripped = content.strip()
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                if parsed.get("success") is False:
                    return True
                if parsed.get("error") and tool_name in ("web_search", "fetch_url", "http_request"):
                    return True
        except Exception:
            pass

    lower = stripped.lower()
    return (
        ("error:" in lower and "exception" in lower)
        or ("traceback" in lower)
        or (lower.startswith("error") and len(stripped) < 500)
    )


def match_tool_calls_with_results(
    messages: list[NormalizedMessage],
    current_index: int,
    *,
    is_streaming: bool = False,
) -> list[ToolActivity]:
    """Pair an assistant message's `tool_calls` with subsequent `tool` result messages."""
    if current_index < 0 or current_index >= len(messages):
        return []
    current = messages[current_index]
    if not current.tool_calls:
        return []

    result_map: dict[str, tuple[str, bool]] = {}
    has_newer_assistant = False

    for i in range(current_index + 1, len(messages)):
        msg = messages[i]
        if msg.role == "assistant":
            has_newer_assistant = True
            break
        if msg.role == "tool" and msg.tool_call_id:
            has_err = _detect_tool_result_error(msg.tool_name or "", msg.content)
            result_map[msg.tool_call_id] = (msg.content, has_err)

    activities: list[ToolActivity] = []
    for tc in current.tool_calls:
        found = result_map.get(tc.id)
        if found is not None:
            content, has_err = found
            status: ToolStatusType = "error" if has_err else "success"
            activities.append(ToolActivity(tool_call=tc, status=status, result=content))
        else:
            status = "running" if (is_streaming or result_map or has_newer_assistant) else "pending"
            activities.append(ToolActivity(tool_call=tc, status=status, result=None))
    return activities


def extract_preview_from_messages(messages: list[NormalizedMessage]) -> PreviewState | None:
    """Inspect recent tool results for `start_preview_server` / `stop_preview_server` state."""
    for msg in reversed(messages):
        if msg.role != "tool" or msg.tool_name not in (
            "start_preview_server",
            "stop_preview_server",
            "get_preview_status",
        ):
            continue
        try:
            data = json.loads(msg.content)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue

        if msg.tool_name == "stop_preview_server" or data.get("status") == "stopped":
            return PreviewState(status="stopped")

        if data.get("success") is True or data.get("running") is True:
            errors = data.get("errors") or []
            last_err = errors[0] if isinstance(errors, list) and errors else data.get("last_error")
            return PreviewState(
                status="running",
                url=data.get("url"),
                port=data.get("port"),
                pid=data.get("pid"),
                workspace_dir=data.get("workspace_dir"),
                logs=list(data.get("recent_logs") or []),
                last_error=last_err,
            )
        if data.get("success") is False:
            errors = data.get("errors") or []
            return PreviewState(
                status="error",
                logs=list(data.get("recent_logs") or []),
                last_error="\n".join(str(e) for e in errors) if errors else "Preview server failed to start.",
            )
    return None


def read_preview_registry(thread_id: str | None, registry_file: Path) -> PreviewState | None:
    """Read active host preview server info for `thread_id` from `~/.cache/.../previews.json`."""
    if not thread_id or not registry_file.is_file():
        return None
    safe_tid = "".join(c if (c.isalnum() or c in "_-") else "_" for c in thread_id.strip())[:64] or "default"
    try:
        data = json.loads(registry_file.read_text(encoding="utf-8"))
        entry = data.get(safe_tid) if isinstance(data, dict) else None
        if not isinstance(entry, dict):
            return None
        pid = int(entry.get("pid") or 0)
        if pid > 0:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return None
            except PermissionError:
                pass
        logs: list[str] = []
        log_path = Path(str(entry.get("log_file") or ""))
        if log_path.is_file():
            try:
                logs = log_path.read_text(encoding="utf-8").splitlines()[-80:]
            except OSError:
                pass
        return PreviewState(
            status="running",
            url=entry.get("url"),
            port=entry.get("port"),
            pid=pid or None,
            workspace_dir=entry.get("workspace_dir"),
            log_file=str(log_path) if log_path else None,
            logs=logs,
            last_error=entry.get("last_error"),
        )
    except Exception:
        return None

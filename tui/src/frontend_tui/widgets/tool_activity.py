"""Grouped expandable tool and sub-agent activity cards matching `ToolActivityGroup.tsx`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rich.syntax import Syntax
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.content import Content
from textual.style import Style
from textual.widgets import Collapsible, Markdown, Static

from frontend_tui.state import ToolActivity

SUBAGENT_STYLES: dict[str, tuple[str, str, str]] = {
    "designer": ("🎨", "Designer", "#f472b6"),
    "image-researcher": ("🖼", "Image Researcher", "#22d3ee"),
    "developer": ("💻", "Developer", "#34d399"),
    "researcher": ("🔎", "Researcher", "#60a5fa"),
}

TOOL_STYLES: dict[str, tuple[str, str, str]] = {
    "write_file": ("📄", "Writing", "#34d399"),
    "edit_file": ("✏️", "Editing", "#fbbf24"),
    "read_file": ("👁", "Reading", "#38bdf8"),
    "delete": ("🗑", "Deleting", "#f87171"),
    "write_todos": ("🗒", "Tasks", "#a78bfa"),
    "task": ("🤖", "Sub-Agent", "#fb7185"),
    "web_search": ("🔍", "Searching", "#22d3ee"),
    "fetch_url": ("🌐", "Fetching", "#2dd4bf"),
    "http_request": ("📡", "HTTP Request", "#60a5fa"),
    "ls": ("📁", "Listing", "#fb923c"),
    "glob": ("🧭", "Finding", "#818cf8"),
    "grep": ("🔎", "Grep", "#c084fc"),
    "build_app": ("🔨", "Building App", "#a3e635"),
    "start_preview_server": ("🚀", "Host Preview", "#34d399"),
    "stop_preview_server": ("⏹", "Stop Preview", "#9ca3af"),
    "get_preview_status": ("📊", "Preview Status", "#38bdf8"),
}

EXT_TO_LEXER: dict[str, str] = {
    "tsx": "tsx",
    "ts": "typescript",
    "jsx": "jsx",
    "js": "javascript",
    "json": "json",
    "css": "css",
    "html": "html",
    "md": "markdown",
    "py": "python",
}


def _status_badge(status: str) -> tuple[str, str]:
    if status == "running":
        return ("●", "bold #38bdf8")
    if status == "success":
        return ("✓", "bold #34d399")
    if status == "error":
        return ("✗", "bold #f87171")
    return ("○", "#6b7280")


def _todo_counts(todos: list[Any]) -> tuple[int, int, int]:
    pending = running = done = 0
    for item in todos:
        if isinstance(item, dict):
            st = item.get("status")
            if st == "pending":
                pending += 1
            elif st == "in_progress":
                running += 1
            elif st == "completed":
                done += 1
    return pending, running, done


def _build_card_title(activity: ToolActivity) -> Content:
    """Build a styled `Content` title without parsing dynamic values as markup."""
    tc = activity.tool_call
    args = tc.args
    badge_sym, badge_style = _status_badge(activity.status)
    icon, label, color = TOOL_STYLES.get(tc.name, ("⚡", tc.name, "#60a5fa"))

    prefix: list[str | Content | tuple[str, str | Style]] = [
        (badge_sym, badge_style),
        f" {icon} ",
    ]

    if tc.name in ("write_file", "edit_file", "read_file", "delete"):
        file_path = str(args.get("file_path") or args.get("path") or "")
        name = Path(file_path).name if file_path else file_path
        parent = str(Path(file_path).parent) if file_path else ""
        return Content.assemble(
            *prefix,
            (label, f"bold {color}"),
            " ",
            (name, "bold #f9fafb"),
            " ",
            (parent, "#9ca3af"),
        )

    if tc.name == "write_todos" and isinstance(args.get("todos"), list):
        p, r, d = _todo_counts(args["todos"])
        summary = f"({r} active · {p} pending · {d} done)"
        return Content.assemble(
            *prefix,
            ("Tasks", f"bold {color}"),
            " ",
            (summary, "#9ca3af"),
        )

    if tc.name == "task":
        sub_type = str(args.get("subagent_type") or "")
        s_icon, s_label, s_color = SUBAGENT_STYLES.get(
            sub_type,
            ("🤖", sub_type or "Sub-Agent", "#fb7185"),
        )
        raw_desc = str(args.get("description") or "")
        desc = raw_desc.splitlines()[0] if raw_desc else ""
        if len(desc) > 56:
            desc = desc[:56] + "..."
        parts: list[str | Content | tuple[str, str | Style]] = [
            (badge_sym, badge_style),
            f" {s_icon} ",
            (s_label, f"bold {s_color}"),
        ]
        if desc:
            parts.append((f" — {desc}", "#9ca3af"))
        return Content.assemble(*parts)

    if tc.name == "build_app":
        parts = [*prefix, ("build_app", f"bold {color}")]
        if activity.result:
            try:
                parsed = json.loads(activity.result)
                if isinstance(parsed, dict) and "success" in parsed:
                    if parsed["success"]:
                        parts.append((" — Build Successful", "bold #34d399"))
                    else:
                        parts.append((" — Build Failed", "bold #f87171"))
            except Exception:
                pass
        return Content.assemble(*parts)

    if tc.name == "start_preview_server":
        parts = [*prefix, ("Host Preview", f"bold {color}")]
        if activity.result:
            try:
                parsed = json.loads(activity.result)
                if isinstance(parsed, dict):
                    if parsed.get("success") and parsed.get("url"):
                        url = str(parsed["url"])
                        mode_tag = "HMR synced" if parsed.get("reused_server") else "Live"
                        parts.append((f" — {url} ({mode_tag})", "bold #34d399"))
                    elif parsed.get("success") is False:
                        parts.append((" — Startup Failed", "bold #f87171"))
            except Exception:
                pass
        return Content.assemble(*parts)

    for key in ("query", "url", "pattern", "path"):
        if isinstance(args.get(key), str) and args[key]:
            val = args[key]
            snippet = val[:52] + ("..." if len(val) > 52 else "")
            return Content.assemble(
                *prefix,
                (label, f"bold {color}"),
                " ",
                (snippet, "#9ca3af"),
            )

    return Content.assemble(*prefix, (label, f"bold {color}"))


class ToolActivityCard(Collapsible):
    """Single collapsible tool call + result card."""

    def __init__(self, activity: ToolActivity, **kwargs) -> None:
        self._activity = activity
        title = _build_card_title(activity)
        # Auto-expand failed builds/previews so errors are immediately visible
        auto_open = activity.status == "error" and activity.tool_call.name in (
            "build_app",
            "start_preview_server",
        )
        super().__init__(title=title, collapsed=not auto_open, classes="tool-card", **kwargs)  # type: ignore[arg-type]

    def compose(self) -> ComposeResult:
        tc = self._activity.tool_call
        args = tc.args
        result = self._activity.result

        # 1. Sub-agent task: Markdown task prompt + Markdown result
        if tc.name == "task":
            desc = str(args.get("description") or "")
            if desc:
                yield Static("[bold #f472b6]TASK BRIEF[/]", classes="tool-section-header")
                yield Markdown(desc, classes="tool-markdown")
            if result:
                yield Static("[bold #34d399]SUB-AGENT OUTPUT[/]", classes="tool-section-header")
                yield Markdown(result, classes="tool-markdown")
            elif self._activity.subagent_stream_text:
                yield Static("[bold #38bdf8]LIVE SUB-AGENT STREAM[/]", classes="tool-section-header")
                yield Markdown(self._activity.subagent_stream_text, classes="tool-markdown")
            return

        # 2. Todo list update
        if tc.name == "write_todos" and isinstance(args.get("todos"), list):
            todo_lines: list[Content] = []
            for item in args["todos"]:
                if not isinstance(item, dict):
                    continue
                st = str(item.get("status") or "pending")
                raw_content = str(item.get("content") or "")
                if st == "in_progress":
                    todo_lines.append(
                        Content.assemble(("◐ ", "bold #38bdf8"), (raw_content, "#f9fafb"))
                    )
                elif st == "completed":
                    todo_lines.append(
                        Content.assemble(("✓ ", "bold #34d399"), (raw_content, "strike #6b7280"))
                    )
                else:
                    todo_lines.append(Content.styled(f"○ {raw_content}", "#9ca3af"))
            body = Content("\n").join(todo_lines) if todo_lines else Content.styled("No tasks", "dim")
            yield Static(body, classes="tool-pre")
            return

        # 3. File write / edit syntax-highlighted snippet
        if tc.name in ("write_file", "edit_file"):
            file_path = str(args.get("file_path") or args.get("path") or "")
            ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else "text"
            lexer = EXT_TO_LEXER.get(ext, "text")
            code_body = str(args.get("content") or args.get("new_string") or "")
            if code_body:
                lines = code_body.splitlines()
                preview_code = "\n".join(lines[:60])
                if len(lines) > 60:
                    preview_code += f"\n// ... ({len(lines) - 60} more lines)"
                yield Static(
                    Syntax(preview_code, lexer, theme="monokai", line_numbers=True, word_wrap=True),
                    classes="tool-syntax",
                )
            if result:
                yield Static(result[:400], markup=False, classes="tool-pre")
            return

        # 4. Build verification structured output
        if tc.name == "build_app" and result:
            try:
                parsed = json.loads(result)
                if isinstance(parsed, dict) and "success" in parsed:
                    ok = bool(parsed.get("success"))
                    status_line = (
                        "[bold #34d399]✓ Compilation & bundle succeeded[/]"
                        if ok
                        else "[bold #f87171]✗ Compilation failed[/]"
                    )
                    yield Static(status_line, classes="tool-section-header")
                    errs = parsed.get("errors") or []
                    if errs:
                        err_text = "\n".join(f"• {e}" for e in errs[:15])
                        yield Static(Content.styled(err_text, "#fca5a5"), classes="tool-pre")
                    warns = parsed.get("warnings") or []
                    if warns:
                        warn_text = "\n".join(f"⚠ {w}" for w in warns[:5])
                        yield Static(Content.styled(warn_text, "#fcd34d"), classes="tool-pre")
                    build_out = str(parsed.get("build_output") or "").strip()
                    if build_out:
                        tail = "\n".join(build_out.splitlines()[-20:])
                        yield Static(Content.styled(tail, "#9ca3af"), classes="tool-pre")
                    return
            except Exception:
                pass

        # 5. Host preview server structured output
        if tc.name in ("start_preview_server", "get_preview_status", "stop_preview_server") and result:
            try:
                parsed = json.loads(result)
                if isinstance(parsed, dict):
                    rows: list[Content] = []
                    if parsed.get("url"):
                        url = str(parsed["url"])
                        link_style = Style.parse("bold underline #60a5fa") + Style(link=url)
                        rows.append(
                            Content.assemble(
                                ("Preview URL: ", "bold #34d399"),
                                Content.styled(url, link_style),
                            )
                        )
                    if parsed.get("port"):
                        rows.append(
                            Content.assemble(
                                ("Port: ", "#9ca3af"),
                                str(parsed["port"]),
                                ("   PID: ", "#9ca3af"),
                                str(parsed.get("pid") or "-"),
                            )
                        )
                    if parsed.get("workspace_dir"):
                        rows.append(
                            Content.assemble(
                                ("Workspace: ", "#9ca3af"),
                                str(parsed["workspace_dir"]),
                            )
                        )
                    for err in parsed.get("errors") or []:
                        rows.append(
                            Content.assemble(
                                ("Error: ", "bold #f87171"),
                                (str(err), "#fca5a5"),
                            )
                        )
                    logs = parsed.get("recent_logs") or []
                    if logs:
                        tail = "\n".join(str(ln) for ln in logs[-12:])
                        rows.append(
                            Content.assemble(
                                ("\nRecent Vite Logs:\n", "dim"),
                                (tail, "#9ca3af"),
                            )
                        )
                    if rows:
                        yield Static(Content("\n").join(rows), classes="tool-pre")
                    else:
                        yield Static(result, markup=False, classes="tool-pre")
                    return
            except Exception:
                pass

        # 6. Generic fallback for other tools (strict plain text)
        if result:
            snippet = result[:800] + (f"\n... [{len(result) // 1024} KB]" if len(result) > 800 else "")
            yield Static(snippet, markup=False, classes="tool-pre")
        elif args:
            pretty = json.dumps(args, indent=2, ensure_ascii=False)
            snippet = pretty[:600] + ("..." if len(pretty) > 600 else "")
            yield Static(snippet, markup=False, classes="tool-pre")


class ToolActivityGroupWidget(Vertical):
    """Vertical group of `ToolActivityCard` items attached to an assistant turn."""

    def __init__(self, activities: list[ToolActivity], **kwargs) -> None:
        super().__init__(classes="tool-activity-group", **kwargs)
        self._activities = activities

    def compose(self) -> ComposeResult:
        for activity in self._activities:
            yield ToolActivityCard(activity)

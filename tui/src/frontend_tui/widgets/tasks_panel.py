"""Collapsible Tasks / Todos right panel matching `TodoList.tsx` & `TodoSection.tsx`."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.content import Content
from textual.widgets import Static

from frontend_tui.state import TodoItem


def _render_progress_bar(completed: int, total: int, width: int = 24) -> Content:
    if total <= 0:
        return Content("")
    pct = round((completed / total) * 100)
    filled = round((completed / total) * width)
    empty = max(0, width - filled)
    return Content.assemble(
        ("PROGRESS", "bold #9ca3af"),
        "  ",
        (f"{completed}/{total} ({pct}%)\n", "#e5e7eb"),
        ("█" * filled, "#8b5cf6"),
        ("░" * empty, "#374151"),
    )


class TasksRightPanel(Vertical):
    """Collapsible right-side panel displaying live agent todos and progress."""

    def __init__(self, *, initially_collapsed: bool = False, **kwargs) -> None:
        classes = "tasks-panel collapsed-panel" if initially_collapsed else "tasks-panel"
        super().__init__(classes=classes, **kwargs)
        self._todos: list[TodoItem] = []

    def compose(self) -> ComposeResult:
        yield Static("[bold #f3f4f6]Tasks[/] [#9ca3af](Ctrl+T)[/]", id="tasks-panel-header")
        yield Static("", id="tasks-progress-box")
        with VerticalScroll(id="tasks-scroll"):
            yield Static(Content.styled("✓ Clear — no tasks yet", "#6b7280"), id="tasks-body")

    def on_mount(self) -> None:
        self._refresh_view()

    @property
    def is_panel_collapsed(self) -> bool:
        return self.has_class("collapsed-panel")

    def toggle_panel(self) -> bool:
        """Toggle visibility and return the new `is_open` boolean."""
        if self.has_class("collapsed-panel"):
            self.remove_class("collapsed-panel")
            return True
        self.add_class("collapsed-panel")
        return False

    def update_todos(self, todos: list[TodoItem]) -> None:
        self._todos = list(todos)
        if self.is_mounted:
            self._refresh_view()

    def _refresh_view(self) -> None:
        progress_box = self.query_one("#tasks-progress-box", Static)
        body = self.query_one("#tasks-body", Static)

        total = len(self._todos)
        if total == 0:
            progress_box.update(Content(""))
            progress_box.display = False
            body.update(Content.styled("✓ Clear — no tasks yet", "#6b7280"))
            return

        in_progress = [t for t in self._todos if t.status == "in_progress"]
        pending = [t for t in self._todos if t.status == "pending"]
        completed = [t for t in self._todos if t.status == "completed"]

        progress_box.display = True
        progress_box.update(_render_progress_bar(len(completed), total))

        sections: list[Content] = []

        if in_progress:
            lines: list[Content] = [
                Content.styled(f"◐ IN PROGRESS ({len(in_progress)})", "bold #60a5fa")
            ]
            for t in in_progress:
                lines.append(
                    Content.assemble(
                        ("  • ", "bold #93c5fd"),
                        (t.content, "#f9fafb"),
                    )
                )
                if t.active_form:
                    lines.append(Content.styled(f"    ↳ {t.active_form}", "#60a5fa"))
            sections.append(Content("\n").join(lines))

        if pending:
            lines = [Content.styled(f"○ PENDING ({len(pending)})", "bold #9ca3af")]
            for t in pending:
                lines.append(Content.styled(f"  • {t.content}", "#9ca3af"))
            sections.append(Content("\n").join(lines))

        if completed:
            lines = [Content.styled(f"✓ COMPLETED ({len(completed)})", "bold #34d399")]
            for t in completed:
                lines.append(
                    Content.assemble(
                        ("  ✓ ", "#34d399"),
                        (t.content, "strike #6b7280"),
                    )
                )
            sections.append(Content("\n").join(lines))

        body.update(Content("\n\n").join(sections))

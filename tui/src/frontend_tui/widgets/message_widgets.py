"""Chat message bubbles and live thinking/streaming indicators."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.content import Content
from textual.widgets import Markdown, Static


class UserBubble(Vertical):
    """Distinct user prompt card in the chat stream."""

    def __init__(self, text: str, **kwargs) -> None:
        super().__init__(classes="user-bubble-row", **kwargs)
        self._text = text

    def compose(self) -> ComposeResult:
        with Vertical(classes="user-bubble"):
            yield Static("[bold #c4b5fd]You[/]", classes="bubble-author")
            # Treat dynamic user input strictly as plain text (never parsed as Rich/Textual markup)
            yield Static(self._text, markup=False, classes="user-bubble-text")


class AssistantBubble(Vertical):
    """Markdown-rendered assistant response card supporting incremental token updates."""

    def __init__(self, text: str = "", *, streaming: bool = False, **kwargs) -> None:
        classes = "ai-bubble streaming-bubble" if streaming else "ai-bubble"
        super().__init__(classes=classes, **kwargs)
        self._text = text
        self._streaming = streaming
        self._md_widget: Markdown | None = None

    def compose(self) -> ComposeResult:
        label = (
            "[bold #f59e0b]✦ Agent (streaming...)[/]"
            if self._streaming
            else "[bold #a78bfa]✦ Coding Agent[/]"
        )
        yield Static(label, classes="bubble-author")
        self._md_widget = Markdown(self._text or "", classes="ai-markdown")
        yield self._md_widget

    def update_content(self, new_text: str) -> None:
        self._text = new_text
        if self._md_widget is not None:
            self._md_widget.update(new_text)


class ThinkingIndicator(Static):
    """Animated status indicator shown while the agent or a sub-agent is thinking/executing."""

    FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def __init__(self, label: str = "Exploring & planning...", **kwargs) -> None:
        super().__init__(classes="thinking-indicator", **kwargs)
        self._label = label
        self._frame_idx = 0

    def on_mount(self) -> None:
        self._refresh_text()
        self.set_interval(0.1, self._tick)

    def _tick(self) -> None:
        if not self.display:
            return
        self._frame_idx = (self._frame_idx + 1) % len(self.FRAMES)
        self._refresh_text()

    def set_label(self, label: str) -> None:
        self._label = label
        self._refresh_text()

    def _refresh_text(self) -> None:
        spinner = self.FRAMES[self._frame_idx]
        self.update(
            Content.assemble(
                (spinner, "bold #f59e0b"),
                " ",
                (self._label, "#e5e7eb"),
            )
        )

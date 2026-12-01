"""Async LangGraph SDK client wrapper supporting multi-mode SSE streaming & cancellation."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from langgraph_sdk import get_client

from frontend_tui.state import extract_message_text


@dataclass
class RunMetadataEvent:
    run_id: str
    thread_id: str


@dataclass
class TokenChunkEvent:
    text_delta: str = ""
    message_id: str | None = None
    namespace: str | None = None
    agent_name: str | None = None
    tool_call_name: str | None = None


@dataclass
class ValuesSnapshotEvent:
    messages: list[dict[str, Any]] = field(default_factory=list)
    files: dict[str, Any] = field(default_factory=dict)
    todos: list[dict[str, Any]] = field(default_factory=list)
    interrupt: Any = None


@dataclass
class CustomStreamEvent:
    payload: dict[str, Any]


@dataclass
class StreamErrorEvent:
    message: str


StreamEventUnion = (
    RunMetadataEvent
    | TokenChunkEvent
    | ValuesSnapshotEvent
    | CustomStreamEvent
    | StreamErrorEvent
)


class LangGraphService:
    """Manages threads, streaming runs, interrupts, and cancellation via `langgraph-sdk`."""

    def __init__(
        self,
        *,
        api_url: str,
        assistant_id: str = "frontend",
        api_key: str | None = None,
    ) -> None:
        self.api_url = api_url
        self.assistant_id = assistant_id
        self.api_key = api_key
        headers = {"X-Api-Key": api_key} if api_key else None
        self._client = get_client(url=api_url, headers=headers)

    async def create_thread(self) -> str:
        thread = await self._client.threads.create()
        return str(thread["thread_id"])

    async def get_thread_values(self, thread_id: str) -> ValuesSnapshotEvent:
        state = await self._client.threads.get_state(thread_id)
        values = state.get("values") if isinstance(state, dict) else {}
        if not isinstance(values, dict):
            values = {}
        tasks = state.get("tasks") if isinstance(state, dict) else []
        interrupt_val = None
        if isinstance(tasks, list):
            for task in tasks:
                if isinstance(task, dict) and task.get("interrupts"):
                    interrupt_val = task["interrupts"][0]
                    break
        return ValuesSnapshotEvent(
            messages=list(values.get("messages") or []),
            files=dict(values.get("files") or {}),
            todos=list(values.get("todos") or []),
            interrupt=interrupt_val,
        )

    async def cancel_run(self, thread_id: str, run_id: str) -> None:
        await self._client.runs.cancel(thread_id, run_id)

    async def stream_message(
        self,
        thread_id: str,
        user_text: str,
    ) -> AsyncIterator[StreamEventUnion]:
        human_msg = {
            "id": str(uuid.uuid4()),
            "type": "human",
            "content": user_text,
        }
        async for ev in self._stream_run(
            thread_id,
            input_payload={"messages": [human_msg]},
            command=None,
        ):
            yield ev

    async def resume_interrupt(
        self,
        thread_id: str,
        resume_value: Any,
    ) -> AsyncIterator[StreamEventUnion]:
        async for ev in self._stream_run(
            thread_id,
            input_payload=None,
            command={"resume": resume_value},
        ):
            yield ev

    async def resolve_interrupt(
        self,
        thread_id: str,
    ) -> AsyncIterator[StreamEventUnion]:
        async for ev in self._stream_run(
            thread_id,
            input_payload=None,
            command={"goto": "__end__", "update": None},
        ):
            yield ev

    async def _stream_run(
        self,
        thread_id: str,
        *,
        input_payload: dict[str, Any] | None,
        command: dict[str, Any] | None,
    ) -> AsyncIterator[StreamEventUnion]:
        try:
            stream = self._client.runs.stream(
                thread_id,
                self.assistant_id,
                input=input_payload,
                command=command,
                stream_mode=["values", "messages-tuple", "updates", "custom"],
                stream_subgraphs=True,
                stream_resumable=True,
                config={"recursion_limit": 120},
            )
            async for part in stream:
                raw_event = str(getattr(part, "event", "") or "")
                data = getattr(part, "data", None)

                # Separate optional subgraph namespace suffix (`messages|tools:...`)
                base_event, _, namespace = raw_event.partition("|")
                ns = namespace or None

                if base_event == "metadata" and isinstance(data, dict):
                    run_id = data.get("run_id")
                    if run_id:
                        yield RunMetadataEvent(run_id=str(run_id), thread_id=thread_id)

                elif base_event == "messages" and isinstance(data, (list, tuple)) and len(data) >= 1:
                    chunk = data[0]
                    meta = data[1] if len(data) > 1 and isinstance(data[1], dict) else {}
                    if isinstance(chunk, dict):
                        msg_type = str(chunk.get("type") or "")
                        # Skip tool result chunks in token stream (values/updates carry full tool outputs)
                        if "tool" in msg_type.lower() and not chunk.get("tool_call_chunks"):
                            continue

                        tcs = chunk.get("tool_call_chunks") or []
                        tc_name: str | None = None
                        if isinstance(tcs, list):
                            for tc in tcs:
                                if isinstance(tc, dict) and tc.get("name"):
                                    tc_name = str(tc["name"])
                                    break

                        # Only emit text deltas when not streaming raw tool-call JSON args
                        text_delta = "" if tcs else extract_message_text(chunk.get("content"))
                        if text_delta or tc_name:
                            yield TokenChunkEvent(
                                text_delta=text_delta,
                                message_id=str(chunk["id"]) if chunk.get("id") else None,
                                namespace=ns,
                                agent_name=meta.get("lc_agent_name"),
                                tool_call_name=tc_name,
                            )

                elif base_event == "values" and ns is None and isinstance(data, dict):
                    interrupt_data = data.get("__interrupt__")
                    yield ValuesSnapshotEvent(
                        messages=list(data.get("messages") or []),
                        files=dict(data.get("files") or {}),
                        todos=list(data.get("todos") or []),
                        interrupt=interrupt_data[0] if isinstance(interrupt_data, list) and interrupt_data else interrupt_data,
                    )

                elif base_event == "updates" and ns is None and isinstance(data, dict):
                    if "__interrupt__" in data:
                        intr = data["__interrupt__"]
                        yield ValuesSnapshotEvent(
                            interrupt=intr[0] if isinstance(intr, list) and intr else intr,
                        )

                elif base_event == "custom" and isinstance(data, dict):
                    yield CustomStreamEvent(payload=data)

                elif base_event == "error":
                    msg = data.get("message") if isinstance(data, dict) else str(data)
                    yield StreamErrorEvent(message=str(msg or "Unknown LangGraph streaming error"))

        except Exception as exc:
            yield StreamErrorEvent(message=f"{type(exc).__name__}: {exc}")

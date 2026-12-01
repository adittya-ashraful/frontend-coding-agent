"""Frontend Agent factory using DeepAgents 0.7+ CompositeBackend."""

from __future__ import annotations

import os
from pathlib import Path

from deepagents import create_deep_agent
from deepagents.backends import (
    CompositeBackend,
    FilesystemBackend,
    StateBackend,
    StoreBackend,
)
from deepagents.middleware.filesystem import FilesystemMiddleware
from deepagents.middleware.permissions import FilesystemPermission
from dotenv import load_dotenv
from langchain.agents.middleware import TodoListMiddleware
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langgraph.store.base import BaseStore

from src.prompts import SYSTEM_PROMPT
from src.subagents import SUBAGENTS
from src.tools import (
    build_app,
    fetch_url,
    get_preview_status,
    http_request,
    start_preview_server,
    stop_preview_server,
    web_search,
)

SKILLS_DIR = (Path(__file__).parent.parent / "skills").resolve()
ASSISTANT_ID = "frontend-agent"

FILESYSTEM_TOOLS = [
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
]


def resolve_model(model_spec: str | None = None) -> BaseChatModel:
    """Initialize a chat model supporting Anthropic, DeepSeek, OpenAI, and Google Gemini.

    Resolution order when `MODEL` is not explicitly configured:
    1. `ANTHROPIC_API_KEY` -> `anthropic:claude-sonnet-4-5-20250929`
    2. `DEEPSEEK_API_KEY`  -> `deepseek:deepseek-chat`
    3. `OPENAI_API_KEY`    -> `openai:gpt-4o`
    4. `GOOGLE_API_KEY` / `GEMINI_API_KEY` -> `google_genai:gemini-2.5-pro`
    5. Fallback default    -> `anthropic:claude-sonnet-4-5-20250929`
    """
    load_dotenv()
    spec = (model_spec or os.environ.get("MODEL", "")).strip()

    if not spec:
        if os.environ.get("ANTHROPIC_API_KEY", "").strip():
            spec = "anthropic:claude-sonnet-4-5-20250929"
        elif os.environ.get("DEEPSEEK_API_KEY", "").strip():
            spec = "deepseek:deepseek-chat"
        elif os.environ.get("OPENAI_API_KEY", "").strip():
            spec = "openai:gpt-4o"
        elif os.environ.get("GOOGLE_API_KEY", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip():
            spec = "google_genai:gemini-2.5-pro"
        else:
            spec = "anthropic:claude-sonnet-4-5-20250929"

    # Normalize bare model names without a provider prefix
    if ":" not in spec:
        if spec.startswith("claude"):
            spec = f"anthropic:{spec}"
        elif spec.startswith("deepseek"):
            spec = f"deepseek:{spec}"
        elif spec.startswith(("gpt-", "o1", "o3", "o4")):
            spec = f"openai:{spec}"
        elif spec.startswith("gemini"):
            spec = f"google_genai:{spec}"
        else:
            spec = f"anthropic:{spec}"

    provider = spec.split(":", 1)[0].lower()
    # DeepSeek chat models enforce an 8192 max_tokens ceiling
    default_max_tokens = 8192 if provider == "deepseek" else 16384
    max_tokens = int(os.environ.get("MODEL_MAX_Tokens") or os.environ.get("MODEL_MAX_TOKENS") or default_max_tokens)

    return init_chat_model(spec, max_tokens=max_tokens)


def create_composite_backend(*, store: BaseStore | None = None) -> CompositeBackend:
    """Create the multi-route CompositeBackend for the frontend agent.

    Routes:
    - `/skills/*` -> Read-only `FilesystemBackend` backed by `agent/skills/` on disk
    - `/memory/*` -> Persistent `StoreBackend` scoped to `(ASSISTANT_ID, "memory")`
    - Default (`/app/*` and all other paths) -> `StateBackend()` streamed live to the GUI
    """
    skills_backend = FilesystemBackend(root_dir=SKILLS_DIR, virtual_mode=True)
    memory_backend = StoreBackend(
        namespace=lambda _rt: (ASSISTANT_ID, "memory"),
        store=store,
    )
    return CompositeBackend(
        default=StateBackend(),
        routes={
            "/skills/": skills_backend,
            "/memory/": memory_backend,
        },
    )


def create_frontend_agent(
    *,
    model: BaseChatModel | str | None = None,
    store: BaseStore | None = None,
):
    """Construct the DeepAgents frontend coding graph."""
    resolved_model = resolve_model(model) if isinstance(model, str) or model is None else model
    backend = create_composite_backend(store=store)

    tools = [
        http_request,
        web_search,
        fetch_url,
        build_app,
        start_preview_server,
        stop_preview_server,
        get_preview_status,
    ]

    # Enforce read-only access on `/skills/**`
    permissions = [
        FilesystemPermission(operations=["write"], paths=["/skills/**"], mode="deny"),
    ]

    middleware = [
        FilesystemMiddleware(backend=backend, tools=FILESYSTEM_TOOLS),
        TodoListMiddleware(),
    ]

    kwargs = {}
    if store is not None:
        kwargs["store"] = store

    return create_deep_agent(
        model=resolved_model,
        system_prompt=SYSTEM_PROMPT,
        tools=tools,
        middleware=middleware,
        backend=backend,
        skills=["/skills/"],
        permissions=permissions,
        subagents=SUBAGENTS,
        **kwargs,
    )


# Entry point referenced by langgraph.json ("./src/agent.py:agent")
agent = create_frontend_agent()

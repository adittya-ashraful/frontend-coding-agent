"""Tests for CompositeBackend routing, multi-provider model resolution, subagents, and tool security."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from langgraph.store.memory import InMemoryStore

from src.agent import create_composite_backend, create_frontend_agent, resolve_model
from src.subagents import DESIGNER_SUBAGENT, IMAGE_RESEARCHER_SUBAGENT
from src.tools import _build_app_impl, _sanitized_build_env, _validate_public_url


def test_composite_backend_routes_skills_memory_and_state():
    store = InMemoryStore()
    backend = create_composite_backend(store=store)

    # /skills/ route reads real SKILL.md directories from disk
    ls_res = backend.ls("/skills/")
    assert ls_res.error is None
    skill_paths = {entry["path"] for entry in ls_res.entries}
    assert "/skills/frontend-design/" in skill_paths
    assert "/skills/component-patterns/" in skill_paths
    assert "/skills/state-management/" in skill_paths

    # /memory/ route persists into StoreBackend
    write_mem = backend.write("/memory/context.md", "# Project Notes\nMinimal brutalist theme")
    assert write_mem.error is None
    downloaded = backend.download_files(["/memory/context.md"])
    assert downloaded[0].error is None
    assert downloaded[0].content is not None
    assert "Minimal brutalist theme" in downloaded[0].content.decode("utf-8")


def test_agent_compiles_with_permissions_and_expected_tools(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-dummy")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("MODEL", raising=False)

    store = InMemoryStore()
    graph = create_frontend_agent(store=store)
    registered_tools = set(graph.nodes["tools"].bound.tools_by_name.keys())

    assert {
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "glob",
        "grep",
        "task",
        "write_todos",
        "build_app",
        "start_preview_server",
        "stop_preview_server",
        "get_preview_status",
        "web_search",
        "fetch_url",
        "http_request",
    }.issubset(registered_tools)
    # Non-sandbox CompositeBackend should not expose broken `execute` tool
    assert "execute" not in registered_tools


def test_resolve_model_supports_deepseek_and_anthropic(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("MODEL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-dummy")

    ds_model = resolve_model()
    assert "DeepSeek" in type(ds_model).__name__
    assert ds_model.max_tokens == 8192

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-dummy")
    ant_model = resolve_model("anthropic:claude-sonnet-4-5-20250929")
    assert "Anthropic" in type(ant_model).__name__


def test_subagents_have_expected_tools():
    assert DESIGNER_SUBAGENT["tools"] == []
    researcher_tool_names = {t.name for t in IMAGE_RESEARCHER_SUBAGENT["tools"]}
    assert researcher_tool_names == {"web_search", "fetch_url", "http_request"}


def test_ssrf_validation_blocks_local_and_private_targets():
    assert _validate_public_url("file:///etc/passwd") is not None
    assert _validate_public_url("http://localhost:2024/threads") is not None
    assert _validate_public_url("http://127.0.0.1:8080") is not None
    assert _validate_public_url("http://169.254.169.254/latest/meta-data/") is not None
    assert _validate_public_url("http://10.0.0.5/internal") is not None


def test_sanitized_build_env_strips_secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "super-secret-deepseek")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "super-secret-anthropic")
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")

    env = _sanitized_build_env()
    assert "DEEPSEEK_API_KEY" not in env
    assert "ANTHROPIC_API_KEY" not in env
    assert "DATABASE_URL" not in env
    assert env["CI"] == "true"


def test_build_app_blocks_path_traversal():
    fake_runtime = SimpleNamespace(
        state={
            "files": {
                "/app/../../escaped.txt": "malicious",
                "/app/package.json": '{"name": "x"}',
            }
        }
    )
    result = _build_app_impl(fake_runtime)  # type: ignore[arg-type]
    assert result["success"] is False
    assert any("Blocked unsafe file path" in err for err in result["errors"])

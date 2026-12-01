"""Tests for host workspace sync, sanitized dev env, port allocation, and preview server lifecycle."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from src.preview_manager import (
    PreviewServerManager,
    _is_pid_alive,
    mark_deps_installed,
    sanitized_dev_env,
    sync_workspace,
)


def _python_http_cmd_builder(workspace_dir: Path, host: str, port: int) -> list[str]:
    """Use Python's built-in http.server so lifecycle tests run fast without npm/network."""
    return [sys.executable, "-m", "http.server", str(port), "--bind", host, "--directory", str(workspace_dir)]


def test_sync_workspace_filters_routes_tracks_diffs_and_preserves_node_modules(tmp_path: Path):
    initial_files = {
        "/app/package.json": '{"name": "demo-app", "version": "0.1.0"}',
        "/app/index.html": "<!doctype html><html><body>Hello v1</body></html>",
        "/app/src/App.tsx": "export function App() { return <div>v1</div>; }",
        "/memory/context.md": "should not materialize",
        "/skills/frontend-design/SKILL.md": "should not materialize",
    }

    res1 = sync_workspace("thread-1", initial_files, workspaces_root=tmp_path)
    ws = res1.workspace_dir
    assert res1.total_files == 3
    assert res1.written_files == 3
    assert res1.deleted_files == 0
    assert res1.needs_install is True
    assert not (ws / "memory").exists()
    assert not (ws / "skills").exists()

    # Simulate installed node_modules
    fake_nm = ws / "node_modules" / "react"
    fake_nm.mkdir(parents=True)
    (fake_nm / "index.js").write_text("module.exports = {};", encoding="utf-8")
    mark_deps_installed(ws, res1.package_json_hash)

    html_mtime_before = (ws / "index.html").stat().st_mtime_ns
    time.sleep(0.02)

    # Second sync: modify App.tsx, delete nothing, keep index.html & package.json identical
    updated_files = {
        "/app/package.json": '{"name": "demo-app", "version": "0.1.0"}',
        "/app/index.html": "<!doctype html><html><body>Hello v1</body></html>",
        "/app/src/old.tsx": "temp",
    }
    res2 = sync_workspace("thread-1", updated_files, workspaces_root=tmp_path)
    assert res2.written_files == 1  # only src/old.tsx written
    assert res2.deleted_files == 1  # src/App.tsx deleted
    assert res2.needs_install is False  # package.json unchanged & node_modules exists
    assert not (ws / "src" / "App.tsx").exists()
    assert (ws / "src" / "old.tsx").is_file()
    assert (fake_nm / "index.js").is_file()  # node_modules untouched
    assert (ws / "index.html").stat().st_mtime_ns == html_mtime_before


def test_sync_workspace_blocks_path_traversal(tmp_path: Path):
    with pytest.raises(ValueError, match="Blocked unsafe file path"):
        sync_workspace(
            "thread-sec",
            {
                "/app/../../escape.txt": "bad",
                "/app/package.json": '{"name": "x"}',
            },
            workspaces_root=tmp_path,
        )


def test_sanitized_dev_env_strips_secrets_and_sets_development_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-ant")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-ds")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-oa")

    env = sanitized_dev_env()
    assert "ANTHROPIC_API_KEY" not in env
    assert "DEEPSEEK_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env
    assert env["NODE_ENV"] == "development"
    assert env["BROWSER"] == "none"


def test_preview_server_lifecycle_hmr_reuse_lru_and_cleanup(tmp_path: Path):
    registry_path = tmp_path / "previews.json"
    workspaces_dir = tmp_path / "workspaces"
    progress_events: list[dict] = []

    manager = PreviewServerManager(
        workspaces_root=workspaces_dir,
        registry_file=registry_path,
        host="127.0.0.1",
        port_start=3810,
        port_end=3825,
        max_servers=2,
        ready_timeout=8.0,
        command_builder=_python_http_cmd_builder,
        skip_npm_install=True,
    )

    try:
        files_v1 = {
            "/app/package.json": '{"name": "timer-app"}',
            "/app/index.html": "<h1>Timer v1</h1>",
        }
        start_res = manager.start_or_update(
            "thread-a",
            files_v1,
            on_progress=progress_events.append,
        )
        assert start_res["success"] is True
        assert start_res["url"].startswith("http://localhost:38")
        assert start_res["reused_server"] is False
        pid_a = start_res["pid"]
        port_a = start_res["port"]
        assert _is_pid_alive(pid_a)

        # Verify actual HTTP response from host server
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port_a}/index.html", timeout=2.0) as resp:
            body = resp.read().decode("utf-8")
        assert "Timer v1" in body

        # Verify registry written
        reg = json.loads(registry_path.read_text(encoding="utf-8"))
        assert "thread-a" in reg
        assert reg["thread-a"]["url"] == start_res["url"]

        # Incremental update on same thread reuses running server in-place
        files_v2 = {
            "/app/package.json": '{"name": "timer-app"}',
            "/app/index.html": "<h1>Timer v2</h1>",
        }
        reuse_res = manager.start_or_update("thread-a", files_v2)
        assert reuse_res["success"] is True
        assert reuse_res["reused_server"] is True
        assert reuse_res["port"] == port_a
        assert reuse_res["pid"] == pid_a

        with opener.open(f"http://127.0.0.1:{port_a}/index.html", timeout=2.0) as resp:
            assert "Timer v2" in resp.read().decode("utf-8")

        # Status check returns running=True
        st = manager.status("thread-a")
        assert st["running"] is True
        assert st["url"] == start_res["url"]

        # Start thread-b and thread-c -> max_servers=2 should evict oldest (thread-a)
        time.sleep(0.05)
        res_b = manager.start_or_update("thread-b", files_v1)
        assert res_b["success"] is True
        assert res_b["port"] != port_a

        time.sleep(0.05)
        res_c = manager.start_or_update("thread-c", files_v1)
        assert res_c["success"] is True

        # thread-a should now be stopped & evicted
        assert not _is_pid_alive(pid_a)
        assert manager.status("thread-a")["running"] is False
        assert manager.status("thread-b")["running"] is True
        assert manager.status("thread-c")["running"] is True

        # Explicit stop on thread-b
        stop_res = manager.stop("thread-b")
        assert stop_res["stopped"] is True
        assert not _is_pid_alive(res_b["pid"])

        stages = [ev["stage"] for ev in progress_events]
        assert "syncing" in stages
        assert "starting" in stages
        assert "ready" in stages
    finally:
        manager.stop_all()

"""Custom tools for the frontend agent with SSRF & build sandboxing guards."""

from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from langchain.tools import ToolRuntime
from langchain_core.tools import StructuredTool, tool
from markdownify import markdownify
from tavily import TavilyClient

from src.preview_manager import (
    DEFAULT_PREVIEW_MANAGER,
    NPM_CACHE_DIR,
    extract_state_file_text as _extract_state_file_text,
    install_dependencies,
    resolve_node_path as _resolve_node_path,
    sanitized_build_env as _sanitized_build_env,
    sanitized_install_env as _sanitized_install_env,
    sync_workspace,
)

MAX_FETCH_BYTES = 2 * 1024 * 1024  # 2 MB download cap
MAX_MARKDOWN_CHARS = 50_000  # Prevent context bloat from huge pages

_tavily_client: TavilyClient | None = None
_env_loaded = False


def _ensure_env() -> None:
    global _env_loaded
    if not _env_loaded:
        load_dotenv()
        _env_loaded = True


def _get_tavily_client() -> TavilyClient | None:
    """Lazily initialize Tavily client after loading environment variables."""
    global _tavily_client
    _ensure_env()
    if _tavily_client is not None:
        return _tavily_client
    api_key = os.environ.get("TAVILY_API_KEY", "").strip()
    if api_key:
        _tavily_client = TavilyClient(api_key=api_key)
    return _tavily_client


def _validate_public_url(url: str) -> str | None:
    """Validate URL scheme and reject loopback/private/link-local/metadata IPs.

    Returns None when safe, or an error string describing why the URL was blocked.
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return "Invalid URL format."

    if parsed.scheme not in ("http", "https"):
        return f"Blocked URL scheme '{parsed.scheme}'. Only http and https are allowed."

    hostname = parsed.hostname
    if not hostname:
        return "URL must include a valid hostname."

    lowered = hostname.lower()
    if lowered in {"localhost", "metadata.google.internal"} or lowered.endswith(".local"):
        return f"Requests to local/internal host '{hostname}' are blocked."

    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        return f"DNS resolution failed for '{hostname}': {exc}"

    for info in addr_infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return f"Blocked request to non-public IP address ({ip}) for host '{hostname}'."

    return None


@tool
def http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: str | dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """Make HTTP requests to public external APIs and web services.

    Args:
        url: Target HTTP/HTTPS URL (public endpoints only)
        method: HTTP method (GET, POST, PUT, DELETE, etc.)
        headers: Optional HTTP headers
        data: Optional request body data (string or JSON dict)
        params: Optional URL query parameters
        timeout: Request timeout in seconds (max 60)

    Returns:
        Dictionary with response status, headers, and content.
    """
    validation_error = _validate_public_url(url)
    if validation_error:
        return {
            "success": False,
            "status_code": 0,
            "headers": {},
            "content": validation_error,
            "url": url,
        }

    bounded_timeout = max(1, min(timeout, 60))
    try:
        kwargs: dict[str, Any] = {
            "url": url,
            "method": method.upper(),
            "timeout": bounded_timeout,
            "allow_redirects": False,
        }
        if headers:
            kwargs["headers"] = headers
        if params:
            kwargs["params"] = params
        if data is not None:
            if isinstance(data, dict):
                kwargs["json"] = data
            else:
                kwargs["data"] = data

        response = requests.request(**kwargs)
        try:
            content: Any = response.json()
        except Exception:
            content = response.text[:MAX_MARKDOWN_CHARS]

        return {
            "success": response.status_code < 400,
            "status_code": response.status_code,
            "headers": dict(response.headers),
            "content": content,
            "url": response.url,
        }
    except requests.exceptions.Timeout:
        return {
            "success": False,
            "status_code": 0,
            "headers": {},
            "content": f"Request timed out after {bounded_timeout} seconds",
            "url": url,
        }
    except requests.exceptions.RequestException as exc:
        return {
            "success": False,
            "status_code": 0,
            "headers": {},
            "content": f"Request error: {exc!s}",
            "url": url,
        }


@tool
def web_search(
    query: str,
    max_results: int = 5,
    topic: Literal["general", "news", "finance"] = "general",
    include_raw_content: bool = False,
) -> dict[str, Any]:
    """Search the web using Tavily for documentation, design references, and image URLs.

    Args:
        query: Specific search query
        max_results: Number of results to return (default: 5)
        topic: Search topic ("general", "news", or "finance")
        include_raw_content: Include full page content (uses more tokens)
    """
    client = _get_tavily_client()
    if client is None:
        return {
            "error": "Tavily API key not configured. Please set TAVILY_API_KEY in agent/.env.",
            "query": query,
        }

    try:
        return client.search(
            query,
            max_results=max(1, min(max_results, 10)),
            include_raw_content=include_raw_content,
            topic=topic,
        )
    except Exception as exc:
        return {"error": f"Web search error: {exc!s}", "query": query}


@tool
def fetch_url(url: str, timeout: int = 30) -> dict[str, Any]:
    """Fetch public web page content and convert HTML to clean Markdown.

    Args:
        url: Public HTTP/HTTPS URL to fetch
        timeout: Request timeout in seconds (default: 30)
    """
    validation_error = _validate_public_url(url)
    if validation_error:
        return {"success": False, "error": validation_error, "url": url}

    bounded_timeout = max(1, min(timeout, 60))
    try:
        with requests.get(
            url,
            timeout=bounded_timeout,
            stream=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; DeepAgents/1.0)"},
        ) as response:
            response.raise_for_status()
            chunks: list[bytes] = []
            downloaded = 0
            for chunk in response.iter_content(chunk_size=16_384):
                if not chunk:
                    continue
                downloaded += len(chunk)
                if downloaded > MAX_FETCH_BYTES:
                    break
                chunks.append(chunk)

            raw_html = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")

        markdown_content = markdownify(raw_html)
        truncated = len(markdown_content) > MAX_MARKDOWN_CHARS
        if truncated:
            markdown_content = markdown_content[:MAX_MARKDOWN_CHARS] + "\n\n...[truncated]"

        return {
            "success": True,
            "url": url,
            "markdown_content": markdown_content,
            "status_code": response.status_code,
            "content_length": len(markdown_content),
            "truncated": truncated,
        }
    except Exception as exc:
        return {"success": False, "error": f"Fetch URL error: {exc!s}", "url": url}


BUILD_APP_DESCRIPTION = """Build and verify the React + TypeScript + Vite application to check for compilation errors.

This tool automatically reads all `/app/*` files from the current agent state, writes them safely
to an isolated temporary workspace, installs dependencies (with lifecycle scripts disabled and
shared local cache enabled), and runs `npm run build` (`tsc && vite build`).

You do NOT need to pass file contents — it reads `/app/*` directly from state.

Returns:
    Dictionary containing:
    - success: Whether the build succeeded (boolean)
    - install_output: Tail of npm install output
    - build_output: Tail of npm run build output
    - errors: Extracted compiler/bundler error lines if build failed
    - warnings: Warning lines (up to 10)

ALWAYS call `build_app()` after creating or modifying application code and fix any errors before finishing."""


def _extract_thread_id(runtime: Any) -> str | None:
    """Extract `thread_id` from LangGraph ToolRuntime config when available."""
    config = getattr(runtime, "config", None)
    if isinstance(config, dict):
        configurable = config.get("configurable")
        if isinstance(configurable, dict):
            tid = configurable.get("thread_id")
            if tid:
                return str(tid)
    return None


def _emit_stream_event(runtime: Any, payload: dict[str, Any]) -> None:
    """Safely emit a custom LangGraph stream event if `stream_writer` is present."""
    writer = getattr(runtime, "stream_writer", None)
    if callable(writer):
        try:
            writer(payload)
        except Exception:
            pass


def _run_build_command(temp_dir: Path, env: dict[str, str]) -> tuple[int, str, int, str]:
    """Run install + build either in Docker (when BUILD_SANDBOX=docker) or hardened subprocess."""
    sandbox_mode = os.environ.get("BUILD_SANDBOX", "local").strip().lower()
    if sandbox_mode == "docker" and shutil.which("docker"):
        docker_image = os.environ.get("BUILD_DOCKER_IMAGE", "node:20-alpine")
        cmd = [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{temp_dir}:/workspace:rw",
            "-w",
            "/workspace",
            "-e",
            "CI=true",
            docker_image,
            "sh",
            "-lc",
            "npm install --legacy-peer-deps --ignore-scripts --no-audit --no-fund && npm run build",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240, env={"PATH": env["PATH"], "HOME": env["HOME"]})
        combined = res.stdout + res.stderr
        return (0 if res.returncode == 0 else res.returncode), "", res.returncode, combined

    install_res = subprocess.run(
        [
            "npm",
            "install",
            "--legacy-peer-deps",
            "--ignore-scripts",
            "--prefer-offline",
            "--no-audit",
            "--no-fund",
        ],
        cwd=temp_dir,
        capture_output=True,
        text=True,
        timeout=150,
        env=_sanitized_install_env(),
    )
    install_out = install_res.stdout + install_res.stderr
    if install_res.returncode != 0:
        return install_res.returncode, install_out, install_res.returncode, ""

    build_res = subprocess.run(
        ["npm", "run", "build"],
        cwd=temp_dir,
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )
    build_out = build_res.stdout + build_res.stderr
    return 0, install_out, build_res.returncode, build_out


def _build_app_impl(runtime: ToolRuntime) -> dict[str, Any]:
    """Safely materialize `/app/*` files and verify compilation."""
    state_files = runtime.state.get("files", {})
    if not state_files:
        return {
            "success": False,
            "install_output": "",
            "build_output": "",
            "errors": ["No files found in state. Create `/app/package.json` and source files first."],
            "warnings": [],
        }

    thread_id = _extract_thread_id(runtime)
    use_docker = os.environ.get("BUILD_SANDBOX", "local").strip().lower() == "docker" and bool(shutil.which("docker"))
    temp_dir: Path | None = None
    try:
        _emit_stream_event(runtime, {"type": "build_status", "stage": "syncing", "thread_id": thread_id})
        if thread_id and not use_docker:
            try:
                sync_res = sync_workspace(thread_id, state_files)
            except ValueError as exc:
                return {
                    "success": False,
                    "install_output": "",
                    "build_output": "",
                    "errors": [str(exc)],
                    "warnings": [],
                }
            workspace_dir = sync_res.workspace_dir
            written_files = sync_res.total_files
            needs_install = sync_res.needs_install
            pkg_hash = sync_res.package_json_hash
        else:
            temp_dir = Path(tempfile.mkdtemp(prefix="frontend-build-")).resolve()
            try:
                sync_res = sync_workspace("isolated", state_files, workspaces_root=temp_dir)
            except ValueError as exc:
                return {
                    "success": False,
                    "install_output": "",
                    "build_output": "",
                    "errors": [str(exc)],
                    "warnings": [],
                }
            workspace_dir = sync_res.workspace_dir
            written_files = sync_res.total_files
            needs_install = True
            pkg_hash = sync_res.package_json_hash

        if written_files == 0 or not (workspace_dir / "package.json").exists():
            return {
                "success": False,
                "install_output": "",
                "build_output": "",
                "errors": ["`/app/package.json` not found. Create `/app/package.json` before calling `build_app`."],
                "warnings": [],
            }

        env = _sanitized_build_env()
        install_output = ""

        if use_docker:
            _emit_stream_event(runtime, {"type": "build_status", "stage": "building", "thread_id": thread_id})
            install_code, install_output, build_code, build_output = _run_build_command(workspace_dir, env)
            if install_code != 0:
                return {
                    "success": False,
                    "install_output": install_output[-3000:],
                    "build_output": "",
                    "errors": [f"npm install failed:\n{install_output[-2000:]}"],
                    "warnings": [],
                }
        else:
            if needs_install:
                _emit_stream_event(runtime, {"type": "build_status", "stage": "installing", "thread_id": thread_id})
                install_code, install_output = install_dependencies(workspace_dir, pkg_hash, timeout=150)
                if install_code != 0:
                    return {
                        "success": False,
                        "install_output": install_output[-3000:],
                        "build_output": "",
                        "errors": [f"npm install failed:\n{install_output[-2000:]}"],
                        "warnings": [],
                    }

            _emit_stream_event(runtime, {"type": "build_status", "stage": "building", "thread_id": thread_id})
            build_res = subprocess.run(
                ["npm", "run", "build"],
                cwd=workspace_dir,
                capture_output=True,
                text=True,
                timeout=180,
                env=env,
            )
            build_code = build_res.returncode
            build_output = build_res.stdout + build_res.stderr

        errors: list[str] = []
        warnings: list[str] = []
        for line in build_output.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            lower = stripped.lower()
            if (
                "error ts" in lower
                or "ts(" in stripped
                or "syntaxerror" in lower
                or "typeerror" in lower
                or "module not found" in lower
                or "cannot find" in lower
                or "failed to resolve import" in lower
                or lower.startswith("error:")
                or "✗" in stripped
            ):
                errors.append(stripped)
            elif "warn" in lower:
                warnings.append(stripped)

        success = build_code == 0
        if not success and not errors:
            tail = [ln.strip() for ln in build_output.splitlines() if ln.strip()][-20:]
            errors = tail or [f"Build exited with status code {build_code}."]

        _emit_stream_event(
            runtime,
            {"type": "build_status", "stage": "done" if success else "failed", "success": success, "thread_id": thread_id},
        )
        return {
            "success": success,
            "install_output": install_output[-2000:],
            "build_output": build_output[-5000:],
            "errors": [] if success else errors[:30],
            "warnings": warnings[:10],
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "install_output": "",
            "build_output": "",
            "errors": ["Build timed out while installing dependencies or compiling."],
            "warnings": [],
        }
    except FileNotFoundError:
        return {
            "success": False,
            "install_output": "",
            "build_output": "",
            "errors": ["`npm` binary not found in PATH. Ensure Node.js and npm are installed."],
            "warnings": [],
        }
    except Exception as exc:
        return {
            "success": False,
            "install_output": "",
            "build_output": "",
            "errors": [f"Build error: {exc!s}"],
            "warnings": [],
        }
    finally:
        if temp_dir and temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)


build_app = StructuredTool.from_function(
    name="build_app",
    description=BUILD_APP_DESCRIPTION,
    func=_build_app_impl,
)


@tool
def start_preview_server(
    force_restart: bool = False,
    *,
    runtime: ToolRuntime,
) -> dict[str, Any]:
    """Start or hot-update the local Vite dev server on the host machine and return a `http://localhost:300x` preview link.

    Materializes `/app/*` files into a persistent per-thread host workspace, installs dependencies
    when `package.json` changes, starts Vite on an available local port (`3000-3099`), and verifies
    HTTP readiness before returning. If a server is already running for this thread and only source
    files changed, files sync in-place for instant Vite HMR.

    Args:
        force_restart: Force a clean restart of the Vite dev server even if one is already running.

    Returns:
        Dictionary with `success`, `url` (e.g. `http://localhost:3000`), `port`, `status`,
        `reused_server`, `errors`, and `recent_logs`.
    """
    thread_id = _extract_thread_id(runtime) or "default"
    state_files = runtime.state.get("files", {})
    return DEFAULT_PREVIEW_MANAGER.start_or_update(
        thread_id,
        state_files,
        force_restart=force_restart,
        on_progress=lambda event: _emit_stream_event(runtime, event),
    )


@tool
def stop_preview_server(*, runtime: ToolRuntime) -> dict[str, Any]:
    """Stop the running local frontend preview server on the host machine for the current thread."""
    thread_id = _extract_thread_id(runtime) or "default"
    res = DEFAULT_PREVIEW_MANAGER.stop(thread_id)
    _emit_stream_event(
        runtime,
        {"type": "preview_server", "stage": "stopped", "thread_id": res["thread_id"], "url": None},
    )
    return res


@tool
def get_preview_status(
    tail_lines: int = 40,
    *,
    runtime: ToolRuntime,
) -> dict[str, Any]:
    """Check whether the host preview server is running and retrieve recent Vite server logs.

    Args:
        tail_lines: Number of most recent log lines to return (default: 40, max: 200).
    """
    thread_id = _extract_thread_id(runtime) or "default"
    return DEFAULT_PREVIEW_MANAGER.status(thread_id, tail_lines=tail_lines)

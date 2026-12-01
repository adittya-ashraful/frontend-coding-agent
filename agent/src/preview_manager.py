"""Host-machine frontend workspace sync and Vite dev server supervisor."""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CACHE_ROOT = Path.home() / ".cache" / "frontend-coding-agent"
NPM_CACHE_DIR = CACHE_ROOT / "npm-cache"
DEFAULT_WORKSPACES_DIR = CACHE_ROOT / "workspaces"
DEFAULT_REGISTRY_FILE = CACHE_ROOT / "previews.json"

MANIFEST_FILENAME = ".agent-manifest.json"
PREVIEW_LOG_FILENAME = ".preview.log"
INTERNAL_FILES = {MANIFEST_FILENAME, PREVIEW_LOG_FILENAME}

ProgressCallback = Callable[[dict[str, Any]], None]

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def sanitize_thread_id(thread_id: str | None) -> str:
    """Return a filesystem-safe directory slug for a thread ID."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", (thread_id or "").strip())[:64]
    return cleaned or "default"


def resolve_node_path() -> str:
    """Build a safe PATH that includes Node/npm (supporting nvm installations)."""
    base_path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    if shutil.which("npm", path=base_path):
        return base_path

    nvm_versions = Path.home() / ".nvm" / "versions" / "node"
    if nvm_versions.is_dir():
        candidates = sorted(nvm_versions.iterdir(), reverse=True)
        for candidate in candidates:
            bin_dir = candidate / "bin"
            if (bin_dir / "npm").exists():
                return f"{bin_dir}:{base_path}"
    return base_path


def sanitized_build_env() -> dict[str, str]:
    """Return a minimal allowlisted environment so API keys/secrets never leak to npm/vite."""
    NPM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": resolve_node_path(),
        "HOME": str(Path.home()),
        "TMPDIR": tempfile.gettempdir(),
        "CI": "true",
        "NODE_ENV": "production",
        "NPM_CONFIG_CACHE": str(NPM_CACHE_DIR),
        "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        "NPM_CONFIG_FUND": "false",
        "NPM_CONFIG_AUDIT": "false",
    }


def sanitized_install_env() -> dict[str, str]:
    """Environment for `npm install` (NODE_ENV unset so devDependencies always install)."""
    env = sanitized_build_env()
    env.pop("NODE_ENV", None)
    return env


def sanitized_dev_env() -> dict[str, str]:
    """Environment for running Vite dev server on the host (secret-free, development mode)."""
    NPM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": resolve_node_path(),
        "HOME": str(Path.home()),
        "TMPDIR": tempfile.gettempdir(),
        "NODE_ENV": "development",
        "BROWSER": "none",
        "FORCE_COLOR": "0",
        "NPM_CONFIG_CACHE": str(NPM_CACHE_DIR),
        "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        "NPM_CONFIG_FUND": "false",
        "NPM_CONFIG_AUDIT": "false",
    }


def extract_state_file_text(file_data: Any) -> str | None:
    """Normalize LangGraph StateBackend file entries into plain UTF-8 strings."""
    if isinstance(file_data, str):
        return file_data
    if isinstance(file_data, dict) and "content" in file_data:
        raw = file_data["content"]
        if isinstance(raw, list):
            return "\n".join(str(line) for line in raw)
        if isinstance(raw, str):
            return raw
    return None


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_manifest(workspace_dir: Path) -> dict[str, Any]:
    manifest_path = workspace_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        return {"files": {}, "installed_package_json_hash": None}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            files = data.get("files")
            return {
                "files": files if isinstance(files, dict) else {},
                "installed_package_json_hash": data.get("installed_package_json_hash"),
            }
    except Exception:
        pass
    return {"files": {}, "installed_package_json_hash": None}


def _save_manifest(workspace_dir: Path, manifest: dict[str, Any]) -> None:
    manifest_path = workspace_dir / MANIFEST_FILENAME
    tmp_path = workspace_dir / f"{MANIFEST_FILENAME}.tmp"
    tmp_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    tmp_path.replace(manifest_path)


def mark_deps_installed(workspace_dir: Path, package_json_hash: str | None) -> None:
    """Record the `package.json` hash after a successful `npm install`."""
    manifest = _load_manifest(workspace_dir)
    manifest["installed_package_json_hash"] = package_json_hash
    _save_manifest(workspace_dir, manifest)


@dataclass
class WorkspaceSyncResult:
    workspace_dir: Path
    total_files: int
    written_files: int
    deleted_files: int
    package_json_hash: str | None
    needs_install: bool


def sync_workspace(
    thread_id: str | None,
    state_files: dict[str, Any],
    *,
    workspaces_root: Path | None = None,
) -> WorkspaceSyncResult:
    """Materialize `/app/*` state files incrementally to a host workspace directory.

    - Skips `/memory/*` and `/skills/*`.
    - Enforces path containment within `workspace_dir` (raises `ValueError` on traversal).
    - Writes only new/changed files (preserving mtimes on unchanged files for smooth Vite HMR).
    - Removes deleted agent-managed files while keeping `node_modules/` and `dist/` intact.
    """
    root = (
        workspaces_root
        or Path(os.environ.get("PREVIEW_WORKSPACES_DIR", str(DEFAULT_WORKSPACES_DIR))).expanduser()
    ).resolve()
    safe_tid = sanitize_thread_id(thread_id)
    workspace_dir = (root / safe_tid).resolve()
    if not workspace_dir.is_relative_to(root):
        raise ValueError(f"Unsafe workspace directory resolution for thread_id: {thread_id}")

    workspace_dir.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(workspace_dir)
    prev_files: dict[str, str] = manifest.get("files", {})
    installed_pkg_hash: str | None = manifest.get("installed_package_json_hash")

    new_files_hashes: dict[str, str] = {}
    written_count = 0

    for file_path, file_data in state_files.items():
        if file_path.startswith(("/memory/", "/skills/", "memory/", "skills/")):
            continue

        content = extract_state_file_text(file_data)
        if content is None:
            continue

        clean_rel = file_path
        if clean_rel.startswith("/app/"):
            clean_rel = clean_rel[5:]
        elif clean_rel.startswith("app/"):
            clean_rel = clean_rel[4:]
        else:
            clean_rel = clean_rel.lstrip("/")

        clean_rel = clean_rel.strip()
        if not clean_rel or clean_rel in INTERNAL_FILES:
            continue

        target_path = (workspace_dir / clean_rel).resolve()
        if not target_path.is_relative_to(workspace_dir):
            raise ValueError(f"Blocked unsafe file path outside workspace: {file_path}")

        rel_posix = target_path.relative_to(workspace_dir).as_posix()
        if rel_posix.startswith(("node_modules/", "dist/")) or rel_posix in INTERNAL_FILES:
            continue

        digest = _sha256_text(content)
        new_files_hashes[rel_posix] = digest

        should_write = True
        if prev_files.get(rel_posix) == digest and target_path.is_file():
            try:
                existing_digest = _sha256_text(target_path.read_text(encoding="utf-8"))
                if existing_digest == digest:
                    should_write = False
            except Exception:
                should_write = True

        if should_write:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(content, encoding="utf-8")
            written_count += 1

    # Remove previously managed files no longer present in `/app/*`
    deleted_count = 0
    protected_roots = {workspace_dir / "node_modules", workspace_dir / "dist"}
    for old_rel in set(prev_files.keys()) - set(new_files_hashes.keys()):
        old_target = (workspace_dir / old_rel).resolve()
        if not old_target.is_relative_to(workspace_dir):
            continue
        if any(old_target == p or old_target.is_relative_to(p) for p in protected_roots):
            continue
        if old_target.is_file():
            try:
                old_target.unlink()
                deleted_count += 1
            except OSError:
                pass
            # Prune empty parent directories up to workspace_dir
            parent = old_target.parent
            while parent != workspace_dir and parent.is_relative_to(workspace_dir):
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent

    pkg_hash = new_files_hashes.get("package.json")
    manifest["files"] = new_files_hashes
    _save_manifest(workspace_dir, manifest)

    node_modules_exists = (workspace_dir / "node_modules").is_dir()
    needs_install = bool(pkg_hash) and (not node_modules_exists or pkg_hash != installed_pkg_hash)

    return WorkspaceSyncResult(
        workspace_dir=workspace_dir,
        total_files=len(new_files_hashes),
        written_files=written_count,
        deleted_files=deleted_count,
        package_json_hash=pkg_hash,
        needs_install=needs_install,
    )


def install_dependencies(workspace_dir: Path, package_json_hash: str | None, *, timeout: int = 180) -> tuple[int, str]:
    """Run hardened `npm install` in `workspace_dir` and record installed hash on success."""
    res = subprocess.run(
        [
            "npm",
            "install",
            "--legacy-peer-deps",
            "--ignore-scripts",
            "--prefer-offline",
            "--no-audit",
            "--no-fund",
        ],
        cwd=workspace_dir,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=sanitized_install_env(),
    )
    output = (res.stdout or "") + (res.stderr or "")
    if res.returncode == 0 and package_json_hash:
        mark_deps_installed(workspace_dir, package_json_hash)
    return res.returncode, output


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_process_group(pid: int, pgid: int | None = None, proc: subprocess.Popen[str] | None = None) -> None:
    """Cleanly terminate a server process group (`SIGTERM` then `SIGKILL`)."""
    target_pgid = pgid
    if target_pgid is None and pid > 0:
        try:
            target_pgid = os.getpgid(pid)
        except OSError:
            target_pgid = None

    if target_pgid and target_pgid > 0:
        try:
            os.killpg(target_pgid, signal.SIGTERM)
        except OSError:
            pass
    elif proc is not None:
        try:
            proc.terminate()
        except OSError:
            pass

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if proc is not None:
            if proc.poll() is not None:
                return
        elif not _is_pid_alive(pid):
            return
        time.sleep(0.1)

    if target_pgid and target_pgid > 0:
        try:
            os.killpg(target_pgid, signal.SIGKILL)
        except OSError:
            pass
    elif proc is not None:
        try:
            proc.kill()
        except OSError:
            pass

    if proc is not None:
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass


def _probe_http(host: str, port: int, timeout: float = 1.0) -> bool:
    """Return True if an HTTP server responds on `http://{host}:{port}/`."""
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "localhost") else host
    url = f"http://{probe_host}:{port}/"
    req = urllib.request.Request(url, method="GET")
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            return 100 <= resp.status < 500
    except urllib.error.HTTPError as exc:
        return 100 <= exc.code < 500
    except Exception:
        return False


def _is_port_available(host: str, port: int) -> bool:
    """Verify no service is listening on `port` and it can be bound cleanly."""
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "localhost") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        if sock.connect_ex((probe_host, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as bind_sock:
        try:
            bind_sock.bind((probe_host, port))
            return True
        except OSError:
            return False


VITE_ERROR_MARKERS = (
    "[vite] internal server error",
    "pre-transform error",
    "failed to resolve import",
    "syntaxerror:",
    "error: failed to scan for dependencies",
    "Port ",
)


@dataclass
class PreviewServerEntry:
    thread_id: str
    host: str
    port: int
    url: str
    pid: int
    pgid: int | None
    workspace_dir: Path
    log_file: Path
    package_json_hash: str | None
    process: subprocess.Popen[str]
    status: str = "starting"
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    last_accessed_mono: float = field(default_factory=time.monotonic)
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=250))
    last_error: str | None = None

    def to_registry_dict(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "host": self.host,
            "port": self.port,
            "url": self.url,
            "pid": self.pid,
            "pgid": self.pgid,
            "workspace_dir": str(self.workspace_dir),
            "log_file": str(self.log_file),
            "status": self.status,
            "last_error": self.last_error,
            "started_at": self.started_at,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }


CommandBuilder = Callable[[Path, str, int], list[str]]


def default_vite_command_builder(workspace_dir: Path, host: str, port: int) -> list[str]:
    """Construct the command to start Vite dev server bound strictly to `host:port`."""
    vite_bin = workspace_dir / "node_modules" / ".bin" / "vite"
    if vite_bin.exists():
        return [str(vite_bin), "--host", host, "--port", str(port), "--strictPort"]
    return ["npm", "run", "dev", "--", "--host", host, "--port", str(port), "--strictPort"]


class PreviewServerManager:
    """Supervises local host frontend preview servers keyed by `thread_id`."""

    def __init__(
        self,
        *,
        workspaces_root: Path | None = None,
        registry_file: Path | None = None,
        host: str | None = None,
        port_start: int | None = None,
        port_end: int | None = None,
        max_servers: int | None = None,
        ready_timeout: float | None = None,
        command_builder: CommandBuilder | None = None,
        skip_npm_install: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._servers: dict[str, PreviewServerEntry] = {}
        self._workspaces_root = workspaces_root
        self._registry_file = registry_file
        self._host_override = host
        self._port_start_override = port_start
        self._port_end_override = port_end
        self._max_servers_override = max_servers
        self._ready_timeout_override = ready_timeout
        self._command_builder = command_builder or default_vite_command_builder
        self._skip_npm_install = skip_npm_install

    @property
    def host(self) -> str:
        return self._host_override or os.environ.get("PREVIEW_HOST", "127.0.0.1").strip() or "127.0.0.1"

    @property
    def port_start(self) -> int:
        if self._port_start_override is not None:
            return self._port_start_override
        return int(os.environ.get("PREVIEW_PORT_START", "3000"))

    @property
    def port_end(self) -> int:
        if self._port_end_override is not None:
            return self._port_end_override
        return int(os.environ.get("PREVIEW_PORT_END", "3099"))

    @property
    def max_servers(self) -> int:
        if self._max_servers_override is not None:
            return self._max_servers_override
        return max(1, int(os.environ.get("MAX_PREVIEW_SERVERS", "5")))

    @property
    def ready_timeout(self) -> float:
        if self._ready_timeout_override is not None:
            return self._ready_timeout_override
        return float(os.environ.get("PREVIEW_READY_TIMEOUT", "25.0"))

    @property
    def registry_path(self) -> Path:
        if self._registry_file is not None:
            return self._registry_file
        return Path(os.environ.get("PREVIEW_REGISTRY_FILE", str(DEFAULT_REGISTRY_FILE))).expanduser().resolve()

    def _allocate_port(self, preferred_port: int | None = None) -> int:
        reserved = {
            entry.port
            for entry in self._servers.values()
            if entry.process.poll() is None
        }
        if (
            preferred_port is not None
            and self.port_start <= preferred_port <= self.port_end
            and preferred_port not in reserved
            and _is_port_available(self.host, preferred_port)
        ):
            return preferred_port

        for port in range(self.port_start, self.port_end + 1):
            if port in reserved:
                continue
            if _is_port_available(self.host, port):
                return port
        raise RuntimeError(
            f"No free preview ports available in range {self.port_start}-{self.port_end}."
        )

    def _read_registry_unlocked(self) -> dict[str, dict[str, Any]]:
        path = self.registry_path
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {k: v for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def _write_registry_unlocked(self) -> None:
        path = self.registry_path
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = self._read_registry_unlocked()

        # Prune dead external entries
        cleaned: dict[str, dict[str, Any]] = {}
        for tid, data in existing.items():
            if tid in self._servers:
                continue
            pid = int(data.get("pid") or 0)
            if _is_pid_alive(pid):
                cleaned[tid] = data

        for tid, entry in self._servers.items():
            if entry.process.poll() is None:
                cleaned[tid] = entry.to_registry_dict()

        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cleaned, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(path)

    def _start_log_reader(self, entry: PreviewServerEntry) -> None:
        def _reader() -> None:
            stream = entry.process.stdout
            if stream is None:
                return
            try:
                with entry.log_file.open("a", encoding="utf-8") as log_fp:
                    for raw_line in stream:
                        line = raw_line.rstrip("\r\n")
                        entry.logs.append(line)
                        log_fp.write(line + "\n")
                        log_fp.flush()
                        lowered = line.lower()
                        if any(marker.lower() in lowered for marker in VITE_ERROR_MARKERS[:5]):
                            entry.last_error = line
            except Exception:
                pass

        thread = threading.Thread(target=_reader, name=f"preview-log-{entry.port}", daemon=True)
        thread.start()

    def _evict_lru_if_needed_unlocked(self, exclude_tid: str) -> None:
        # First prune exited processes
        dead = [tid for tid, e in self._servers.items() if e.process.poll() is not None]
        for tid in dead:
            self._servers.pop(tid, None)

        while len(self._servers) >= self.max_servers:
            candidates = [e for tid, e in self._servers.items() if tid != exclude_tid]
            if not candidates:
                break
            oldest = min(candidates, key=lambda e: e.last_accessed_mono)
            self._stop_entry_unlocked(oldest.thread_id)

    def _stop_entry_unlocked(self, safe_tid: str) -> bool:
        entry = self._servers.pop(safe_tid, None)
        stopped = False
        if entry is not None:
            entry.status = "stopped"
            _terminate_process_group(entry.pid, entry.pgid, entry.process)
            stopped = True
        else:
            # Check registry in case server was started before hot-reload
            reg = self._read_registry_unlocked()
            reg_item = reg.get(safe_tid)
            if reg_item:
                pid = int(reg_item.get("pid") or 0)
                pgid = reg_item.get("pgid")
                if pid > 0 and _is_pid_alive(pid):
                    _terminate_process_group(pid, int(pgid) if pgid else None, None)
                    stopped = True

        # Remove from registry file
        path = self.registry_path
        if path.is_file():
            reg = self._read_registry_unlocked()
            if safe_tid in reg:
                reg.pop(safe_tid, None)
                tmp = path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(reg, indent=2, sort_keys=True), encoding="utf-8")
                tmp.replace(path)
        else:
            self._write_registry_unlocked()
        return stopped

    def start_or_update(
        self,
        thread_id: str | None,
        state_files: dict[str, Any],
        *,
        force_restart: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """Materialize `/app/*`, install deps if needed, and start or HMR-update the host server."""
        safe_tid = sanitize_thread_id(thread_id)

        def _emit(stage: str, **extra: Any) -> None:
            if on_progress is not None:
                try:
                    on_progress({"type": "preview_server", "stage": stage, "thread_id": safe_tid, **extra})
                except Exception:
                    pass

        if not state_files:
            return {
                "success": False,
                "status": "error",
                "url": None,
                "port": None,
                "errors": ["No files found in state. Create `/app/package.json` and source files first."],
                "recent_logs": [],
            }

        try:
            _emit("syncing")
            sync_res = sync_workspace(
                safe_tid,
                state_files,
                workspaces_root=self._workspaces_root,
            )
        except ValueError as exc:
            _emit("error", error=str(exc))
            return {
                "success": False,
                "status": "error",
                "url": None,
                "port": None,
                "errors": [str(exc)],
                "recent_logs": [],
            }

        workspace_dir = sync_res.workspace_dir
        if sync_res.total_files == 0 or not (workspace_dir / "package.json").is_file():
            msg = "`/app/package.json` not found. Create `/app/package.json` before starting preview."
            _emit("error", error=msg)
            return {
                "success": False,
                "status": "error",
                "url": None,
                "port": None,
                "errors": [msg],
                "recent_logs": [],
            }

        preferred_port: int | None = None
        with self._lock:
            existing = self._servers.get(safe_tid)
            if existing is not None:
                preferred_port = existing.port
                is_alive = existing.process.poll() is None and _probe_http(existing.host, existing.port)
                if not is_alive or force_restart or (sync_res.needs_install and not self._skip_npm_install):
                    self._stop_entry_unlocked(safe_tid)
                    existing = None
                else:
                    existing.last_accessed_mono = time.monotonic()
                    existing.last_error = None
                    self._write_registry_unlocked()
                    _emit(
                        "ready",
                        url=existing.url,
                        port=existing.port,
                        reused_server=True,
                    )
                    return {
                        "success": True,
                        "status": "running",
                        "url": existing.url,
                        "port": existing.port,
                        "pid": existing.pid,
                        "reused_server": True,
                        "reinstalled_deps": False,
                        "written_files": sync_res.written_files,
                        "workspace_dir": str(workspace_dir),
                        "errors": [existing.last_error] if existing.last_error else [],
                        "recent_logs": list(existing.logs)[-30:],
                    }

        reinstalled_deps = False
        if sync_res.needs_install and not self._skip_npm_install:
            _emit("installing")
            try:
                code, install_out = install_dependencies(workspace_dir, sync_res.package_json_hash)
            except FileNotFoundError:
                err = "`npm` binary not found in PATH. Ensure Node.js and npm are installed on the host."
                _emit("error", error=err)
                return {
                    "success": False,
                    "status": "error",
                    "url": None,
                    "port": None,
                    "errors": [err],
                    "recent_logs": [],
                }
            except subprocess.TimeoutExpired:
                err = "Timed out while running `npm install` for preview workspace."
                _emit("error", error=err)
                return {
                    "success": False,
                    "status": "error",
                    "url": None,
                    "port": None,
                    "errors": [err],
                    "recent_logs": [],
                }

            if code != 0:
                err = f"npm install failed:\n{install_out[-2000:]}"
                _emit("error", error=err)
                return {
                    "success": False,
                    "status": "error",
                    "url": None,
                    "port": None,
                    "errors": [err],
                    "recent_logs": install_out.splitlines()[-30:],
                }
            reinstalled_deps = True

        with self._lock:
            self._evict_lru_if_needed_unlocked(exclude_tid=safe_tid)
            try:
                port = self._allocate_port(preferred_port=preferred_port)
            except RuntimeError as exc:
                _emit("error", error=str(exc))
                return {
                    "success": False,
                    "status": "error",
                    "url": None,
                    "port": None,
                    "errors": [str(exc)],
                    "recent_logs": [],
                }

            public_host = "localhost" if self.host in ("127.0.0.1", "0.0.0.0", "localhost") else self.host
            url = f"http://{public_host}:{port}"
            log_file = workspace_dir / PREVIEW_LOG_FILENAME
            try:
                log_file.write_text("", encoding="utf-8")
            except OSError:
                pass

            cmd = self._command_builder(workspace_dir, self.host, port)
            _emit("starting", port=port, url=url)
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=workspace_dir,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                    env=sanitized_dev_env(),
                    start_new_session=True,
                )
            except FileNotFoundError as exc:
                err = f"Failed to launch preview server binary: {exc}"
                _emit("error", error=err)
                return {
                    "success": False,
                    "status": "error",
                    "url": None,
                    "port": None,
                    "errors": [err],
                    "recent_logs": [],
                }

            try:
                pgid = os.getpgid(proc.pid)
            except OSError:
                pgid = None

            entry = PreviewServerEntry(
                thread_id=safe_tid,
                host=self.host,
                port=port,
                url=url,
                pid=proc.pid,
                pgid=pgid,
                workspace_dir=workspace_dir,
                log_file=log_file,
                package_json_hash=sync_res.package_json_hash,
                process=proc,
            )
            self._servers[safe_tid] = entry
            self._start_log_reader(entry)

        # Wait outside the global lock while polling HTTP readiness
        deadline = time.monotonic() + self.ready_timeout
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            if _probe_http(entry.host, entry.port):
                ready = True
                break
            time.sleep(0.2)

        if not ready:
            with self._lock:
                recent = list(entry.logs)[-40:]
                exit_code = proc.poll()
                self._stop_entry_unlocked(safe_tid)
            reason = (
                f"Preview server exited early with code {exit_code}."
                if exit_code is not None
                else f"Preview server did not become ready within {self.ready_timeout:.0f}s."
            )
            errors = [reason]
            if recent:
                errors.append("\n".join(recent[-15:]))
            _emit("error", error=reason)
            return {
                "success": False,
                "status": "error",
                "url": None,
                "port": None,
                "errors": errors,
                "recent_logs": recent,
            }

        # Give Vite 150ms after initial HTTP response to flush any immediate transform error
        time.sleep(0.15)
        with self._lock:
            entry.status = "running"
            entry.last_accessed_mono = time.monotonic()
            self._write_registry_unlocked()
            recent_logs = list(entry.logs)[-30:]
            detected_error = entry.last_error

        _emit(
            "ready",
            url=entry.url,
            port=entry.port,
            reused_server=False,
        )
        return {
            "success": True,
            "status": "running",
            "url": entry.url,
            "port": entry.port,
            "pid": entry.pid,
            "reused_server": False,
            "reinstalled_deps": reinstalled_deps,
            "written_files": sync_res.written_files,
            "workspace_dir": str(workspace_dir),
            "errors": [detected_error] if detected_error else [],
            "recent_logs": recent_logs,
        }

    def stop(self, thread_id: str | None) -> dict[str, Any]:
        """Stop the preview server running for `thread_id`."""
        safe_tid = sanitize_thread_id(thread_id)
        with self._lock:
            stopped = self._stop_entry_unlocked(safe_tid)
        return {
            "success": True,
            "stopped": stopped,
            "status": "stopped",
            "thread_id": safe_tid,
        }

    def status(self, thread_id: str | None, *, tail_lines: int = 40) -> dict[str, Any]:
        """Inspect status and recent Vite logs for `thread_id`."""
        safe_tid = sanitize_thread_id(thread_id)
        bounded_tail = max(5, min(tail_lines, 200))
        with self._lock:
            entry = self._servers.get(safe_tid)
            if entry is not None:
                alive = entry.process.poll() is None and _probe_http(entry.host, entry.port)
                if not alive:
                    recent = list(entry.logs)[-bounded_tail:]
                    self._stop_entry_unlocked(safe_tid)
                    return {
                        "running": False,
                        "status": "stopped",
                        "url": None,
                        "port": None,
                        "recent_logs": recent,
                        "last_error": entry.last_error,
                    }
                entry.last_accessed_mono = time.monotonic()
                return {
                    "running": True,
                    "status": "running",
                    "url": entry.url,
                    "port": entry.port,
                    "pid": entry.pid,
                    "workspace_dir": str(entry.workspace_dir),
                    "recent_logs": list(entry.logs)[-bounded_tail:],
                    "last_error": entry.last_error,
                }

            # Fallback to registry if started in another worker
            reg = self._read_registry_unlocked().get(safe_tid)
            if reg:
                pid = int(reg.get("pid") or 0)
                port = int(reg.get("port") or 0)
                host = str(reg.get("host") or self.host)
                if pid > 0 and _is_pid_alive(pid) and port > 0 and _probe_http(host, port):
                    log_lines: list[str] = []
                    log_path = Path(str(reg.get("log_file") or ""))
                    if log_path.is_file():
                        try:
                            log_lines = log_path.read_text(encoding="utf-8").splitlines()[-bounded_tail:]
                        except OSError:
                            pass
                    return {
                        "running": True,
                        "status": "running",
                        "url": reg.get("url"),
                        "port": port,
                        "pid": pid,
                        "workspace_dir": reg.get("workspace_dir"),
                        "recent_logs": log_lines,
                        "last_error": reg.get("last_error"),
                    }
                self._stop_entry_unlocked(safe_tid)

        return {
            "running": False,
            "status": "stopped",
            "url": None,
            "port": None,
            "recent_logs": [],
            "last_error": None,
        }

    def stop_all(self) -> None:
        """Stop all preview servers managed by this process."""
        with self._lock:
            for tid in list(self._servers.keys()):
                self._stop_entry_unlocked(tid)


DEFAULT_PREVIEW_MANAGER = PreviewServerManager()
atexit.register(DEFAULT_PREVIEW_MANAGER.stop_all)

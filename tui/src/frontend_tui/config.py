"""Configuration and CLI options for the Frontend Coding Agent TUI."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_API_URL = "http://localhost:2024"
DEFAULT_ASSISTANT_ID = "frontend"
DEFAULT_REGISTRY_FILE = Path.home() / ".cache" / "frontend-coding-agent" / "previews.json"


def default_download_dir() -> Path:
    """Prefer `~/Downloads` when it exists, falling back to `./exports`."""
    env_dir = os.environ.get("FRONTEND_TUI_DOWNLOAD_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    downloads = Path.home() / "Downloads"
    if downloads.is_dir():
        return downloads
    return (Path.cwd() / "exports").resolve()


@dataclass
class TUIConfig:
    api_url: str = DEFAULT_API_URL
    api_key: str | None = None
    assistant_id: str = DEFAULT_ASSISTANT_ID
    thread_id: str | None = None
    download_dir: Path = default_download_dir()
    registry_file: Path = DEFAULT_REGISTRY_FILE


def parse_cli_config(argv: list[str] | None = None) -> TUIConfig:
    """Parse CLI flags and environment variables into `TUIConfig`."""
    load_dotenv()
    parser = argparse.ArgumentParser(
        prog="frontend-tui",
        description="Streaming Terminal UI for the DeepAgents Frontend Coding Agent",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("LANGGRAPH_API_URL")
        or os.environ.get("VITE_API_URL")
        or DEFAULT_API_URL,
        help="LangGraph API URL (default: http://localhost:2024)",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("LANGGRAPH_API_KEY") or None,
        help="Optional LangGraph / LangSmith API key",
    )
    parser.add_argument(
        "--assistant-id",
        default=os.environ.get("LANGGRAPH_ASSISTANT_ID") or DEFAULT_ASSISTANT_ID,
        help="Graph / assistant ID from langgraph.json (default: frontend)",
    )
    parser.add_argument(
        "--thread-id",
        default=None,
        help="Optional existing thread ID to resume",
    )
    parser.add_argument(
        "--download-dir",
        default=None,
        help="Default directory for downloaded .zip archives (default: ~/Downloads)",
    )

    args = parser.parse_args(argv)
    dl_dir = Path(args.download_dir).expanduser().resolve() if args.download_dir else default_download_dir()
    reg_env = os.environ.get("PREVIEW_REGISTRY_FILE", "").strip()
    reg_file = Path(reg_env).expanduser().resolve() if reg_env else DEFAULT_REGISTRY_FILE

    return TUIConfig(
        api_url=str(args.url).rstrip("/"),
        api_key=args.api_key,
        assistant_id=str(args.assistant_id),
        thread_id=args.thread_id,
        download_dir=dl_dir,
        registry_file=reg_file,
    )

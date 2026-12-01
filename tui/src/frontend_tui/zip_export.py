"""Project `.zip` archive exporter matching `gui/src/utils/zipExport.ts`."""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ZipExportResult:
    archive_path: Path
    archive_name: str
    file_count: int
    total_bytes: int


def _to_kebab_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    return slug[:48]


def normalize_app_relpath(raw_path: str) -> str | None:
    """Convert `/app/src/App.tsx` -> `src/App.tsx`, excluding `/memory/*`, `/skills/*`, and unsafe paths."""
    if not raw_path or raw_path.startswith(("/memory/", "memory/", "/skills/", "skills/")):
        return None

    clean = raw_path
    if clean.startswith("/app/"):
        clean = clean[5:]
    elif clean.startswith("app/"):
        clean = clean[4:]
    else:
        clean = clean.lstrip("/")

    clean = clean.strip().replace("\\", "/")
    if not clean:
        return None

    parts = [p for p in clean.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def resolve_project_archive_name(files: dict[str, str], fallback_name: str = "frontend-app") -> str:
    """Derive archive slug from `package.json` `name` or `index.html` `<title>`."""
    pkg_content = files.get("/app/package.json") or files.get("package.json") or files.get("/package.json")
    if pkg_content:
        try:
            parsed = json.loads(pkg_content)
            if isinstance(parsed, dict) and isinstance(parsed.get("name"), str):
                slug = _to_kebab_slug(parsed["name"])
                if slug and slug not in {"app", "vite-app", "next-app", "react-app", "frontend-app"}:
                    return slug
        except Exception:
            pass

    html_content = files.get("/app/index.html") or files.get("index.html") or files.get("/index.html")
    if html_content:
        match = re.search(r"<title>([^<]+)</title>", html_content, flags=re.IGNORECASE)
        if match:
            slug = _to_kebab_slug(match.group(1))
            if slug and slug not in {"app-title", "vite-app", "react-app"}:
                return slug

    return _to_kebab_slug(fallback_name) or "frontend-app"


def export_project_zip(
    files: dict[str, str],
    destination: Path | str,
    *,
    fallback_name: str = "frontend-app",
) -> ZipExportResult:
    """Write all `/app/*` files into a `.zip` archive on disk.

    `destination` can be either:
    - A directory path (e.g. `~/Downloads`) -> writes `<destination>/<slug>.zip`
    - An explicit `.zip` file path (e.g. `~/Downloads/my-app.zip`) -> writes directly there.
    """
    entries: list[tuple[str, bytes]] = []
    for raw_path, content in sorted(files.items()):
        rel = normalize_app_relpath(raw_path)
        if not rel:
            continue
        entries.append((rel, (content or "").encode("utf-8")))

    if not entries:
        raise ValueError("No `/app/*` workspace files available to export yet.")

    archive_slug = resolve_project_archive_name(files, fallback_name=fallback_name)
    dest_path = Path(destination).expanduser()

    if dest_path.suffix.lower() == ".zip":
        archive_path = dest_path.resolve()
    else:
        archive_path = (dest_path / f"{archive_slug}.zip").resolve()

    archive_path.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, data in entries:
            zf.writestr(rel_path, data)

    size = archive_path.stat().st_size
    return ZipExportResult(
        archive_path=archive_path,
        archive_name=archive_path.name,
        file_count=len(entries),
        total_bytes=size,
    )

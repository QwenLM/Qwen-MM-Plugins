"""MCP tool: search and download free CC0 PolyHaven HDRIs, PBR textures, and 3D models."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from shared.content import json_text, text_error

_HEADERS = {"User-Agent": "qwen-mm-plugins-code2video/1.0"}
_API_BASE = "https://api.polyhaven.com"


class PolyHavenAssetsArgs(BaseModel):
    action: Literal["search", "download"] = "search"
    asset_type: Literal["all", "hdris", "textures", "models"] = "all"
    categories: Optional[str] = None
    query: Optional[str] = None
    limit: int = Field(default=15, ge=1, le=50)
    asset_id: Optional[str] = None
    resolution: Literal["1k", "2k", "4k"] = "2k"
    file_format: Optional[str] = None
    output_dir: Optional[str] = None


TOOL = {"name": "polyhaven_assets", "args": PolyHavenAssetsArgs}


def _search(asset_type: str, categories: str | None, query: str | None, limit: int) -> dict[str, Any]:
    import requests

    params: dict[str, str] = {"t": asset_type}
    if categories:
        params["c"] = categories
    resp = requests.get(f"{_API_BASE}/assets", params=params, headers=_HEADERS, timeout=30)
    resp.raise_for_status()
    raw = resp.json()

    q_terms = [tok.lower() for tok in (query or "").split() if tok.strip()]
    matches: list[dict[str, Any]] = []
    for asset_id, meta in raw.items():
        if not isinstance(meta, dict):
            continue
        haystack = " ".join(
            [
                asset_id,
                str(meta.get("name", "")),
                " ".join(meta.get("categories") or []),
                " ".join(meta.get("tags") or []),
            ]
        ).lower()
        if q_terms and not all(term in haystack for term in q_terms):
            continue
        matches.append(
            {
                "id": asset_id,
                "name": meta.get("name", asset_id),
                "type": meta.get("type"),
                "categories": meta.get("categories", []),
                "tags": (meta.get("tags") or [])[:10],
                "download_count": meta.get("download_count", 0),
                "thumbnail_url": meta.get("thumbnail_url"),
            }
        )
    matches.sort(key=lambda item: item.get("download_count", 0), reverse=True)
    return {
        "total_matches": len(matches),
        "returned": min(len(matches), limit),
        "assets": matches[:limit],
    }


def _safe_destination(root: Path, name: str) -> Path:
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"unsafe relative path from PolyHaven manifest: {name}")
    dest = (root / rel).resolve()
    if not dest.is_relative_to(root):
        raise ValueError(f"unsafe relative path from PolyHaven manifest: {name}")
    return dest


def _download_file(url: str, dest: Path) -> str:
    import requests

    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, headers=_HEADERS, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with dest.open("wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
    return str(dest)


def _download(
    asset_id: str,
    asset_type: str,
    resolution: str,
    file_format: str | None,
    output_dir: str,
) -> dict[str, Any]:
    import requests

    if not re.fullmatch(r"[A-Za-z0-9_-]+", asset_id):
        raise ValueError(f"invalid PolyHaven asset_id: {asset_id!r}")

    resp = requests.get(f"{_API_BASE}/files/{asset_id}", headers=_HEADERS, timeout=30)
    resp.raise_for_status()
    files_data = resp.json()

    dest_root = Path(output_dir).expanduser().resolve() / asset_id
    if dest_root.is_symlink():
        raise ValueError(f"asset directory must not be a symlink: {dest_root}")
    dest_root.mkdir(parents=True, exist_ok=True)
    downloaded: list[str] = []

    if asset_type == "hdris":
        fmt = file_format or "hdr"
        entry = (files_data.get("hdri") or {}).get(resolution, {}).get(fmt)
        if not entry or "url" not in entry:
            raise ValueError(f"HDRI {asset_id!r} not available at {resolution}/{fmt}")
        downloaded.append(_download_file(entry["url"], _safe_destination(dest_root, f"{asset_id}_{resolution}.{fmt}")))
    elif asset_type == "models":
        fmt = file_format or "gltf"
        entry = (files_data.get(fmt) or {}).get(resolution, {}).get(fmt)
        if not entry or "url" not in entry:
            raise ValueError(f"model {asset_id!r} not available at {resolution}/{fmt}")
        main_ext = "gltf" if fmt == "gltf" else fmt
        downloaded.append(_download_file(entry["url"], _safe_destination(dest_root, f"{asset_id}.{main_ext}")))
        for rel_name, inc in (entry.get("include") or {}).items():
            if isinstance(inc, dict) and "url" in inc:
                downloaded.append(_download_file(inc["url"], _safe_destination(dest_root, rel_name)))
    elif asset_type == "textures":
        fmt = file_format or "jpg"
        for map_name, map_info in files_data.items():
            if map_name in {"blend", "gltf", "usd", "fbx", "hdri"} or not isinstance(map_info, dict):
                continue
            entry = (map_info.get(resolution) or {}).get(fmt)
            if isinstance(entry, dict) and "url" in entry:
                dest = _safe_destination(dest_root, f"{asset_id}_{map_name}_{resolution}.{fmt}")
                downloaded.append(_download_file(entry["url"], dest))
        if not downloaded:
            raise ValueError(f"no texture maps found for {asset_id!r} at {resolution}/{fmt}")
    else:
        raise ValueError("for action='download', specify asset_type as 'hdris', 'textures', or 'models'")

    return {
        "asset_id": asset_id,
        "asset_type": asset_type,
        "resolution": resolution,
        "output_dir": str(dest_root),
        "downloaded_files": downloaded,
    }


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Search and download free CC0 3D models, PBR textures, and HDRI environment maps from
    PolyHaven directly to your workspace (no API key required). Downloaded assets can be used
    across Blender, Three.js, Remotion (@remotion/three), and HyperFrames.

    Args:
        action: Operation to perform: 'search' to find assets or 'download' to save an asset locally.
        asset_type: Asset category ('all', 'hdris', 'textures', or 'models'). Must be 'hdris',
            'textures', or 'models' when action='download'.
        categories: Optional comma-separated PolyHaven category filter for action='search' (e.g.
            'indoor,studio' or 'wood').
        query: Optional space-separated keyword filter matched against asset id, name, categories,
            and tags during action='search'.
        limit: Maximum number of search results to return (1-50). Default 15.
        asset_id: PolyHaven asset ID to download (required for action='download').
        resolution: Target asset resolution ('1k', '2k', or '4k'). Default '2k'.
        file_format: Optional format override ('hdr'/'exr' for hdris, 'gltf'/'blend' for models,
            'jpg'/'png' for textures). Uses sensible defaults when omitted.
        output_dir: Local directory where downloaded files will be saved (required for
            action='download').
    """
    action = arguments.get("action", "search")
    asset_type = arguments.get("asset_type", "all")
    try:
        if action == "search":
            return [
                json_text(
                    _search(
                        asset_type,
                        arguments.get("categories"),
                        arguments.get("query"),
                        int(arguments.get("limit", 15)),
                    )
                )
            ]

        asset_id = arguments.get("asset_id")
        output_dir = arguments.get("output_dir")
        if not asset_id or not output_dir:
            return text_error("asset_id and output_dir are required for action='download'")
        return [
            json_text(
                _download(
                    asset_id,
                    asset_type,
                    arguments.get("resolution", "2k"),
                    arguments.get("file_format"),
                    output_dir,
                )
            )
        ]
    except Exception as exc:
        return text_error(str(exc))

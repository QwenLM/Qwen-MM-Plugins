"""MCP tool: standalone 3D GLB asset generation via Hyper3D Rodin (main_site or fal_ai)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from shared.content import json_text, text_error
from shared.env import get_env


class Generate3DHyper3DArgs(BaseModel):
    action: Literal["generate", "submit", "poll", "download"] = "generate"
    text_prompt: Optional[str] = None
    image_paths_or_urls: Optional[list[str]] = None
    bbox_condition: Optional[list[float]] = None
    provider_mode: Optional[Literal["main_site", "fal_ai"]] = None
    task_uuid: Optional[str] = None
    subscription_key: Optional[str] = None
    request_id: Optional[str] = None
    output_dir: Optional[str] = None
    asset_name: str = "hyper3d_asset"
    poll_interval_sec: float = Field(default=5.0, ge=1.0, le=30.0)
    timeout_sec: int = Field(default=300, ge=10, le=900)


TOOL = {"name": "generate_3d_hyper3d", "args": Generate3DHyper3DArgs}


def _normalize_bbox(bbox: list[float] | None) -> list[int] | None:
    if bbox is None:
        return None
    if len(bbox) != 3 or any(v <= 0 for v in bbox):
        raise ValueError("bbox_condition must be a list of 3 positive numbers [Length, Width, Height]")
    max_val = max(bbox)
    return [max(1, int(round(float(v) / max_val * 100))) for v in bbox]


def _safe_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._-")
    return cleaned or "hyper3d_asset"


def _resolve_credentials(provider_mode: str | None) -> tuple[str, str]:
    api_key = get_env("HYPER3D_API_KEY") or get_env("BLENDERMCP_HYPER3D_API_KEY")
    mode = (provider_mode or get_env("HYPER3D_MODE", "main_site") or "main_site").strip().lower()
    if mode not in {"main_site", "fal_ai"}:
        raise ValueError(f"unsupported HYPER3D_MODE {mode!r}; use 'main_site' or 'fal_ai'")
    if not api_key:
        raise ValueError(
            "HYPER3D_API_KEY (or BLENDERMCP_HYPER3D_API_KEY) is not set; configure it via environment "
            "or ~/.qwen-mm-plugins/config"
        )
    return api_key, mode


def _submit_main_site(
    api_key: str,
    text_prompt: str | None,
    images: list[str] | None,
    bbox: list[int] | None,
) -> dict[str, Any]:
    import requests

    files: list[tuple[str, Any]] = []
    for idx, src in enumerate(images or []):
        if re.match(r"^https?://", src, re.IGNORECASE):
            resp = requests.get(src, timeout=30)
            resp.raise_for_status()
            suffix = Path(src.split("?", 1)[0]).suffix or ".png"
            files.append(("images", (f"{idx:04d}{suffix}", resp.content)))
        else:
            p = Path(src).expanduser().resolve()
            if not p.is_file():
                raise ValueError(f"image file not found: {p}")
            files.append(("images", (f"{idx:04d}{p.suffix or '.png'}", p.read_bytes())))
    files.extend(
        [
            ("tier", (None, "Sketch")),
            ("mesh_mode", (None, "Raw")),
            ("texture_mode", (None, "high")),
        ]
    )
    if text_prompt:
        files.append(("prompt", (None, text_prompt)))
    if bbox:
        files.append(("bbox_condition", (None, json.dumps(bbox))))

    resp = requests.post(
        "https://hyperhuman.deemos.com/api/v2/rodin",
        headers={"Authorization": f"Bearer {api_key}"},
        files=files,
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    return {
        "provider_mode": "main_site",
        "task_uuid": data.get("uuid"),
        "subscription_key": (data.get("jobs") or {}).get("subscription_key"),
        "raw": data,
    }


def _submit_fal_ai(
    api_key: str,
    text_prompt: str | None,
    images: list[str] | None,
    bbox: list[int] | None,
) -> dict[str, Any]:
    import requests

    payload: dict[str, Any] = {"tier": "Sketch"}
    if text_prompt:
        payload["prompt"] = text_prompt
    if images:
        if any(not re.match(r"^https?://", src, re.IGNORECASE) for src in images):
            raise ValueError("fal_ai mode requires HTTP/HTTPS URLs for image_paths_or_urls")
        payload["input_image_urls"] = images
    if bbox:
        payload["bbox_condition"] = bbox

    resp = requests.post(
        "https://queue.fal.run/fal-ai/hyper3d/rodin",
        headers={"Authorization": f"Key {api_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    return {
        "provider_mode": "fal_ai",
        "request_id": data.get("request_id"),
        "raw": data,
    }


def _poll_status(api_key: str, mode: str, subscription_key: str | None, request_id: str | None) -> dict[str, Any]:
    import requests

    if mode == "main_site":
        if not subscription_key:
            raise ValueError("subscription_key is required for main_site polling")
        resp = requests.post(
            "https://hyperhuman.deemos.com/api/v2/status",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"subscription_key": subscription_key},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        statuses = [job.get("status") for job in data.get("jobs", [])]
        done = bool(statuses) and all(s == "Done" for s in statuses)
        failed = any(s in {"Failed", "Error", "Cancelled"} for s in statuses)
        return {"provider_mode": mode, "done": done, "failed": failed, "status_list": statuses}

    if not request_id:
        raise ValueError("request_id is required for fal_ai polling")
    resp = requests.get(
        f"https://queue.fal.run/fal-ai/hyper3d/requests/{request_id}/status",
        headers={"Authorization": f"Key {api_key}"},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    status = str(data.get("status") or "")
    return {
        "provider_mode": mode,
        "done": status == "COMPLETED",
        "failed": status in {"FAILED", "CANCELLED"},
        "status": status,
        "raw": data,
    }


def _download_glb(
    api_key: str,
    mode: str,
    task_uuid: str | None,
    request_id: str | None,
    output_dir: str,
    asset_name: str,
) -> dict[str, Any]:
    import requests

    dest_dir = Path(output_dir).expanduser().resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    glb_url: str | None = None

    if mode == "main_site":
        if not task_uuid:
            raise ValueError("task_uuid is required to download main_site assets")
        resp = requests.post(
            "https://hyperhuman.deemos.com/api/v2/download",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"task_uuid": task_uuid},
            timeout=30,
        )
        resp.raise_for_status()
        for item in resp.json().get("list", []):
            if str(item.get("name", "")).lower().endswith(".glb"):
                glb_url = item.get("url")
                break
    else:
        if not request_id:
            raise ValueError("request_id is required to download fal_ai assets")
        resp = requests.get(
            f"https://queue.fal.run/fal-ai/hyper3d/requests/{request_id}",
            headers={"Authorization": f"Key {api_key}"},
            timeout=30,
        )
        resp.raise_for_status()
        glb_url = (resp.json().get("model_mesh") or {}).get("url")

    if not glb_url:
        raise ValueError("no .glb download URL returned; verify that the generation job completed")

    out_path = dest_dir / f"{_safe_stem(asset_name)}.glb"
    with requests.get(glb_url, stream=True, timeout=120) as dl:
        dl.raise_for_status()
        with out_path.open("wb") as f:
            for chunk in dl.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)

    return {
        "provider_mode": mode,
        "glb_path": str(out_path),
        "file_size_bytes": out_path.stat().st_size,
        "source_url": glb_url,
    }


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate a textured 3D GLB asset via Hyper3D Rodin (supporting both main_site and fal_ai
    backends) and save it directly to disk so Blender, Three.js, Remotion (@remotion/three), or
    HyperFrames can import it. Generate single objects or props, then normalize scale, pivot, and
    materials in your scene.

    Args:
        action: Operation to perform. 'generate' submits, polls until completion, and downloads the
            .glb file in one call; 'submit', 'poll', and 'download' expose asynchronous step control.
        text_prompt: Short English description of the single 3D object to generate (required when
            image_paths_or_urls is omitted).
        image_paths_or_urls: Optional list of local image paths (main_site) or public HTTP/HTTPS
            image URLs (main_site or fal_ai) conditioning the 3D model.
        bbox_condition: Optional 3-element positive ratio [Length, Width, Height] controlling the
            generated model's bounding-box proportions.
        provider_mode: Hyper3D backend override ('main_site' or 'fal_ai'). Defaults to HYPER3D_MODE
            env/config or 'main_site'.
        task_uuid: Task UUID returned by 'submit' in main_site mode (used by 'download').
        subscription_key: Subscription key returned by 'submit' in main_site mode (used by 'poll').
        request_id: Request ID returned by 'submit' in fal_ai mode (used by 'poll' and 'download').
        output_dir: Directory where the downloaded .glb file is saved (required for 'generate' and
            'download').
        asset_name: Base filename (without extension) for the saved .glb asset. Default
            'hyper3d_asset'.
        poll_interval_sec: Polling interval in seconds for action='generate' (1-30). Default 5.0.
        timeout_sec: Maximum wait time in seconds for action='generate' (10-900). Default 300.
    """
    action = arguments.get("action", "generate")
    try:
        api_key, mode = _resolve_credentials(arguments.get("provider_mode"))
        if action == "submit":
            text_prompt = arguments.get("text_prompt")
            images = arguments.get("image_paths_or_urls")
            if not text_prompt and not images:
                return text_error("provide text_prompt and/or image_paths_or_urls")
            bbox = _normalize_bbox(arguments.get("bbox_condition"))
            res = (
                _submit_main_site(api_key, text_prompt, images, bbox)
                if mode == "main_site"
                else _submit_fal_ai(api_key, text_prompt, images, bbox)
            )
            return [json_text(res)]

        if action == "poll":
            res = _poll_status(api_key, mode, arguments.get("subscription_key"), arguments.get("request_id"))
            return [json_text(res)]

        if action == "download":
            output_dir = arguments.get("output_dir")
            if not output_dir:
                return text_error("output_dir is required for action='download'")
            res = _download_glb(
                api_key,
                mode,
                arguments.get("task_uuid"),
                arguments.get("request_id"),
                output_dir,
                arguments.get("asset_name", "hyper3d_asset"),
            )
            return [json_text(res)]

        # action == "generate": submit -> poll -> download
        output_dir = arguments.get("output_dir")
        if not output_dir:
            return text_error("output_dir is required for action='generate'")
        text_prompt = arguments.get("text_prompt")
        images = arguments.get("image_paths_or_urls")
        if not text_prompt and not images:
            return text_error("provide text_prompt and/or image_paths_or_urls")
        bbox = _normalize_bbox(arguments.get("bbox_condition"))

        submitted = (
            _submit_main_site(api_key, text_prompt, images, bbox)
            if mode == "main_site"
            else _submit_fal_ai(api_key, text_prompt, images, bbox)
        )
        deadline = time.monotonic() + int(arguments.get("timeout_sec", 300))
        interval = float(arguments.get("poll_interval_sec", 5.0))
        while True:
            status = _poll_status(api_key, mode, submitted.get("subscription_key"), submitted.get("request_id"))
            if status["failed"]:
                return text_error(f"Hyper3D generation failed: {json.dumps(status)}")
            if status["done"]:
                break
            if time.monotonic() >= deadline:
                return text_error(
                    f"Hyper3D generation timed out; resume with action='poll'/'download' using {json.dumps(submitted)}"
                )
            time.sleep(interval)

        downloaded = _download_glb(
            api_key,
            mode,
            submitted.get("task_uuid"),
            submitted.get("request_id"),
            output_dir,
            arguments.get("asset_name", "hyper3d_asset"),
        )
        downloaded["task_uuid"] = submitted.get("task_uuid")
        downloaded["request_id"] = submitted.get("request_id")
        return [json_text(downloaded)]
    except Exception as exc:
        return text_error(str(exc))

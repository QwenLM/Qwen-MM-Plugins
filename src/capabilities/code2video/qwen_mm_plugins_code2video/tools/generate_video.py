"""MCP tool: 2D video clip generation via DashScope Wan (wan2.7-t2v / wan2.7-i2v)."""

from __future__ import annotations

import hashlib
from http import HTTPStatus
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from shared.content import json_text, text_error
from shared.env import get_env


class GenerateVideoArgs(BaseModel):
    mode: Literal["text_to_video", "first_frame", "first_last_frame"] = "text_to_video"
    prompt: str
    first_frame_url: Optional[str] = None
    last_frame_url: Optional[str] = None
    size: str = "1280*720"
    duration: int = Field(default=5, ge=2, le=15)
    negative_prompt: str = ""
    prompt_extend: bool = True
    seed: int = 12345
    output_dir: Optional[str] = None


TOOL = {"name": "generate_video", "args": GenerateVideoArgs}

_WAN27_SIZE_PRESETS = {
    "1280*720": ("720P", "16:9"),
    "720*1280": ("720P", "9:16"),
    "960*960": ("720P", "1:1"),
    "1024*1024": ("720P", "1:1"),
    "1920*1080": ("1080P", "16:9"),
}


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate a 2D video clip via DashScope Wan 2.7 (wan2.7-t2v / wan2.7-i2v) for embedding as
    B-roll, generative backdrops, or hybrid live-action footage inside HyperFrames, Remotion, or
    Blender compositions.

    Args:
        mode: Generation mode: 'text_to_video' (wan2.7-t2v), 'first_frame' (wan2.7-i2v from an
            opening frame), or 'first_last_frame' (wan2.7-i2v interpolating between two frames).
        prompt: Cinematic video description specifying subject motion, camera movement, and visual
            style.
        first_frame_url: Public HTTP/HTTPS image URL for the opening frame (required for
            'first_frame' and 'first_last_frame').
        last_frame_url: Public HTTP/HTTPS image URL for the closing frame (required for
            'first_last_frame').
        size: Resolution preset: '1280*720', '720*1280', '960*960', '1024*1024', or '1920*1080'.
            Default '1280*720'. Image-guided modes use the opening image's aspect ratio, so this
            selects only the 720P/1080P resolution tier in those modes.
        duration: Video duration in seconds (2-15). Default 5.
        negative_prompt: Undesired artifacts to avoid in the generated clip.
        prompt_extend: Enable Wan prompt rewriting for richer visual motion. Default true.
        seed: Integer random seed for reproducibility. Default 12345.
        output_dir: Optional local directory where the generated MP4 clip will be saved.
    """
    prompt = arguments.get("prompt") or ""
    if not prompt:
        return text_error("prompt is required")

    mode = arguments.get("mode", "text_to_video")
    first_frame_url = arguments.get("first_frame_url")
    last_frame_url = arguments.get("last_frame_url")
    size = arguments.get("size", "1280*720")
    preset = _WAN27_SIZE_PRESETS.get(size)
    if preset is None:
        return text_error(f"unsupported size {size!r}; use one of: {', '.join(_WAN27_SIZE_PRESETS)}")
    resolution, ratio = preset

    if mode == "first_frame" and not first_frame_url:
        return text_error("first_frame_url is required for first_frame mode")
    if mode == "first_last_frame" and (not first_frame_url or not last_frame_url):
        return text_error("both first_frame_url and last_frame_url are required for first_last_frame mode")

    api_key = get_env("DASHSCOPE_API_KEY")
    if not api_key:
        return text_error("DASHSCOPE_API_KEY not set")

    try:
        import dashscope
        from dashscope import VideoSynthesis
    except ImportError:
        return text_error("missing dependency. Install with: pip install dashscope")

    from shared.api_dashscope import API_V1, retry_call, save_url_to_dir

    duration = int(arguments.get("duration", 5))
    negative_prompt = arguments.get("negative_prompt", "")
    prompt_extend = bool(arguments.get("prompt_extend", True))
    seed = int(arguments.get("seed", 12345))
    output_dir = arguments.get("output_dir")

    try:
        dashscope.base_http_api_url = API_V1
        if mode == "text_to_video":
            model = "wan2.7-t2v"
            rsp = retry_call(
                VideoSynthesis.call,
                api_key=api_key,
                model=model,
                prompt=prompt,
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                negative_prompt=negative_prompt,
                prompt_extend=prompt_extend,
                watermark=False,
                seed=seed,
            )
        else:
            model = "wan2.7-i2v"
            media: list[dict[str, str]] = [{"type": "first_frame", "url": str(first_frame_url)}]
            if mode == "first_last_frame":
                media.append({"type": "last_frame", "url": str(last_frame_url)})
            rsp = retry_call(
                VideoSynthesis.call,
                api_key=api_key,
                model=model,
                prompt=prompt,
                media=media,
                resolution=resolution,
                duration=duration,
                negative_prompt=negative_prompt,
                prompt_extend=prompt_extend,
                watermark=False,
                seed=seed,
            )

        if rsp.status_code != HTTPStatus.OK:
            return text_error(f"[{rsp.code}] {rsp.message}")
        if getattr(rsp.output, "task_status", None) != "SUCCEEDED":
            return text_error(f"video generation did not succeed: {getattr(rsp.output, 'task_status', 'UNKNOWN')}")

        video_url = rsp.output.video_url
        saved_path: str | None = None
        if output_dir:
            out_dir = Path(output_dir).expanduser().resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            key = hashlib.sha256(video_url.encode("utf-8")).hexdigest()[:16]
            dest = out_dir / f"wan_{mode}_{key}.mp4"
            save_url_to_dir(video_url, str(dest), timeout=180)
            saved_path = str(dest)

        return [
            json_text(
                {
                    "model": model,
                    "mode": mode,
                    "resolution": resolution,
                    "ratio": ratio if mode == "text_to_video" else None,
                    "duration_seconds": duration,
                    "video_url": video_url,
                    "saved_path": saved_path,
                }
            )
        ]
    except Exception as exc:
        return text_error(str(exc))

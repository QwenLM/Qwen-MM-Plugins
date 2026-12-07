"""MCP tool: extract timeline keyframes, native detail frames, or a contact sheet for visual review."""

from __future__ import annotations

import base64
import math
from io import BytesIO
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from shared.content import image as image_block
from shared.content import require_file, text, text_error
from shared.env import VIDEO_MIN_PIXELS
from shared.image import find_font, image_to_content, smart_resize
from shared.video import extract_frames_by_seeking, format_timestamp, get_video_info


class InspectVideoFramesArgs(BaseModel):
    video_path: str
    mode: Literal["timeline", "native_detail", "contact_sheet"] = "timeline"
    num_frames: int = Field(default=6, ge=1, le=16)
    timestamps: Optional[list[float]] = Field(default=None, max_length=16)
    start_sec: Optional[float] = Field(default=None, ge=0.0)
    end_sec: Optional[float] = Field(default=None, ge=0.0)


TOOL = {"name": "inspect_video_frames", "args": InspectVideoFramesArgs}


def _select_timestamps(
    duration: float,
    num_frames: int,
    explicit: list[float] | None,
    start_sec: float | None,
    end_sec: float | None,
) -> list[float]:
    if explicit:
        if len(explicit) > 16 or any(not math.isfinite(t) for t in explicit):
            raise ValueError("timestamps must contain at most 16 finite values")
        clamped = [max(0.0, min(float(t), max(duration - 0.02, 0.0))) for t in explicit]
        return clamped
    lo = max(0.0, float(start_sec or 0.0))
    hi = min(duration, float(end_sec)) if end_sec is not None else duration
    if hi <= lo:
        raise ValueError("sampling window must overlap the video and end after start_sec")
    safe_hi = max(lo, hi - 0.03)
    if num_frames == 1 or safe_hi <= lo:
        return [round(lo, 3)]
    step = (safe_hi - lo) / (num_frames - 1)
    return [round(lo + i * step, 3) for i in range(num_frames)]


def _build_contact_sheet(frames: list[tuple[float, str]], max_seconds: float):
    from PIL import Image, ImageDraw

    pil_frames = []
    for ts, b64 in frames:
        img = Image.open(BytesIO(base64.b64decode(b64))).convert("RGB")
        pil_frames.append((ts, img))

    cols = min(4, max(1, math.ceil(math.sqrt(len(pil_frames)))))
    rows = math.ceil(len(pil_frames) / cols)
    cell_w = 480
    first_w, first_h = pil_frames[0][1].size
    cell_h = max(120, int(round(cell_w * first_h / max(first_w, 1))))
    pad = 12
    sheet = Image.new("RGB", (cols * cell_w + (cols + 1) * pad, rows * cell_h + (rows + 1) * pad), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    font = find_font(18)

    for idx, (ts, img) in enumerate(pil_frames):
        r, c = divmod(idx, cols)
        x = pad + c * (cell_w + pad)
        y = pad + r * (cell_h + pad)
        resized = img.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
        sheet.paste(resized, (x, y))
        label = f"t={format_timestamp(ts, max_seconds)}"
        bbox = draw.textbbox((0, 0), label, font=font)
        lw = bbox[2] - bbox[0] + 12
        lh = bbox[3] - bbox[1] + 8
        draw.rectangle([x + 6, y + 6, x + 6 + lw, y + 6 + lh], fill=(0, 0, 0))
        draw.text((x + 12, y + 10), label, fill=(255, 255, 255), font=font)

    return sheet


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract rendered video frames as MCP images for visual inspection during the
    code-render-inspect loop. Use 'timeline' for evenly spaced scene progression, 'native_detail'
    for high-resolution inspection of fine text, geometry, contact, and shading (avoiding thumbnail
    artifacts), or 'contact_sheet' for a compact labeled grid overview.

    Args:
        video_path: Path to the rendered video file to inspect.
        mode: Inspection mode. 'timeline' returns individual resized keyframes across the timeline;
            'native_detail' returns up to 4 high/native-resolution frames at explicit timestamps;
            'contact_sheet' stitches up to 16 labeled frames into one overview grid.
        num_frames: Number of frames to sample when timestamps is omitted (1-16). Default 6.
        timestamps: Explicit list of up to 16 timestamps in seconds to extract (recommended for
            'native_detail', max 4 frames in native_detail mode).
        start_sec: Optional start timestamp in seconds for the sampling window.
        end_sec: Optional end timestamp in seconds for the sampling window.
    """
    err = require_file(arguments["video_path"])
    if err:
        return err

    video_path = arguments["video_path"]
    mode = arguments.get("mode", "timeline")
    num_frames = int(arguments.get("num_frames", 6))
    explicit = arguments.get("timestamps")
    start_sec = arguments.get("start_sec")
    end_sec = arguments.get("end_sec")

    try:
        info = get_video_info(video_path)
        duration = float(info.get("duration") or 0.0)
        orig_w = int(info.get("width") or 1920)
        orig_h = int(info.get("height") or 1080)
        if duration <= 0 or not math.isfinite(duration):
            return text_error("video has zero or unknown duration")

        sample_ts = _select_timestamps(duration, num_frames, explicit, start_sec, end_sec)
        if mode == "native_detail":
            sample_ts = sample_ts[:4]
            target_h, target_w = orig_h, orig_w
            quality = 2
        elif mode == "contact_sheet":
            target_h, target_w = smart_resize(orig_h, orig_w, VIDEO_MIN_PIXELS, 480 * 480)
            quality = 4
        else:
            target_h, target_w = smart_resize(orig_h, orig_w, VIDEO_MIN_PIXELS, 960 * 540)
            quality = 3

        frames = extract_frames_by_seeking(video_path, sample_ts, target_h, target_w, quality=quality)
        if not frames:
            return text_error("failed to extract any frames from video")

        summary = (
            f"Video: {orig_w}x{orig_h}, {info.get('native_fps', 0):.2f} fps, {duration:.2f}s | "
            f"mode={mode}, extracted {len(frames)} frame(s)"
        )
        blocks: list[dict[str, Any]] = [text(summary)]

        if mode == "contact_sheet":
            sheet = _build_contact_sheet(frames, duration)
            blocks.append(image_to_content(sheet, budget="large"))
            return blocks

        for ts, b64 in frames:
            blocks.append(text(f"Frame at t={format_timestamp(ts, duration)} ({target_w}x{target_h})"))
            blocks.append(image_block(b64, mime="image/jpeg"))
        return blocks
    except Exception as exc:
        return text_error(str(exc))

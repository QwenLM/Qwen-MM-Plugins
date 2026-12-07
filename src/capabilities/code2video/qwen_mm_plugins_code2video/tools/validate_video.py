"""MCP tool: technical delivery validation for rendered Code2Video MP4 files."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from array import array
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from shared.content import json_text, require_file, text_error
from shared.env import get_int_env
from shared.syscmd import find_tool


class ValidateVideoArgs(BaseModel):
    video_path: str
    expected_width: Optional[int] = Field(default=None, ge=2, le=8192)
    expected_height: Optional[int] = Field(default=None, ge=2, le=8192)
    expected_fps: Optional[float] = Field(default=None, gt=0)
    expected_frame_count: Optional[int] = Field(default=None, ge=1)
    min_duration: Optional[float] = Field(default=None, gt=0)
    max_duration: Optional[float] = Field(default=None, gt=0)
    require_h264_yuv420p: bool = True
    require_audio: Optional[bool] = None
    full_decode: bool = True


TOOL = {"name": "validate_video", "args": ValidateVideoArgs}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_fps(rate_str: str | None) -> float | None:
    if not rate_str or rate_str in ("0/0", "N/A"):
        return None
    try:
        return float(Fraction(rate_str))
    except (ValueError, ZeroDivisionError):
        return None


def measure_audio_signal(media_path: Path, duration_seconds: float, ffmpeg: str) -> dict[str, Any]:
    """Decode audio to 48 kHz stereo s16le PCM and measure peak level (-60 dBFS silence floor)."""
    timeout = max(get_int_env("QWEN_MM_FFMPEG_TIMEOUT"), int(duration_seconds * 2) + 30)
    cmd = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(media_path),
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-f",
        "s16le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if proc.returncode != 0 or not proc.stdout:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()[-400:]
        raise ValueError(f"audio stream could not be decoded: {stderr or 'empty pcm output'}")
    pcm = proc.stdout
    usable_len = len(pcm) - (len(pcm) % 4)
    if usable_len == 0:
        raise ValueError("decoded audio stream contains zero samples")
    pcm = pcm[:usable_len]
    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = max((abs(s) for s in samples), default=0)
    peak_dbfs = round(20.0 * math.log10(peak / 32768.0), 3) if peak > 0 else float("-inf")
    audio_dur = (usable_len // 4) / 48000.0
    return {
        "duration_seconds": round(audio_dur, 4),
        "sample_rate": 48000,
        "channels": 2,
        "peak_amplitude": peak,
        "peak_dbfs": peak_dbfs if math.isfinite(peak_dbfs) else -120.0,
        "non_silent": peak >= 33,  # ~ -60 dBFS audibility floor
    }


def validate_video_file(
    video_path: Path,
    *,
    expected_width: int | None = None,
    expected_height: int | None = None,
    expected_fps: float | None = None,
    expected_frame_count: int | None = None,
    min_duration: float | None = None,
    max_duration: float | None = None,
    require_h264_yuv420p: bool = True,
    require_audio: bool | None = None,
    full_decode: bool = True,
) -> dict[str, Any]:
    """Validate technical delivery compliance of a rendered video file."""
    ffprobe = find_tool("ffprobe")
    ffmpeg = find_tool("ffmpeg")
    timeout = get_int_env("QWEN_MM_FFMPEG_TIMEOUT")

    probe_cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(video_path),
    ]
    probe_proc = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=timeout)
    if probe_proc.returncode != 0:
        raise ValueError(f"ffprobe failed: {probe_proc.stderr.strip()[-400:]}")
    probe = json.loads(probe_proc.stdout)
    streams = probe.get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not v_streams:
        raise ValueError("file has no video stream")

    vs = v_streams[0]
    fmt = probe.get("format", {})
    width = int(vs.get("width") or 0)
    height = int(vs.get("height") or 0)
    codec = str(vs.get("codec_name") or "")
    pix_fmt = str(vs.get("pix_fmt") or "")
    fps = _parse_fps(vs.get("avg_frame_rate")) or _parse_fps(vs.get("r_frame_rate"))
    raw_count = vs.get("nb_frames")
    frame_count = int(raw_count) if str(raw_count).isdigit() else None
    raw_duration = vs.get("duration") or fmt.get("duration")
    duration = float(raw_duration) if raw_duration not in (None, "N/A") else 0.0
    has_audio = bool(a_streams)

    issues: list[str] = []
    if width <= 0 or height <= 0:
        issues.append(f"invalid video dimensions: {width}x{height}")
    if duration <= 0 or not math.isfinite(duration):
        issues.append("video duration must be positive")
    if require_h264_yuv420p:
        if codec != "h264":
            issues.append(f"codec is {codec!r}, expected 'h264'")
        if pix_fmt != "yuv420p":
            issues.append(f"pixel format is {pix_fmt!r}, expected 'yuv420p'")
    if expected_width is not None and width != expected_width:
        issues.append(f"width is {width}, expected {expected_width}")
    if expected_height is not None and height != expected_height:
        issues.append(f"height is {height}, expected {expected_height}")
    if expected_fps is not None:
        if fps is None or not math.isclose(fps, expected_fps, rel_tol=0.0, abs_tol=0.01):
            issues.append(f"fps is {fps}, expected {expected_fps}")
    if expected_frame_count is not None and frame_count != expected_frame_count:
        issues.append(f"frame count is {frame_count}, expected {expected_frame_count}")
    if min_duration is not None and duration < min_duration - 0.05:
        issues.append(f"duration {duration:.3f}s is shorter than minimum {min_duration}s")
    if max_duration is not None and duration > max_duration + 0.05:
        issues.append(f"duration {duration:.3f}s exceeds maximum {max_duration}s")

    if full_decode:
        decode_timeout = max(timeout, int(duration * 2) + 30)
        dec = subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-err_detect",
                "explode",
                "-i",
                str(video_path),
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=decode_timeout,
        )
        if dec.returncode != 0:
            issues.append(f"full decode failed: {dec.stderr.strip()[-400:]}")

    audio_metrics: dict[str, Any] | None = None
    if has_audio:
        try:
            audio_metrics = measure_audio_signal(video_path, max(duration, 1.0), ffmpeg)
            if require_audio is True and not audio_metrics["non_silent"]:
                issues.append(f"audio stream is effectively silent (peak {audio_metrics['peak_dbfs']} dBFS < -60 dBFS)")
            if require_audio is True and audio_metrics["duration_seconds"] < duration - 0.1:
                issues.append("audio duration does not cover video duration")
        except ValueError as exc:
            issues.append(str(exc))

    if require_audio is True and not has_audio:
        issues.append("missing required audio stream")
    elif require_audio is False and has_audio:
        issues.append("unexpected audio stream present when silent output was requested")

    return {
        "passed": not issues,
        "issues": issues,
        "video_path": str(video_path.resolve()),
        "video_sha256": _sha256_file(video_path),
        "file_size_bytes": video_path.stat().st_size,
        "metadata": {
            "width": width,
            "height": height,
            "fps": round(fps, 4) if fps is not None else None,
            "frame_count": frame_count,
            "duration_seconds": round(duration, 4),
            "codec": codec,
            "pix_fmt": pix_fmt,
            "has_audio": has_audio,
            "audio_codec": a_streams[0].get("codec_name") if has_audio else None,
        },
        "audio_metrics": audio_metrics,
        "full_decode_checked": full_decode,
    }


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Verify technical delivery compliance of a rendered video file (resolution, FPS, H.264/yuv420p,
    full frame decode integrity, audio stream audibility >= -60 dBFS, and SHA-256 fingerprint).
    Technical verification does not replace visual inspection of rendered frames.

    Args:
        video_path: Path to the rendered MP4 video file to validate.
        expected_width: Optional required frame width in pixels (e.g. 1920).
        expected_height: Optional required frame height in pixels (e.g. 1080).
        expected_fps: Optional required frame rate (e.g. 30 or 24).
        expected_frame_count: Optional exact required number of video frames.
        min_duration: Optional minimum acceptable duration in seconds.
        max_duration: Optional maximum acceptable duration in seconds.
        require_h264_yuv420p: Require H.264 video codec and 8-bit yuv420p pixel format. Default true.
        require_audio: Set true to require an audible non-silent audio track, false to require silent
            output, or omit to inspect audio without enforcing presence/absence.
        full_decode: Run a strict full-file FFmpeg decode check (-xerror -err_detect explode) to
            catch corrupted packets or truncated streams. Default true.
    """
    err = require_file(arguments["video_path"])
    if err:
        return err

    try:
        report = validate_video_file(
            Path(arguments["video_path"]),
            expected_width=arguments.get("expected_width"),
            expected_height=arguments.get("expected_height"),
            expected_fps=arguments.get("expected_fps"),
            expected_frame_count=arguments.get("expected_frame_count"),
            min_duration=arguments.get("min_duration"),
            max_duration=arguments.get("max_duration"),
            require_h264_yuv420p=bool(arguments.get("require_h264_yuv420p", True)),
            require_audio=arguments.get("require_audio"),
            full_decode=bool(arguments.get("full_decode", True)),
        )
        return [json_text(report)]
    except Exception as exc:
        return text_error(str(exc))

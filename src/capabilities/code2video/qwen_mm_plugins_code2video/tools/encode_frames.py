"""MCP tool: encode deterministic PNG frame sequences into compliant H.264 MP4 with optional audio."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from shared.content import json_text, text_error
from shared.env import get_int_env
from shared.syscmd import find_tool

from .validate_video import measure_audio_signal, validate_video_file


class EncodeFramesArgs(BaseModel):
    output_path: str
    frames_dir: Optional[str] = None
    manifest_path: Optional[str] = None
    glob_pattern: str = "*.png"
    fps: int = Field(default=30, ge=1, le=120)
    crf: int = Field(default=18, ge=0, le=51)
    soundtrack_path: Optional[str] = None
    audio_copy_path: Optional[str] = None
    overwrite: bool = False
    verify: bool = True


TOOL = {"name": "encode_frames", "args": EncodeFramesArgs}


def _collect_frame_paths(
    frames_dir: str | None,
    manifest_path: str | None,
    glob_pattern: str,
) -> tuple[list[Path], int | None]:
    if bool(frames_dir) == bool(manifest_path):
        raise ValueError("Provide exactly one of frames_dir or manifest_path")

    if manifest_path:
        mp = Path(manifest_path).expanduser().resolve()
        if not mp.is_file():
            raise ValueError(f"manifest_path not found: {mp}")
        data = json.loads(mp.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("manifest_path must contain a JSON object")
        entries = data.get("frames")
        if not isinstance(entries, list) or not entries:
            raise ValueError("manifest_path contains no frames entries")
        if any(
            not isinstance(item, dict)
            or type(item.get("frame")) is not int
            or item["frame"] < 0
            or not isinstance(item.get("path"), str)
            for item in entries
        ):
            raise ValueError("each manifest frame needs a nonnegative integer frame index and a path")
        sorted_entries = sorted(entries, key=lambda item: item["frame"])
        indices = [item["frame"] for item in sorted_entries]
        if indices != list(range(indices[0], indices[0] + len(indices))):
            raise ValueError("manifest frame indices must be consecutive and unique")
        paths: list[Path] = []
        for item in sorted_entries:
            rel = Path(item["path"])
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"unsafe frame path in manifest: {item['path']}")
            resolved = (mp.parent / rel).resolve()
            if not resolved.is_relative_to(mp.parent) or not resolved.is_file():
                raise ValueError(f"missing frame listed in manifest: {resolved}")
            paths.append(resolved)
        manifest_fps = data.get("fps")
        if manifest_fps is not None and (type(manifest_fps) is not int or not 1 <= manifest_fps <= 120):
            raise ValueError("manifest fps must be an integer between 1 and 120")
        return paths, manifest_fps

    directory = Path(frames_dir or "").expanduser().resolve()
    if not directory.is_dir():
        raise ValueError(f"frames_dir not found: {directory}")
    paths = sorted(p for p in directory.glob(glob_pattern) if p.is_file())
    if not paths:
        raise ValueError(f"no frames matching {glob_pattern!r} in {directory}")
    return paths, None


def _write_concat_file(frame_paths: list[Path], fps: int, dest: Path) -> None:
    frame_duration = f"{1.0 / fps:.10f}"
    lines: list[str] = []
    for p in frame_paths:
        if "\n" in str(p) or "\r" in str(p):
            raise ValueError("frame paths cannot contain line breaks")
        escaped = str(p).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
        # The image demuxer otherwise uses a 1/25 time base, rounding timestamps and
        # duplicating/dropping frames when the requested rate differs from 25 fps.
        lines.append(f"option framerate {fps}")
        lines.append(f"duration {frame_duration}")
    # Repeat final frame per FFmpeg concat demuxer spec so last frame keeps full duration.
    last_escaped = str(frame_paths[-1]).replace("'", "'\\''")
    lines.append(f"file '{last_escaped}'")
    lines.append(f"option framerate {fps}")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Encode an ordered PNG/image frame sequence (from Blender, Three.js, Remotion, or HyperFrames)
    into a delivery-compliant H.264 (yuv420p, +faststart) MP4 video, optionally muxing an AAC
    soundtrack or stream-copying aligned reference audio, and running full post-encode verification.

    Args:
        output_path: Destination MP4 file path (must end with .mp4).
        frames_dir: Directory containing sorted frame images (mutually exclusive with manifest_path).
        manifest_path: Path to a frames.json manifest listing ordered frame files and optional fps
            (mutually exclusive with frames_dir).
        glob_pattern: Glob pattern used with frames_dir to locate frames in lexicographic order.
            Default '*.png'.
        fps: Output frame rate in frames per second (overridden by manifest fps when present).
            Default 30.
        crf: H.264 constant rate factor (0-51; lower is higher quality). Default 18.
        soundtrack_path: Optional prepared audio file (WAV/FLAC/MP3/AAC) to validate as audible
            (>= -60 dBFS) and mux as 192k 48 kHz AAC. Mutually exclusive with audio_copy_path.
        audio_copy_path: Optional aligned reference audio/video file whose audio stream is copied
            unchanged. Mutually exclusive with soundtrack_path.
        overwrite: Allow replacing an existing output_path file. Default false.
        verify: Run strict full-decode validation on the resulting MP4 before publishing. Default
            true.
    """
    output = Path(arguments["output_path"]).expanduser().resolve()
    if output.suffix.lower() != ".mp4":
        return text_error("output_path must have a .mp4 extension")
    overwrite = bool(arguments.get("overwrite", False))
    if output.exists() and not overwrite:
        return text_error(f"output_path already exists (set overwrite=true to replace): {output}")

    soundtrack_path = arguments.get("soundtrack_path")
    audio_copy_path = arguments.get("audio_copy_path")
    if soundtrack_path and audio_copy_path:
        return text_error("provide either soundtrack_path or audio_copy_path, not both")

    try:
        frame_paths, manifest_fps = _collect_frame_paths(
            arguments.get("frames_dir"),
            arguments.get("manifest_path"),
            arguments.get("glob_pattern", "*.png"),
        )
        fps = manifest_fps or int(arguments.get("fps", 30))
        crf = int(arguments.get("crf", 18))
        verify = bool(arguments.get("verify", True))
        duration_seconds = len(frame_paths) / float(fps)

        ffmpeg = find_tool("ffmpeg")
        timeout = max(get_int_env("QWEN_MM_FFMPEG_TIMEOUT"), int(duration_seconds * 4) + 60)

        from PIL import Image

        with Image.open(frame_paths[0]) as first_img:
            width, height = first_img.size
        if width % 2 != 0 or height % 2 != 0:
            return text_error(f"H.264 yuv420p requires even dimensions, got {width}x{height}")
        for frame_path in frame_paths[1:]:
            with Image.open(frame_path) as img:
                if img.size != (width, height):
                    return text_error(f"frame dimensions differ from {width}x{height}: {frame_path}")

        output.parent.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=f".{output.stem}.encode-", dir=output.parent))
        try:
            concat_list = work_dir / "frames.txt"
            _write_concat_file(frame_paths, fps, concat_list)
            video_only = work_dir / "video_only.mp4"

            encode_cmd = [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-vsync",
                "cfr",
                "-r",
                str(fps),
                "-frames:v",
                str(len(frame_paths)),
                "-c:v",
                "libx264",
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(video_only),
            ]
            proc = subprocess.run(encode_cmd, capture_output=True, text=True, timeout=timeout)
            if proc.returncode != 0:
                return text_error(f"ffmpeg video encoding failed: {proc.stderr.strip()[-500:]}")

            final_candidate = video_only
            audio_mode = "none"
            if soundtrack_path:
                src_audio = Path(soundtrack_path).expanduser().resolve()
                if not src_audio.is_file():
                    return text_error(f"soundtrack_path not found: {src_audio}")
                metrics = measure_audio_signal(src_audio, duration_seconds, ffmpeg)
                if not metrics["non_silent"]:
                    return text_error(f"soundtrack is silent or below -60 dBFS (peak {metrics['peak_dbfs']} dBFS)")
                if metrics["duration_seconds"] < duration_seconds - 0.1:
                    return text_error(
                        f"soundtrack duration ({metrics['duration_seconds']}s) does not cover video "
                        f"duration ({duration_seconds:.3f}s)"
                    )
                muxed = work_dir / "with_soundtrack.mp4"
                mux_cmd = [
                    ffmpeg,
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(video_only),
                    "-i",
                    str(src_audio),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-t",
                    f"{duration_seconds:.6f}",
                    "-movflags",
                    "+faststart",
                    str(muxed),
                ]
                mux_proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=timeout)
                if mux_proc.returncode != 0:
                    return text_error(f"ffmpeg soundtrack muxing failed: {mux_proc.stderr.strip()[-500:]}")
                final_candidate = muxed
                audio_mode = "soundtrack_aac"
            elif audio_copy_path:
                src_audio = Path(audio_copy_path).expanduser().resolve()
                if not src_audio.is_file():
                    return text_error(f"audio_copy_path not found: {src_audio}")
                metrics = measure_audio_signal(src_audio, duration_seconds, ffmpeg)
                if not metrics["non_silent"]:
                    return text_error("reference audio is silent or below -60 dBFS")
                if metrics["duration_seconds"] < duration_seconds - 0.1:
                    return text_error("reference audio duration does not cover video duration")
                muxed = work_dir / "with_ref_audio.mp4"
                mux_cmd = [
                    ffmpeg,
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(video_only),
                    "-i",
                    str(src_audio),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "copy",
                    "-t",
                    f"{duration_seconds:.6f}",
                    "-movflags",
                    "+faststart",
                    str(muxed),
                ]
                mux_proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=timeout)
                if mux_proc.returncode != 0:
                    return text_error(f"ffmpeg audio copy muxing failed: {mux_proc.stderr.strip()[-500:]}")
                final_candidate = muxed
                audio_mode = "stream_copy"

            validation: dict[str, Any] | None = None
            if verify:
                validation = validate_video_file(
                    final_candidate,
                    expected_width=width,
                    expected_height=height,
                    expected_fps=float(fps),
                    expected_frame_count=len(frame_paths),
                    min_duration=duration_seconds,
                    max_duration=duration_seconds,
                    require_h264_yuv420p=True,
                    require_audio=(audio_mode != "none"),
                    full_decode=True,
                )
                if not validation["passed"]:
                    return text_error("post-encode validation failed: " + "; ".join(validation["issues"]))

            if not overwrite and output.exists():
                return text_error(f"output_path already exists: {output}")
            final_candidate.replace(output)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

        result: dict[str, Any] = {
            "output_path": str(output),
            "frame_count": len(frame_paths),
            "width": width,
            "height": height,
            "fps": fps,
            "duration_seconds": round(duration_seconds, 4),
            "audio_mode": audio_mode,
            "verified": verify,
        }
        if validation is not None:
            result["video_sha256"] = validation["video_sha256"]
            result["audio_metrics"] = validation["audio_metrics"]
        return [json_text(result)]
    except Exception as exc:
        return text_error(str(exc))

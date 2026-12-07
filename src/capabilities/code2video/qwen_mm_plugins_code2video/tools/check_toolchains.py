"""MCP tool: probe local Code2Video rendering toolchains and configured generation APIs."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from shared.content import json_text
from shared.env import get_env
from shared.syscmd import which_tool


class CheckToolchainsArgs(BaseModel):
    include_gpu: bool = True


TOOL = {"name": "check_toolchains", "args": CheckToolchainsArgs}


def _run_version(cmd: list[str], timeout: int = 10) -> str | None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    output = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode != 0 or not output:
        return None
    return output.splitlines()[0].strip()


def _parse_node_major(version: str | None) -> int | None:
    if not version:
        return None
    token = version.lstrip("v").split(".", 1)[0]
    return int(token) if token.isdigit() else None


def _find_browser() -> dict[str, Any]:
    candidates = [
        ("PUPPETEER_EXECUTABLE_PATH", get_env("PUPPETEER_EXECUTABLE_PATH")),
        ("REMOTION_BROWSER_EXECUTABLE", get_env("REMOTION_BROWSER_EXECUTABLE")),
    ]
    for env_name, raw in candidates:
        if raw:
            p = Path(raw).expanduser()
            if p.is_file():
                return {"available": True, "path": str(p), "source": env_name}
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = which_tool(name) or shutil.which(name)
        if found:
            return {"available": True, "path": found, "source": f"PATH:{name}"}
    return {
        "available": False,
        "path": None,
        "source": None,
        "note": "No system browser detected; Remotion/HyperFrames/Playwright can download Chrome on demand.",
    }


def _probe_gpu() -> dict[str, Any]:
    nvidia_smi = which_tool("nvidia-smi") or shutil.which("nvidia-smi")
    if not nvidia_smi:
        return {"nvidia_gpu_available": False, "devices": []}
    try:
        proc = subprocess.run(
            [nvidia_smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return {"nvidia_gpu_available": False, "devices": []}
    if proc.returncode != 0:
        return {"nvidia_gpu_available": False, "devices": []}
    devices = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return {"nvidia_gpu_available": bool(devices), "devices": devices}


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Inspect local availability of the four Code2Video rendering stacks (Blender, Three.js,
    Remotion, HyperFrames), FFmpeg/ffprobe media tools, optional GPU hardware, and configured
    3D/2D/video/TTS generation API credentials (boolean presence only; secrets are never printed).

    Args:
        include_gpu: Whether to probe NVIDIA GPU hardware via nvidia-smi. Default true.
    """
    include_gpu = bool(arguments.get("include_gpu", True))

    ffmpeg = which_tool("ffmpeg")
    ffprobe = which_tool("ffprobe")
    node = which_tool("node")
    npm = which_tool("npm")
    npx = which_tool("npx")
    node_version = _run_version([node, "--version"]) if node else None
    node_major = _parse_node_major(node_version)
    node_22_ok = node_major is not None and node_major >= 22

    blender_cfg = get_env("BLENDER_BINARY")
    blender = (
        str(Path(blender_cfg).expanduser())
        if blender_cfg and Path(blender_cfg).expanduser().is_file()
        else which_tool("blender")
    )
    blender_version = _run_version([blender, "--version"]) if blender else None

    hyperframes_bin = which_tool("hyperframes")
    browser = _find_browser()

    has_dashscope = bool(get_env("DASHSCOPE_API_KEY"))
    has_hyper3d = bool(get_env("HYPER3D_API_KEY") or get_env("BLENDERMCP_HYPER3D_API_KEY"))
    has_hunyuan_cloud = bool(
        (get_env("HUNYUAN3D_SECRET_ID") or get_env("BLENDERMCP_HUNYUAN3D_SECRET_ID"))
        and (get_env("HUNYUAN3D_SECRET_KEY") or get_env("BLENDERMCP_HUNYUAN3D_SECRET_KEY"))
    )
    has_hunyuan_local = bool(get_env("HUNYUAN3D_API_URL") or get_env("BLENDERMCP_HUNYUAN3D_API_URL"))

    report: dict[str, Any] = {
        "media": {
            "ffmpeg": {
                "available": bool(ffmpeg),
                "path": ffmpeg,
                "version": _run_version([ffmpeg, "-version"]) if ffmpeg else None,
            },
            "ffprobe": {"available": bool(ffprobe), "path": ffprobe},
        },
        "stacks": {
            "blender": {
                "ready": bool(blender and ffmpeg),
                "binary": blender,
                "version": blender_version,
            },
            "threejs": {
                "ready": bool(node and npm and ffmpeg),
                "node": node,
                "node_version": node_version,
                "browser": browser,
            },
            "remotion": {
                "ready": bool(node_22_ok and npm and npx and ffmpeg),
                "node": node,
                "node_version": node_version,
                "node_ge_22": node_22_ok,
                "browser": browser,
            },
            "hyperframes": {
                "ready": bool(node_22_ok and npx and ffmpeg),
                "node": node,
                "node_version": node_version,
                "node_ge_22": node_22_ok,
                "hyperframes_cli_on_path": hyperframes_bin,
                "browser": browser,
            },
        },
        "generation_providers": {
            "polyhaven_cc0": {"configured": True, "requires_api_key": False},
            "qwen_image_wan_tts_dashscope": {"configured": has_dashscope, "env_var": "DASHSCOPE_API_KEY"},
            "hyper3d_rodin": {
                "configured": has_hyper3d,
                "env_vars": ["HYPER3D_API_KEY", "BLENDERMCP_HYPER3D_API_KEY"],
                "mode": get_env("HYPER3D_MODE", "main_site"),
            },
            "hunyuan3d": {
                "configured": has_hunyuan_cloud or has_hunyuan_local,
                "cloud_configured": has_hunyuan_cloud,
                "local_configured": has_hunyuan_local,
                "env_vars": ["HUNYUAN3D_SECRET_ID", "HUNYUAN3D_SECRET_KEY", "HUNYUAN3D_API_URL"],
            },
        },
    }
    if include_gpu:
        report["gpu"] = _probe_gpu()
    return [json_text(report)]

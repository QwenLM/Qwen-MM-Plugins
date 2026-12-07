"""Qwen-MM-Plugins code2video: programmatic 2D/3D video production tools across Blender, Three.js,
Remotion, and HyperFrames, plus 3D/2D/video/TTS asset generation and delivery verification.
"""

from mcp_framework import build_registry

__version__ = "1.0.0"

SPECS, get_handler, list_tools = build_registry(__name__, ["tools"])

SYSTEM_DEPS = [
    {
        "label": "video encoding, audio muxing, frame extraction & delivery validation (ffmpeg)",
        "extra": "code2video",
        "tools": ["ffmpeg", "ffprobe"],
        "hint": "apt install ffmpeg   |   brew install ffmpeg",
    },
    {
        "label": "web rendering stacks: Three.js, Remotion, and HyperFrames (Node.js >= 22)",
        "extra": "code2video",
        "tools": ["node", "npm", "npx"],
        "hint": "https://nodejs.org/  (install Node.js 22+ LTS)",
        "startup": False,
    },
    {
        "label": "3D offline rendering stack: Blender (headless bpy + Cycles/EEVEE)",
        "extra": "code2video",
        "tools": ["blender"],
        "hint": "apt install blender   |   brew install --cask blender   |   https://www.blender.org/download/",
        "startup": False,
    },
]

SYSTEM_DEPS_NOTE = (
    "  Only install the rendering stack(s) you plan to use (Blender, Three.js, Remotion, or HyperFrames).\n"
    "  Cloud generation tools (Qwen-Image, Wan T2V/I2V, Qwen-TTS, Hyper3D Rodin, Hunyuan3D) and PolyHaven\n"
    "  download assets directly to disk so all four stacks can consume them."
)

USAGE_NOTE = (
    "Programmatic 2D/3D video production (Blender / Three.js / Remotion / HyperFrames).\n"
    "Local tools: check_toolchains, encode_frames, validate_video, inspect_video_frames.\n"
    "Asset & generation tools: polyhaven_assets (free CC0), generate_3d_hyper3d, generate_3d_hunyuan,\n"
    "generate_image (Qwen-Image), generate_video (Wan T2V/I2V), generate_tts (Qwen3-TTS-Flash).\n"
    "Set provider keys via environment or ~/.qwen-mm-plugins/config (DASHSCOPE_API_KEY,\n"
    "HYPER3D_API_KEY, HUNYUAN3D_SECRET_ID / HUNYUAN3D_SECRET_KEY / HUNYUAN3D_API_URL)."
)

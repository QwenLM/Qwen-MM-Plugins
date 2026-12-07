"""MCP tool: narration/voiceover TTS via Qwen3-TTS-Flash (DashScope) with exact duration measurement."""

from __future__ import annotations

import hashlib
import tempfile
import wave
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from shared.content import json_text, text_error
from shared.env import get_env


class GenerateTtsArgs(BaseModel):
    text: str
    voice: str = "Cherry"
    language_type: str = "Auto"
    output_dir: Optional[str] = None
    filename: Optional[str] = None


TOOL = {"name": "generate_tts", "args": GenerateTtsArgs}


def _measure_wav_duration(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate > 0:
                return round(frames / float(rate), 4)
    except (wave.Error, OSError):
        return None
    return None


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Synthesize speech narration via DashScope Qwen3-TTS-Flash (qwen3-tts-flash). When output_dir
    is supplied, downloads the WAV file and measures its exact duration so animations, scene cuts,
    and captions can synchronize to real speech timing rather than estimates.

    Args:
        text: Narration text to synthesize (split long scripts at sentence boundaries, <= ~512
            tokens per call).
        voice: Qwen-TTS system voice name (e.g. 'Cherry', 'Serena', 'Ethan', 'Chelsie'). Default
            'Cherry'.
        language_type: Speech language ('Auto', 'Chinese', 'English', 'Japanese', 'Korean', etc.).
            Default 'Auto'.
        output_dir: Optional local directory to save the synthesized WAV file and measure its exact
            duration.
        filename: Optional filename (with or without .wav) inside output_dir; defaults to a name
            identifying the generated result. Reusing a filename replaces its previous audio.
    """
    text_in = (arguments.get("text") or "").strip()
    if not text_in:
        return text_error("text is required")

    voice = arguments.get("voice", "Cherry")
    language_type = arguments.get("language_type", "Auto")
    output_dir = arguments.get("output_dir")
    filename = arguments.get("filename")

    api_key = get_env("DASHSCOPE_API_KEY")
    if not api_key:
        return text_error("DASHSCOPE_API_KEY not set")

    try:
        import dashscope
    except ImportError:
        return text_error("missing dependency. Install with: pip install dashscope")

    from shared.api_dashscope import API_V1, retry_call, save_url_to_dir

    try:
        dashscope.base_http_api_url = API_V1
        resp = retry_call(
            dashscope.MultiModalConversation.call,
            model="qwen3-tts-flash",
            api_key=api_key,
            text=text_in,
            voice=voice,
            language_type=language_type,
        )
        if resp.status_code != 200:
            return text_error(f"[{resp.code}] {resp.message}")

        audio_url = resp.output["audio"]["url"]
        expires_at = resp.output["audio"].get("expires_at")
        characters = resp.usage.get("characters", 0) if resp.usage else 0

        saved_path: str | None = None
        duration_seconds: float | None = None
        if output_dir:
            out_dir = Path(output_dir).expanduser().resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            if filename:
                safe_name = Path(filename).name
                if not safe_name.lower().endswith(".wav"):
                    safe_name += ".wav"
            else:
                key = hashlib.sha256(audio_url.encode("utf-8")).hexdigest()[:16]
                safe_name = f"tts_{key}.wav"
            dest = out_dir / safe_name
            # The shared downloader skips existing paths. Stage each new result so
            # reusing an explicit filename updates its audio and measured duration.
            with tempfile.TemporaryDirectory(prefix=".tts-", dir=out_dir) as temp_dir:
                staged = Path(temp_dir) / "speech.wav"
                save_url_to_dir(audio_url, str(staged), timeout=60)
                staged.replace(dest)
            saved_path = str(dest)
            duration_seconds = _measure_wav_duration(dest)

        return [
            json_text(
                {
                    "audio_url": audio_url,
                    "voice": voice,
                    "language_type": language_type,
                    "characters": characters,
                    "expires_at": expires_at,
                    "saved_path": saved_path,
                    "duration_seconds": duration_seconds,
                }
            )
        ]
    except Exception as exc:
        return text_error(str(exc))

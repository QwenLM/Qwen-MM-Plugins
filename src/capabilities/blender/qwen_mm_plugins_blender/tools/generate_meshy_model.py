"""MCP tool: start a textured Meshy text-to-3D or image-to-3D task."""

from __future__ import annotations

import base64
import os
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel

PROMPT_MAX = 800
IMAGE_MAX_BYTES = 20 * 1024 * 1024
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


class GenerateMeshyModelArgs(BaseModel):
    text_prompt: Optional[str] = None
    input_image: Optional[str] = None
    pose_mode: Optional[Literal["a-pose", "t-pose"]] = None


TOOL = {"name": "generate_meshy_model", "args": GenerateMeshyModelArgs}


def _image_reference(image: str) -> tuple[Optional[str], Optional[str]]:
    """Return (url_or_data_uri, error). A local file is read here, on the MCP side, and sent as a
    base64 data URI, so it works when Blender runs on another host."""
    if re.match(r"^(https?://|data:image/)", image, re.IGNORECASE):
        return image, None
    path = os.path.expanduser(image)
    if not os.path.isfile(path):
        return None, f"Image file not found: {image}"
    mime = IMAGE_TYPES.get(os.path.splitext(path)[1].lower())
    if not mime:
        return None, "Meshy accepts JPG, PNG or WebP images"
    if os.path.getsize(path) > IMAGE_MAX_BYTES:
        return None, "Meshy accepts images up to 20 MB"
    with open(path, "rb") as handle:
        encoded = base64.b64encode(handle.read()).decode("ascii")
    return f"data:{mime};base64,{encoded}", None


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Start one Meshy task for a single 3D asset. Give exactly one of text_prompt or input_image.
    Each call starts a paid task on the user's Meshy account, and the model comes back textured
    (PBR), for text and image alike.

    The returned JSON has task_id. Poll it with poll_meshy_job_status until SUCCEEDED, then call
    import_generated_asset_meshy with the model_url from that poll. Do not call this again for the
    same asset while a task is running: every call is a new paid task. Meshy sizes the model to
    real-world height with its origin at the bottom, so do not rescale it unless the scene needs a
    different size.

    Args:
        text_prompt: A description of the single object to generate, up to 800 characters.
        input_image: A local image path (JPG/PNG/WebP, up to 20 MB), an http(s) URL, or a
            data:image/... URI showing the object.
        pose_mode: Optional, for characters only: "a-pose" or "t-pose".
    """
    import json

    from qwen_mm_plugins_blender.loader import get_connection

    text_prompt = (arguments.get("text_prompt") or "").strip()
    input_image = (arguments.get("input_image") or "").strip()
    pose_mode = arguments.get("pose_mode")
    if bool(text_prompt) == bool(input_image):
        return [{"type": "text", "text": "Error: give either text_prompt or input_image, not both."}]
    if len(text_prompt) > PROMPT_MAX:
        return [{"type": "text", "text": f"Error: Meshy prompts are limited to {PROMPT_MAX} characters."}]
    if pose_mode not in (None, "a-pose", "t-pose"):
        return [{"type": "text", "text": "Error: pose_mode must be 'a-pose' or 't-pose'."}]

    params: dict[str, Any] = {}
    if text_prompt:
        params["text_prompt"] = text_prompt
    else:
        image, error = _image_reference(input_image)
        if error:
            return [{"type": "text", "text": f"Error: {error}"}]
        params["image"] = image
    if pose_mode:
        params["pose_mode"] = pose_mode

    try:
        result = get_connection().send_command("create_meshy_job", params)
        return [{"type": "text", "text": json.dumps(result)}]
    except Exception as e:
        return [{"type": "text", "text": f"Error generating Meshy task: {e}"}]

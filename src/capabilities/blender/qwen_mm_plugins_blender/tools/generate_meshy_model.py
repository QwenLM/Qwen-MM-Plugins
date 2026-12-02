"""MCP tool: start a Meshy text-to-3D or image-to-3D generation task."""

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
    """Start a Meshy generation task for a single 3D asset. Give exactly one of text_prompt or
    input_image. Each call starts a paid task on the user's Meshy account.

    The returned JSON has task_id and kind:
    - kind "i2m" (image to 3D): poll it with poll_meshy_job_status until SUCCEEDED; the result is
      already textured (PBR).
    - kind "t2p" (text preview, untextured): poll it until SUCCEEDED, then call refine_meshy_model
      with the preview task_id to add textures, and poll the refine task (kind "t2r") until it
      SUCCEEDS. Skip the refine only when an untextured mesh is enough.
    Then call import_generated_asset_meshy with the model_url from the final poll. Meshy sizes the
    model to real-world height with its origin at the bottom, so do not rescale it unless the scene
    needs a different size.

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

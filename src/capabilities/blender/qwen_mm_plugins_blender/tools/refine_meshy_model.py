"""MCP tool: texture a finished Meshy text-to-3D preview."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class RefineMeshyModelArgs(BaseModel):
    preview_task_id: str


TOOL = {"name": "refine_meshy_model", "args": RefineMeshyModelArgs}


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Add PBR textures to a Meshy text preview (kind "t2p") after it has SUCCEEDED. Starts one paid
    refine task; calling it again for the same preview returns the refine task already started.
    Returns JSON with task_id and kind "t2r"; poll it with poll_meshy_job_status.

    Args:
        preview_task_id: The task_id of the finished "t2p" preview task.
    """
    import json

    from qwen_mm_plugins_blender.loader import get_connection

    preview_task_id = (arguments.get("preview_task_id") or "").strip()
    if not preview_task_id:
        return [{"type": "text", "text": "Error: preview_task_id is required."}]
    try:
        result = get_connection().send_command("refine_meshy_job", {"preview_task_id": preview_task_id})
        return [{"type": "text", "text": json.dumps(result)}]
    except Exception as e:
        return [{"type": "text", "text": f"Error refining Meshy task: {e}"}]

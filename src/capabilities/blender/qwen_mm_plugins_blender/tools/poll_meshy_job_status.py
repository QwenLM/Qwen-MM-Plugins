"""MCP tool: poll the status of a Meshy generation task."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class PollMeshyJobStatusArgs(BaseModel):
    task_id: str
    kind: Literal["t2p", "t2r", "i2m"]


TOOL = {"name": "poll_meshy_job_status", "args": PollMeshyJobStatusArgs}


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Check one Meshy task. Returns JSON with status (PENDING, IN_PROGRESS, SUCCEEDED, FAILED or
    CANCELED) and progress (0-100). When status is SUCCEEDED it also has model_url, the GLB to pass
    to import_generated_asset_meshy (or, for a "t2p" preview you want textured, refine first). This
    does not wait: call it again until the status is SUCCEEDED, FAILED or CANCELED.

    Args:
        task_id: The task_id returned by generate_meshy_model or refine_meshy_model.
        kind: The kind returned with that task_id: "t2p", "t2r" or "i2m".
    """
    import json

    from qwen_mm_plugins_blender.loader import get_connection

    task_id = (arguments.get("task_id") or "").strip()
    kind = arguments.get("kind")
    if not task_id:
        return [{"type": "text", "text": "Error: task_id is required."}]
    if kind not in ("t2p", "t2r", "i2m"):
        return [{"type": "text", "text": "Error: kind must be 't2p', 't2r' or 'i2m'."}]
    try:
        result = get_connection().send_command("poll_meshy_job_status", {"task_id": task_id, "kind": kind})
        return [{"type": "text", "text": json.dumps(result, indent=2)}]
    except Exception as e:
        return [{"type": "text", "text": f"Error polling Meshy task: {e}"}]

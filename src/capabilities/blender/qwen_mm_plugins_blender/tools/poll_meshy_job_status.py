"""MCP tool: poll the status of a Meshy generation task."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class PollMeshyJobStatusArgs(BaseModel):
    task_id: str


TOOL = {"name": "poll_meshy_job_status", "args": PollMeshyJobStatusArgs}


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Check one Meshy task. Returns JSON with status (PENDING, IN_PROGRESS, SUCCEEDED, FAILED or
    CANCELED) and progress (0-100). When status is SUCCEEDED it also has model_url, the GLB to pass
    to import_generated_asset_meshy. This does not wait: call it again until the status is
    SUCCEEDED, FAILED or CANCELED, waiting poll_again_after_seconds between calls when it is given.
    An "error" with "retryable": false (for example an unknown task id) will not go away by polling
    again; a FAILED task with "retryable": true can be generated again as is.

    Args:
        task_id: The task_id returned by generate_meshy_model.
    """
    import json

    from qwen_mm_plugins_blender.loader import get_connection

    task_id = (arguments.get("task_id") or "").strip()
    if not task_id:
        return [{"type": "text", "text": "Error: task_id is required."}]
    try:
        result = get_connection().send_command("poll_meshy_job_status", {"task_id": task_id})
        return [{"type": "text", "text": json.dumps(result, indent=2)}]
    except Exception as e:
        return [{"type": "text", "text": f"Error polling Meshy task: {e}"}]

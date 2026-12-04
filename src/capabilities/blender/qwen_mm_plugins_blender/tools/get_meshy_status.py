"""MCP tool: check whether the Meshy integration is enabled in Blender."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class MeshyStatusArgs(BaseModel):
    pass


TOOL = {"name": "get_meshy_status", "args": MeshyStatusArgs}


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Check if the Meshy integration is enabled in Blender and which Meshy model it uses. Returns a
    message saying whether the Meshy generation tools are available.
    """
    from qwen_mm_plugins_blender.loader import get_connection

    try:
        result = get_connection().send_command("get_meshy_status")
        return [{"type": "text", "text": result.get("message", "")}]
    except Exception as e:
        return [{"type": "text", "text": f"Error checking Meshy status: {e}"}]

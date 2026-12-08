#!/usr/bin/env python3
"""Blender startup script — loads blender-mcp addon and configures the TCP port.

Invoked by: xvfb-run -a <blender> --python blender_startup.py

Environment variables:
  BLENDER_PORT           TCP port for the addon server (default 9876)
  BLENDER_MCP_ADDON_PATH Path to the blender-mcp addon.py file
  BLENDERMCP_MESHY_API_KEY  Optional; enables the Meshy integration with this key
  BLENDERMCP_MESHY_MODEL    Optional Meshy model id (latest, meshy-6, meshy-6-lite)
  BLENDERMCP_MESHY_TEXTURE_MODEL  Optional Meshy texture model (meshy-7, meshy-6-lite)
"""

import bpy
import os
import sys

port = int(os.environ.get("BLENDER_PORT", "9876"))
addon_path = os.environ.get(
    "BLENDER_MCP_ADDON_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "addon.py"),
)

if not os.path.isfile(addon_path):
    print(f"[startup] ERROR: addon not found at {addon_path}", file=sys.stderr)
    sys.exit(1)

print(f"[startup] Loading blender-mcp addon from {addon_path}")
print(f"[startup] Target port: {port}")

# exec(addon.py) in the current namespace.
# Since __name__ == "__main__", the addon's `if __name__ == "__main__": register()`
# guard will fire, registering all classes and auto-starting the server on port 9876.
exec(open(addon_path, encoding="utf-8").read())

# If a custom port is requested, stop the default server and restart on the new port.
if port != 9876 and hasattr(bpy.types, "blendermcp_server"):
    print(f"[startup] Restarting server on port {port} ...")
    bpy.types.blendermcp_server.stop()
    # BlenderMCPServer is now in global scope from the exec'd addon code.
    bpy.types.blendermcp_server = BlenderMCPServer(port=port)  # noqa: F821
    bpy.types.blendermcp_server.start()

# Enable PolyHaven (free CC0 asset library) by default.
try:
    bpy.context.scene.blendermcp_use_polyhaven = True
    print("[startup] PolyHaven enabled")
except AttributeError:
    pass

# Enable Meshy when its key is in the environment, so a headless (xvfb) launch can use it without
# the sidebar. The addon reads BLENDERMCP_MESHY_API_KEY itself; the key is never stored in the scene.
if os.environ.get("BLENDERMCP_MESHY_API_KEY", "").strip():
    try:
        bpy.context.scene.blendermcp_use_meshy = True
        meshy_model = os.environ.get("BLENDERMCP_MESHY_MODEL", "").strip()
        if meshy_model:
            if meshy_model in MESHY_MODELS:  # noqa: F821 (defined by the exec'd addon)
                bpy.context.scene.blendermcp_meshy_model = meshy_model
            else:
                print(f"[startup] Ignoring unknown BLENDERMCP_MESHY_MODEL={meshy_model!r}", file=sys.stderr)
        texture_model = os.environ.get("BLENDERMCP_MESHY_TEXTURE_MODEL", "").strip()
        if texture_model:
            if texture_model in MESHY_TEXTURE_MODELS:  # noqa: F821 (defined by the exec'd addon)
                bpy.context.scene.blendermcp_meshy_texture_model = texture_model
            else:
                print(f"[startup] Ignoring unknown BLENDERMCP_MESHY_TEXTURE_MODEL={texture_model!r}", file=sys.stderr)
        print("[startup] Meshy enabled from BLENDERMCP_MESHY_API_KEY")
    except AttributeError:
        pass

print(f"[startup] Ready — Blender MCP server listening on port {port}")
# Blender stays in interactive mode after --python finishes (no sys.exit).

# Stack 1: Blender (`bpy`) — Headless 3D Offline Animation

Use Blender when the video requires physically based rendering (Cycles/EEVEE), complex 3D modeling, articulated mechanical or character rigs, rigid-body/cloth/fluid simulations, or cinematic camera lighting.

## Execution Model (Headless)

Run scripts deterministically without a GUI:

```bash
blender --background --python build_scene.py -- --output-dir ./renders/frames
```

- Always save intermediate `.blend` checkpoints (`bpy.ops.wm.save_as_mainfile(filepath=...)`) before long renders so lighting, camera, or timing fixes do not require rebuilding geometry from scratch.
- Keep one Blender writer process per project at a time and preserve the `.blend` source alongside rendered frames.

## Proven Cycles Render Defaults (Single-GPU Safe)

Configure Cycles explicitly in your render script instead of relying on factory defaults:

```python
import bpy

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 64  # 16–32 for draft checks; 64–128 for final delivery
scene.cycles.seed = 0
scene.cycles.use_animated_seed = False
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = 0.025
scene.cycles.use_denoising = True
scene.cycles.denoiser = "OPENIMAGEDENOISE"
scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
scene.cycles.denoising_prefilter = "ACCURATE"
scene.render.use_persistent_data = True
scene.render.resolution_x = 1920
scene.render.resolution_y = 1080
scene.render.resolution_percentage = 100
scene.render.fps = 30
scene.render.fps_base = 1.0
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.image_settings.color_depth = "8"
scene.view_settings.view_transform = "AgX"  # fallback "Filmic" on older Blender
```

### GPU Selection Policy
- Probe available Cycles devices via `bpy.context.preferences.addons["cycles"].preferences` (`OPTIX` → `CUDA` → `CPU` fallback if headless machine has no GPU).
- When running on multi-GPU hosts, activate only the first allocated GPU (respecting `CUDA_VISIBLE_DEVICES`) and enable `scene.cycles.denoising_use_gpu = (device != "CPU")`.
- For fast stylized/non-photorealistic 3D previews or CPU-only hosts where Cycles is too slow, `BLENDER_EEVEE_NEXT` (Blender 4.2+) / `BLENDER_EEVEE` can be used if the visual look matches the request — disclose if you switch engines.

## Full-Timeline PNG Frame Rendering & Common Pitfalls

1. **Prefer one full-timeline frame render** into `frames/frame_000001.png` ... `frame_000NNN.png`, then call `encode_frames` to produce the verified H.264 MP4 + AAC soundtrack.
2. **Timeline camera-marker trap**: `bpy.ops.render.render()` re-evaluates `scene.timeline_markers` camera bindings on every frame. Setting `scene.camera = cam` alone is overridden if camera markers exist! Either bind cameras intentionally via markers or explicitly override/clear marker cameras when rendering a specific camera.
3. **Draft preview first**: Render 4–8 representative frames (e.g., start, beat transitions, contact frames, end) at `960x540` / `16 samples`, encode or inspect them, and verify framing/contact/lighting before launching a full `1920x1080` render.

## Physical Motion, Contact & Simulation Hygiene

- **Units & Gravity**: Blender uses meters, Z-up, right-handed coordinates (`gravity = [0, 0, -9.81]` m/s²). Always apply transforms (`bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)`) before setting up rigid-body collisions, bevels, or physics constraints.
- **Choose the right driver per segment**:
  - `keyframe`: analytical arcs, mechanical gear ratios, directed camera/character beats. Do not slap generic ease-in/ease-out onto ballistic free-fall axes (`p(t) = p0 + v0*t + 0.5*g*t^2`).
  - `simulation`: colliding rigid bodies, domino chains, cloth, fluids. Always set explicit collision shapes (`CONVEX_HULL` / `MESH` with sensible margin), substeps (`substeps_per_frame`), and **bake** caches (`bpy.ops.ptcache.bake_all(bake=True)`) before rendering.
  - `hybrid`: preserve world-space position and release velocity at grasp/release handoffs; avoid competing keyframes and rigid-body ownership on the same DOF.
- **Contact checks**: Never trust bounding boxes alone. Verify actual mesh clearance/grounding at contact frames (no sinking into floors, no floating props, no foot sliding).

## Built-in Add-ons & Importing Generated 3D Assets

- Introspect enabled add-ons before assuming (`[a.module for a in bpy.context.preferences.addons]`).
- Useful add-ons when installed:
  - Architecture: Archimesh (`bpy.ops.mesh.archimesh_door`, `.archimesh_window`, `.archimesh_room`)
  - Terrain: A.N.T. Landscape (`bpy.ops.mesh.landscape_add`) — wrap in `bpy.context.temp_override(...)` if `poll()` requires a `VIEW_3D` area
  - Destruction: Cell Fracture (`bpy.ops.object.add_fracture_cell_objects(source={'VERT_CHILD'})`) — generates fracture geometry only; you must still configure rigid-body masses, initial velocities, and baking
  - Trees/Foliage: Sapling (`bpy.ops.curve.tree_add`) or Geometry Nodes instancing
- **Importing MCP-generated or PolyHaven assets**:
  - GLB/GLTF: `bpy.ops.import_scene.gltf(filepath="assets/chair.glb")`
  - OBJ: `bpy.ops.wm.obj_import(filepath="assets/model.obj")` (Blender 4.0+)
  - HDRI: load `.hdr`/`.exr` into World `ShaderNodeTexEnvironment`
  - **Refine after import**: normalize scale to real-world meters, place origin at resting base, check `bound_box` world coordinates so objects rest cleanly on supports, and tune/replace materials so lighting cohesion matches the rest of the scene.

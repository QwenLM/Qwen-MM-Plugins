# Assets, 3D/2D/Video Generation & Audio Production

Code2Video excels when procedural code controls layout, physics, timing, typography, and camera choreography while generated or CC0 assets supply rich hero meshes, PBR materials, HDRIs, artwork, B-roll footage, and narration.

## 1. Standalone 3D Assets (Usable in All 4 Stacks)

All 3D MCP tools save files directly to `assets/` on disk so Blender (`bpy.ops.import_scene.gltf` / `wm.obj_import`), Three.js (`GLTFLoader`), Remotion (`@remotion/three` + `useGLTF`), and HyperFrames (Three.js adapter) can consume them identically.

| Need | MCP Tool | Auth / Key | Output |
| --- | --- | --- | --- |
| Free CC0 HDRIs, PBR textures & 3D models | `polyhaven_assets` (`action="search"` → `"download"`) | None (free CC0) | `.hdr`/`.exr`, PBR `.jpg`/`.png` maps, `.gltf`/`.blend` |
| Custom single 3D hero prop/character (text or image) | `generate_3d_hyper3d` (`action="generate"`) | `HYPER3D_API_KEY` (or `BLENDERMCP_HYPER3D_API_KEY`) | Textured `.glb` |
| Custom single 3D asset (Tencent Cloud or local server) | `generate_3d_hunyuan` (`action="generate"`) | `HUNYUAN3D_SECRET_ID` + `HUNYUAN3D_SECRET_KEY`, or `HUNYUAN3D_API_URL` | Extracted `.glb` / `.obj` + `.mtl` + textures |

### 3D Asset Discipline (Lessons from Production)
- **Single objects only**: Never ask a 3D generator for an entire room, terrain + buildings, or multi-character scene in one shot — generate individual hero props/characters and assemble/stage them in code.
- **Image → 3D pipeline**: When exact silhouette or art style matters, generate a clean isolated single-subject image first via `generate_image` (neutral background, clear 3/4 view), inspect it, then pass it to `generate_3d_hyper3d` or `generate_3d_hunyuan`.
- **Import → Normalize → Refine**:
  1. Inspect actual world bounding box immediately after import.
  2. Normalize scale to real-world meters and place the pivot/base cleanly on `Z=0` (Blender) or `Y=0` (Three.js).
  3. Tune or replace flat/mismatched materials so roughness, specular response, and color harmonize with scene lighting.
  4. If a retrieved/generated mesh is a poor fit or has broken topology, discard it and build procedurally — forcing a bad asset degrades final quality more than clean stylized modeling.

## 2. 2D Images & Generative Video B-Roll

| Need | MCP Tool | Auth / Key | Best Use Cases |
| --- | --- | --- | --- |
| Custom 2D artwork, textures, backdrops, decals, style plates | `generate_image` (`text_to_image` / `image_edit` / `image_translate`) | `DASHSCOPE_API_KEY` | Surface decals, painted skyboxes/backdrops, illustrated characters, UI hero art, concept reference for 3D/I2V |
| Generative video clips (2–15s) | `generate_video` (`text_to_video` / `first_frame` / `first_last_frame`) | `DASHSCOPE_API_KEY` | Ambient backgrounds, atmospheric/organic B-roll, live-action inserts composited inside HyperFrames or Remotion `<Video>` |

- Save generated images/clips inside `<project>/assets/` via `output_dir` so they are local, deterministic, and independent of 24-hour signed URL expiration.

## 3. Narration (TTS), Sound Effects & Soundtrack Mixing

Unless the user explicitly requests a silent video, deliver a complete, audible soundtrack synchronized to visual events:

1. **Voiceover / Narration (only when requested or implied by an explainer/tutorial)**:
   - Split script cleanly at sentence boundaries (≤ ~512 tokens per call).
   - Call `generate_tts` with `output_dir="./assets/tts"` — it returns the saved `.wav` path and **exact measured `duration_seconds`**.
   - Lock scene/beat start times and captions to measured audio durations rather than guessed reading speeds.
2. **Sound Effects, Ambience & Music Bed**:
   - Synthesize clean procedural SFX/ambience/rhythm beds via Python (`numpy` / `scipy` / `wave` — impacts, whooshes, ticks, UI clicks, drones, resonant chords, harmonic pads timed to exact beat timestamps) or mix provided reference audio tracks.
   - Normalize narration loudness to roughly `-16 LUFS` (`ffmpeg -af loudnorm=I=-16:TP=-1.5:LRA=11`) and duck background music under speech (~ `-18` to `-22 dB` relative to voice) so narration remains crisp.
3. **Muxing & Verification**:
   - Export a mixed `assets/soundtrack.wav` (48 kHz stereo) covering the full video duration.
   - Pass `soundtrack_path="assets/soundtrack.wav"` to `encode_frames` (or embed `<audio id="soundtrack">` in HyperFrames / `<Audio>` in Remotion).
   - `encode_frames` and `validate_video` enforce that the delivered audio track is non-silent (peak ≥ −60 dBFS) and decodes cleanly. If audio cannot be generated due to missing resources, report the limitation honestly instead of inserting a silent track.

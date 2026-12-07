---
name: qwen-mm-plugins-code2video
description: Programmatic 2D and 3D video creation from code (Code2Video) across four rendering stacks — Blender (offline ray-traced 3D via bpy), Three.js (WebGL browser 3D), Remotion (React + @remotion/three timeline compositions), and HyperFrames (HTML/CSS/SVG/GSAP/Canvas deterministic video) — combined with standalone 3D generation (Hyper3D Rodin, Hunyuan3D, PolyHaven CC0), 2D image/video generation (Qwen-Image, Wan T2V/I2V), TTS narration (Qwen3-TTS-Flash), frame encoding, visual frame inspection, and strict delivery verification. Use whenever a user asks to author, animate, or render a 2D/3D explainer, motion graphic, product/architecture showcase, physics/science mechanism, data visualization, or narrative animation through executable code.
---

# Code2Video: Programmatic 2D & 3D Video Production

Author executable 2D and 3D animations through an iterative **code → render → inspect → refine** loop, choosing the best rendering stack for the request and augmenting procedural code with generated 3D meshes, textures, 2D illustrations, B-roll clips, and synchronized audio.

## 1. Environment Preflight

Before choosing a stack or writing code, call `check_toolchains` to verify which local runtimes (`blender`, `node`/`npm`/`npx`, `ffmpeg`/`ffprobe`, headless browser, GPU) and generation providers (PolyHaven CC0, DashScope, Hyper3D Rodin, Hunyuan3D) are available.

- Never guess tool availability or silently downgrade a requested visual medium (e.g., substituting flat 2D slides when photorealistic 3D was requested) without disclosing the blocker.
- Preserve inputs, source code, intermediate checkpoints, and rendered deliverables cleanly inside the working directory. Keep API keys out of source files, logs, and outputs.

## 2. Four Rendering Stacks — Selection Guide

Pick the stack that matches the requested visual medium, motion complexity, and available toolchain. If the user specifies a stack explicitly, honor it.

| Stack | Primary Domain | Best For | Reference |
| --- | --- | --- | --- |
| **Blender (`bpy`)** | 3D offline ray-traced / PBR | Photorealistic lighting & materials (Cycles/EEVEE), rigid-body/cloth/fluid physics, articulated mechanisms, organic/architectural scenes, multi-camera cinematography | [references/stack-blender.md](references/stack-blender.md) |
| **Three.js (WebGL)** | 3D real-time / stylized WebGL | Isometric traffic/system simulations, clean low-poly 3D worlds, custom GLSL shaders, interactive/procedural 3D geometry & data visualizations rendered via headless browser | [references/stack-threejs.md](references/stack-threejs.md) |
| **Remotion (React + R3F)** | 2D & hybrid 2D/3D component timelines | Complex React-driven multi-scene motion graphics, data dashboards, `@remotion/three` + React Three Fiber 3D scenes, programmatic springs & typography | [references/stack-remotion.md](references/stack-remotion.md) |
| **HyperFrames (HTML/GSAP/SVG)** | 2D HTML-native deterministic video | Swiss/editorial motion graphics, SVG diagrams, kinetic typography, CSS/Canvas/GSAP/Three.js compositions without a bundler build step, embedded media & audio mixing | [references/stack-hyperframes.md](references/stack-hyperframes.md) |

Read the selected stack's reference guide **before** scaffolding your project.

## 3. Core Production Loop (Code → Render → Inspect → Refine)

1. **Plan the specification**
   - Extract binding constraints from the user request: subject, beats/stages, duration (or content-driven pacing), resolution & aspect ratio (default `1920x1080`, `30 fps` unless specified), audio/narration needs, and any supplied reference files.
   - Establish coherent real-world scale, layout hierarchy, color palette, camera framing, and causal motion timing before coding.
2. **Acquire or generate supporting assets (when they genuinely fit)**
   - Read [references/assets-and-generation.md](references/assets-and-generation.md).
   - Use MCP tools to save assets directly into your project's `assets/` directory so any of the four stacks can load them:
     - **3D models / HDRIs / PBR textures**: `polyhaven_assets` (free CC0, no key), `generate_3d_hyper3d` (Hyper3D Rodin → `.glb`), `generate_3d_hunyuan` (Hunyuan3D → `.glb`/`.obj`).
     - **2D artwork / textures / concept refs**: `generate_image` (Qwen-Image `qwen-image-2.0-pro`).
     - **Generative video clips / B-roll**: `generate_video` (Wan `wan2.7-t2v` / `wan2.7-i2v`).
     - **Voiceover / narration**: `generate_tts` (Qwen3-TTS-Flash → `.wav` with exact measured duration).
   - **Refine rule**: A generated or downloaded asset is a starting point, not a finished scene. Always normalize bounding-box scale, pivot, contact/grounding, materials, and lighting; discard poor-fit assets and model procedurally instead.
3. **Author deterministic, frame-driven code**
   - Drive every animation from an explicit frame index or normalized time `t = frame / fps` — **never** wall-clock `Date.now()`, `performance.now()`, `requestAnimationFrame` delta drift, or unseeded `Math.random()`.
   - Build the complete requested timeline; never pad missing action with blank frames, frozen stills, or repeated loops.
4. **Render intermediate checks & inspect visually**
   - Render key moments (or a fast low-sample/draft pass) and call `inspect_video_frames`:
     - Use `mode="contact_sheet"` or `mode="timeline"` to audit overall pacing, transitions, and continuity.
     - Use `mode="native_detail"` on critical timestamps to inspect fine text legibility, surface shading, mesh contact, and alignment — never judge fine detail from thumbnails alone.
   - Fix foundational defects (clipping, floating, text overlap, wrong proportions, broken physics, cropped framing) before surface polish.
5. **Prepare audio & soundtrack**
   - Unless the user explicitly requests silence, include audio appropriate to the animation: synchronized SFX, ambience, background music, and narration (when requested, timed via `generate_tts` measured durations).
   - Verify the final audio track is audible (peak ≥ −60 dBFS), covers the intended duration, and aligns with visible events. Never substitute a silent track and claim audio was delivered.
6. **Final full-timeline render, encode & verify**
   - Render the full frame sequence (or stack-native MP4) at target resolution and FPS.
   - When rendering PNG sequences (Blender, Three.js, Remotion frame batches), call `encode_frames` to encode H.264 `yuv420p` `+faststart` MP4 with validated AAC soundtrack (`192k`, `48 kHz`).
   - Always finish by calling `validate_video` (`full_decode=true`, expected dimensions/FPS/audio) AND visually verifying key final frames with `inspect_video_frames` (`mode="native_detail"`).
   - Report actual output paths, verified specifications (resolution, FPS, duration, codec, audio status, SHA-256), editable source files, and any known limitations honestly.

## 4. Quality Bar & Reference Map

Apply the seven-dimension self-check before final delivery — see [references/quality-and-delivery.md](references/quality-and-delivery.md):

1. **Visual Rendering Quality** (clean shading, lighting, anti-aliasing, legible text)
2. **Visual Design & Composition** (hierarchy, contrast, safe margins, purposeful framing)
3. **Subject & Scene Consistency** (stable geometry, identity, scale, and palette across frames)
4. **Motion Quality & Smoothness** (causal acceleration, plausible contact/weight, no teleporting or jitter)
5. **Temporal & Content Coherence** (clear stage progression matching every requested beat)
6. **Camera & Presentation Quality** (intentional camera moves, unobstructed subject, readable callouts)
7. **Pacing & Closure** (well-timed beats and clean visual/audio resolution — never abrupt mid-motion cutoff)

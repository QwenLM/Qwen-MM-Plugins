# Visual Quality Self-Check & Technical Delivery Contract

Before declaring a Code2Video deliverable complete, pass **both** the Technical Delivery Contract and a grounded Visual Quality Self-Check using actual rendered frames.

## 1. Visual Quality Self-Check (7 Dimensions)

Inspect actual frames via `inspect_video_frames` — first `mode="contact_sheet"` or `mode="timeline"` for whole-video flow, then `mode="native_detail"` on key moments (opening, peak action/contact, dense text/diagram frame, closing) because thumbnail scaling hides font blur, aliasing, and mesh clipping.

| # | Dimension | What to Verify on Actual Rendered Frames | Common Failure Modes to Fix |
| --- | --- | --- | --- |
| 1 | **Visual Rendering Quality** | Clean lighting, readable shading, crisp typography, no dark/muddy exposure, no Cycles fireflies or aliasing | Unlit flat gray meshes, unreadable low-contrast text, missing CJK glyphs (tofu boxes), blown-out highlights |
| 2 | **Visual Design & Composition** | Clear focal hierarchy, balanced whitespace, safe margins (`>= 48px` on 1080p), cohesive palette | Overlapping labels/callouts, cluttered layout, subject or title clipped by frame edge |
| 3 | **Subject & Scene Consistency** | Object identity, scale, colors, typography, and environment stay stable across cuts and time | Objects popping/rescaling between scenes, drifting colors, broken lighting continuity |
| 4 | **Motion Quality & Smoothness** | Causal acceleration/deceleration, believable gravity/inertia/rebound, clean contacts | Floating props, mesh interpenetration/clipping, foot sliding, instant teleportation, generic ease-in/out on ballistic free-fall |
| 5 | **Temporal & Content Coherence** | Every requested stage, state transition, formula/label, and causal link actually occurs on screen in order | Missing beats, static placeholder frames, rushed transitions that skip requested steps |
| 6 | **Camera & Presentation Quality** | Intentional framing and camera moves; key actions/mechanisms remain unobstructed and readable | Camera clipping through walls/objects, jarring unintended cuts, important action hidden behind foreground geometry |
| 7 | **Pacing & Closure** | Breathable timing per beat (viewers can read text and follow events) and a clean resolved ending | Abrupt mid-motion cutoff, lingering dead screen, overly rushed narration/captions |

### Grounding Rules for Self-Review
- **Code is not visual evidence**: declaring a label, collision, or animation in Python/JS does not prove it rendered visibly or cleanly. Always verify on rendered frames.
- **Stylized ≠ sloppy**: minimalist 2D graphics, low-poly 3D, fixed cameras, and deliberate holds can achieve top quality when proportions, alignment, contrast, and motion timing are crisp.
- **Prioritize foundational defects**: fix wrong physics, clipping/floating, missing beats, or clipped/overlapping text before tweaking minor color polish.

## 2. Technical Delivery Contract

Unless the user specifies different parameters, default to:

- **Container & Video Codec**: MP4 (`+faststart`), H.264 (`libx264`), 8-bit `yuv420p`
- **Resolution & Frame Rate**: `1920x1080`, `30 fps` (even dimensions required for `yuv420p`)
- **Audio**: AAC `192k`, `48 kHz` stereo, audible peak ≥ −60 dBFS, covering the timeline (omit only when silent output is explicitly requested)
- **Full Decode Integrity**: passes `ffmpeg -v error -xerror -err_detect explode -i <output.mp4> -f null -` with zero decode errors
- **Editable Source Preservation**: keep the clean project source (`.blend` + `.py` for Blender, HTML/JS/assets for Three.js, `src/` + `package.json` + `package-lock.json` for Remotion, `index.html` + `compositions/` + `assets/` for HyperFrames) alongside the final MP4.

### Mandatory Final Sign-Off Sequence

1. Call `validate_video(video_path=..., expected_width=1920, expected_height=1080, expected_fps=30, require_audio=<true|false>, full_decode=true)`.
2. Call `inspect_video_frames(video_path=..., mode="native_detail", timestamps=[...])` on at least opening, midpoint/peak action, and ending frames.
3. Only after both pass, report the final MP4 path, editable source directory, verified technical metadata (resolution, FPS, duration, codec, audio dBFS, SHA-256), and any residual caveats.

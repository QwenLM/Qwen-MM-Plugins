# Stack 3: Remotion (React + `@remotion/three`) — Component Timeline Video

Use Remotion when the video benefits from React component architecture, data-driven UI/chart/typography choreography, complex multi-scene sequences, or hybrid 2D HUD + 3D React Three Fiber (`@remotion/three`) scenes.

## Pinned Compatible Starter Stack

Remotion requires **Node.js >= 22**. Known-good pinned versions verified in headless Linux + GPU rendering:

```json
{
  "dependencies": {
    "remotion": "4.0.534",
    "@remotion/bundler": "4.0.534",
    "@remotion/renderer": "4.0.534",
    "@remotion/cli": "4.0.534",
    "react": "19.3.0",
    "react-dom": "19.3.0",
    "@remotion/three": "4.0.534",
    "three": "0.186.1",
    "@react-three/fiber": "9.8.1"
  }
}
```

- Keep `package.json` and `package-lock.json` pinned cleanly (`npm install --package-lock-only --save-exact <pkg>@<ver>`, then `npm ci --no-audit --no-fund`). Do not commit or archive `node_modules` as a deliverable.

## Determinism Rules (Critical)

1. **Frame-driven everything**: Every visual property must derive from `useCurrentFrame()` and `useVideoConfig()` via `interpolate()` (with `extrapolateLeft: 'clamp', extrapolateRight: 'clamp'`) and `spring()`.
2. **Never use CSS transitions/animations or `setInterval`/`requestAnimationFrame`** — headless frame capture seeks frames out of order across parallel workers, so wall-clock CSS/JS timers produce flickering or frozen frames.
3. **Never use unseeded `Math.random()`** — use Remotion's `random('seed-name')`.
4. **Assets & Media**:
   - Place images, generated `.glb` models, audio tracks, and B-roll clips under `public/` and reference them with `staticFile('...')`.
   - Use `<Img>` (not `<img>`), `<OffthreadVideo>` / `<Video>` for embedded clips, and `<Audio>` for soundtracks/SFX/narration.
   - Wait for custom fonts via `delayRender()` / `continueRender()` or `@remotion/google-fonts` / local `@font-face` so text never flashes fallback fonts.
5. **3D with `@remotion/three`**:
   - Wrap R3F scenes in `<ThreeCanvas width={width} height={height}>` (never raw `<Canvas>`).
   - Drive camera/object transforms from `useCurrentFrame()` inside child components; disable OrbitControls/damping.
6. **Content-driven duration**: Never leave placeholder `durationInFrames={0}` or an arbitrary short default — compute the exact positive integer `durationInFrames` from your planned scene/narration durations (`Math.ceil(totalSeconds * fps)`).

## Headless Rendering & GPU Hygiene

Render directly to MP4 or to PNG frame sequences (to combine with `encode_frames`):

```bash
# Direct MP4 render (fast single-command delivery)
npx remotion render src/index.tsx Main out/output.mp4 \
  --codec=h264 --pixel-format=yuv420p --crf=18 \
  --gl=vulkan --chrome-mode=chrome-for-testing

# Single-frame visual spot checks during iteration (fast!)
npx remotion still src/index.tsx Main preview/f000.png --frame=0 --gl=vulkan
npx remotion still src/index.tsx Main preview/f150.png --frame=150 --gl=vulkan
```

- **Browser / GL flags**:
  - Set `--browser-executable` (or `REMOTION_BROWSER_EXECUTABLE`) when using a preinstalled Chrome for Testing binary.
  - On GPU hosts, prefer `--gl=vulkan` or `--gl=angle-egl` with `--chrome-mode=chrome-for-testing`; inspect browser GPU info when diagnosing slow renders (a GPU allocated to a container does not guarantee Chrome activated hardware GL).
  - On CPU-only hosts, use `--gl=swangle` or `--gl=swiftshader`.
- **Post-render checks**: Always run `validate_video` (`expected_width=1920`, `expected_height=1080`, `expected_fps=30`, `full_decode=true`) and inspect native-resolution keyframes with `inspect_video_frames` (`mode="native_detail"`).

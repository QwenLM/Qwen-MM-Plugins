# Stack 2: Three.js (WebGL) — Deterministic Browser 3D Animation

Use Three.js when the task suits stylized/low-poly 3D worlds, isometric engineering/traffic/logistics systems, interactive-style scientific & mathematical 3D visualizations, custom GLSL shaders, or crisp HUD-annotated 3D explainers rendered in headless Chromium.

## Deterministic Frame-Stepped Architecture (Mandatory)

Never record real-time playback (`MediaRecorder` or `requestAnimationFrame` wall-clock deltas) — real-time capture drops frames and breaks timing reproducibility. Instead:

1. Build a self-contained HTML/JS scene that exposes a **pure deterministic seek function** on `window`:
   ```js
   window.__SCENE_READY = false;
   window.__TOTAL_FRAMES = 900; // e.g., 30s * 30fps
   window.__FPS = 30;

   // Compute all object transforms, cameras, shaders, and overlays purely from `frame`.
   window.seekToFrame = (frame) => {
     const t = frame / window.__FPS;
     updateSceneAtTime(t, frame);
     renderer.render(scene, camera);
   };
   ```
2. Set `window.__SCENE_READY = true` only **after** all `GLTFLoader` models, HDRIs (`RGBELoader`), textures, and `document.fonts.ready` have finished loading.
3. For stateful simulations (e.g., traffic queues, mechanical interlocks, particle trajectories), **pre-simulate deterministically** in fixed dt steps (`1 / 30` or `1 / 120` s) into a frame-indexed state table before rendering so `seekToFrame(f)` is O(1) and 100% reproducible.
4. Use a seeded PRNG (e.g., Mulberry32) instead of `Math.random()`.

## Headless Capture Script (Playwright / Puppeteer → PNG → `encode_frames`)

Serve the project over `http://127.0.0.1:<port>` (avoids CORS issues when loading local `.glb`/textures), launch headless Chromium at exact viewport `1920x1080` (`deviceScaleFactor: 1`), wait for `window.__SCENE_READY === true`, loop `frame = 0 .. totalFrames - 1`, call `await page.evaluate(f => window.seekToFrame(f), frame)`, and capture `frame_000000.png` via `page.screenshot(...)` (or canvas `toDataURL('image/png')` when there are no HTML HUD overlays).

### WebGL Rendering Flags (Linux Headless)
- **With GPU (Vulkan/EGL)**:
  `--use-gl=angle`, `--use-angle=vulkan`, `--enable-features=Vulkan`, `--ignore-gpu-blocklist` (or `--use-angle=egl`)
- **CPU Fallback (no GPU)**:
  `--use-gl=angle`, `--use-angle=swiftshader`, `--enable-unsafe-swiftshader`
- Always configure `WebGLRenderer({ antialias: true, preserveDrawingBuffer: true })`, `renderer.setPixelRatio(1)`, `renderer.setSize(1920, 1080)`, `renderer.toneMapping = THREE.ACESFilmicToneMapping`, and `renderer.outputColorSpace = THREE.SRGBColorSpace`.
- Log WebGL vendor/renderer strings (`gl.getParameter(UNMASKED_RENDERER_WEBGL)`) so you know whether hardware acceleration or SwiftShader ran.

## Scene Craft & Asset Integration

- **Lighting & Shadows**: Combine a `HemisphereLight` (sky/ground fill) + shadowed `DirectionalLight` (`shadow.mapSize = 2048x2048`, tight orthographic shadow camera frustum fitted to the scene bounds, subtle `shadow.bias = -0.0005`) or a PolyHaven HDRI via `PMREMGenerator`.
- **Loading MCP-generated / PolyHaven 3D Assets**:
  - Load `.glb`/`.gltf` with `GLTFLoader` from `assets/`.
  - Immediately compute `new THREE.Box3().setFromObject(root)`, normalize scale to scene meters, center X/Z and place bottom at `y = 0` so assets rest cleanly on surfaces without floating or clipping.
  - Enable `castShadow` and `receiveShadow` on traversed child meshes.
- **Camera & Framing**:
  - For isometric/system diagrams, use `OrthographicCamera` with consistent frustum bounds or a long-focal `PerspectiveCamera` (`fov = 30–40`).
  - Keep HUD callouts, legends, and state indicators in crisp CSS/SVG overlay layers with safe margins (`>= 48px` from frame edges) and high contrast.
- **Visual Verification**:
  - First render 6–8 keyframe PNGs across every major state transition (e.g., opening, peak action, state handoffs, ending) and inspect them before rendering all frames.
  - Encode the full frame sequence with `encode_frames` (adding synthesized/mixed soundtrack WAV) and validate with `validate_video` + `inspect_video_frames`.

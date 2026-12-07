# Stack 4: HyperFrames (HTML / CSS / SVG / GSAP / Canvas) — HTML-Native Video

Use HyperFrames when creating 2D motion graphics, editorial/Swiss kinetic typography, SVG technical/educational diagrams, product launch explainers, data visualizations, or hybrid media compositions with zero bundler overhead. Requires **Node.js >= 22** and `ffmpeg`.

## Project Bootstrap & CLI Workflow

```bash
# Scaffold non-interactively
npx hyperframes init my-video --non-interactive --example blank
cd my-video

# Install project-local GSAP so renders work completely offline/air-gapped
npm install gsap
mkdir -p assets && cp node_modules/gsap/dist/gsap.min.js assets/gsap.min.js

# Iterative check -> visual snapshot -> final render loop
npx hyperframes lint
npx hyperframes check
npx hyperframes snapshot --at 0,3,8,15
npx hyperframes render --output artifacts/output.mp4
```

- Set `PUPPETEER_EXECUTABLE_PATH=/path/to/chrome` if using a preinstalled Chrome/Chromium, or run `npx hyperframes browser ensure`.
- Self-host fonts (`@font-face` pointing to local `.woff2`/`.ttf` files) and JS libraries (`assets/gsap.min.js`) inside the project — headless renders should not depend on external CDN fetches.

## Core HTML Composition Contract

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body { width: 100%; height: 100%; overflow: hidden; background: #141414; }
    #stage { position: relative; width: 100%; height: 100%; overflow: hidden; }
  </style>
</head>
<body>
  <div id="stage"
       data-composition-id="main"
       data-start="0"
       data-duration="12"
       data-width="1920"
       data-height="1080"
       data-fps="30">

    <section class="clip" data-start="0" data-duration="6" data-track-index="0">
      <div class="hero-inner">
        <h1 id="title">PRODUCT LAUNCH // 2026</h1>
      </div>
    </section>

    <audio id="bgm"
           src="assets/soundtrack.wav"
           data-start="0"
           data-duration="12"
           data-track-index="2"
           data-volume="0.85"></audio>

    <script src="assets/gsap.min.js"></script>
    <script>
      const tl = gsap.timeline({ paused: true });
      tl.fromTo("#title", { opacity: 0, y: 36 }, { opacity: 1, y: 0, duration: 0.7, ease: "power3.out" }, 0.2);
      window.__timelines = window.__timelines || {};
      window.__timelines["main"] = tl;
    </script>
  </div>
</body>
</html>
```

### Modular Sub-Compositions
- For multi-scene videos (> 20s or >= 4 distinct scenes), split scenes into `compositions/scene-01.html` ... wrapped in `<template>` and mounted in `index.html` via `<div class="clip" data-composition-src="compositions/scene-01.html" data-composition-id="scene-01" data-start="0" data-duration="8"></div>`.
- **Transport rule**: Inside a `<template>` sub-composition, put `<style>` and `<script>` **inside** the `<template>` element (not in `<head>`), and match the host `data-composition-id`, inner root `data-composition-id`, and `window.__timelines["<id>"]` key identically.
- Prefix element IDs with the scene ID (`#scene-01-title`) so every ID stays unique across the assembled page.

## First-Pass Lint Gotchas (Avoid Immediately)

1. **Never combine CSS `transform` with a GSAP tween on the same property** (`gsap_css_transform_conflict`). Center with Flexbox/Grid or `inset: 0`, and set initial offsets inside `gsap.fromTo(el, { x: -40 }, { x: 0 })` or `xPercent`/`yPercent`.
2. **Never tween `visibility`, `display`, or `autoAlpha` on a `.clip` element** (`gsap_animates_clip_element`). The framework owns `.clip` visibility; animate a child wrapper instead.
3. **Every `<audio>` MUST have a unique `id`** (`media_missing_id`) — without an `id`, the audio mixer silently drops the track!
4. **Never put `crossorigin` on `<video>` or `<audio>`** (`media_crossorigin_breaks_preview`).
5. **Never nest a `<video data-start>` inside another timed element that also has `data-start`** (`video_nested_in_timed_element`). Put timing on the wrapper or the video, not both.
6. **Never wrap a standalone root `index.html` in `<template>`** (`standalone_composition_wrapped_in_template`). Only sub-compositions use `<template>`.
7. **Always size root `#stage` to `width: 100%; height: 100%`** rather than hardcoded `1920px`/`1080px` — canvas dimensions come from `data-width`/`data-height`.
8. **Register one paused timeline (`gsap.timeline({ paused: true })`)** per composition at `window.__timelines["<id>"]`; never use render-time clocks (`Date.now()`, `requestAnimationFrame`), CSS animations without seek adapters, or unseeded `Math.random()`.
9. **Clear lint errors first**: a lint error disables layout and contrast audits in `npx hyperframes check`, making `0/0` look falsely clean.

## Post-Render Verification
- Run `validate_video` on the exported MP4 (`expected_width=1920`, `expected_height=1080`, `expected_fps=30`, `require_audio=true` unless silent was requested) and visually inspect both `mode="timeline"` and `mode="native_detail"` via `inspect_video_frames`.

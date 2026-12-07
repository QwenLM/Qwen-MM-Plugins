"""MCP tool: 2D image generation, editing, and translation via Qwen-Image (DashScope)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from shared.content import json_text, text_error
from shared.env import get_env


class GenerateImageArgs(BaseModel):
    mode: Literal["text_to_image", "image_edit", "image_translate"] = "text_to_image"
    prompt: Optional[str] = None
    image_urls: Optional[list[str]] = None
    size: str = "1024*1024"
    negative_prompt: str = "低分辨率，低画质，肢体畸形，画面过饱和"
    prompt_extend: bool = True
    seed: Optional[int] = None
    n: int = Field(default=1, ge=1, le=4)
    source_lang: str = "zh"
    target_lang: str = "en"
    output_dir: Optional[str] = None


TOOL = {"name": "generate_image", "args": GenerateImageArgs}


def _save_urls(urls: list[str], arguments: dict[str, Any], mode: str) -> dict[str, Any]:
    from shared.api_dashscope import save_url_to_dir

    saved_paths: list[str] = []
    output_dir = arguments.get("output_dir")
    if output_dir:
        out_dir = Path(output_dir).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        for idx, url in enumerate(urls):
            # Identify the generated result, not just its prompt: another generation
            # with the same inputs must not silently reuse an older local image.
            key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
            suffix = f"_{idx}" if len(urls) > 1 else ""
            dest = out_dir / f"img_{mode}_{key}{suffix}.png"
            save_url_to_dir(url, str(dest), timeout=60)
            saved_paths.append(str(dest))
    return {"mode": mode, "image_urls": urls, "saved_paths": saved_paths}


def _text_to_image(arguments: dict[str, Any], api_key: str) -> list[dict[str, Any]]:
    import dashscope
    from dashscope import MultiModalConversation

    from shared.api_dashscope import API_V1, retry_call

    prompt = arguments.get("prompt") or ""
    if not prompt:
        return text_error("prompt is required for text_to_image mode")

    dashscope.base_http_api_url = API_V1
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "model": "qwen-image-2.0-pro",
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
        "result_format": "message",
        "stream": False,
        "watermark": False,
        "prompt_extend": bool(arguments.get("prompt_extend", True)),
        "negative_prompt": arguments.get("negative_prompt", "低分辨率，低画质，肢体畸形，画面过饱和"),
        "size": arguments.get("size", "1024*1024"),
    }
    if arguments.get("seed") is not None:
        kwargs["seed"] = arguments["seed"]
    if int(arguments.get("n", 1)) > 1:
        kwargs["n"] = int(arguments["n"])

    resp = retry_call(MultiModalConversation.call, **kwargs)
    if resp.status_code != 200:
        return text_error(f"[{resp.code}] {resp.message}")

    urls = [item["image"] for item in resp.output.choices[0].message.content if "image" in item]
    if not urls:
        return text_error("Qwen-Image returned no image URLs")
    return [json_text(_save_urls(urls, arguments, "text_to_image"))]


def _image_edit(arguments: dict[str, Any], api_key: str) -> list[dict[str, Any]]:
    import dashscope
    from dashscope import MultiModalConversation

    from shared.api_dashscope import API_V1, retry_call

    prompt = arguments.get("prompt") or ""
    image_urls = arguments.get("image_urls") or []
    if not prompt:
        return text_error("prompt is required for image_edit mode")
    if not image_urls:
        return text_error("image_urls is required for image_edit mode (1-3 images)")

    dashscope.base_http_api_url = API_V1
    content: list[dict[str, str]] = [{"image": url} for url in image_urls[:3]]
    content.append({"text": prompt})
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "model": "qwen-image-2.0-pro",
        "messages": [{"role": "user", "content": content}],
        "stream": False,
        "watermark": False,
        "prompt_extend": bool(arguments.get("prompt_extend", True)),
        "negative_prompt": arguments.get("negative_prompt", " "),
        "size": arguments.get("size", "1024*1024"),
    }
    if arguments.get("seed") is not None:
        kwargs["seed"] = arguments["seed"]
    if int(arguments.get("n", 1)) > 1:
        kwargs["n"] = int(arguments["n"])

    resp = retry_call(MultiModalConversation.call, **kwargs)
    if resp.status_code != 200:
        return text_error(f"[{resp.code}] {resp.message}")

    urls = [item["image"] for item in resp.output.choices[0].message.content if "image" in item]
    if not urls:
        return text_error("Qwen-Image edit returned no image URLs")
    return [json_text(_save_urls(urls, arguments, "image_edit"))]


def _image_translate(arguments: dict[str, Any], api_key: str) -> list[dict[str, Any]]:
    from shared.api_dashscope import API_V1, poll_dashscope_task, submit_dashscope_async

    image_urls = arguments.get("image_urls") or []
    if not image_urls:
        return text_error("image_urls is required for image_translate mode")

    payload = {
        "model": "qwen-mt-image",
        "input": {
            "image_url": image_urls[0],
            "source_lang": arguments.get("source_lang", "zh"),
            "target_lang": arguments.get("target_lang", "en"),
        },
    }
    task_id, submitted = submit_dashscope_async("services/aigc/image2image/image-synthesis", payload, api_key)
    if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 128:
        return text_error(f"failed to create translation task: {json.dumps(submitted)}")
    task_id = task_id.strip()
    result = poll_dashscope_task(task_id, api_key, base_url=API_V1, interval=3.0, timeout=180.0)
    output = result.get("output", {})
    if output.get("task_status") != "SUCCEEDED":
        return text_error(f"image translation did not succeed (task_id={task_id}): {json.dumps(output)}")
    out_url = output.get("image_url")
    if not out_url:
        return text_error(f"image_translate succeeded without image_url: {json.dumps(result)}")
    return [json_text(_save_urls([out_url], arguments, "image_translate"))]


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate, edit, or translate 2D images via DashScope Qwen-Image (qwen-image-2.0-pro /
    qwen-mt-image). Useful for creating custom textures, illustrations, backdrops, storyboard art,
    or clean single-subject reference images for 3D generation or image-to-video.

    Args:
        mode: Operation mode: 'text_to_image', 'image_edit' (1-3 reference images), or
            'image_translate'. Default 'text_to_image'.
        prompt: Detailed text description for generation or editing instructions (required for
            text_to_image and image_edit).
        image_urls: Input image URLs or data URIs (1-3 images for image_edit; 1 image for
            image_translate).
        size: Output resolution formatted as 'WIDTH*HEIGHT' (e.g. '1024*1024', '1280*720',
            '1920*1080'). Default '1024*1024'.
        negative_prompt: Undesired visual elements to suppress during generation.
        prompt_extend: Enable automatic prompt enrichment by Qwen-Image. Default true.
        seed: Optional integer seed for reproducible image generation.
        n: Number of images to generate (1-4). Default 1.
        source_lang: Source language code for image_translate (e.g. 'zh', 'en'). Default 'zh'.
        target_lang: Target language code for image_translate (e.g. 'en', 'zh'). Default 'en'.
        output_dir: Optional local directory to download generated PNG files into.
    """
    api_key = get_env("DASHSCOPE_API_KEY")
    if not api_key:
        return text_error("DASHSCOPE_API_KEY not set")

    mode = arguments.get("mode", "text_to_image")
    try:
        if mode == "text_to_image":
            return _text_to_image(arguments, api_key)
        if mode == "image_edit":
            return _image_edit(arguments, api_key)
        if mode == "image_translate":
            return _image_translate(arguments, api_key)
        return text_error(f"unsupported mode: {mode}")
    except ImportError:
        return text_error("missing dependency. Install with: pip install dashscope")
    except Exception as exc:
        return text_error(str(exc))

"""Regression coverage for Code2Video delivery and provider contracts (offline)."""

import base64
import json
import shutil
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from PIL import Image
from qwen_mm_plugins_code2video.tools import (
    encode_frames,
    generate_image,
    generate_video,
    inspect_video_frames,
    polyhaven_assets,
)

from shared import api_dashscope

FFMPEG = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg/ffprobe unavailable"
)


@pytest.fixture
def frames(tmp_path):
    directory = tmp_path / "frames with 'quotes'"
    directory.mkdir()
    for index in range(12):
        Image.new("RGB", (32, 32), (index * 20,) * 3).save(directory / f"{index:03d}.png")
    return directory


@FFMPEG
@pytest.mark.parametrize("fps", [1, 24, 30, 60, 120])
def test_encode_preserves_every_frame_and_exact_duration(frames, tmp_path, fps):
    output = tmp_path / "output.mp4"
    result = encode_frames.handle({"frames_dir": str(frames), "output_path": str(output), "fps": fps})
    report = json.loads(result[0]["text"])
    assert report["verified"]
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)],
        capture_output=True,
        text=True,
        check=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert int(stream["nb_frames"]) == 12
    assert float(stream["duration"]) == pytest.approx(12 / fps, abs=1e-6)
    decoded = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(output), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        capture_output=True,
        check=True,
    ).stdout
    frame_bytes = 32 * 32 * 3
    assert len(decoded) == 12 * frame_bytes
    # A correct count alone could still hide duplicated/dropped intermediate frames.
    for index in range(12):
        assert abs(decoded[index * frame_bytes] - index * 20) <= 3


@FFMPEG
@pytest.mark.parametrize("audio_duration", [0.25, 1.2])
def test_copy_audio_never_truncates_video(frames, tmp_path, audio_duration):
    audio = tmp_path / "audio.m4a"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=duration={audio_duration}", "-c:a", "aac", str(audio)],
        capture_output=True,
        check=True,
    )
    output = tmp_path / "output.mp4"
    result = encode_frames.handle(
        {"frames_dir": str(frames), "output_path": str(output), "fps": 12, "audio_copy_path": str(audio)}
    )
    if audio_duration < 1:
        assert "does not cover" in result[0]["text"]
        assert not output.exists()
    else:
        assert json.loads(result[0]["text"])["frame_count"] == 12


@pytest.mark.parametrize("fps", [0, -1, 121, 29.97, True])
def test_manifest_rejects_invalid_fps(frames, tmp_path, fps):
    manifest = tmp_path / "frames.json"
    manifest.write_text(json.dumps({"fps": fps, "frames": [{"frame": 0, "path": f"{frames.name}/000.png"}]}))
    result = encode_frames.handle({"manifest_path": str(manifest), "output_path": str(tmp_path / "out.mp4")})
    assert "manifest fps" in result[0]["text"]


@pytest.mark.parametrize("indices", [[0, 0], [0, 2]])
def test_manifest_rejects_missing_or_duplicate_frames(frames, tmp_path, indices):
    manifest = tmp_path / "frames.json"
    manifest.write_text(json.dumps({"frames": [{"frame": i, "path": f"{frames.name}/000.png"} for i in indices]}))
    result = encode_frames.handle({"manifest_path": str(manifest), "output_path": str(tmp_path / "out.mp4")})
    assert "consecutive and unique" in result[0]["text"]


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED"])
def test_image_translation_uses_shared_async_contract(monkeypatch, tmp_path, status):
    import requests

    def response(payload):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)

    def submit(url, **kwargs):
        assert url == f"{api_dashscope.API_V1}/services/aigc/image2image/image-synthesis"
        assert kwargs["json"]["input"]["target_lang"] == "fr"
        return response({"output": {"task_id": "translation-123"}})

    def poll(url, **kwargs):
        assert url == f"{api_dashscope.API_V1}/tasks/translation-123"
        return response({"output": {"task_status": status, "image_url": "https://example.com/translated.png"}})

    monkeypatch.setattr(generate_image, "get_env", lambda *_: "test-key")
    monkeypatch.setattr(requests, "post", submit)
    monkeypatch.setattr(requests, "get", poll)
    result = generate_image.handle(
        {"mode": "image_translate", "image_urls": ["https://example.com/input.png"], "target_lang": "fr"}
    )
    if status == "SUCCEEDED":
        assert json.loads(result[0]["text"])["image_urls"] == ["https://example.com/translated.png"]
    else:
        assert "did not succeed" in result[0]["text"]


def test_regenerated_images_save_new_results(monkeypatch, tmp_path):
    import requests

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, **kw: SimpleNamespace(raise_for_status=lambda: None, content=url.encode()),
    )
    arguments = {"prompt": "a cube", "output_dir": str(tmp_path)}
    first = generate_image._save_urls(["https://example.com/first.png"], arguments, "text_to_image")
    second = generate_image._save_urls(["https://example.com/second.png"], arguments, "text_to_image")
    assert first["saved_paths"] != second["saved_paths"]
    assert Path(second["saved_paths"][0]).read_bytes() == b"https://example.com/second.png"


@pytest.mark.parametrize("mode", ["text_to_image", "image_edit"])
def test_image_generation_sdk_contract(monkeypatch, mode):
    def generate(**kwargs):
        assert kwargs["model"] == "qwen-image-2.0-pro"
        content = kwargs["messages"][0]["content"]
        assert content[-1] == {"text": "a cube"}
        if mode == "image_edit":
            assert content[0] == {"image": "https://example.com/input.png"}
        message = SimpleNamespace(content=[{"image": "https://example.com/output.png"}])
        return SimpleNamespace(status_code=200, output=SimpleNamespace(choices=[SimpleNamespace(message=message)]))

    sdk = ModuleType("dashscope")
    sdk.MultiModalConversation = SimpleNamespace(call=generate)
    monkeypatch.setitem(sys.modules, "dashscope", sdk)
    monkeypatch.setattr(generate_image, "get_env", lambda *_: "test-key")
    result = generate_image.handle({"mode": mode, "prompt": "a cube", "image_urls": ["https://example.com/input.png"]})
    assert json.loads(result[0]["text"])["image_urls"] == ["https://example.com/output.png"]


@pytest.mark.parametrize("mode", ["text_to_video", "first_frame", "first_last_frame"])
def test_video_generation_saves_each_result(monkeypatch, tmp_path, mode):
    import requests

    urls = iter(["https://example.com/one.mp4", "https://example.com/two.mp4"])

    def generate(**kwargs):
        assert kwargs["resolution"] == "720P"
        if mode == "text_to_video":
            assert kwargs["model"] == "wan2.7-t2v"
            assert kwargs["ratio"] == "16:9"
        else:
            assert kwargs["model"] == "wan2.7-i2v"
            assert kwargs["media"][0] == {"type": "first_frame", "url": "https://example.com/first.png"}
            if mode == "first_last_frame":
                assert kwargs["media"][1] == {"type": "last_frame", "url": "https://example.com/last.png"}
        return SimpleNamespace(status_code=200, output=SimpleNamespace(task_status="SUCCEEDED", video_url=next(urls)))

    sdk = ModuleType("dashscope")
    sdk.VideoSynthesis = SimpleNamespace(call=generate)
    monkeypatch.setitem(sys.modules, "dashscope", sdk)
    monkeypatch.setattr(generate_video, "get_env", lambda *_: "test-key")
    monkeypatch.setattr(
        requests, "get", lambda url, **kw: SimpleNamespace(raise_for_status=lambda: None, content=url.encode())
    )
    args = {
        "mode": mode,
        "prompt": "a cube",
        "first_frame_url": "https://example.com/first.png",
        "last_frame_url": "https://example.com/last.png",
        "output_dir": str(tmp_path),
    }
    first = json.loads(generate_video.handle(args)[0]["text"])
    second = json.loads(generate_video.handle(args)[0]["text"])
    assert second["ratio"] == ("16:9" if mode == "text_to_video" else None)
    assert first["saved_path"] != second["saved_path"]
    assert Path(second["saved_path"]).read_bytes() == b"https://example.com/two.mp4"


def test_polyhaven_rejects_symlink_escape(tmp_path):
    root = tmp_path / "asset"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "textures").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="unsafe"):
        polyhaven_assets._safe_destination(root, "textures/texture.png")
    with pytest.raises(ValueError, match="unsafe"):
        polyhaven_assets._safe_destination(root, "../outside/texture.png")


@FFMPEG
def test_inspection_preserves_display_rotation(rotated_video):
    result = inspect_video_frames.handle({"video_path": rotated_video, "mode": "native_detail", "timestamps": [0.5]})
    image_block = next(block for block in result if block["type"] == "image")
    with Image.open(BytesIO(base64.b64decode(image_block["data"]))) as image:
        assert image.size == (120, 320)


def test_inspection_rejects_window_past_video():
    with pytest.raises(ValueError, match="sampling window"):
        inspect_video_frames._select_timestamps(3.0, 6, None, 5.0, None)

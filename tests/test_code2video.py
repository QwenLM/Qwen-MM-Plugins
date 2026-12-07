"""Offline tests for the code2video capability: discovery, docstrings, encoding, validation,
frame inspection, 3D/2D/video/TTS generation handlers, and skill integrity.
"""

from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import sys
import types
import wave
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
import qwen_mm_plugins_code2video as c2v

EXPECTED_TOOLS = {
    "check_toolchains",
    "encode_frames",
    "validate_video",
    "inspect_video_frames",
    "generate_3d_hyper3d",
    "generate_3d_hunyuan",
    "polyhaven_assets",
    "generate_image",
    "generate_video",
    "generate_tts",
}


def _write_wav(path: Path, duration_sec: float = 0.5, amplitude: int = 8000, rate: int = 48000) -> None:
    n_samples = int(duration_sec * rate)
    frames = bytearray()
    for i in range(n_samples):
        val = int(amplitude * math.sin(2.0 * math.pi * 440.0 * i / rate))
        frames.extend(struct.pack("<hh", val, val))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))


def test_lists_all_code2video_tools():
    names = {t["name"] for t in c2v.list_tools()}
    assert names == EXPECTED_TOOLS


def test_every_tool_has_schema_handler_and_google_docstring():
    import importlib

    for tool in c2v.list_tools():
        assert tool["description"], f"{tool['name']} missing description"
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert callable(c2v.get_handler(tool["name"]))
        mod = importlib.import_module(f"qwen_mm_plugins_code2video.tools.{tool['name']}")
        assert set(mod.TOOL) == {"name", "args"}
        for field_name, field_info in mod.TOOL["args"].model_fields.items():
            assert field_info.description is None, f"{tool['name']}.{field_name} should use handle docstring"
            assert schema["properties"][field_name].get("description"), f"{tool['name']}.{field_name} undocumented"


def test_unknown_tool_has_no_handler():
    assert c2v.get_handler("does_not_exist") is None


def test_skill_and_references_exist():
    cap_dir = Path(__file__).resolve().parents[1] / "src" / "capabilities" / "code2video"
    skill_md = cap_dir / "skill" / "SKILL.md"
    text = skill_md.read_text(encoding="utf-8")
    assert "name: qwen-mm-plugins-code2video" in text
    for ref in (
        "stack-blender.md",
        "stack-threejs.md",
        "stack-remotion.md",
        "stack-hyperframes.md",
        "assets-and-generation.md",
        "quality-and-delivery.md",
    ):
        ref_path = cap_dir / "skill" / "references" / ref
        assert ref_path.is_file(), f"missing skill reference: {ref}"
        assert f"references/{ref}" in text


def test_check_toolchains_redacts_secrets(monkeypatch):
    from qwen_mm_plugins_code2video.tools import check_toolchains

    secret = "sk-super-secret-value-999"
    monkeypatch.setattr(check_toolchains, "get_env", lambda name, default=None: secret if "KEY" in name else default)
    result = check_toolchains.handle({"include_gpu": False})
    raw = result[0]["text"]
    assert secret not in raw
    parsed = json.loads(raw)
    assert set(parsed["stacks"]) == {"blender", "threejs", "remotion", "hyperframes"}
    assert parsed["generation_providers"]["qwen_image_wan_tts_dashscope"]["configured"] is True
    assert parsed["generation_providers"]["polyhaven_cc0"]["configured"] is True


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg/ffprobe unavailable")
def test_encode_validate_and_inspect_frames_roundtrip(tmp_path):
    from PIL import Image
    from qwen_mm_plugins_code2video.tools import encode_frames, inspect_video_frames, validate_video

    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    colors = [(220, 40, 40), (40, 200, 80), (40, 100, 220), (230, 190, 40)]
    for i in range(12):
        img = Image.new("RGB", (320, 180), colors[i % len(colors)])
        img.save(frames_dir / f"frame_{i:06d}.png")

    soundtrack = tmp_path / "soundtrack.wav"
    _write_wav(soundtrack, duration_sec=0.6, amplitude=9000)

    out_mp4 = tmp_path / "delivery.mp4"
    enc_res = encode_frames.handle(
        {
            "output_path": str(out_mp4),
            "frames_dir": str(frames_dir),
            "fps": 24,
            "soundtrack_path": str(soundtrack),
            "verify": True,
        }
    )
    enc_data = json.loads(enc_res[0]["text"])
    assert out_mp4.is_file()
    assert enc_data["frame_count"] == 12
    assert enc_data["width"] == 320 and enc_data["height"] == 180
    assert enc_data["audio_mode"] == "soundtrack_aac"
    assert enc_data["audio_metrics"]["non_silent"] is True

    # Reject silent soundtrack
    silent_wav = tmp_path / "silent.wav"
    _write_wav(silent_wav, duration_sec=0.6, amplitude=0)
    silent_res = encode_frames.handle(
        {
            "output_path": str(tmp_path / "silent_out.mp4"),
            "frames_dir": str(frames_dir),
            "fps": 24,
            "soundtrack_path": str(silent_wav),
        }
    )
    assert silent_res[0]["text"].startswith("Error:")
    assert "silent" in silent_res[0]["text"].lower()

    # Validate delivery contract
    val_res = validate_video.handle(
        {
            "video_path": str(out_mp4),
            "expected_width": 320,
            "expected_height": 180,
            "expected_fps": 24,
            "require_audio": True,
            "full_decode": True,
        }
    )
    val_data = json.loads(val_res[0]["text"])
    assert val_data["passed"] is True
    assert val_data["metadata"]["codec"] == "h264"
    assert val_data["metadata"]["pix_fmt"] == "yuv420p"

    # Visual frame inspection (timeline + contact_sheet + native_detail)
    tl_blocks = inspect_video_frames.handle({"video_path": str(out_mp4), "mode": "timeline", "num_frames": 3})
    assert any(b.get("type") == "image" for b in tl_blocks)

    sheet_blocks = inspect_video_frames.handle({"video_path": str(out_mp4), "mode": "contact_sheet", "num_frames": 4})
    assert sum(1 for b in sheet_blocks if b.get("type") == "image") == 1

    detail_blocks = inspect_video_frames.handle(
        {"video_path": str(out_mp4), "mode": "native_detail", "timestamps": [0.0, 0.25]}
    )
    assert sum(1 for b in detail_blocks if b.get("type") == "image") == 2


def test_hyper3d_generate_main_site_and_bbox(monkeypatch, tmp_path):
    import requests
    from qwen_mm_plugins_code2video.tools import generate_3d_hyper3d

    assert generate_3d_hyper3d._normalize_bbox([2.0, 1.0, 0.5]) == [100, 50, 25]
    with pytest.raises(ValueError):
        generate_3d_hyper3d._normalize_bbox([1.0, 0.0, 1.0])

    monkeypatch.setattr(
        generate_3d_hyper3d,
        "get_env",
        lambda name, default=None: "test-rodin-key" if name == "HYPER3D_API_KEY" else default,
    )

    class _Resp:
        def __init__(self, payload=None, content=b""):
            self._payload = payload
            self._content = content

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

        def iter_content(self, chunk_size=65536):
            yield self._content

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_post(url, **kwargs):
        if url.endswith("/rodin"):
            return _Resp({"uuid": "u-123", "jobs": {"subscription_key": "sub-123"}})
        if url.endswith("/status"):
            return _Resp({"jobs": [{"status": "Done"}]})
        if url.endswith("/download"):
            return _Resp({"list": [{"name": "mesh.glb", "url": "https://cdn.example/mesh.glb"}]})
        raise AssertionError(url)

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: _Resp(content=b"glTF-binary-bytes"))

    res = generate_3d_hyper3d.handle(
        {
            "action": "generate",
            "text_prompt": "a wooden chair",
            "bbox_condition": [1.0, 1.0, 2.0],
            "output_dir": str(tmp_path),
            "asset_name": "chair",
        }
    )
    data = json.loads(res[0]["text"])
    saved = Path(data["glb_path"])
    assert saved.is_file()
    assert saved.read_bytes() == b"glTF-binary-bytes"


def test_hunyuan3d_tc3_signing_and_official_download(monkeypatch, tmp_path):
    import requests
    from qwen_mm_plugins_code2video.tools import generate_3d_hunyuan

    headers, endpoint, body = generate_3d_hunyuan.build_tc3_headers(
        action="SubmitHunyuanTo3DJob",
        payload={"Num": 1, "Prompt": "a cube"},
        secret_id="sid",
        secret_key="skey",
        timestamp=1700000000,
    )
    assert endpoint == "https://hunyuan.tencentcloudapi.com"
    assert headers["Authorization"].startswith("TC3-HMAC-SHA256 Credential=sid/2023-11-14/hunyuan/tc3_request,")
    assert '"Prompt":"a cube"' in body

    zip_buf = BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("model.obj", "v 0 0 0\n")
        zf.writestr("model.mtl", "newmtl default\n")
    zip_bytes = zip_buf.getvalue()

    class _Resp:
        def __init__(self, payload=None, content=b""):
            self._payload = payload
            self._content = content

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

        def iter_content(self, chunk_size=65536):
            yield self._content

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        generate_3d_hunyuan,
        "get_env",
        lambda name, default=None: "v" if name in {"HUNYUAN3D_SECRET_ID", "HUNYUAN3D_SECRET_KEY"} else default,
    )

    def fake_post(url, headers=None, **kwargs):
        act = (headers or {}).get("X-TC-Action")
        if act == "SubmitHunyuanTo3DJob":
            return _Resp({"Response": {"JobId": "abc99"}})
        if act == "QueryHunyuanTo3DJob":
            return _Resp({"Response": {"Status": "DONE", "ResultFile3Ds": [{"Url": "https://cdn.example/m.zip"}]}})
        raise AssertionError(act)

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: _Resp(content=zip_bytes))

    res = generate_3d_hunyuan.handle(
        {
            "action": "generate",
            "text_prompt": "ceramic vase",
            "output_dir": str(tmp_path),
            "asset_name": "vase",
        }
    )
    data = json.loads(res[0]["text"])
    assert data["job_id"] == "job_abc99"
    assert any(p.endswith("model.obj") for p in data["mesh_files"])
    assert Path(data["mesh_files"][0]).is_file()


def test_polyhaven_search_and_download(monkeypatch, tmp_path):
    import requests
    from qwen_mm_plugins_code2video.tools import polyhaven_assets

    class _Resp:
        def __init__(self, payload=None, content=b""):
            self._payload = payload
            self._content = content

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

        def iter_content(self, chunk_size=65536):
            yield self._content

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_get(url, **kwargs):
        if url.endswith("/assets"):
            return _Resp(
                {
                    "studio_small_08": {
                        "name": "Studio Small 08",
                        "type": 0,
                        "categories": ["studio", "indoor"],
                        "tags": ["softbox"],
                        "download_count": 500,
                    },
                    "outdoor_field": {
                        "name": "Outdoor Field",
                        "type": 0,
                        "categories": ["outdoor"],
                        "tags": ["grass"],
                        "download_count": 100,
                    },
                }
            )
        if url.endswith("/files/studio_small_08"):
            return _Resp({"hdri": {"2k": {"hdr": {"url": "https://dl.polyhaven.org/studio.hdr"}}}})
        return _Resp(content=b"#?RADIANCE\n")

    monkeypatch.setattr(requests, "get", fake_get)

    search_res = polyhaven_assets.handle({"action": "search", "asset_type": "hdris", "query": "studio"})
    search_data = json.loads(search_res[0]["text"])
    assert search_data["returned"] == 1
    assert search_data["assets"][0]["id"] == "studio_small_08"

    dl_res = polyhaven_assets.handle(
        {
            "action": "download",
            "asset_type": "hdris",
            "asset_id": "studio_small_08",
            "resolution": "2k",
            "output_dir": str(tmp_path),
        }
    )
    dl_data = json.loads(dl_res[0]["text"])
    assert Path(dl_data["downloaded_files"][0]).is_file()


def test_dashscope_tools_require_api_key_and_measure_tts_wav(monkeypatch, tmp_path):
    from qwen_mm_plugins_code2video.tools import generate_image, generate_tts, generate_video

    from shared import api_dashscope

    monkeypatch.setattr(generate_image, "get_env", lambda name, default=None: None)
    monkeypatch.setattr(generate_video, "get_env", lambda name, default=None: None)
    monkeypatch.setattr(generate_tts, "get_env", lambda name, default=None: None)

    assert "DASHSCOPE_API_KEY" in generate_image.handle({"prompt": "cube"})[0]["text"]
    assert "DASHSCOPE_API_KEY" in generate_video.handle({"prompt": "cube"})[0]["text"]
    assert "DASHSCOPE_API_KEY" in generate_tts.handle({"text": "hello"})[0]["text"]

    # Mocked TTS + real WAV duration measurement
    class MultiModalConversation:
        @staticmethod
        def call(**kwargs):
            return types.SimpleNamespace(
                status_code=200,
                output={"audio": {"url": "https://example.com/voice.wav", "expires_at": "2099-01-01"}},
                usage={"characters": 5},
            )

    dashscope_mod = types.ModuleType("dashscope")
    dashscope_mod.MultiModalConversation = MultiModalConversation
    dashscope_mod.base_http_api_url = None
    monkeypatch.setitem(sys.modules, "dashscope", dashscope_mod)
    monkeypatch.setattr(generate_tts, "get_env", lambda name, default=None: "test-key")
    monkeypatch.setattr(api_dashscope, "retry_call", lambda fn, **kwargs: fn(**kwargs))
    monkeypatch.setattr(
        api_dashscope,
        "save_url_to_dir",
        lambda url, dest, timeout=60: _write_wav(Path(dest), duration_sec=0.5),
    )

    tts_res = generate_tts.handle({"text": "hello", "output_dir": str(tmp_path), "filename": "line1"})
    tts_data = json.loads(tts_res[0]["text"])
    assert tts_data["saved_path"].endswith("line1.wav")
    assert math.isclose(tts_data["duration_seconds"], 0.5, abs_tol=0.01)

    # The real shared downloader skips existing files; a named TTS result must
    # nevertheless replace the previous narration and measure the new audio.
    def save_new_audio(url, dest, timeout=60):
        if not Path(dest).exists():
            _write_wav(Path(dest), duration_sec=0.8)

    monkeypatch.setattr(api_dashscope, "save_url_to_dir", save_new_audio)
    updated = generate_tts.handle({"text": "updated narration", "output_dir": str(tmp_path), "filename": "line1"})
    assert json.loads(updated[0]["text"])["duration_seconds"] == pytest.approx(0.8)


def test_cli_version_and_check_system():
    entry = Path(__file__).resolve().parents[1] / "src" / "capabilities" / "code2video" / "qwen_mm_plugins_code2video"
    ver = subprocess.run([sys.executable, str(entry), "--version"], capture_output=True, text=True, check=True)
    assert c2v.__version__ in ver.stdout
    chk = subprocess.run([sys.executable, str(entry), "--check-system"], capture_output=True, text=True, check=True)
    assert "ffmpeg" in chk.stdout.lower()

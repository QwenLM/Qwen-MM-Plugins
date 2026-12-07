"""MCP tool: standalone 3D asset generation via Hunyuan3D (Tencent Cloud API or local server)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from shared.content import json_text, text_error
from shared.env import get_env


class Generate3DHunyuanArgs(BaseModel):
    action: Literal["generate", "submit", "poll", "download"] = "generate"
    text_prompt: Optional[str] = None
    image_path_or_url: Optional[str] = None
    provider_mode: Optional[Literal["official", "local"]] = None
    job_id: Optional[str] = None
    zip_file_url: Optional[str] = None
    output_dir: Optional[str] = None
    asset_name: str = "hunyuan3d_asset"
    region: str = "ap-guangzhou"
    poll_interval_sec: float = Field(default=5.0, ge=1.0, le=30.0)
    timeout_sec: int = Field(default=300, ge=10, le=900)


TOOL = {"name": "generate_3d_hunyuan", "args": Generate3DHunyuanArgs}


def _safe_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._-")
    return cleaned or "hunyuan3d_asset"


def build_tc3_headers(
    *,
    action: str,
    payload: dict[str, Any],
    secret_id: str,
    secret_key: str,
    region: str = "ap-guangzhou",
    service: str = "hunyuan",
    version: str = "2023-09-01",
    timestamp: int | None = None,
) -> tuple[dict[str, str], str, str]:
    """Construct Tencent Cloud TC3-HMAC-SHA256 authorization headers and JSON body."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    date = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    host = f"{service}.tencentcloudapi.com"
    endpoint = f"https://{host}"
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    content_type = "application/json; charset=utf-8"
    canonical_headers = f"content-type:{content_type}\nhost:{host}\nx-tc-action:{action.lower()}\n"
    signed_headers = "content-type;host;x-tc-action"
    hashed_payload = hashlib.sha256(body.encode("utf-8")).hexdigest()
    canonical_request = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{hashed_payload}"

    credential_scope = f"{date}/{service}/tc3_request"
    hashed_canonical = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    string_to_sign = f"TC3-HMAC-SHA256\n{ts}\n{credential_scope}\n{hashed_canonical}"

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    secret_date = _sign(("TC3" + secret_key).encode("utf-8"), date)
    secret_service = _sign(secret_date, service)
    secret_signing = _sign(secret_service, "tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (
        f"TC3-HMAC-SHA256 Credential={secret_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    headers = {
        "Authorization": authorization,
        "Content-Type": content_type,
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(ts),
        "X-TC-Version": version,
        "X-TC-Region": region,
    }
    return headers, endpoint, body


def _resolve_mode(provider_mode: str | None) -> tuple[str, dict[str, str]]:
    secret_id = get_env("HUNYUAN3D_SECRET_ID") or get_env("BLENDERMCP_HUNYUAN3D_SECRET_ID") or ""
    secret_key = get_env("HUNYUAN3D_SECRET_KEY") or get_env("BLENDERMCP_HUNYUAN3D_SECRET_KEY") or ""
    api_url = get_env("HUNYUAN3D_API_URL") or get_env("BLENDERMCP_HUNYUAN3D_API_URL") or ""

    mode = provider_mode
    if mode is None:
        if api_url and not (secret_id and secret_key):
            mode = "local"
        else:
            mode = "official"

    if mode == "local":
        if not api_url:
            raise ValueError("HUNYUAN3D_API_URL (or BLENDERMCP_HUNYUAN3D_API_URL) is not set for local Hunyuan3D mode")
        return "local", {"api_url": api_url.rstrip("/")}

    if not (secret_id and secret_key):
        raise ValueError(
            "HUNYUAN3D_SECRET_ID and HUNYUAN3D_SECRET_KEY (or BLENDERMCP_HUNYUAN3D_*) are not set; "
            "configure them or set HUNYUAN3D_API_URL for a local Hunyuan3D server"
        )
    return "official", {"secret_id": secret_id, "secret_key": secret_key}


def _generate_local(
    api_url: str,
    text_prompt: str | None,
    image_src: str | None,
    output_dir: str,
    asset_name: str,
) -> dict[str, Any]:
    import requests

    payload: dict[str, Any] = {"texture": True}
    if text_prompt:
        payload["text"] = text_prompt
    if image_src:
        if re.match(r"^https?://", image_src, re.IGNORECASE):
            img_resp = requests.get(image_src, timeout=30)
            img_resp.raise_for_status()
            payload["image"] = base64.b64encode(img_resp.content).decode("ascii")
        else:
            p = Path(image_src).expanduser().resolve()
            if not p.is_file():
                raise ValueError(f"image file not found: {p}")
            payload["image"] = base64.b64encode(p.read_bytes()).decode("ascii")

    resp = requests.post(f"{api_url}/generate", json=payload, timeout=300)
    resp.raise_for_status()
    dest_dir = Path(output_dir).expanduser().resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / f"{_safe_stem(asset_name)}.glb"
    out_path.write_bytes(resp.content)
    return {
        "provider_mode": "local",
        "glb_path": str(out_path),
        "file_size_bytes": out_path.stat().st_size,
    }


def _submit_official(
    creds: dict[str, str],
    text_prompt: str | None,
    image_src: str | None,
    region: str,
) -> dict[str, Any]:
    import requests

    if text_prompt and image_src:
        raise ValueError("Tencent Cloud official Hunyuan3D accepts either text_prompt or image_path_or_url, not both")
    payload: dict[str, Any] = {"Num": 1}
    if text_prompt:
        if len(text_prompt) > 200:
            raise ValueError("official Hunyuan3D text_prompt must be <= 200 characters")
        payload["Prompt"] = text_prompt
    elif image_src:
        if re.match(r"^https?://", image_src, re.IGNORECASE):
            payload["ImageUrl"] = image_src
        else:
            p = Path(image_src).expanduser().resolve()
            if not p.is_file():
                raise ValueError(f"image file not found: {p}")
            payload["ImageBase64"] = base64.b64encode(p.read_bytes()).decode("ascii")

    headers, endpoint, body = build_tc3_headers(
        action="SubmitHunyuanTo3DJob",
        payload=payload,
        secret_id=creds["secret_id"],
        secret_key=creds["secret_key"],
        region=region,
    )
    resp = requests.post(endpoint, headers=headers, data=body.encode("utf-8"), timeout=60)
    resp.raise_for_status()
    data = resp.json()
    response_body = data.get("Response", {})
    if "Error" in response_body:
        err = response_body["Error"]
        raise ValueError(f"[{err.get('Code')}] {err.get('Message')}")
    job_id = response_body.get("JobId")
    return {"provider_mode": "official", "job_id": f"job_{job_id}" if job_id else None, "raw": data}


def _poll_official(creds: dict[str, str], job_id: str, region: str) -> dict[str, Any]:
    import requests

    clean_id = job_id.removeprefix("job_")
    headers, endpoint, body = build_tc3_headers(
        action="QueryHunyuanTo3DJob",
        payload={"JobId": clean_id},
        secret_id=creds["secret_id"],
        secret_key=creds["secret_key"],
        region=region,
    )
    resp = requests.post(endpoint, headers=headers, data=body.encode("utf-8"), timeout=30)
    resp.raise_for_status()
    data = resp.json()
    response_body = data.get("Response", {})
    if "Error" in response_body:
        err = response_body["Error"]
        raise ValueError(f"[{err.get('Code')}] {err.get('Message')}")
    status = str(response_body.get("Status") or "")
    files = response_body.get("ResultFile3Ds") or []
    download_url = files[0].get("Url") if files and isinstance(files[0], dict) else None
    return {
        "provider_mode": "official",
        "job_id": f"job_{clean_id}",
        "status": status,
        "done": status == "DONE",
        "failed": status in {"FAIL", "FAILED"},
        "zip_file_url": download_url,
        "result_files": files,
    }


def _download_zip(zip_url: str, output_dir: str, asset_name: str) -> dict[str, Any]:
    import requests

    if not re.match(r"^https?://", zip_url, re.IGNORECASE):
        raise ValueError("zip_file_url must be an HTTP/HTTPS URL")
    dest_dir = Path(output_dir).expanduser().resolve() / _safe_stem(asset_name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir / "model.zip"
    with requests.get(zip_url, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with zip_path.open("wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)

    extracted: list[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.namelist():
            member_path = (dest_dir / member).resolve()
            if not member_path.is_relative_to(dest_dir):
                raise ValueError(f"unsafe path in zip archive: {member}")
        zf.extractall(dest_dir)
        extracted = [str((dest_dir / m).resolve()) for m in zf.namelist() if not m.endswith("/")]
    zip_path.unlink(missing_ok=True)

    mesh_files = [p for p in extracted if Path(p).suffix.lower() in {".glb", ".gltf", ".obj", ".fbx"}]
    return {
        "output_dir": str(dest_dir),
        "mesh_files": mesh_files,
        "extracted_files": extracted,
    }


def handle(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate a 3D model via Hunyuan3D (Tencent Cloud official API or self-hosted local server)
    and save the extracted mesh/textures to disk so Blender, Three.js, Remotion, or HyperFrames can
    import them.

    Args:
        action: Operation to perform. 'generate' submits, polls, and downloads/extracts to disk;
            'submit', 'poll', and 'download' allow asynchronous step-by-step control (official API).
        text_prompt: Short English or Chinese description of the 3D object (<= 200 chars on official
            API; mutually exclusive with image_path_or_url on official API).
        image_path_or_url: Local image path or public HTTP/HTTPS URL for image-to-3D generation.
        provider_mode: Backend override ('official' for Tencent Cloud or 'local' for self-hosted
            Hunyuan3D). Auto-detected from configured credentials when omitted.
        job_id: Job ID returned by 'submit' in official mode (used by 'poll').
        zip_file_url: Result archive URL returned by 'poll' in official mode (used by 'download').
        output_dir: Directory where the generated .glb or extracted .obj/.glb mesh files are saved
            (required for 'generate' and 'download').
        asset_name: Base filename or subfolder name for the downloaded asset. Default
            'hunyuan3d_asset'.
        region: Tencent Cloud API region for official mode. Default 'ap-guangzhou'.
        poll_interval_sec: Polling interval in seconds for action='generate' (1-30). Default 5.0.
        timeout_sec: Maximum wait time in seconds for action='generate' (10-900). Default 300.
    """
    action = arguments.get("action", "generate")
    region = arguments.get("region", "ap-guangzhou")
    try:
        if action == "download":
            zip_url = arguments.get("zip_file_url")
            output_dir = arguments.get("output_dir")
            if not zip_url or not output_dir:
                return text_error("zip_file_url and output_dir are required for action='download'")
            return [json_text(_download_zip(zip_url, output_dir, arguments.get("asset_name", "hunyuan3d_asset")))]

        mode, creds = _resolve_mode(arguments.get("provider_mode"))

        if mode == "local":
            if action not in {"generate", "submit"}:
                return text_error("local Hunyuan3D server is synchronous; use action='generate'")
            output_dir = arguments.get("output_dir")
            if not output_dir:
                return text_error("output_dir is required for local Hunyuan3D generation")
            text_prompt = arguments.get("text_prompt")
            image_src = arguments.get("image_path_or_url")
            if not text_prompt and not image_src:
                return text_error("provide text_prompt and/or image_path_or_url")
            return [
                json_text(
                    _generate_local(
                        creds["api_url"],
                        text_prompt,
                        image_src,
                        output_dir,
                        arguments.get("asset_name", "hunyuan3d_asset"),
                    )
                )
            ]

        if action == "submit":
            text_prompt = arguments.get("text_prompt")
            image_src = arguments.get("image_path_or_url")
            if not text_prompt and not image_src:
                return text_error("provide text_prompt or image_path_or_url")
            return [json_text(_submit_official(creds, text_prompt, image_src, region))]

        if action == "poll":
            job_id = arguments.get("job_id")
            if not job_id:
                return text_error("job_id is required for action='poll'")
            return [json_text(_poll_official(creds, job_id, region))]

        # action == "generate" (official)
        output_dir = arguments.get("output_dir")
        if not output_dir:
            return text_error("output_dir is required for action='generate'")
        text_prompt = arguments.get("text_prompt")
        image_src = arguments.get("image_path_or_url")
        if not text_prompt and not image_src:
            return text_error("provide text_prompt or image_path_or_url")

        submitted = _submit_official(creds, text_prompt, image_src, region)
        job_id = submitted.get("job_id")
        if not job_id:
            return text_error(f"Hunyuan3D did not return a JobId: {json.dumps(submitted)}")

        deadline = time.monotonic() + int(arguments.get("timeout_sec", 300))
        interval = float(arguments.get("poll_interval_sec", 5.0))
        polled: dict[str, Any] = {}
        while True:
            polled = _poll_official(creds, job_id, region)
            if polled["failed"]:
                return text_error(f"Hunyuan3D generation failed: {json.dumps(polled)}")
            if polled["done"]:
                break
            if time.monotonic() >= deadline:
                return text_error(f"Hunyuan3D generation timed out; resume with action='poll' using job_id={job_id!r}")
            time.sleep(interval)

        zip_url = polled.get("zip_file_url")
        if not zip_url:
            return text_error(f"Hunyuan3D job finished without a downloadable file URL: {json.dumps(polled)}")
        downloaded = _download_zip(zip_url, output_dir, arguments.get("asset_name", "hunyuan3d_asset"))
        downloaded["job_id"] = job_id
        downloaded["provider_mode"] = "official"
        return [json_text(downloaded)]
    except Exception as exc:
        return text_error(str(exc))

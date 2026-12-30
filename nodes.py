"""ComfyUI Custom Nodes for GetAPI (https://getapi.pro)."""

from __future__ import annotations

import base64
import json
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

try:
    from . import client as _client
except ImportError:
    import client as _client

_MAX_SEED = 0xFFFFFFFFFFFFFFFF
_TERMINAL_SUCCESS = ("succeeded", "completed", "success")
_TERMINAL_FAILURE = ("failed", "canceled", "cancelled", "error", "expired")

_SEEDANCE_MODELS = [
    "bytedance/seedance-2.6",
    "bytedance/seedance-2.6-flash",
    "bytedance/seedance-2.5",
    "bytedance/seedance-2.5-flash",
    "bytedance/seedance-2.0",
    "bytedance/seedance-2.0-fast",
    "bytedance/seedance-2.0-mini",
]
_DASHSCOPE_VIDEO_MODELS = [
    "kuaishou/kling-4.5-preview",
    "kuaishou/kling-4.0",
    "kuaishou/kling-4.0-flash",
    "kuaishou/kling-4.0-omni",
    "alibaba/wan-3.0-prime",
    "alibaba/wan-3.0",
    "alibaba/happywan-prime",
    "alibaba/happywan",
]
_MINIMAX_VIDEO_MODELS = [
    "minimax/minimax-h3",
    "minimax/minimax-h3-highspeed",
    "minimax/minimax-h3-lite",
    "minimax/minimax-h3-max",
]
_NANO_BANANA_MODELS = [
    "google/nano-banana-3",
    "google/nano-banana-2.1",
    "google/nano-banana-2",
    "google/nano-banana-pro",
]
_GPT_IMAGE_MODELS = [
    "openai/gpt-image-2.6-sunburst",
    "openai/gpt-image-2.6-flare",
    "openai/gpt-image-2.5-sunburst",
    "openai/gpt-image-2.5-flare",
    "openai/gpt-image-2",
]
_MINIMAX_IMAGE_MODELS = [
    "minimax/minimax-h3-image",
    "minimax/minimax-h3-image-highspeed",
]
_QWEN_IMAGE_MODELS = [
    "qwen/qwen-image-3.0-pro",
    "qwen/qwen-image-3.0",
]
_SPEECH_MODELS = [
    "minimax/speech-2.8-hd",
    "minimax/speech-2.8-turbo",
    "qwen/qwen-audio-3.1-tts-plus",
    "qwen/qwen-audio-3.1-tts-next",
    "qwen/qwen-audio-3.1-tts-flash",
]


def _auth_bearer(api_key: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {_client.resolve_api_key(api_key)}",
        "Content-Type": "application/json",
    }


def _effective_model(model: str, custom_model: str = "") -> str:
    override = (custom_model or "").strip()
    return override or model


def _uses_openai_video_protocol(model_id: str) -> bool:
    """Return True for video models routed via POST /v1/video/generations."""
    low = (model_id or "").strip().lower()
    if "pixverse" in low:
        return True
    if "kling" in low and "omni" not in low:
        return True
    return False


def _extract_video_url(payload: Dict[str, Any]) -> str:
    content = payload.get("content") or {}
    if isinstance(content, dict) and content.get("video_url"):
        return str(content["video_url"])
    if isinstance(content, dict) and content.get("url"):
        return str(content["url"])
    output = payload.get("output") or {}
    if isinstance(output, dict) and output.get("video_url"):
        return str(output["video_url"])
    if isinstance(output, dict) and output.get("url"):
        return str(output["url"])
    data = payload.get("data")
    if isinstance(data, dict):
        if data.get("video_url"):
            return str(data["video_url"])
        if data.get("url"):
            return str(data["url"])
    if isinstance(data, list) and data and isinstance(data[0], dict):
        outputs = data[0].get("outputs")
        if isinstance(outputs, list) and outputs and isinstance(outputs[0], dict) and outputs[0].get("url"):
            return str(outputs[0]["url"])
        if data[0].get("url"):
            return str(data[0]["url"])
    task = payload.get("task") or {}
    if isinstance(task, dict):
        t_content = task.get("content") or {}
        if isinstance(t_content, dict) and (t_content.get("url") or t_content.get("video_url")):
            return str(t_content.get("url") or t_content.get("video_url"))
        if task.get("video_url"):
            return str(task["video_url"])
    if payload.get("url"):
        return str(payload["url"])
    if payload.get("video_url"):
        return str(payload["video_url"])
    return ""


def _extract_openai_image(payload: Dict[str, Any]) -> Tuple[bytes, str]:
    """Return (raw_bytes, image_url) from OpenAI or MiniMax image responses."""
    data = payload.get("data")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        first = data[0]
        b64_val = first.get("b64_json")
        if isinstance(b64_val, str) and b64_val.strip():
            return base64.b64decode(b64_val), ""
        url_val = first.get("url")
        if isinstance(url_val, str) and url_val.strip():
            return b"", url_val.strip()
    if isinstance(data, dict):
        urls = data.get("image_urls")
        if isinstance(urls, list) and urls and isinstance(urls[0], str) and urls[0].strip():
            return b"", urls[0].strip()
    return b"", ""


def _extract_minimax_audio(payload: Dict[str, Any]) -> Tuple[bytes, str]:
    base_resp = payload.get("base_resp")
    if isinstance(base_resp, dict):
        code = base_resp.get("status_code")
        if isinstance(code, int) and code != 0:
            msg = str(base_resp.get("status_msg") or "Unknown error")
            raise RuntimeError(f"MiniMax speech error ({code}): {_client.redact_secrets(msg)}")
    data = payload.get("data")
    if not isinstance(data, dict):
        return b"", ""
    audio = str(data.get("audio") or "").strip()
    if not audio:
        return b"", ""
    if audio.startswith(("http://", "https://")):
        return b"", audio
    try:
        return bytes.fromhex(audio), ""
    except ValueError as exc:
        raise RuntimeError("MiniMax speech returned unsupported audio payload encoding") from exc


def _video_status_request(
    engine: str,
    base: str,
    headers: Dict[str, str],
    task_id: str,
) -> Tuple[str, Dict[str, Any]]:
    encoded_id = urllib.parse.quote(task_id.strip(), safe="")
    if engine == "seedance":
        _, res = _client.http_json("GET", f"{base}/api/v3/contents/generations/tasks/{encoded_id}", headers)
        return str(res.get("status") or ""), res
    if engine == "dashscope":
        _, res = _client.http_json("GET", f"{base}/api/v1/tasks/{encoded_id}", headers)
        out = res.get("output") if isinstance(res.get("output"), dict) else res
        return str(out.get("task_status") or out.get("status") or ""), res
    if engine == "minimax":
        _, res = _client.http_json("GET", f"{base}/v2/query/video_generation/{encoded_id}", headers)
        task = res.get("task") if isinstance(res.get("task"), dict) else res
        return str(task.get("status") or ""), res
    if engine == "openai-video":
        _, res = _client.http_json("GET", f"{base}/v1/video/generations/{encoded_id}", headers)
        data = res.get("data")
        if isinstance(data, dict) and data.get("status"):
            return str(data["status"]), res
        if isinstance(data, list) and data and isinstance(data[0], dict) and data[0].get("status"):
            return str(data[0]["status"]), res
        return str(res.get("status") or ""), res
    raise ValueError(f"Unsupported video task engine: {engine!r}")


def _poll_video_task(
    engine: str,
    base: str,
    headers: Dict[str, str],
    task_id: str,
    gen_id: str,
    poll_interval_seconds: float,
    timeout_seconds: float,
) -> Dict[str, Any]:
    label = f"engine={engine} task_id={task_id} generation_id={gen_id}" if gen_id else f"engine={engine} task_id={task_id}"
    return _client.poll_until_ready(
        lambda: _video_status_request(engine, base, headers, task_id),
        terminal_success=_TERMINAL_SUCCESS,
        terminal_failure=_TERMINAL_FAILURE,
        interval_seconds=poll_interval_seconds,
        timeout_seconds=timeout_seconds,
        task_label=label,
    )


def _decode_or_download_image(raw_img: bytes, image_url: str) -> bytes:
    if raw_img:
        return raw_img
    if image_url.startswith("data:"):
        _, b64_part = image_url.split(",", 1)
        return base64.b64decode(b64_part)
    if image_url:
        return _client.download_bytes(image_url, max_bytes=_client.MAX_IMAGE_AUDIO_BYTES)
    return b""


class GetAPIConfigNode:
    """Shared connection config node so artists avoid pasting api_key into every node."""

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "api_key": ("STRING", {"default": ""}),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
            },
            "optional": {
                "output_dir": ("STRING", {"default": ""}),
            },
        }

    RETURN_TYPES = ("GETAPI_CONFIG",)
    RETURN_NAMES = ("config",)
    FUNCTION = "build"
    CATEGORY = "GetAPI/Config"

    def build(
        self,
        api_key: str,
        base_url: str = _client.DEFAULT_BASE_URL,
        output_dir: str = "",
    ) -> Tuple[Dict[str, str]]:
        normalized_base = _client.normalize_base_url(base_url)
        raw_out = (output_dir or "").strip()
        if raw_out:
            normalized_out = _client.normalize_output_subdir(raw_out)
            _client.resolve_output_dir(normalized_out)
        else:
            normalized_out = ""
        cfg = {
            "api_key": (api_key or "").strip(),
            "base_url": normalized_base,
            "output_dir": normalized_out,
        }
        return (cfg,)


class GetAPISeedanceVideoNode:
    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "Architectural travertine courtyard at sunrise, slow dolly"}),
                "model": (_SEEDANCE_MODELS,),
                "resolution": (["1080p", "720p", "480p", "4k"],),
                "duration": ("INT", {"default": 5, "min": 4, "max": 12}),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "image": ("IMAGE",),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "save_to_disk": ("BOOLEAN", {"default": False}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "poll_interval_seconds": ("FLOAT", {"default": 4.0, "min": 0.05, "max": 30.0}),
                "timeout_seconds": ("FLOAT", {"default": 14400.0, "min": 5.0, "max": 14400.0}),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "wait_for_completion": ("BOOLEAN", {"default": True}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("video_url", "local_mp4_path", "task_id", "generation_id")
    FUNCTION = "generate"
    CATEGORY = "GetAPI/Video"

    def generate(
        self,
        prompt: str,
        model: str,
        resolution: str,
        duration: int,
        api_key: str,
        image: Any = None,
        base_url: str = _client.DEFAULT_BASE_URL,
        save_to_disk: bool = False,
        output_dir: str = "getapi",
        poll_interval_seconds: float = 4.0,
        timeout_seconds: float = 14400.0,
        custom_model: str = "",
        seed: int = 0,
        wait_for_completion: bool = True,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, str, str, str]:
        _ = seed  # Used by ComfyUI control_after_generate to re-run identical prompts
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)
        selected_model = _effective_model(model, custom_model)

        content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        if image is not None:
            b64_png = _client.tensor_to_png_base64(image)
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64_png}"},
                "role": "first_frame",
            })

        hdrs, created = _client.http_json(
            "POST",
            f"{base}/api/v3/contents/generations/tasks",
            headers,
            {"model": selected_model, "content": content, "resolution": resolution, "duration": int(duration)},
        )
        task_id = str(created.get("id") or created.get("task_id") or "")
        gen_id = hdrs.get("x-getapi-generation-id", task_id)
        if not task_id:
            raise RuntimeError(f"Seedance submission returned no task ID: {created}")

        _client.record_task_submission(eff_out, "seedance", selected_model, task_id, gen_id, save_journal=save_to_disk)
        if not wait_for_completion:
            return ("", "", task_id, gen_id)

        completed = _poll_video_task("seedance", base, headers, task_id, gen_id, poll_interval_seconds, timeout_seconds)
        video_url = _extract_video_url(completed)
        local_path = ""
        if save_to_disk and video_url:
            raw_mp4 = _client.download_bytes(video_url, max_bytes=_client.MAX_VIDEO_BYTES)
            local_path = _client.save_media_file(raw_mp4, eff_out, "seedance", "mp4")
        return (video_url, local_path, task_id, gen_id)


class GetAPIKlingWanVideoNode:
    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "Editorial studio tracking shot across stone surface"}),
                "model": (_DASHSCOPE_VIDEO_MODELS,),
                "duration": ("INT", {"default": 5, "min": 5, "max": 10}),
                "resolution": (["1080P", "720P", "480P"],),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "image": ("IMAGE",),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "save_to_disk": ("BOOLEAN", {"default": False}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "poll_interval_seconds": ("FLOAT", {"default": 4.0, "min": 0.05, "max": 30.0}),
                "timeout_seconds": ("FLOAT", {"default": 14400.0, "min": 5.0, "max": 14400.0}),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "wait_for_completion": ("BOOLEAN", {"default": True}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("video_url", "local_mp4_path", "task_id", "generation_id")
    FUNCTION = "generate"
    CATEGORY = "GetAPI/Video"

    def generate(
        self,
        prompt: str,
        model: str,
        duration: int,
        resolution: str,
        api_key: str,
        image: Any = None,
        base_url: str = _client.DEFAULT_BASE_URL,
        save_to_disk: bool = False,
        output_dir: str = "getapi",
        poll_interval_seconds: float = 4.0,
        timeout_seconds: float = 14400.0,
        custom_model: str = "",
        seed: int = 0,
        wait_for_completion: bool = True,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, str, str, str]:
        _ = seed
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)
        selected_model = _effective_model(model, custom_model)

        if _uses_openai_video_protocol(selected_model):
            body = {
                "model": selected_model,
                "prompt": prompt,
                "duration": int(duration),
                "resolution": resolution.lower(),
            }
            if image is not None:
                b64_png = _client.tensor_to_png_base64(image)
                body["image_url"] = f"data:image/png;base64,{b64_png}"
            hdrs, created = _client.http_json("POST", f"{base}/v1/video/generations", headers, body)
            data = created.get("data") if isinstance(created.get("data"), dict) else {}
            task_id = str(created.get("id") or created.get("task_id") or data.get("id") or data.get("task_id") or "")
            gen_id = hdrs.get("x-getapi-generation-id", task_id)
            if not task_id:
                raise RuntimeError(f"OpenAI-video submission returned no task_id: {created}")
            engine = "openai-video"
        else:
            submit_headers = {**headers, "X-DashScope-Async": "enable"}
            if image is not None:
                path = "/api/v1/services/aigc/image2video/video-synthesis"
                b64_png = _client.tensor_to_png_base64(image)
                body = {
                    "model": selected_model,
                    "input": {"prompt": prompt, "img_url": f"data:image/png;base64,{b64_png}"},
                    "parameters": {"duration": int(duration), "resolution": resolution},
                }
            else:
                path = "/api/v1/services/aigc/video-generation/video-synthesis"
                body = {
                    "model": selected_model,
                    "input": {"prompt": prompt},
                    "parameters": {"duration": int(duration), "resolution": resolution},
                }

            hdrs, created = _client.http_json("POST", f"{base}{path}", submit_headers, body)
            task_id = str((created.get("output") or {}).get("task_id") or created.get("task_id") or "")
            gen_id = hdrs.get("x-getapi-generation-id", task_id)
            if not task_id:
                raise RuntimeError(f"DashScope video submission returned no task_id: {created}")
            engine = "dashscope"

        _client.record_task_submission(eff_out, engine, selected_model, task_id, gen_id, save_journal=save_to_disk)
        if not wait_for_completion:
            return ("", "", task_id, gen_id)

        completed = _poll_video_task(engine, base, headers, task_id, gen_id, poll_interval_seconds, timeout_seconds)
        video_url = _extract_video_url(completed)
        local_path = ""
        if save_to_disk and video_url:
            raw_mp4 = _client.download_bytes(video_url, max_bytes=_client.MAX_VIDEO_BYTES)
            local_path = _client.save_media_file(raw_mp4, eff_out, "kling_wan", "mp4")
        return (video_url, local_path, task_id, gen_id)


class GetAPIMiniMaxH3VideoNode:
    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "Warm daylight illuminating glass perfume bottle on basalt stone"}),
                "resolution": (["768P", "2K"],),
                "ratio": (["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],),
                "duration": ("INT", {"default": 4, "min": 4, "max": 10}),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "save_to_disk": ("BOOLEAN", {"default": False}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "poll_interval_seconds": ("FLOAT", {"default": 4.0, "min": 0.05, "max": 30.0}),
                "timeout_seconds": ("FLOAT", {"default": 14400.0, "min": 5.0, "max": 14400.0}),
                "model": (_MINIMAX_VIDEO_MODELS, {"default": "minimax/minimax-h3"}),
                "image": ("IMAGE",),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "wait_for_completion": ("BOOLEAN", {"default": True}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("video_url", "local_mp4_path", "task_id", "generation_id")
    FUNCTION = "generate"
    CATEGORY = "GetAPI/Video"

    def generate(
        self,
        prompt: str,
        resolution: str,
        ratio: str,
        duration: int,
        api_key: str,
        base_url: str = _client.DEFAULT_BASE_URL,
        save_to_disk: bool = False,
        output_dir: str = "getapi",
        poll_interval_seconds: float = 4.0,
        timeout_seconds: float = 14400.0,
        model: str = "minimax/minimax-h3",
        image: Any = None,
        custom_model: str = "",
        seed: int = 0,
        wait_for_completion: bool = True,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, str, str, str]:
        _ = seed
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)
        selected_model = _effective_model(model, custom_model)

        content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        if image is not None:
            b64_png = _client.tensor_to_png_base64(image)
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64_png}"},
                "role": "first_frame",
            })

        payload = {
            "model": selected_model,
            "content": content,
            "resolution": resolution,
            "ratio": ratio,
            "duration": int(duration),
        }
        hdrs, created = _client.http_json("POST", f"{base}/v2/video_generation", headers, payload)
        task_id = str(created.get("task_id") or "")
        gen_id = hdrs.get("x-getapi-generation-id", task_id)
        if not task_id:
            raise RuntimeError(f"MiniMax H3 submission returned no task_id: {created}")

        _client.record_task_submission(eff_out, "minimax", selected_model, task_id, gen_id, save_journal=save_to_disk)
        if not wait_for_completion:
            return ("", "", task_id, gen_id)

        completed = _poll_video_task("minimax", base, headers, task_id, gen_id, poll_interval_seconds, timeout_seconds)
        video_url = _extract_video_url(completed)
        local_path = ""
        if save_to_disk and video_url:
            raw_mp4 = _client.download_bytes(video_url, max_bytes=_client.MAX_VIDEO_BYTES)
            local_path = _client.save_media_file(raw_mp4, eff_out, "minimax_h3", "mp4")
        return (video_url, local_path, task_id, gen_id)


class GetAPIVideoTaskRecoveryNode:
    """Resume polling or inspect an existing video task ID after a crash or cancel."""

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "engine": (["seedance", "dashscope", "minimax", "openai-video"],),
                "task_id": ("STRING", {"default": ""}),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "wait_for_completion": ("BOOLEAN", {"default": True}),
                "save_to_disk": ("BOOLEAN", {"default": True}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "poll_interval_seconds": ("FLOAT", {"default": 4.0, "min": 0.05, "max": 30.0}),
                "timeout_seconds": ("FLOAT", {"default": 14400.0, "min": 5.0, "max": 14400.0}),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("video_url", "local_mp4_path", "status", "raw_json")
    FUNCTION = "recover"
    CATEGORY = "GetAPI/Video"

    def recover(
        self,
        engine: str,
        task_id: str,
        api_key: str,
        wait_for_completion: bool = True,
        save_to_disk: bool = True,
        output_dir: str = "getapi",
        poll_interval_seconds: float = 4.0,
        timeout_seconds: float = 14400.0,
        base_url: str = _client.DEFAULT_BASE_URL,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, str, str, str]:
        tid = (task_id or "").strip()
        if not tid:
            raise ValueError("task_id is required to recover a video job.")
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)

        if wait_for_completion:
            payload = _poll_video_task(engine, base, headers, tid, "", poll_interval_seconds, timeout_seconds)
            state, _ = _video_status_request(engine, base, headers, tid) if not payload else ("succeeded", payload)
            norm_state = str(state or "succeeded").strip().lower()
        else:
            raw_state, payload = _video_status_request(engine, base, headers, tid)
            norm_state = str(raw_state or "").strip().lower()

        video_url = _extract_video_url(payload)
        local_path = ""
        if save_to_disk and video_url and norm_state in _TERMINAL_SUCCESS:
            raw_mp4 = _client.download_bytes(video_url, max_bytes=_client.MAX_VIDEO_BYTES)
            local_path = _client.save_media_file(raw_mp4, eff_out, f"recovered_{engine}", "mp4")
        return (video_url, local_path, norm_state, json.dumps(payload, ensure_ascii=False))


class GetAPINanoBananaImageNode:
    _MODEL_WIRE = _client.NANO_BANANA_WIRE_MODELS

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "Studio product photography of brushed aluminum audio hardware"}),
                "model": (_NANO_BANANA_MODELS,),
                "image_size": (["2K", "1K", "4K"],),
                "aspect_ratio": (["1:1", "16:9", "9:16", "3:4", "4:3"],),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "reference_image": ("IMAGE",),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "save_to_disk": ("BOOLEAN", {"default": False}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("image", "saved_path", "generation_id")
    FUNCTION = "generate"
    CATEGORY = "GetAPI/Image"

    def generate(
        self,
        prompt: str,
        model: str,
        image_size: str,
        aspect_ratio: str,
        api_key: str,
        reference_image: Any = None,
        base_url: str = _client.DEFAULT_BASE_URL,
        save_to_disk: bool = False,
        output_dir: str = "getapi",
        custom_model: str = "",
        seed: int = 0,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[Any, str, str]:
        _ = seed
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        selected_model = _effective_model(model, custom_model)
        wire_model = _client.resolve_nano_banana_wire_model(selected_model)
        headers = {
            "x-goog-api-key": effective_key,
            "Content-Type": "application/json",
        }
        parts: List[Dict[str, Any]] = [{"text": prompt}]
        if reference_image is not None:
            for b64_png in _client.tensor_batch_to_png_base64_list(reference_image, max_images=6):
                parts.append({"inlineData": {"mimeType": "image/png", "data": b64_png}})

        hdrs, res = _client.http_json(
            "POST",
            f"{base}/v1beta/models/{urllib.parse.quote(wire_model, safe='')}:generateContent",
            headers,
            {
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "responseModalities": ["TEXT", "IMAGE"],
                    "imageConfig": {"imageSize": image_size, "aspectRatio": aspect_ratio},
                },
            },
            timeout=240,
        )
        gen_id = hdrs.get("x-getapi-generation-id", "")
        raw_img = b""
        for cand in res.get("candidates", []):
            for part in (cand.get("content") or {}).get("parts", []):
                inline = part.get("inlineData") or {}
                if inline.get("data"):
                    raw_img = base64.b64decode(inline["data"])
                    break
            if raw_img:
                break
        if not raw_img:
            raise RuntimeError(f"Gemini image response did not include inlineData: {json.dumps(res)[:400]}")

        saved_path = _client.save_media_file(raw_img, eff_out, "nano_banana", "png") if save_to_disk else ""
        tensor = _client.png_bytes_to_comfy_tensor(raw_img)
        return (tensor, saved_path, gen_id)


class GetAPIGPTImageNode:
    """OpenAI /v1/images/generations & multipart /v1/images/edits node with batch refs."""

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "Editorial product packshot on travertine plinth, crisp daylight"}),
                "model": (_GPT_IMAGE_MODELS,),
                "size": (["1024x1024", "1536x1024", "1024x1536", "auto"],),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "reference_image": ("IMAGE",),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "save_to_disk": ("BOOLEAN", {"default": False}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("image", "saved_path", "generation_id")
    FUNCTION = "generate"
    CATEGORY = "GetAPI/Image"

    def generate(
        self,
        prompt: str,
        model: str,
        size: str,
        api_key: str,
        reference_image: Any = None,
        custom_model: str = "",
        seed: int = 0,
        base_url: str = _client.DEFAULT_BASE_URL,
        save_to_disk: bool = False,
        output_dir: str = "getapi",
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[Any, str, str]:
        _ = seed
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)
        selected_model = _effective_model(model, custom_model)

        if reference_image is not None:
            frames = _client.tensor_batch_to_png_bytes_list(reference_image, max_images=5)
            field_name = "image" if len(frames) == 1 else "image[]"
            fields: List[Tuple[str, str]] = [("model", selected_model), ("prompt", prompt)]
            if size:
                fields.append(("size", size))
            files = [(field_name, f"ref_{idx + 1}.png", "image/png", raw) for idx, raw in enumerate(frames)]
            hdrs, res = _client.http_multipart_json(
                f"{base}/v1/images/edits",
                headers,
                fields,
                files,
                timeout=240,
            )
        else:
            payload: Dict[str, Any] = {"model": selected_model, "prompt": prompt, "n": 1}
            if size:
                payload["size"] = size
            hdrs, res = _client.http_json(
                "POST",
                f"{base}/v1/images/generations",
                headers,
                payload,
                timeout=240,
            )

        gen_id = hdrs.get("x-getapi-generation-id", "")
        raw_img, img_url = _extract_openai_image(res)
        final_bytes = _decode_or_download_image(raw_img, img_url)
        if not final_bytes:
            raise RuntimeError(f"GPT Image response did not return image bytes or URL: {json.dumps(res)[:400]}")

        saved_path = _client.save_media_file(final_bytes, eff_out, "gpt_image", "png") if save_to_disk else ""
        tensor = _client.png_bytes_to_comfy_tensor(final_bytes)
        return (tensor, saved_path, gen_id)


class GetAPIMiniMaxImageNode:
    """MiniMax H3 Image generation and editing node (supports up to 5 reference images)."""

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "Studio macro shot of matte ceramic flask, soft directional light"}),
                "model": (_MINIMAX_IMAGE_MODELS,),
                "image_size": (["2K", "1K", "4K"],),
                "aspect_ratio": (["1:1", "16:9", "9:16", "3:4", "4:3"],),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "reference_image": ("IMAGE",),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "save_to_disk": ("BOOLEAN", {"default": False}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("image", "saved_path", "generation_id")
    FUNCTION = "generate"
    CATEGORY = "GetAPI/Image"

    def generate(
        self,
        prompt: str,
        model: str,
        image_size: str,
        aspect_ratio: str,
        api_key: str,
        reference_image: Any = None,
        custom_model: str = "",
        seed: int = 0,
        base_url: str = _client.DEFAULT_BASE_URL,
        save_to_disk: bool = False,
        output_dir: str = "getapi",
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[Any, str, str]:
        _ = seed
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)
        selected_model = _effective_model(model, custom_model)

        payload: Dict[str, Any] = {
            "model": selected_model,
            "prompt": prompt,
            "area": image_size,
            "aspect_ratio": aspect_ratio,
            "n": 1,
            "response_format": "url",
        }
        endpoint = "/v1/images/generations"
        if reference_image is not None:
            b64_list = _client.tensor_batch_to_png_base64_list(reference_image, max_images=5)
            if b64_list:
                endpoint = "/v1/images/edits"
                payload["images"] = [{"image_url": f"data:image/png;base64,{b64}"} for b64 in b64_list]

        hdrs, res = _client.http_json("POST", f"{base}{endpoint}", headers, payload, timeout=240)
        gen_id = hdrs.get("x-getapi-generation-id", "")
        raw_img, img_url = _extract_openai_image(res)
        final_bytes = _decode_or_download_image(raw_img, img_url)
        if not final_bytes:
            raise RuntimeError(f"MiniMax H3 Image response did not return image bytes or URL: {json.dumps(res)[:400]}")

        saved_path = _client.save_media_file(final_bytes, eff_out, "minimax_image", "png") if save_to_disk else ""
        tensor = _client.png_bytes_to_comfy_tensor(final_bytes)
        return (tensor, saved_path, gen_id)


class GetAPIQwenImageNode:
    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "Minimalist ceramic vase on limestone pedestal, architectural light"}),
                "model": (_QWEN_IMAGE_MODELS,),
                "size": (["1024*1024", "1328*1328", "1664*928", "928*1664"],),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "reference_image": ("IMAGE",),
                "save_to_disk": ("BOOLEAN", {"default": False}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("image", "image_url", "generation_id")
    FUNCTION = "generate"
    CATEGORY = "GetAPI/Image"

    def generate(
        self,
        prompt: str,
        model: str,
        size: str,
        api_key: str,
        base_url: str = _client.DEFAULT_BASE_URL,
        reference_image: Any = None,
        save_to_disk: bool = False,
        output_dir: str = "getapi",
        custom_model: str = "",
        seed: int = 0,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[Any, str, str]:
        _ = seed
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)
        selected_model = _effective_model(model, custom_model)

        content: List[Dict[str, Any]] = []
        if reference_image is not None:
            for b64_png in _client.tensor_batch_to_png_base64_list(reference_image, max_images=6):
                content.append({"image": f"data:image/png;base64,{b64_png}"})
        content.append({"text": prompt})

        hdrs, res = _client.http_json(
            "POST",
            f"{base}/api/v1/services/aigc/multimodal-generation/generation",
            headers,
            {
                "model": selected_model,
                "input": {"messages": [{"role": "user", "content": content}]},
                "parameters": {"size": size, "n": 1},
            },
            timeout=240,
        )
        gen_id = hdrs.get("x-getapi-generation-id", "")
        image_url = ""
        output = res.get("output") or {}
        for choice in output.get("choices", []):
            for item in (choice.get("message") or {}).get("content", []):
                if isinstance(item, dict) and item.get("image"):
                    image_url = str(item["image"])
                    break
            if image_url:
                break
        if not image_url and output.get("results"):
            image_url = str(output["results"][0].get("url") or "")
        if not image_url:
            raise RuntimeError(f"Qwen image response returned no image URL: {json.dumps(res)[:400]}")

        raw_img = _decode_or_download_image(b"", image_url)
        if save_to_disk:
            _client.save_media_file(raw_img, eff_out, "qwen_image", "png")
        tensor = _client.png_bytes_to_comfy_tensor(raw_img)
        return (tensor, image_url, gen_id)


class GetAPISpeechNode:
    """Lightweight text-to-speech node for pairing voiceovers with generated videos."""

    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "text": ("STRING", {"multiline": True, "default": "A calm sunrise across architectural travertine walls."}),
                "model": (_SPEECH_MODELS,),
                "format": (["mp3", "wav"],),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "voice": ("STRING", {"default": ""}),
                "speed": ("FLOAT", {"default": 1.0, "min": 0.5, "max": 2.0, "step": 0.05}),
                "custom_model": ("STRING", {"default": ""}),
                "seed": ("INT", {"default": 0, "min": 0, "max": _MAX_SEED}),
                "save_to_disk": ("BOOLEAN", {"default": True}),
                "output_dir": ("STRING", {"default": "getapi"}),
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING")
    RETURN_NAMES = ("audio_url", "local_audio_path", "generation_id")
    FUNCTION = "synthesize"
    CATEGORY = "GetAPI/Audio"

    def synthesize(
        self,
        text: str,
        model: str,
        format: str,  # noqa: A002
        api_key: str,
        voice: str = "",
        speed: float = 1.0,
        custom_model: str = "",
        seed: int = 0,
        save_to_disk: bool = True,
        output_dir: str = "getapi",
        base_url: str = _client.DEFAULT_BASE_URL,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, str, str]:
        _ = seed
        effective_key, base, eff_out = _client.resolve_connection(api_key, base_url, output_dir, config)
        headers = _auth_bearer(effective_key)
        selected_model = _effective_model(model, custom_model)
        audio_fmt = "wav" if str(format).lower() == "wav" else "mp3"
        protocol = _client.resolve_speech_protocol(selected_model)

        if protocol == "minimax-speech":
            voice_setting: Dict[str, Any] = {
                "voice_id": (voice or "").strip() or "male-qn-qingse",
                "speed": float(speed),
            }
            hdrs, res = _client.http_json(
                "POST",
                f"{base}/v1/t2a_v2",
                headers,
                {
                    "model": selected_model,
                    "text": text,
                    "stream": False,
                    "voice_setting": voice_setting,
                    "audio_setting": {"format": audio_fmt, "sample_rate": 32000},
                    "output_format": "url",
                },
                timeout=180,
            )
            gen_id = hdrs.get("x-getapi-generation-id", "")
            raw_audio, audio_url = _extract_minimax_audio(res)
            if not raw_audio and not audio_url:
                raise RuntimeError(f"MiniMax speech response did not include audio URL or data: {json.dumps(res)[:400]}")
            local_path = ""
            if save_to_disk:
                if not raw_audio and audio_url:
                    raw_audio = _client.download_bytes(audio_url, max_bytes=_client.MAX_IMAGE_AUDIO_BYTES)
                if raw_audio:
                    local_path = _client.save_media_file(raw_audio, eff_out, "minimax_tts", audio_fmt)
            return (audio_url, local_path, gen_id)

        payload: Dict[str, Any] = {
            "model": selected_model,
            "input": text,
            "voice": (voice or "").strip() or "Cherry",
            "response_format": audio_fmt,
            "speed": float(speed),
        }
        hdrs, raw_audio = _client.http_bytes(
            "POST",
            f"{base}/v1/audio/speech",
            headers,
            payload=payload,
            timeout=180,
            max_bytes=_client.MAX_IMAGE_AUDIO_BYTES,
        )
        gen_id = hdrs.get("x-getapi-generation-id", "")
        local_path = _client.save_media_file(raw_audio, eff_out, "qwen_tts", audio_fmt) if save_to_disk else ""
        return ("", local_path, gen_id)


class GetAPIReceiptLookupNode:
    @classmethod
    def INPUT_TYPES(cls) -> Dict[str, Any]:
        return {
            "required": {
                "generation_id": ("STRING", {"default": ""}),
                "api_key": ("STRING", {"default": ""}),
            },
            "optional": {
                "base_url": ("STRING", {"default": _client.DEFAULT_BASE_URL}),
                "config": ("GETAPI_CONFIG",),
            },
        }

    RETURN_TYPES = ("STRING", "INT", "STRING", "STRING")
    RETURN_NAMES = ("total_cost_usd", "latency_ms", "tokens_summary", "receipt_json")
    FUNCTION = "lookup"
    CATEGORY = "GetAPI/Audit"

    def lookup(
        self,
        generation_id: str,
        api_key: str,
        base_url: str = _client.DEFAULT_BASE_URL,
        config: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, int, str, str]:
        data = _client.query_generation_receipt(api_key, base_url, generation_id, config=config)
        cost = str(data.get("total_cost_usd") or "0")
        latency = int(data.get("latency_ms") or 0)
        summary = (
            f"in={data.get('tokens_prompt', 0)} out={data.get('tokens_completion', 0)} "
            f"cached={data.get('tokens_cached', 0)}"
        )
        return (cost, latency, summary, json.dumps(data, ensure_ascii=False))

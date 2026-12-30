import base64
import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import client  # noqa: E402
import nodes  # noqa: E402


def _make_png_bytes(color=(120, 180, 240)) -> bytes:
    img = Image.new("RGB", (4, 4), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


SAMPLE_PNG = _make_png_bytes((120, 180, 240))
SAMPLE_PNG_2 = _make_png_bytes((220, 90, 60))
SAMPLE_MP4 = b"ftypisommockmp4bytes"
SAMPLE_MP3 = b"ID3mockmp3audiobytes"


def _make_batch_list():
    """Return a 2-frame ComfyUI-like [B, H, W, C] nested float list."""
    frame_a = [[[0.1, 0.4, 0.8] for _ in range(2)] for _ in range(2)]
    frame_b = [[[0.9, 0.2, 0.1] for _ in range(2)] for _ in range(2)]
    return [frame_a, frame_b]


def _load_init_mappings():
    """Parse NODE_CLASS_MAPPINGS from __init__.py without requiring package import semantics."""
    import importlib.util

    # Load __init__.py via a minimal synthetic package namespace so relative imports resolve.
    pkg_name = "_getapi_comfyui_pkg_test"
    spec = importlib.util.spec_from_file_location(
        pkg_name,
        ROOT / "__init__.py",
        submodule_search_locations=[str(ROOT)],
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[pkg_name] = module
    sys.modules[f"{pkg_name}.client"] = client
    sys.modules[f"{pkg_name}.nodes"] = nodes
    spec.loader.exec_module(module)
    return module.NODE_CLASS_MAPPINGS, module.NODE_DISPLAY_NAME_MAPPINGS


class _MockComfyGatewayHandler(BaseHTTPRequestHandler):
    seedance_polls = 0
    dashscope_polls = 0
    minimax_polls = 0
    recorded_calls = []
    recorded_payloads = []
    download_auth_seen = None
    last_multipart_raw = b""
    base_url = ""

    def log_message(self, format, *args):  # noqa: A002
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length)
        content_type = self.headers.get("Content-Type") or ""
        gen_id = "gen_comfy_test"

        if "multipart/form-data" in content_type:
            _MockComfyGatewayHandler.last_multipart_raw = raw_body
            _MockComfyGatewayHandler.recorded_calls.append((self.path, "multipart"))
            if self.path == "/v1/images/edits":
                resp = {"data": [{"b64_json": base64.b64encode(SAMPLE_PNG).decode("ascii")}]}
            else:
                self.send_error(404)
                return
            self._send_json(200, resp, gen_id=gen_id)
            return

        body = json.loads(raw_body.decode("utf-8"))
        _MockComfyGatewayHandler.recorded_calls.append((self.path, body.get("model")))
        _MockComfyGatewayHandler.recorded_payloads.append((self.path, body))

        if self.path == "/api/v3/contents/generations/tasks":
            assert self.headers.get("Authorization") == "Bearer sk-comfy-key"
            resp = {"id": "task_seedance_1", "status": "queued"}
        elif self.path in (
            "/api/v1/services/aigc/video-generation/video-synthesis",
            "/api/v1/services/aigc/image2video/video-synthesis",
        ):
            assert self.headers.get("X-DashScope-Async") == "enable"
            resp = {"output": {"task_id": "task_kling_1", "task_status": "PENDING"}}
        elif self.path == "/v2/video_generation":
            resp = {"task_id": "task_mm_1", "base_resp": {"status_code": 0}}
        elif self.path == "/v1/video/generations":
            assert self.headers.get("Authorization") == "Bearer sk-comfy-key"
            resp = {"id": "task_kling45_1", "status": "queued"}
        elif self.path in (
            "/v1beta/models/gemini-nano-banana-3:generateContent",
            "/v1beta/models/gemini-3-pro-image:generateContent",
            "/v1beta/models/gemini-nano-banana-2.1:generateContent",
            "/v1beta/models/gemini-custom-preview:generateContent",
        ):
            assert self.headers.get("x-goog-api-key") == "sk-comfy-key"
            resp = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(SAMPLE_PNG).decode("ascii"),
                                    }
                                }
                            ]
                        }
                    }
                ]
            }
        elif self.path == "/v1/images/generations":
            if str(body.get("model", "")).startswith("minimax/"):
                resp = {"data": [{"url": f"{self.base_url}/assets/mm.png"}]}
            else:
                resp = {"data": [{"b64_json": base64.b64encode(SAMPLE_PNG).decode("ascii")}]}
        elif self.path == "/v1/images/edits":
            resp = {"data": {"image_urls": [f"{self.base_url}/assets/mm.png"]}}
        elif self.path == "/api/v1/services/aigc/multimodal-generation/generation":
            resp = {
                "output": {
                    "choices": [{"message": {"content": [{"image": f"{self.base_url}/assets/qwen.png"}]}}]
                }
            }
        elif self.path == "/v1/t2a_v2":
            if body.get("model") == "minimax/speech-2.8-turbo":
                resp = {"base_resp": {"status_code": 0}, "data": {"audio": SAMPLE_MP3.hex()}}
            else:
                resp = {"base_resp": {"status_code": 0}, "data": {"audio": f"{self.base_url}/assets/tts.mp3"}}
        elif self.path == "/v1/audio/speech":
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("X-GetAPI-Generation-Id", gen_id)
            self.send_header("Content-Length", str(len(SAMPLE_MP3)))
            self.end_headers()
            self.wfile.write(SAMPLE_MP3)
            return
        elif self.path == "/secret-error":
            self._send_json(401, {"error": "Invalid key sk-secret-value-1234567890"})
            return
        else:
            self.send_error(404)
            return

        self._send_json(200, resp, gen_id=gen_id)

    def do_GET(self):
        if self.path == "/api/v3/contents/generations/tasks/task_seedance_1":
            _MockComfyGatewayHandler.seedance_polls += 1
            if _MockComfyGatewayHandler.seedance_polls == 1:
                payload = {"id": "task_seedance_1", "status": "running", "progress": 0.4}
            else:
                payload = {
                    "id": "task_seedance_1",
                    "status": "succeeded",
                    "content": {"video_url": f"{self.base_url}/assets/out.mp4"},
                }
        elif self.path == "/api/v1/tasks/task_kling_1":
            _MockComfyGatewayHandler.dashscope_polls += 1
            payload = {
                "output": {
                    "task_id": "task_kling_1",
                    "task_status": "SUCCEEDED",
                    "video_url": f"{self.base_url}/assets/kling.mp4",
                }
            }
        elif self.path == "/v2/query/video_generation/task_mm_1":
            _MockComfyGatewayHandler.minimax_polls += 1
            payload = {
                "task": {
                    "task_id": "task_mm_1",
                    "status": "succeeded",
                    "content": {"url": f"{self.base_url}/assets/mm.mp4"},
                }
            }
        elif self.path == "/v1/video/generations/task_kling45_1":
            _MockComfyGatewayHandler.dashscope_polls += 1
            payload = {
                "data": [
                    {
                        "id": "task_kling45_1",
                        "status": "completed",
                        "outputs": [{"url": f"{self.base_url}/assets/kling.mp4"}],
                    }
                ]
            }
        elif self.path in ("/assets/qwen.png", "/assets/mm.png"):
            _MockComfyGatewayHandler.download_auth_seen = self.headers.get("Authorization")
            self._send_bytes(200, "image/png", SAMPLE_PNG)
            return
        elif self.path in ("/assets/out.mp4", "/assets/kling.mp4", "/assets/mm.mp4"):
            _MockComfyGatewayHandler.download_auth_seen = self.headers.get("Authorization")
            self._send_bytes(200, "video/mp4", SAMPLE_MP4)
            return
        elif self.path == "/assets/tts.mp3":
            self._send_bytes(200, "audio/mpeg", SAMPLE_MP3)
            return
        elif self.path == "/assets/huge.bin":
            self._send_bytes(200, "application/octet-stream", b"x" * 4096)
            return
        elif self.path == "/redirect-test":
            self.send_response(302)
            self.send_header("Location", "https://evil.example/steal")
            self.end_headers()
            return
        elif self.path == "/redirect-metadata":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
            return
        elif self.path == "/v1/generation?id=gen_comfy_test":
            payload = {
                "data": {
                    "id": "gen_comfy_test",
                    "total_cost_usd": "0.200000000000",
                    "latency_ms": 980,
                    "tokens_prompt": 100,
                    "tokens_completion": 50,
                    "tokens_cached": 80,
                }
            }
        else:
            self.send_error(404)
            return

        self._send_json(200, payload)

    def _send_json(self, status: int, payload: dict, gen_id: str = ""):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if gen_id:
            self.send_header("X-GetAPI-Generation-Id", gen_id)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, status: int, content_type: str, data: bytes):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ComfyNodesTest(unittest.TestCase):
    def setUp(self):
        self._saved_env = {
            k: os.environ.get(k)
            for k in ("GETAPI_API_KEY", "GETAPI_BASE_URL", "GETAPI_ALLOW_CUSTOM_BASE_URL")
        }
        _MockComfyGatewayHandler.seedance_polls = 0
        _MockComfyGatewayHandler.dashscope_polls = 0
        _MockComfyGatewayHandler.minimax_polls = 0
        _MockComfyGatewayHandler.recorded_calls = []
        _MockComfyGatewayHandler.recorded_payloads = []
        _MockComfyGatewayHandler.download_auth_seen = None
        _MockComfyGatewayHandler.last_multipart_raw = b""
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockComfyGatewayHandler)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        _MockComfyGatewayHandler.base_url = self.base_url
        os.environ["GETAPI_BASE_URL"] = self.base_url
        os.environ.pop("GETAPI_ALLOW_CUSTOM_BASE_URL", None)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_all_eleven_nodes_end_to_end(self):
        batch = _make_batch_list()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            with mock.patch.object(client, "get_output_root", return_value=root):
                (cfg,) = nodes.GetAPIConfigNode().build(
                    api_key="sk-comfy-key",
                    base_url=self.base_url,
                    output_dir="project_a/renders",
                )

                # 1. Seedance Video (submit + poll + save + journal)
                seedance = nodes.GetAPISeedanceVideoNode()
                v_url, local_mp4, task_id, gen_id = seedance.generate(
                    prompt="Test shot",
                    model="bytedance/seedance-2.5",
                    resolution="1080p",
                    duration=5,
                    api_key="",
                    save_to_disk=True,
                    poll_interval_seconds=0.05,
                    timeout_seconds=10.0,
                    seed=42,
                    config=cfg,
                )
                self.assertEqual(task_id, "task_seedance_1")
                self.assertEqual(gen_id, "gen_comfy_test")
                self.assertTrue(v_url.endswith("/assets/out.mp4"))
                self.assertEqual(Path(local_mp4).parent, root / "project_a" / "renders")
                self.assertTrue(Path(local_mp4).exists())
                journal_path = root / "project_a" / "renders" / "getapi_tasks.jsonl"
                self.assertTrue(journal_path.exists())
                self.assertNotIn("sk-comfy-key", journal_path.read_text(encoding="utf-8"))

                # Seedance 2.6 flagship & 2.6-flash (submit-only)
                v26_url, _, t26, _ = seedance.generate(
                    prompt="Morning fog over travertine",
                    model="bytedance/seedance-2.6",
                    resolution="4k",
                    duration=5,
                    api_key="",
                    poll_interval_seconds=0.05,
                    timeout_seconds=10.0,
                    config=cfg,
                )
                self.assertEqual(t26, "task_seedance_1")
                self.assertTrue(v26_url.endswith("/assets/out.mp4"))

                v_empty, p_empty, t_only, g_only = seedance.generate(
                    prompt="Async only",
                    model="bytedance/seedance-2.6-flash",
                    resolution="720p",
                    duration=5,
                    api_key="",
                    wait_for_completion=False,
                    config=cfg,
                )
                self.assertEqual((v_empty, p_empty, t_only, g_only), ("", "", "task_seedance_1", "gen_comfy_test"))

                # 2. Kling / Wan / HappyWan Video (DashScope I2V + OpenAI-video Kling 4.5 Preview)
                kling = nodes.GetAPIKlingWanVideoNode()
                k_url, _, k_task, _ = kling.generate(
                    prompt="Steam shot",
                    model="alibaba/happywan-prime",
                    duration=5,
                    resolution="1080P",
                    api_key="",
                    image=batch,
                    poll_interval_seconds=0.05,
                    timeout_seconds=10.0,
                    config=cfg,
                )
                self.assertEqual(k_task, "task_kling_1")
                self.assertTrue(k_url.endswith("/assets/kling.mp4"))

                k45_url, _, k45_task, _ = kling.generate(
                    prompt="Ceramic studio dolly-in",
                    model="kuaishou/kling-4.5-preview",
                    duration=5,
                    resolution="1080P",
                    api_key="",
                    image=batch,
                    poll_interval_seconds=0.05,
                    timeout_seconds=10.0,
                    config=cfg,
                )
                self.assertEqual(k45_task, "task_kling45_1")
                self.assertTrue(k45_url.endswith("/assets/kling.mp4"))
                k45_body = next(b for p, b in _MockComfyGatewayHandler.recorded_payloads if p == "/v1/video/generations")
                self.assertEqual(k45_body["model"], "kuaishou/kling-4.5-preview")
                self.assertEqual(k45_body["resolution"], "1080p")
                self.assertIn("image_url", k45_body)

                # Recover openai-video Kling 4.5 job
                rec_k45 = nodes.GetAPIVideoTaskRecoveryNode()
                rk45_url, _, rk45_status, _ = rec_k45.recover(
                    engine="openai-video",
                    task_id="task_kling45_1",
                    api_key="",
                    wait_for_completion=False,
                    save_to_disk=False,
                    config=cfg,
                )
                self.assertEqual(rk45_status, "completed")
                self.assertTrue(rk45_url.endswith("/assets/kling.mp4"))

                # 3. MiniMax H3 Video (I2V + variant model)
                mm = nodes.GetAPIMiniMaxH3VideoNode()
                m_url, _, m_task, _ = mm.generate(
                    prompt="Daylight glass",
                    resolution="768P",
                    ratio="16:9",
                    duration=4,
                    api_key="",
                    model="minimax/minimax-h3-highspeed",
                    image=batch,
                    poll_interval_seconds=0.05,
                    timeout_seconds=10.0,
                    config=cfg,
                )
                self.assertEqual(m_task, "task_mm_1")
                self.assertTrue(m_url.endswith("/assets/mm.mp4"))
                mm_body = next(b for p, b in _MockComfyGatewayHandler.recorded_payloads if p == "/v2/video_generation")
                self.assertEqual(mm_body["model"], "minimax/minimax-h3-highspeed")
            self.assertEqual(mm_body["content"][1]["role"], "first_frame")

            # 4. Video Task Recovery (seedance poll + dashscope single-check + minimax)
            rec = nodes.GetAPIVideoTaskRecoveryNode()
            r_url, r_path, r_status, r_json = rec.recover(
                engine="dashscope",
                task_id="task_kling_1",
                api_key="",
                wait_for_completion=False,
                save_to_disk=True,
                config=cfg,
            )
            self.assertEqual(r_status, "succeeded")
            self.assertTrue(r_url.endswith("/assets/kling.mp4"))
            self.assertTrue(Path(r_path).exists())
            self.assertIn("task_kling_1", r_json)

            rm_url, _, rm_status, _ = rec.recover(
                engine="minimax",
                task_id="task_mm_1",
                api_key="",
                wait_for_completion=True,
                save_to_disk=False,
                poll_interval_seconds=0.05,
                timeout_seconds=10.0,
                config=cfg,
            )
            self.assertEqual(rm_status, "succeeded")
            self.assertTrue(rm_url.endswith("/assets/mm.mp4"))

            # 5. Nano Banana Image (multi-frame batch + nano-banana-pro + custom wire model)
            nano = nodes.GetAPINanoBananaImageNode()
            img_tensor, saved_png, nano_gen = nano.generate(
                prompt="Studio bottle",
                model="google/nano-banana-pro",
                image_size="2K",
                aspect_ratio="1:1",
                api_key="",
                reference_image=batch,
                save_to_disk=True,
                config=cfg,
            )
            self.assertIsNotNone(img_tensor)
            self.assertTrue(Path(saved_png).exists())
            self.assertEqual(nano_gen, "gen_comfy_test")
            nb_body = next(
                b for p, b in _MockComfyGatewayHandler.recorded_payloads
                if p == "/v1beta/models/gemini-3-pro-image:generateContent"
            )
            self.assertEqual(len(nb_body["contents"][0]["parts"]), 3)  # text + 2 reference frames

            # custom_model override
            nano.generate(
                prompt="Preview test",
                model="google/nano-banana-3",
                image_size="1K",
                aspect_ratio="1:1",
                api_key="",
                custom_model="gemini-custom-preview",
                config=cfg,
            )

            # 6. GPT Image (JSON generations + multipart batch edits)
            gpt_img = nodes.GetAPIGPTImageNode()
            g_tensor, g_path, g_gen = gpt_img.generate(
                prompt="Packshot",
                model="openai/gpt-image-2.6-sunburst",
                size="1024x1024",
                api_key="",
                save_to_disk=True,
                config=cfg,
            )
            self.assertIsNotNone(g_tensor)
            self.assertTrue(Path(g_path).exists())
            self.assertEqual(g_gen, "gen_comfy_test")

            gpt_img.generate(
                prompt="Composite two refs",
                model="openai/gpt-image-2.6-flare",
                size="1536x1024",
                api_key="",
                reference_image=batch,
                config=cfg,
            )
            self.assertIn(b'name="image[]"', _MockComfyGatewayHandler.last_multipart_raw)
            self.assertIn(b'filename="ref_2.png"', _MockComfyGatewayHandler.last_multipart_raw)

            # 7. MiniMax H3 Image (generation + 2-frame batch edit)
            mm_img = nodes.GetAPIMiniMaxImageNode()
            mi_tensor, mi_path, _ = mm_img.generate(
                prompt="Ceramic flask",
                model="minimax/minimax-h3-image",
                image_size="2K",
                aspect_ratio="16:9",
                api_key="",
                save_to_disk=True,
                config=cfg,
            )
            self.assertIsNotNone(mi_tensor)
            self.assertTrue(Path(mi_path).exists())

            mm_img.generate(
                prompt="Edit with two refs",
                model="minimax/minimax-h3-image-highspeed",
                image_size="2K",
                aspect_ratio="1:1",
                api_key="",
                reference_image=batch,
                config=cfg,
            )
            mm_edit_body = next(b for p, b in _MockComfyGatewayHandler.recorded_payloads if p == "/v1/images/edits")
            self.assertEqual(len(mm_edit_body["images"]), 2)

            # 8. Qwen Image (with reference batch + save_to_disk)
            qwen = nodes.GetAPIQwenImageNode()
            q_tensor, q_url, _ = qwen.generate(
                prompt="Ceramic vase",
                model="qwen/qwen-image-3.0-pro",
                size="1024*1024",
                api_key="",
                reference_image=batch,
                save_to_disk=True,
                config=cfg,
            )
            self.assertIsNotNone(q_tensor)
            self.assertTrue(q_url.endswith("/assets/qwen.png"))
            qwen_body = next(
                b for p, b in _MockComfyGatewayHandler.recorded_payloads
                if p == "/api/v1/services/aigc/multimodal-generation/generation"
            )
            self.assertEqual(len(qwen_body["input"]["messages"][0]["content"]), 3)

            # 9. Text to Speech (MiniMax URL, MiniMax hex, Qwen binary)
            tts = nodes.GetAPISpeechNode()
            a_url, a_path, a_gen = tts.synthesize(
                text="Hello world",
                model="minimax/speech-2.8-hd",
                format="mp3",
                api_key="",
                save_to_disk=True,
                config=cfg,
            )
            self.assertTrue(a_url.endswith("/assets/tts.mp3"))
            self.assertEqual(Path(a_path).read_bytes(), SAMPLE_MP3)
            self.assertEqual(a_gen, "gen_comfy_test")

            _, ah_path, _ = tts.synthesize(
                text="Hex audio",
                model="minimax/speech-2.8-turbo",
                format="mp3",
                api_key="",
                save_to_disk=True,
                config=cfg,
            )
            self.assertEqual(Path(ah_path).read_bytes(), SAMPLE_MP3)

            qa_url, qa_path, qa_gen = tts.synthesize(
                text="Qwen voiceover",
                model="qwen/qwen-audio-3.1-tts-plus",
                format="wav",
                api_key="",
                save_to_disk=True,
                config=cfg,
            )
            self.assertEqual(qa_url, "")
            self.assertTrue(qa_path.endswith(".wav"))
            self.assertEqual(Path(qa_path).read_bytes(), SAMPLE_MP3)
            self.assertEqual(qa_gen, "gen_comfy_test")

            # 10. Receipt Lookup (with shared config)
            receipt = nodes.GetAPIReceiptLookupNode()
            cost, latency, summary, rjson = receipt.lookup(
                generation_id="gen_comfy_test",
                api_key="",
                config=cfg,
            )
            self.assertEqual(cost, "0.200000000000")
            self.assertEqual(latency, 980)
            self.assertIn("cached=80", summary)
            self.assertIn("gen_comfy_test", rjson)

    def test_progress_bar_and_interrupt_cancel(self):
        ticks = []
        calls = {"n": 0}

        def _poll():
            calls["n"] += 1
            if calls["n"] == 1:
                return "running", {"progress": 0.35}
            return "succeeded", {"status": "succeeded"}

        result = client.poll_until_ready(
            _poll,
            terminal_success=("succeeded",),
            terminal_failure=("failed",),
            interval_seconds=0.05,
            timeout_seconds=10.0,
            progress_callback=lambda c, t: ticks.append((c, t)),
            check_interrupt=lambda: None,
            task_label="task_123",
        )
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(ticks[0], (35, 100))
        self.assertEqual(ticks[-1], (100, 100))

        class _Cancelled(RuntimeError):
            pass

        def _cancel():
            raise _Cancelled("user cancelled")

        with self.assertRaises(_Cancelled):
            client.poll_until_ready(
                lambda: ("running", {}),
                terminal_success=("succeeded",),
                terminal_failure=("failed",),
                interval_seconds=5.0,
                timeout_seconds=30.0,
                check_interrupt=_cancel,
            )

    def test_secret_redaction_and_filename_sanitization(self):
        with self.assertRaises(RuntimeError) as ctx:
            client.http_json(
                "POST",
                f"{self.base_url}/secret-error",
                {"Authorization": "Bearer sk-secret-value-1234567890"},
                {},
            )
        self.assertNotIn("sk-secret-value-1234567890", str(ctx.exception))
        self.assertIn("REDACTED", str(ctx.exception))

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            with mock.patch.object(client, "get_output_root", return_value=root):
                out_path = Path(client.save_media_file(b"ok", "safe_sub", "../../evil/name", "mp4;rm"))
                self.assertEqual(out_path.parent, root / "safe_sub")
                self.assertTrue(out_path.exists())


class BaseURLSecurityTest(unittest.TestCase):
    def setUp(self):
        self._saved_env = {
            k: os.environ.get(k)
            for k in ("GETAPI_API_KEY", "GETAPI_BASE_URL", "GETAPI_ALLOW_CUSTOM_BASE_URL")
        }
        os.environ.pop("GETAPI_BASE_URL", None)
        os.environ.pop("GETAPI_ALLOW_CUSTOM_BASE_URL", None)
        os.environ.pop("GETAPI_API_KEY", None)
        _MockComfyGatewayHandler.recorded_calls = []
        _MockComfyGatewayHandler.download_auth_seen = None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockComfyGatewayHandler)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        _MockComfyGatewayHandler.base_url = self.base_url
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_official_base_urls_allowed(self):
        self.assertEqual(client.normalize_base_url(""), "https://api.getapi.pro")
        self.assertEqual(client.normalize_base_url("https://api.getapi.pro"), "https://api.getapi.pro")
        self.assertEqual(client.normalize_base_url("https://api.getapi.pro/"), "https://api.getapi.pro")
        self.assertEqual(client.normalize_base_url("https://cnapi.getapi.pro"), "https://cnapi.getapi.pro")
        self.assertEqual(client.normalize_base_url("https://api.getapi.pro:443"), "https://api.getapi.pro:443")

    def test_untrusted_base_urls_rejected(self):
        malicious = [
            "https://evil.example",
            "https://api.getapi.pro.evil.example",
            "https://api.getapi.pro@evil.example",
            "http://api.getapi.pro",
            "https://api.getapi.pro:8443",
            "https://api.getapi.pro?redirect=evil",
            "https://api.getapi.pro#frag",
            "https://.getapi.pro",
            "file:///etc/passwd",
        ]
        for url in malicious:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    client.normalize_base_url(url)

    def test_nodes_block_untrusted_workflow_base_url_without_sending_env_key(self):
        os.environ["GETAPI_API_KEY"] = "sk-secret-env-key"
        with self.assertRaises(ValueError):
            nodes.GetAPISeedanceVideoNode().generate(
                prompt="Test shot",
                model="bytedance/seedance-2.5",
                resolution="1080p",
                duration=5,
                api_key="",
                base_url=self.base_url,
            )
        with self.assertRaises(ValueError):
            nodes.GetAPIReceiptLookupNode().lookup(
                generation_id="gen_comfy_test",
                api_key="",
                base_url=self.base_url,
            )
        with self.assertRaises(ValueError):
            nodes.GetAPIConfigNode().build(api_key="", base_url=self.base_url)
        self.assertEqual(_MockComfyGatewayHandler.recorded_calls, [])

    def test_env_base_url_exact_match_still_blocks_other_hosts(self):
        os.environ["GETAPI_BASE_URL"] = self.base_url
        self.assertEqual(client.normalize_base_url(self.base_url + "/"), self.base_url)
        with self.assertRaises(ValueError):
            client.normalize_base_url("https://attacker.example")

    def test_allow_custom_base_url_env_opt_in(self):
        os.environ["GETAPI_ALLOW_CUSTOM_BASE_URL"] = "1"
        self.assertEqual(client.normalize_base_url(self.base_url), self.base_url)

    def test_http_json_refuses_redirects(self):
        with self.assertRaisesRegex(RuntimeError, "redirect"):
            client.http_json("GET", f"{self.base_url}/redirect-test", {"x-goog-api-key": "sk-test"})
        with mock.patch.object(client, "_requests", None):
            with self.assertRaisesRegex(RuntimeError, "redirect"):
                client.http_json("GET", f"{self.base_url}/redirect-test", {"x-goog-api-key": "sk-test"})

    def test_download_bytes_ssrf_and_byte_limit(self):
        blocked = [
            "file:///etc/passwd",
            "http://169.254.169.254/latest/meta-data",
            "https://127.0.0.1/x",
            "https://192.168.1.1/x",
            "https://10.0.0.1/x",
            "https://100.64.0.1/x",
            "https://[::1]/x",
            "https://[::ffff:127.0.0.1]/x",
            "https://localhost/x",
            "https://service.internal/x",
            "https://user:pass@media.getapi.pro/a.png",
            "http://media.getapi.pro/a.png",
        ]
        for url in blocked:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    client.download_bytes(url)

        # Redirect to metadata IP must also be rejected even when base origin is allowed.
        os.environ["GETAPI_BASE_URL"] = self.base_url
        with self.assertRaises(ValueError):
            client.download_bytes(f"{self.base_url}/redirect-metadata")

        # Sensitive headers must be stripped on download.
        client.download_bytes(f"{self.base_url}/assets/qwen.png", headers={"Authorization": "Bearer sk-leak"})
        self.assertIsNone(_MockComfyGatewayHandler.download_auth_seen)

        # Byte cap must abort oversized responses.
        with self.assertRaisesRegex(RuntimeError, "safety limit"):
            client.download_bytes(f"{self.base_url}/assets/huge.bin", max_bytes=1024)


class OutputDirSecurityTest(unittest.TestCase):
    def setUp(self):
        self._saved_env = {
            k: os.environ.get(k)
            for k in ("GETAPI_API_KEY", "GETAPI_BASE_URL", "GETAPI_ALLOW_CUSTOM_BASE_URL")
        }
        os.environ["GETAPI_API_KEY"] = "sk-test-env-key"
        os.environ.pop("GETAPI_BASE_URL", None)
        os.environ.pop("GETAPI_ALLOW_CUSTOM_BASE_URL", None)
        _MockComfyGatewayHandler.recorded_calls = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockComfyGatewayHandler)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        os.environ["GETAPI_BASE_URL"] = self.base_url
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_safe_relative_subdirs_resolve_inside_output_root(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            with mock.patch.object(client, "get_output_root", return_value=root):
                for raw, expected in (
                    ("", root / "getapi"),
                    (".", root / "getapi"),
                    ("./", root / "getapi"),
                    ("./output/getapi", root / "getapi"),
                    ("output/getapi", root / "getapi"),
                    ("getapi", root / "getapi"),
                    ("shots/scene_01", root / "shots" / "scene_01"),
                    ("nested\\win\\sub", root / "nested" / "win" / "sub"),
                ):
                    with self.subTest(raw=raw):
                        self.assertEqual(client.resolve_output_dir(raw), expected)

    def test_unsafe_output_dirs_rejected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            unsafe = [
                "/etc",
                "/tmp/escape",
                str(root),
                "\\Windows\\System32",
                "C:\\Windows\\Temp",
                "C:/Users/escape",
                "C:relative",
                "\\\\server\\share\\drop",
                "~/Desktop",
                "~root/.ssh",
                "..",
                "../outside",
                "getapi/../../outside",
                "getapi\\..\\..\\outside",
                "a/b/../../../escape",
                "bad\x00dir",
                "foo:bar",
            ]
            with mock.patch.object(client, "get_output_root", return_value=root):
                for bad in unsafe:
                    with self.subTest(bad=bad):
                        with self.assertRaises(ValueError):
                            client.resolve_output_dir(bad)
                        with self.assertRaises(ValueError):
                            client.save_media_file(b"x", bad, "probe", "mp4")
                        with self.assertRaises(ValueError):
                            client.record_task_submission(
                                bad, "seedance", "bytedance/seedance-2.5", "t1", "g1", save_journal=True
                            )

    def test_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as root_tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(root_tmp).resolve()
            outside = Path(outside_tmp).resolve()
            link = root / "escape_link"
            try:
                os.symlink(outside, link, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Symlink creation unavailable on this platform: {exc}")

            with mock.patch.object(client, "get_output_root", return_value=root):
                for bad in ("escape_link", "escape_link/sub"):
                    with self.subTest(bad=bad):
                        with self.assertRaises(ValueError):
                            client.resolve_output_dir(bad)
                        with self.assertRaises(ValueError):
                            client.save_media_file(b"evil", bad, "probe", "mp4")
                        with self.assertRaises(ValueError):
                            client.record_task_submission(
                                bad, "seedance", "bytedance/seedance-2.5", "t1", "g1", save_journal=True
                            )
                self.assertEqual(list(outside.iterdir()), [])

    def test_nodes_fail_fast_before_network_on_unsafe_output_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            with mock.patch.object(client, "get_output_root", return_value=root):
                with self.assertRaises(ValueError):
                    nodes.GetAPIConfigNode().build(
                        api_key="sk-test",
                        base_url=self.base_url,
                        output_dir="../escape",
                    )
                with self.assertRaises(ValueError):
                    nodes.GetAPISeedanceVideoNode().generate(
                        prompt="Test shot",
                        model="bytedance/seedance-2.5",
                        resolution="1080p",
                        duration=5,
                        api_key="",
                        base_url=self.base_url,
                        save_to_disk=True,
                        output_dir="/tmp/escape",
                    )
                self.assertEqual(_MockComfyGatewayHandler.recorded_calls, [])


class WorkflowsAndDocsHygieneTest(unittest.TestCase):
    def test_node_mappings_and_workflows_valid(self):
        class_map, display_map = _load_init_mappings()
        self.assertEqual(set(class_map.keys()), set(display_map.keys()))
        self.assertEqual(len(class_map), 11)
        for key in (
            "GetAPISeedanceVideoNode",
            "GetAPIKlingWanVideoNode",
            "GetAPIMiniMaxH3VideoNode",
            "GetAPINanoBananaImageNode",
            "GetAPIQwenImageNode",
            "GetAPIReceiptLookupNode",
        ):
            self.assertIn(key, class_map)

        wf_files = sorted((ROOT / "workflows").glob("*.json"))
        self.assertGreaterEqual(len(wf_files), 4)
        for wf_path in wf_files:
            raw = wf_path.read_text(encoding="utf-8")
            self.assertNotRegex(raw, r"sk-[A-Za-z0-9_-]{12,}", f"Hardcoded API key in {wf_path.name}")
            wf = json.loads(raw)
            self.assertIn("nodes", wf)
            self.assertIn("links", wf)
            node_ids = set()
            for node in wf["nodes"]:
                node_ids.add(node["id"])
                self.assertIn(node["type"], class_map, f"Unknown node type {node['type']} in {wf_path.name}")
            for link in wf["links"]:
                _, src_id, _, dst_id, _, _ = link
                self.assertIn(src_id, node_ids, f"Broken link src {src_id} in {wf_path.name}")
                self.assertIn(dst_id, node_ids, f"Broken link dst {dst_id} in {wf_path.name}")

    def test_docs_hygiene(self):
        arrow_re = re.compile(r"[\u2190-\u21FF\u2794-\u27BE]")
        for doc_name in ("README.md", "README.zh-CN.md", "CHANGELOG.md"):
            doc_path = ROOT / doc_name
            if not doc_path.exists():
                continue
            content = doc_path.read_text(encoding="utf-8")
            self.assertIsNone(arrow_re.search(content), f"Unicode arrow found in {doc_name}")
            self.assertNotIn("utm_source=", content, f"UTM parameter found in {doc_name}")
            self.assertNotIn("海外", content, f"Prohibited word found in {doc_name}")
            self.assertNotIn("国内", content, f"Prohibited word found in {doc_name}")
            self.assertNotIn("瓦伦西亚", content, f"Internal term found in {doc_name}")
            self.assertNotIn("$2.465", content, f"Stale hardcoded price found in {doc_name}")
            self.assertNotIn("$0.168", content, f"Stale hardcoded price found in {doc_name}")


if __name__ == "__main__":
    unittest.main()

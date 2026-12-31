<p align="center">
  <img src="./assets/logo.svg" width="64" height="64" alt="GetAPI logo" />
</p>

<h1 align="center">GetAPI Custom Nodes for ComfyUI</h1>

<p align="center">
  11 production ComfyUI nodes for AI video, multi-reference image editing, voiceover synthesis, crash-safe task recovery, and USD generation receipts via one unified <a href="https://getapi.pro">GetAPI</a> key.
</p>

<p align="center">
  <a href="https://github.com/getapi-pro/getapi-comfyui-nodes/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/getapi-pro/getapi-comfyui-nodes/ci.yml?branch=main&style=flat-square&label=CI" alt="CI" /></a>
  <a href="https://github.com/getapi-pro/getapi-comfyui-nodes/releases/latest"><img src="https://img.shields.io/github/v/release/getapi-pro/getapi-comfyui-nodes?style=flat-square&label=Release" alt="Release" /></a>
  <a href="https://registry.comfy.org/publishers/getapi-pro/nodes/getapi-comfyui-nodes"><img src="https://img.shields.io/badge/ComfyUI_Registry-getapi--comfyui--nodes-0D9488?style=flat-square" alt="ComfyUI Registry" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-334155?style=flat-square" alt="MIT License" /></a>
</p>

<p align="center">
  <strong>English</strong> | <a href="./README.zh-CN.md">简体中文</a>
</p>

---

## Highlights

- **Native ComfyUI execution UX**: Real-time `ProgressBar` polling updates and responsive prompt **Cancel** / interrupt handling inside async video nodes (no more frozen queues or blind waiting).
- **Re-runnable variations**: Optional `seed` input across every generation node enables ComfyUI `control_after_generate` randomization so pressing **Queue Prompt** creates a fresh render instead of returning cached output.
- **Multi-reference `IMAGE` batch support**: Pass multi-frame ComfyUI `IMAGE` batches into **Nano Banana**, **GPT Image**, **MiniMax H3 Image**, and **Qwen Image** without dropping frames beyond index 0.
- **Crash-safe video recovery**: Every video node logs its `task_id` and `generation_id` before polling begins (and appends a key-free record to `getapi_tasks.jsonl` when `save_to_disk` is enabled). Resume any interrupted job via **GetAPI Video Task Recovery** instead of paying for a duplicate render.
- **Future-proof `custom_model` override**: Every generation node accepts an optional `custom_model` string; Nano Banana wire IDs resolve automatically against the live public catalog (`https://getapi.pro/api/public/catalog`) with a 5-minute cache.
- **Hardened for workflow sharing**: Workflow `base_url` values are restricted to `https://api.getapi.pro` and `https://*.getapi.pro` by default, media downloads enforce SSRF validation and byte limits, and API keys are redacted from error messages.

## Installation

### Option 1: ComfyUI CLI (Registry)

```bash
comfy node install getapi-comfyui-nodes
```

### Option 2: ComfyUI Manager

Search for **`GetAPI AI Video & Image Nodes`** in ComfyUI Manager and install the latest published version.

### Option 3: Manual Git Install (Latest `main` / `v1.2.0`)

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/getapi-pro/getapi-comfyui-nodes.git
cd getapi-comfyui-nodes
pip install -r requirements.txt
```

Restart ComfyUI after installation. Only `requests` and `Pillow` are required; no heavy audio or GPU dependencies are added.

## Key Setup and Safe Workflow Sharing

Create an API key at [`https://getapi.pro/keys`](https://getapi.pro/keys). Live USD pricing and active models are published at [`https://getapi.pro/pricing`](https://getapi.pro/pricing) and [`https://getapi.pro/models`](https://getapi.pro/models).

Recommended setup (keeps keys out of exported PNG and JSON workflows):

```bash
export GETAPI_API_KEY="sk-getapi-..."
```

On Windows PowerShell:

```powershell
$env:GETAPI_API_KEY = "sk-getapi-..."
```

If you prefer setting connection details inside the graph, place one **`GetAPI Config`** node and wire its `config` socket to downstream nodes instead of pasting `api_key` into every node. Clear `api_key` fields before publishing or sharing workflow files.

### Host Allowlist and Download Security

- By default, `base_url` accepts only `https://api.getapi.pro` and `https://*.getapi.pro` so third-party workflows cannot redirect `GETAPI_API_KEY`.
- To connect a private relay or local test server, set host-level `GETAPI_BASE_URL` (exact origin match) or `GETAPI_ALLOW_CUSTOM_BASE_URL=1`.
- Media downloads (`download_bytes`) require `https://` by default, strip authentication headers, block `localhost`, `.local`, `.internal`, embedded credentials, and private/loopback/link-local/CGNAT IP ranges (including IPv4-mapped IPv6), re-validate up to 3 redirect hops, and enforce streaming caps (`50 MB` for image/audio, `250 MB` for video).
- `output_dir` only accepts relative subdirectories within ComfyUI's output directory (defaulting to `getapi`; legacy `./output/getapi` also maps safely to `getapi`). Absolute paths, drive/UNC paths, `~`, `..` traversal, and symlinks escaping the output root are rejected before any request or file write.

## Included Nodes (11)

All 6 original node class keys (`v1.0.0`) and their required input sockets remain fully backward compatible. New inputs are strictly optional.

| Node Display Name | Category | Built-in Models | Endpoint Protocol |
| --- | --- | --- | --- |
| `GetAPI Config` | `GetAPI/Config` | Shared `api_key`, `base_url`, `output_dir` | Local validated config socket |
| `GetAPI Seedance Video` | `GetAPI/Video` | `bytedance/seedance-2.6`, `seedance-2.6-flash` (backward-compatible: `seedance-2.5`, `2.5-flash`, `2.0`, `2.0-fast`, `2.0-mini`) | `POST /api/v3/contents/generations/tasks` |
| `GetAPI Kling & Wan Video` | `GetAPI/Video` | `kuaishou/kling-4.5-preview`, `kling-4.0`, `kling-4.0-flash`, `kling-4.0-omni`, `alibaba/wan-3.0-prime`, `wan-3.0`, `alibaba/happywan-prime`, `happywan` | `POST /v1/video/generations` (Kling 4.5 / 4.0) or `/api/v1/services/aigc/...` (Omni / Wan / HappyWan) |
| `GetAPI MiniMax H3 Video` | `GetAPI/Video` | `minimax/minimax-h3`, `minimax-h3-highspeed`, `minimax-h3-lite`, `minimax-h3-max` (T2V and first-frame I2V) | `POST /v2/video_generation` |
| `GetAPI Video Task Recovery` | `GetAPI/Video` | Existing task IDs for `seedance`, `openai-video`, `dashscope`, `minimax` | Task status polling and MP4 download |
| `GetAPI Nano Banana Image` | `GetAPI/Image` | `google/nano-banana-3`, `nano-banana-2.1`, `nano-banana-2`, `nano-banana-pro` (batch up to 6 refs) | `POST /v1beta/models/...:generateContent` |
| `GetAPI GPT Image` | `GetAPI/Image` | `openai/gpt-image-2.6-sunburst`, `2.6-flare`, `2.5-sunburst`, `2.5-flare`, `gpt-image-2` (batch up to 5 refs) | `POST /v1/images/generations` or multipart `/v1/images/edits` |
| `GetAPI MiniMax H3 Image` | `GetAPI/Image` | `minimax/minimax-h3-image`, `minimax-h3-image-highspeed` (batch up to 5 refs) | `POST /v1/images/generations` or `/v1/images/edits` |
| `GetAPI Qwen Image` | `GetAPI/Image` | `qwen/qwen-image-3.0-pro`, `qwen/qwen-image-3.0` (batch up to 6 refs) | `POST /api/v1/services/aigc/multimodal-generation/generation` |
| `GetAPI Text to Speech` | `GetAPI/Audio` | `minimax/speech-2.8-hd`, `speech-2.8-turbo`, `qwen/qwen-audio-3.1-tts-plus`, `tts-next`, `tts-flash` | `POST /v1/t2a_v2` or `POST /v1/audio/speech` |
| `GetAPI Generation Receipt` | `GetAPI/Audit` | Any `generation_id` returned by GetAPI | `GET /v1/generation?id=<id>` |

## Crash-Safe Video Task Recovery

Video renders typically run asynchronously for several minutes. If ComfyUI closes, loses network connectivity, or you cancel a wait loop after submission:

1. Read the logged `task_id` from the ComfyUI console or `<ComfyUI output>/getapi/getapi_tasks.jsonl`.
2. Open `workflows/video_task_recovery_and_receipt_workflow.json` (or add **`GetAPI Video Task Recovery`**).
3. Select the matching `engine` (`seedance`, `openai-video`, `dashscope`, or `minimax`), paste the `task_id`, and queue once to download the completed MP4 and inspect the receipt.

For submit-only batch pipelines, toggle `wait_for_completion` to `False` on any video node to emit `task_id` and `generation_id` immediately.

## Starter Workflows

Drag any JSON file from [`workflows/`](./workflows/) onto the ComfyUI canvas:

- [`nano_banana_3_to_kling_4_i2v_workflow.json`](./workflows/nano_banana_3_to_kling_4_i2v_workflow.json): Nano Banana 3 keyframe connected into Kling image-to-video (defaults to `kuaishou/kling-4.0`; switch dropdown to `kuaishou/kling-4.5-preview` anytime).
- [`seedance_2_5_t2v_workflow.json`](./workflows/seedance_2_5_t2v_workflow.json): Seedance text-to-video paired with `GetAPI Generation Receipt` (defaults to `bytedance/seedance-2.5`; switch dropdown to `bytedance/seedance-2.6` or `seedance-2.6-flash` anytime).
- [`minimax_h3_image_to_video_and_voiceover_workflow.json`](./workflows/minimax_h3_image_to_video_and_voiceover_workflow.json): Shared `GetAPI Config`, MiniMax H3 Image, MiniMax H3 Video (first-frame I2V), MiniMax Speech voiceover, and receipt audit.
- [`video_task_recovery_and_receipt_workflow.json`](./workflows/video_task_recovery_and_receipt_workflow.json): Recover an existing video `task_id` and reconcile its exact USD receipt.

## Development and Testing

```bash
python -m compileall -q __init__.py client.py nodes.py tests
python -m unittest discover -s tests -v
```

CI runs automatically on Python 3.10 and 3.12 with zero external API charges using a local mock gateway.

## Official Links

- [ComfyUI Documentation](https://getapi.pro/docs/comfyui)
- [AI Video API Overview](https://getapi.pro/solutions/ai-video-api)
- [Live Model Catalog](https://getapi.pro/models)
- [Live USD Pricing](https://getapi.pro/pricing)
- [Changelog](./CHANGELOG.md)
- [X (`@getapi_pro`)](https://x.com/getapi_pro)
- [Telegram Developer Community](https://t.me/getapipro)

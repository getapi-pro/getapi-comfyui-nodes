<p align="center">
  <img src="./assets/logo.svg" width="64" height="64" alt="GetAPI logo" />
</p>

<h1 align="center">GetAPI 官方 ComfyUI 节点插件</h1>

<p align="center">
  11 个生产级 ComfyUI 节点，一把 <a href="https://getapi.pro/zh-cn">GetAPI</a> 美元密钥统一调用全球主流 AI 视频、多图参考编辑、语音配音、中断任务找回与账单核验。
</p>

<p align="center">
  <a href="https://github.com/getapi-pro/getapi-comfyui-nodes/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/getapi-pro/getapi-comfyui-nodes/ci.yml?branch=main&style=flat-square&label=CI" alt="CI" /></a>
  <a href="https://github.com/getapi-pro/getapi-comfyui-nodes/releases/latest"><img src="https://img.shields.io/github/v/release/getapi-pro/getapi-comfyui-nodes?style=flat-square&label=Release" alt="Release" /></a>
  <a href="https://registry.comfy.org/publishers/getapi-pro/nodes/getapi-comfyui-nodes"><img src="https://img.shields.io/badge/ComfyUI_Registry-getapi--comfyui--nodes-0D9488?style=flat-square" alt="ComfyUI Registry" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-334155?style=flat-square" alt="MIT License" /></a>
</p>

<p align="center">
  <a href="./README.md">English</a> | <strong>简体中文</strong>
</p>

---

## 核心特性

- **原生进度条与随时取消**：视频异步轮询已接入 ComfyUI 原生 `ProgressBar` 与即时 **Cancel** 中断检测，长任务不再卡死队列或盲等。
- **同提示词一键抽卡重跑**：全部生成节点新增可选 `seed` 输入，配合 ComfyUI `control_after_generate` 随机化即可重复点击 **Queue Prompt** 生成新版本，不再命中旧节点缓存。
- **多图参考 `IMAGE` 批次直传**：**Nano Banana**、**GPT Image**、**MiniMax H3 Image** 与 **Qwen Image** 支持接收多帧 `IMAGE` 批次作为参考图，不再静默丢弃第 1 张之后的画面。
- **断电/取消任务防重复扣费找回**：所有视频节点在开始轮询前即记录 `task_id` 与 `generation_id`（开启 `save_to_disk` 时自动追加无密钥的 `getapi_tasks.jsonl` 日志）。遇到断网或误取消，直接用 **GetAPI Video Task Recovery** 继续拉取结果，避免重复提交计费。
- **新模型免升级即用**：全部生成节点均提供可选 `custom_model` 输入；Nano Banana 节点会自动按 5 分钟缓存查询公开模型目录（`https://getapi.pro/api/public/catalog`）解析实际调用名。
- **工作流分享安全加固**：默认限制 `base_url` 仅允许 `https://api.getapi.pro` 与 `https://*.getapi.pro`，媒体下载执行 SSRF 拦截与流式体积上限校验，所有报错信息自动脱敏 API Key。

## 安装方式

### 方式一：ComfyUI CLI（Registry）

```bash
comfy node install getapi-comfyui-nodes
```

### 方式二：ComfyUI Manager

在 ComfyUI Manager 中搜索 **`GetAPI AI Video & Image Nodes`** 并安装已发布的最新版本。

### 方式三：手动克隆（最新 `main` / `v1.2.0`）

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/getapi-pro/getapi-comfyui-nodes.git
cd getapi-comfyui-nodes
pip install -r requirements.txt
```

安装完成后重启 ComfyUI。插件仅依赖 `requests` 与 `Pillow`，不引入任何体积庞大的音视频或 GPU 依赖包。

## 密钥配置与安全分享

在 [`https://getapi.pro/zh-cn/keys`](https://getapi.pro/zh-cn/keys) 创建 API Key。实时美元价格与在售模型请始终查阅 [`https://getapi.pro/zh-cn/pricing`](https://getapi.pro/zh-cn/pricing) 与 [`https://getapi.pro/zh-cn/models`](https://getapi.pro/zh-cn/models)。

推荐通过系统环境变量配置（导出的 PNG / JSON 工作流中不会携带密钥）：

```bash
export GETAPI_API_KEY="sk-getapi-..."
```

Windows PowerShell：

```powershell
$env:GETAPI_API_KEY = "sk-getapi-..."
```

若习惯在画布内统一配置，可放置一个 **`GetAPI Config`** 节点并连线至下游节点的 `config` 输入口，避免在每个节点重复粘贴 `api_key`。对外分享工作流文件前请清空 `api_key` 字段。

### 域名白名单与下载防护

- 默认情况下，`base_url` 仅允许 `https://api.getapi.pro` 与 `https://*.getapi.pro`，防止第三方工作流静默将 `GETAPI_API_KEY` 转发至外部地址。
- 如需接入自建中转或本地模拟测试服务，请在宿主机设置 `GETAPI_BASE_URL`（需与节点地址同源）或 `GETAPI_ALLOW_CUSTOM_BASE_URL=1`。
- 媒体下载（`download_bytes`）默认强制 `https://`、剥离认证请求头，拦截 `localhost`、`.local`、`.internal`、内嵌凭据以及私有/回环/链路本地/CGNAT IP（含 IPv4 映射 IPv6），最多校验 3 次重定向并限制流式下载体积（图片/音频 `50 MB`，视频 `250 MB`）。
- `output_dir` 仅允许填写 ComfyUI 输出目录下的相对子目录（默认 `getapi`，旧版 `./output/getapi` 仍自动映射至 `getapi`）；任何绝对路径、盘符/UNC 路径、`~`、`..` 目录穿越及逃逸输出根目录的软链接都会在发请求或写盘前被拒绝。

## 内置节点一览（共 11 个）

`v1.0.0` 原有的 6 个节点类名与必填输入口保持 100% 向后兼容，新增参数均放在 `optional` 中。

| 节点名称 | 分类 | 内置支持模型 | 接口协议 |
| --- | --- | --- | --- |
| `GetAPI Config` | `GetAPI/Config` | 共享 `api_key`、`base_url`、`output_dir` | 本地校验配置输出口 |
| `GetAPI Seedance Video` | `GetAPI/Video` | `bytedance/seedance-2.6`、`seedance-2.6-flash`（向后兼容：`seedance-2.5`、`2.5-flash`、`2.0`、`2.0-fast`、`2.0-mini`） | `POST /api/v3/contents/generations/tasks` |
| `GetAPI Kling & Wan Video` | `GetAPI/Video` | `kuaishou/kling-4.5-preview`、`kling-4.0`、`kling-4.0-flash`、`kling-4.0-omni`、`alibaba/wan-3.0-prime`、`wan-3.0`、`alibaba/happywan-prime`、`happywan` | `POST /v1/video/generations`（Kling 4.5 / 4.0）或 `/api/v1/services/aigc/...`（Omni / Wan / HappyWan） |
| `GetAPI MiniMax H3 Video` | `GetAPI/Video` | `minimax/minimax-h3`、`minimax-h3-highspeed`、`minimax-h3-lite`、`minimax-h3-max`（支持文生与首帧图生） | `POST /v2/video_generation` |
| `GetAPI Video Task Recovery` | `GetAPI/Video` | 任意已提交的 `seedance`、`openai-video`、`dashscope`、`minimax` 任务 ID | 状态轮询与 MP4 补下载 |
| `GetAPI Nano Banana Image` | `GetAPI/Image` | `google/nano-banana-3`、`nano-banana-2.1`、`nano-banana-2`、`nano-banana-pro`（最多 6 张参考图批次） | `POST /v1beta/models/...:generateContent` |
| `GetAPI GPT Image` | `GetAPI/Image` | `openai/gpt-image-2.6-sunburst`、`2.6-flare`、`2.5-sunburst`、`2.5-flare`、`gpt-image-2`（最多 5 张参考图批次） | `POST /v1/images/generations` 或 multipart `/v1/images/edits` |
| `GetAPI MiniMax H3 Image` | `GetAPI/Image` | `minimax/minimax-h3-image`、`minimax-h3-image-highspeed`（最多 5 张参考图批次） | `POST /v1/images/generations` 或 `/v1/images/edits` |
| `GetAPI Qwen Image` | `GetAPI/Image` | `qwen/qwen-image-3.0-pro`、`qwen/qwen-image-3.0`（最多 6 张参考图批次） | `POST /api/v1/services/aigc/multimodal-generation/generation` |
| `GetAPI Text to Speech` | `GetAPI/Audio` | `minimax/speech-2.8-hd`、`speech-2.8-turbo`、`qwen/qwen-audio-3.1-tts-plus`、`tts-next`、`tts-flash` | `POST /v1/t2a_v2` 或 `POST /v1/audio/speech` |
| `GetAPI Generation Receipt` | `GetAPI/Audit` | 任意调用返回的 `generation_id` | `GET /v1/generation?id=<id>` |

## 中断任务找回与异步批处理

视频任务通常需要异步渲染数分钟。若 ComfyUI 意外关闭、断网或在等待阶段点击了取消：

1. 在 ComfyUI 控制台或 `<ComfyUI output>/getapi/getapi_tasks.jsonl` 中找到提交时记录的 `task_id`。
2. 拖入 `workflows/video_task_recovery_and_receipt_workflow.json`（或添加 **`GetAPI Video Task Recovery`** 节点）。
3. 选择对应 `engine`（`seedance`、`openai-video`、`dashscope` 或 `minimax`），填入 `task_id` 后执行一次即可拉取已完成的 MP4 并核对回执。

在批量提交场景下，可将视频节点的 `wait_for_completion` 设为 `False`，节点会立即返回 `task_id` 与 `generation_id` 供下游记录。

## 示例工作流

将 [`workflows/`](./workflows/) 下的任意 JSON 文件直接拖入 ComfyUI 画布即可运行：

- [`nano_banana_3_to_kling_4_i2v_workflow.json`](./workflows/nano_banana_3_to_kling_4_i2v_workflow.json)：Nano Banana 3 出图直连可灵首帧图生视频（默认 `kuaishou/kling-4.0`，下拉可随时切至 `kuaishou/kling-4.5-preview`）。
- [`seedance_2_5_t2v_workflow.json`](./workflows/seedance_2_5_t2v_workflow.json)：Seedance 文生视频并自动查询 `/v1/generation` 美元回执（默认 `bytedance/seedance-2.5`，下拉可随时切至 `bytedance/seedance-2.6` 或 `seedance-2.6-flash`）。
- [`minimax_h3_image_to_video_and_voiceover_workflow.json`](./workflows/minimax_h3_image_to_video_and_voiceover_workflow.json)：共享 `GetAPI Config`，串联 MiniMax H3 生图、H3 首帧图生视频、Speech 2.8 配音与账单核验。
- [`video_task_recovery_and_receipt_workflow.json`](./workflows/video_task_recovery_and_receipt_workflow.json)：恢复查询已有视频 `task_id` 并同步核验精准美元账单。

## 本地开发与测试

```bash
python -m compileall -q __init__.py client.py nodes.py tests
python -m unittest discover -s tests -v
```

CI 在 Python 3.10 与 3.12 环境通过本地模拟网关运行全套节点、安全与工作流校验测试，不消耗真实 API 额度。

## 相关链接

- [ComfyUI 接入专页](https://getapi.pro/zh-cn/docs/comfyui)
- [AI 视频 API 方案](https://getapi.pro/zh-cn/solutions/ai-video-api)
- [实时模型目录](https://getapi.pro/zh-cn/models)
- [透明美元价目表](https://getapi.pro/zh-cn/pricing)
- [更新日志](./CHANGELOG.md)
- [X（`@getapi_pro`）](https://x.com/getapi_pro)
- [Telegram 开发者群](https://t.me/getapipro)

# Changelog

All notable changes to `getapi-comfyui-nodes` are documented in this file.

## [1.2.0] - 2026-12-31

### Added
- Added `bytedance/seedance-2.6` and `bytedance/seedance-2.6-flash` (including `"4k"` resolution option in `GetAPISeedanceVideoNode`), plus `kuaishou/kling-4.5-preview` and `kuaishou/kling-4.0-flash`.
- Added OpenAI-compatible video endpoint routing (`POST /v1/video/generations` and `GET /v1/video/generations/{id}`, `engine="openai-video"`) for non-`omni` Kling and PixVerse models.
- Added `"openai-video"` option to `GetAPIVideoTaskRecoveryNode` for resuming and saving completed video jobs across restarts or cancels.
- Expanded unit tests covering `seedance-2.6` (`4k`), `seedance-2.6-flash`, and `kling-4.5-preview` image-to-video submission plus `openai-video` task recovery.

### Changed
- Updated `README.md` and `README.zh-CN.md` to highlight `Seedance 2.6` / `2.6-flash` and `Kling 4.5 Preview` while keeping all 11 node class keys and existing `Seedance 2.5`, `Kling 4.0`, `Kling 4.0 Omni`, `Wan 3.0`, and `HappyWan` workflows 100% backward compatible.

## [1.1.1] - 2026-12-22

### Security
- Confined `output_dir` strictly to relative subdirectories inside ComfyUI's output directory (`folder_paths.get_output_directory()`, falling back to `./output` outside ComfyUI) across `resolve_connection()`, `GetAPIConfigNode`, `save_media_file()`, and `record_task_submission()`.
- Rejected absolute paths, drive-prefixed and UNC paths, `~` expansion, control characters, `:` path segments, `..` parent traversal, and symlinks escaping the output root (or targeting a symlinked file/journal) before any outbound request or disk write.
- Changed default `output_dir` widget value to `"getapi"` while retaining backward compatibility for legacy `"./output/getapi"` and `"output/getapi"` defaults.

## [1.1.0] - 2026-12-20

### Added
- Native ComfyUI `ProgressBar` updates and responsive prompt **Cancel** / interrupt handling inside `poll_until_ready()` (safely guarded for standalone test environments).
- Optional `seed` input across all generation nodes so ComfyUI `control_after_generate` can re-run identical prompts without hitting stale node cache.
- Optional `custom_model` override input across all generation nodes, plus lazy 5-minute cached resolution against `https://getapi.pro/api/public/catalog` for Nano Banana wire model IDs.
- Multi-frame ComfyUI `IMAGE` batch reference support on `GetAPI Nano Banana Image`, `GetAPI GPT Image`, `GetAPI MiniMax H3 Image`, and `GetAPI Qwen Image`.
- Five new production nodes (11 total, all 6 existing node keys and required inputs remain 100% backward compatible):
  - `GetAPI Config` (`GetAPIConfigNode`) for sharing API key, validated `base_url`, and `output_dir` across a workflow.
  - `GetAPI Video Task Recovery` (`GetAPIVideoTaskRecoveryNode`) to inspect or resume polling existing `seedance`, `dashscope`, or `minimax` video tasks and save completed MP4 files after a crash or cancel.
  - `GetAPI GPT Image` (`GetAPIGPTImageNode`) supporting OpenAI `/v1/images/generations` and pure-Python multipart `/v1/images/edits` with batch references.
  - `GetAPI MiniMax H3 Image` (`GetAPIMiniMaxImageNode`) supporting `/v1/images/generations` and `/v1/images/edits` with up to 5 reference images.
  - `GetAPI Text to Speech` (`GetAPISpeechNode`) supporting MiniMax `/v1/t2a_v2` (URL or hex audio) and Qwen `/v1/audio/speech` binary output.
- Expanded model lists: `bytedance/seedance-2.0-fast`, `bytedance/seedance-2.0-mini`, `alibaba/happywan`, `alibaba/happywan-prime`, `minimax/minimax-h3-highspeed`, `minimax/minimax-h3-lite`, `minimax/minimax-h3-max`, `google/nano-banana-2.1`, and `google/nano-banana-pro`.
- First-frame I2V (`image`) and `model` variant support on `GetAPI MiniMax H3 Video`, plus `reference_image` and `save_to_disk` support on `GetAPI Qwen Image`.
- `wait_for_completion` toggle and structured task ID logging / optional `getapi_tasks.jsonl` journal on all video generation nodes before polling begins.
- Two new starter workflows: `minimax_h3_image_to_video_and_voiceover_workflow.json` and `video_task_recovery_and_receipt_workflow.json`.
- GitHub Actions CI matrix across Python 3.10 and 3.12, official SVG brand icon, and comprehensive bilingual READMEs.

### Security
- Hardened `download_bytes()` against SSRF: HTTPS-only by default, blocks `localhost`, `.local`, `.internal`, embedded credentials, and private/loopback/link-local/CGNAT/reserved IP ranges (including IPv4-mapped IPv6), strips authentication headers on media downloads, validates redirects hop-by-hop (max 3), and enforces streaming byte limits (`50 MB` image/audio, `250 MB` video).
- Added secret redaction (`sk-***REDACTED***`) on HTTP and async polling error messages.
- Sanitized filename prefixes and extensions in `save_media_file()` and resolved default output paths via ComfyUI `folder_paths.get_output_directory()`.

## [1.0.0] - 2026-12-19

### Added
- Initial public release with 6 nodes (`Seedance`, `Kling & Wan`, `MiniMax H3`, `Nano Banana`, `Qwen Image`, `Generation Receipt`), ComfyUI Registry packaging, and official host allowlist enforcement for workflow `base_url` values.

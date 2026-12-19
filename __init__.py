from .nodes import (
    GetAPIConfigNode,
    GetAPIGPTImageNode,
    GetAPIKlingWanVideoNode,
    GetAPIMiniMaxH3VideoNode,
    GetAPIMiniMaxImageNode,
    GetAPINanoBananaImageNode,
    GetAPIQwenImageNode,
    GetAPIReceiptLookupNode,
    GetAPISeedanceVideoNode,
    GetAPISpeechNode,
    GetAPIVideoTaskRecoveryNode,
)

NODE_CLASS_MAPPINGS = {
    "GetAPIConfigNode": GetAPIConfigNode,
    "GetAPISeedanceVideoNode": GetAPISeedanceVideoNode,
    "GetAPIKlingWanVideoNode": GetAPIKlingWanVideoNode,
    "GetAPIMiniMaxH3VideoNode": GetAPIMiniMaxH3VideoNode,
    "GetAPIVideoTaskRecoveryNode": GetAPIVideoTaskRecoveryNode,
    "GetAPINanoBananaImageNode": GetAPINanoBananaImageNode,
    "GetAPIGPTImageNode": GetAPIGPTImageNode,
    "GetAPIMiniMaxImageNode": GetAPIMiniMaxImageNode,
    "GetAPIQwenImageNode": GetAPIQwenImageNode,
    "GetAPISpeechNode": GetAPISpeechNode,
    "GetAPIReceiptLookupNode": GetAPIReceiptLookupNode,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "GetAPIConfigNode": "GetAPI Config",
    "GetAPISeedanceVideoNode": "GetAPI Seedance Video",
    "GetAPIKlingWanVideoNode": "GetAPI Kling & Wan Video",
    "GetAPIMiniMaxH3VideoNode": "GetAPI MiniMax H3 Video",
    "GetAPIVideoTaskRecoveryNode": "GetAPI Video Task Recovery",
    "GetAPINanoBananaImageNode": "GetAPI Nano Banana Image",
    "GetAPIGPTImageNode": "GetAPI GPT Image",
    "GetAPIMiniMaxImageNode": "GetAPI MiniMax H3 Image",
    "GetAPIQwenImageNode": "GetAPI Qwen Image",
    "GetAPISpeechNode": "GetAPI Text to Speech",
    "GetAPIReceiptLookupNode": "GetAPI Generation Receipt",
}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

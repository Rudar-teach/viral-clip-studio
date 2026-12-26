"""ComfyUI API workflow builders for local manga panel generation.

Only built-in ComfyUI nodes are used for the text-to-image path. Reference
conditioning uses a real IP-Adapter image-conditioning workflow (custom nodes
and separate weights) and is gated on those being installed locally.
"""
from __future__ import annotations

import uuid

from .comfy import PRESETS, SETUP_REQUIREMENTS

NEGATIVE_PROMPT = (
    'text, letters, words, caption, subtitle, speech bubble, dialogue balloon, '
    'watermark, signature, logo, distorted anatomy, extra fingers, blurry, '
    'low quality, jpeg artifacts'
)

IP_ADAPTER_REQUIREMENTS = {
    'nodes': ['IPAdapterUnifiedLoader', 'IPAdapter'],
    'weights': [
        'ip-adapter_sdxl_vit-h.safetensors',
        'CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors',
    ],
    'official_url': 'https://github.com/cubiq/ComfyUI_IPAdapter_plus',
    'model_url': 'https://huggingface.co/h94/IP-Adapter/resolve/main/sdxl_models/ip-adapter_sdxl_vit-h.safetensors',
    'clip_url': 'https://huggingface.co/h94/IP-Adapter/resolve/main/models/image_encoder/model.safetensors',
    'license': 'Apache-2.0 (weights: CreativeML Open RAIL-M / CC-BY-NC-SA for some variants)',
    'notes': 'Install ComfyUI_IPAdapter_plus into ComfyUI/custom_nodes and place the '
             'IP-Adapter SDXL weight and CLIP-ViT-H image encoder in the locations '
             'documented by that node pack. Nothing is downloaded automatically.',
}


def resolve_checkpoint(preset_id: str, checkpoints: list[str]) -> str:
    preset = PRESETS.get(preset_id)
    if preset is None:
        raise ValueError(f'Unknown preset: {preset_id}')
    exact = preset['checkpoint']
    if exact in checkpoints:
        return exact
    marker = 'sd_xl_base' if preset_id.startswith('sdxl') else 'v1-5-pruned'
    for candidate in checkpoints:
        if marker in candidate.lower():
            return candidate
    raise ValueError(
        f'Checkpoint {exact} is missing. Download it from '
        f'{SETUP_REQUIREMENTS["sdxl_base_1_0" if preset_id.startswith("sdxl") else "sd15"]["official_url"]} '
        f'({SETUP_REQUIREMENTS["sdxl_base_1_0" if preset_id.startswith("sdxl") else "sd15"]["size_label"]}, '
        f'{SETUP_REQUIREMENTS["sdxl_base_1_0" if preset_id.startswith("sdxl") else "sd15"]["license"]}) '
        'into ComfyUI/models/checkpoints/ first.'
    )


def text_to_image(preset_id: str, checkpoint: str, prompt: str, seed: int,
                  page_number: int) -> dict:
    """Build a single-image 9:16 ComfyUI API prompt with no captions/bubbles."""
    preset = PRESETS[preset_id]
    prefix = f'VS_page_{int(page_number):04d}_{uuid.uuid4().hex[:8]}'
    return {
        '1': {'class_type': 'CheckpointLoaderSimple', 'inputs': {'ckpt_name': checkpoint}},
        '2': {'class_type': 'CLIPTextEncode',
              'inputs': {'text': prompt, 'clip': ['1', 1]}},
        '3': {'class_type': 'CLIPTextEncode',
              'inputs': {'text': NEGATIVE_PROMPT, 'clip': ['1', 1]}},
        '4': {'class_type': 'EmptyLatentImage',
              'inputs': {'width': preset['width'], 'height': preset['height'], 'batch_size': 1}},
        '5': {'class_type': 'KSampler', 'inputs': {
            'seed': int(seed), 'steps': preset['steps'], 'cfg': preset['cfg'],
            'sampler_name': preset['sampler'], 'scheduler': preset['scheduler'],
            'denoise': 1.0, 'model': ['1', 0], 'positive': ['2', 0],
            'negative': ['3', 0], 'latent_image': ['4', 0],
        }},
        '6': {'class_type': 'VAEDecode', 'inputs': {'samples': ['5', 0], 'vae': ['1', 2]}},
        '7': {'class_type': 'SaveImage',
              'inputs': {'filename_prefix': prefix, 'images': ['6', 0]}},
    }


def ip_adapter_reference(preset_id: str, checkpoint: str, prompt: str, seed: int,
                         page_number: int, reference_filename: str,
                         weight: float = 0.75) -> dict:
    """Build an IP-Adapter image-conditioned ComfyUI workflow.

    The reference image is actually fed through LoadImage -> IPAdapter,
    conditioning the diffusion model; the filename is never put in the prompt.
    Requires ComfyUI_IPAdapter_plus and its model weights to be installed.
    """
    graph = text_to_image(preset_id, checkpoint, prompt, seed, page_number)
    graph['8'] = {'class_type': 'LoadImage', 'inputs': {'image': reference_filename}}
    graph['9'] = {'class_type': 'IPAdapterUnifiedLoader',
                  'inputs': {'model': ['1', 0], 'preset': 'DEFAULT'}}
    graph['10'] = {'class_type': 'IPAdapter', 'inputs': {
        'model': ['9', 0], 'ipadapter': ['9', 1], 'image': ['8', 0],
        'weight': float(weight), 'start_at': 0.0, 'end_at': 0.85,
    }}
    graph['5']['inputs']['model'] = ['10', 0]
    return graph

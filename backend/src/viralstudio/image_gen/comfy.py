"""ComfyUI status, official local setup requirements and GPU verification."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from .. import config

DEFAULT_COMFY_URL = os.environ.get('COMFYUI_URL', 'http://127.0.0.1:8188')

# Official download pages and exact file sizes (bytes), surfaced to the user
# before any install or download. Nothing here is downloaded automatically.
SETUP_REQUIREMENTS = {
    'comfyui': {
        'name': 'ComfyUI v0.50.0 (portable Windows NVIDIA build)',
        'official_url': 'https://github.com/Comfy-Org/ComfyUI/releases/download/v0.50.0/ComfyUI_windows_portable_nvidia.7z',
        'size_bytes': 1970315900,
        'size_label': '1.83 GiB (1,970,315,900 bytes)',
        'license': 'GPL-3.0',
        'notes': 'Extract to a local folder such as D:\\ComfyUI and launch run_nvidia_gpu.bat. '
                 'Keep it bound to 127.0.0.1 only.',
    },
    'sdxl_base_1_0': {
        'name': 'SDXL Base 1.0 (sd_xl_base_1.0.safetensors)',
        'official_url': 'https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors',
        'size_bytes': 6938078334,
        'size_label': '6.46 GiB (6,938,078,334 bytes)',
        'license': 'CreativeML Open RAIL++-M License (July 26, 2023)',
        'license_url': 'https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/main/LICENSE.md',
        'install_to': 'ComfyUI/models/checkpoints/',
    },
    'sdxl_refiner': {
        'name': 'SDXL Refiner 1.0 (optional, not used for first test)',
        'official_url': 'https://huggingface.co/stabilityai/stable-diffusion-xl-refiner-1.0/resolve/main/sd_xl_refiner_1.0.safetensors',
        'size_bytes': 6314694596,
        'size_label': '5.88 GiB (6,314,694,596 bytes)',
        'license': 'Stability AI Non-Commercial / CreativeML Open RAIL++-M License',
        'license_url': 'https://huggingface.co/stabilityai/stable-diffusion-xl-refiner-1.0/blob/main/LICENSE.md',
        'install_to': 'ComfyUI/models/checkpoints/',
    },
    'sd15': {
        'name': 'SD 1.5 lighter local preset (v1-5-pruned-emaonly.safetensors)',
        'official_url': 'https://huggingface.co/runwayml/stable-diffusion-v1-5/resolve/main/v1-5-pruned-emaonly.safetensors',
        'size_bytes': 4265123007,
        'size_label': '3.97 GiB (4,265,123,007 bytes)',
        'license': 'CreativeML Open RAIL-M License',
        'license_url': 'https://huggingface.co/runwayml/stable-diffusion-v1-5/blob/main/LICENSE',
        'install_to': 'ComfyUI/models/checkpoints/',
    },
    'reference_controlnet': {
        'name': 'ControlNet XL reference/line-art model (only if reference mode is enabled)',
        'official_url': 'https://huggingface.co/comfyanonymous/ControlNet-v1-1_fp16_sfp16_comfyui/tree/main',
        'license': 'Apache-2.0 / CreativeML Open RAIL-M',
        'notes': 'Exact weight file and size depend on the conditioning workflow chosen; '
                 'do not download until the user approves reference mode.',
    },
}

PRESETS = {
    'sdxl_576x1024': {
        'id': 'sdxl_576x1024',
        'label': 'SDXL Base 1.0 — 576×1024 (9:16, first test)',
        'checkpoint': 'sd_xl_base_1.0.safetensors',
        'width': 576, 'height': 1024,
        'steps': 25, 'cfg': 7.0,
        'sampler': 'euler', 'scheduler': 'normal',
        'free_vram_gb': 6.0,
    },
    'sd15_512x896': {
        'id': 'sd15_512x896',
        'label': 'SD 1.5 lighter preset — 512×896 (9:16, ~4:7 ratio)',
        'checkpoint': 'v1-5-pruned-emaonly.safetensors',
        'width': 512, 'height': 896,
        'steps': 25, 'cfg': 7.0,
        'sampler': 'euler', 'scheduler': 'normal',
        'free_vram_gb': 4.0,
    },
    'sd15_576x1024': {
        'id': 'sd15_576x1024',
        'label': 'SD 1.5 lighter preset — 576×1024 (9:16)',
        'checkpoint': 'v1-5-pruned-emaonly.safetensors',
        'width': 576, 'height': 1024,
        'steps': 25, 'cfg': 7.0,
        'sampler': 'euler', 'scheduler': 'normal',
        'free_vram_gb': 4.0,
    },
}


def _http_json(path: str, timeout: float = 5.0) -> dict:
    url = DEFAULT_COMFY_URL.rstrip('/') + path
    req = urllib.request.Request(url, headers={'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _find_comfy_root() -> Path | None:
    env = os.environ.get('COMFYUI_PATH')
    if env and (Path(env) / 'main.py').exists():
        return Path(env)
    try:
        data = _http_json('/system_stats', timeout=3.0)
        for dev in data.get('devices') or []:
            for name in ('comfyui_path', 'comfy_path'):
                candidate = dev.get(name)
                if candidate and (Path(candidate) / 'main.py').exists():
                    return Path(candidate)
    except Exception:
        pass
    return None


def list_checkpoints(comfy_root: Path | None = None) -> list[str]:
    roots = []
    if comfy_root:
        roots.append(comfy_root / 'models' / 'checkpoints')
    env = os.environ.get('COMFYUI_PATH')
    if env:
        roots.append(Path(env) / 'models' / 'checkpoints')
    # From /system_stats comfyui_path is more reliable than guessing drives.
    found: list[str] = []
    for folder in roots:
        if folder.is_dir():
            for f in sorted(folder.iterdir()):
                if f.is_file() and f.suffix.lower() in ('.safetensors', '.ckpt', '.pt'):
                    if f.name not in found:
                        found.append(f.name)
    try:
        for item in _http_json('/object_info/CheckpointLoaderSimple', timeout=3.0).get('input', {}).get('required', {}).get('ckpt_name', [[]])[0]:
            if isinstance(item, str) and item not in found:
                found.append(item)
    except Exception:
        pass
    return found


def _nvidia_free_vram_gb() -> float | None:
    exe = shutil.which('nvidia-smi')
    if not exe:
        return None
    try:
        out = subprocess.check_output([
            exe, '--query-gpu=memory.free,memory.total,name',
            '--format=csv,noheader,nounits',
        ], timeout=8, text=True).strip().splitlines()
        if not out:
            return None
        parts = [p.strip() for p in out[0].split(',')]
        return round(float(parts[0]) / 1024.0, 2)
    except Exception:
        return None


def _gpu_name() -> str:
    exe = shutil.which('nvidia-smi')
    if not exe:
        return ''
    try:
        out = subprocess.check_output(
            [exe, '--query-gpu=name', '--format=csv,noheader'],
            timeout=8, text=True).strip().splitlines()
        return out[0].strip() if out else ''
    except Exception:
        return ''


def status() -> dict:
    """Read-only local ComfyUI + GPU status. Never downloads or installs anything."""
    comfy_root = _find_comfy_root()
    checkpoints = list_checkpoints(comfy_root)
    free_vram = _nvidia_free_vram_gb()
    gpu = _gpu_name()
    reachable = False
    device = ''
    comfy_version = ''
    try:
        stats = _http_json('/system_stats', timeout=3.0)
        reachable = True
        devs = stats.get('devices') or []
        if devs:
            device = str(devs[0].get('type') or '')
            if devs[0].get('name'):
                gpu = str(devs[0]['name'])
        comfy_version = str(stats.get('system', {}).get('comfyui_version') or '')
    except (urllib.error.URLError, ValueError, OSError):
        pass

    # Does the loopback port have any listener at all?
    port_open = False
    try:
        with socket.create_connection(('127.0.0.1', 8188), timeout=1.0):
            port_open = True
    except OSError:
        pass

    available_presets = []
    for preset in PRESETS.values():
        if preset['checkpoint'] in checkpoints:
            available_presets.append(preset['id'])
    # SDXL checkpoint present under any versioned filename also counts.
    if any('sd_xl_base' in c.lower() for c in checkpoints) and 'sdxl_576x1024' not in available_presets:
        available_presets.insert(0, 'sdxl_576x1024')
    if any('v1-5-pruned' in c.lower() for c in checkpoints):
        for pid in ('sd15_512x896', 'sd15_576x1024'):
            if pid not in available_presets:
                available_presets.append(pid)

    blockers = []
    if not port_open:
        blockers.append('ComfyUI is not running on 127.0.0.1:8188')
    elif not reachable:
        blockers.append('127.0.0.1:8188 replied, but not with the ComfyUI API')
    if not checkpoints:
        blockers.append('No SDXL or SD 1.5 checkpoint found in ComfyUI/models/checkpoints')
    elif not available_presets:
        blockers.append('No compatible checkpoint found (need SDXL Base 1.0 or SD 1.5)')
    if device and device.lower() not in ('cuda', 'mps', 'hip', 'xpu'):
        blockers.append(f'ComfyUI is reporting device {device!r}, not NVIDIA CUDA')
    if gpu and 'nvidia' not in gpu.lower() and not device.lower().startswith('cuda'):
        blockers.append(f'No NVIDIA GPU detected ({gpu})')

    return {
        'comfy_url': DEFAULT_COMFY_URL,
        'comfy_running': reachable,
        'port_open': port_open,
        'comfy_root': str(comfy_root) if comfy_root else '',
        'comfy_version': comfy_version,
        'device': device,
        'gpu_name': gpu,
        'free_vram_gb': free_vram,
        'checkpoints': checkpoints,
        'presets': PRESETS,
        'available_presets': available_presets,
        'default_output_directory': str(Path.home() / 'ai_videos' / 'generated_panels'),
        'setup_requirements': SETUP_REQUIREMENTS,
        'blockers': blockers,
        'ready': reachable and bool(available_presets) and not blockers,
    }

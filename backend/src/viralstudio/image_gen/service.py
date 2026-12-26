"""Single-job local ComfyUI generation driver.

One panel at a time, no cloud or paid fallback, no CPU fallback, no overwrites.
Progress and timings are persisted per page so a batch can be resumed cleanly.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import comfy, store, workflows

_client_id = uuid.uuid4().hex[:16]
_thread: threading.Thread | None = None
_lock = threading.RLock()


def _post(path: str, payload: dict, timeout: float = 30.0) -> dict:
    url = comfy.DEFAULT_COMFY_URL.rstrip('/') + path
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(
        url, data=data, method='POST',
        headers={'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _get(path: str, timeout: float = 10.0) -> dict:
    url = comfy.DEFAULT_COMFY_URL.rstrip('/') + path
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _upload_reference(image_path: Path) -> str:
    """Upload a reference image to ComfyUI's input folder via its HTTP API."""
    boundary = uuid.uuid4().hex
    body = b''
    body += (f'--{boundary}\r\n'
             f'Content-Disposition: form-data; name="image"; filename="{image_path.name}"\r\n'
             'Content-Type: image/png\r\n\r\n').encode('utf-8')
    body += image_path.read_bytes()
    body += f'\r\n--{boundary}--\r\n'.encode('utf-8')
    url = comfy.DEFAULT_COMFY_URL.rstrip('/') + '/upload/image'
    req = urllib.request.Request(
        url, data=body, method='POST',
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode('utf-8'))
    return data.get('name') or image_path.name


def _output_files() -> Path:
    """Find ComfyUI's output directory, preferring the running API's own root."""
    root = comfy._find_comfy_root()
    if root:
        return root / 'output'
    raise RuntimeError(
        'Could not locate ComfyUI/output. Set COMFYUI_PATH to your ComfyUI folder '
        'or start ComfyUI so /system_stats reports comfyui_path.'
    )


def _wait_for_prompt(prompt_id: str, timeout: float = 600.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            hist = _get(f'/history/{prompt_id}', timeout=10)
            entry = hist.get(prompt_id)
            if entry:
                status = entry.get('status') or {}
                if status.get('status_str') == 'error' or status.get('completed_false'):
                    messages = status.get('messages') or []
                    detail = json.dumps(messages[-3:], ensure_ascii=False)[:700]
                    raise RuntimeError(f'ComfyUI workflow failed: {detail}')
                outputs = entry.get('outputs') or {}
                for node in outputs.values():
                    for image in node.get('images') or []:
                        if image.get('filename'):
                            return image
                if status.get('completed') is True:
                    raise RuntimeError('ComfyUI finished without returning an image')
        except urllib.error.URLError as exc:
            # ComfyUI restarting mid-job: keep polling until deadline.
            last_error = str(exc)
        time.sleep(1.0)
    raise TimeoutError(f'ComfyUI did not finish prompt {prompt_id} within {int(timeout)}s')


def _record(state: dict, item: dict, **fields) -> None:
    """Persist an item update in the latest state snapshot (workers reload each page)."""
    current = store.load()
    live = next((it for it in current['items']
                 if it['page_number'] == item['page_number']), None)
    if live is None:
        return
    live.update(fields)
    live['updated_at'] = time.time()
    state = current
    done = [it for it in state['items'] if it['status'] == 'done']
    failed = [it for it in state['items'] if it['status'] == 'error']
    durations = [it['generation_seconds'] for it in done
                 if isinstance(it.get('generation_seconds'), (int, float))]
    loads = [it['load_seconds'] for it in done
             if isinstance(it.get('load_seconds'), (int, float))]
    job = state['job']
    job['completed'] = len(done)
    job['failed'] = len(failed)
    job['total'] = len(state['items'])
    if loads:
        job['first_image_load_seconds'] = round(loads[0], 2)
    if durations:
        # Average generation time after the first image (model load excluded).
        after_load = durations[1:] if len(durations) > 1 else durations
        job['average_generation_seconds'] = round(sum(after_load) / len(after_load), 2)
    store.save(state)


def _run() -> None:
    state = store.load()
    preset_id = state['preset']
    status = comfy.status()
    if not status['comfy_running']:
        _fail(state, 'ComfyUI is not running on 127.0.0.1:8188')
        return
    device = str(status.get('device') or '')
    if device.lower() not in ('cuda', ''):
        _fail(state, f'ComfyUI reported device {device!r}; NVIDIA CUDA is required')
        return
    checkpoints = status['checkpoints']
    try:
        checkpoint = workflows.resolve_checkpoint(preset_id, checkpoints)
    except ValueError as exc:
        _fail(state, str(exc))
        return
    preset = comfy.PRESETS[preset_id]
    free_vram = status.get('free_vram_gb')
    if free_vram is not None and free_vram < preset['free_vram_gb']:
        lighter = ('sd15_512x896' if preset_id.startswith('sdxl') else None)
        hint = (f' Free VRAM is {free_vram} GB; consider the lighter local preset '
                f'"sd15_512x896" (SD 1.5, 3.97 GiB).' if lighter else '')
        _fail(state, f'Not enough free VRAM for {preset["label"]} '
                     f'(need ~{preset["free_vram_gb"]} GB).{hint}')
        return

    ref_mode = state.get('reference_mode') or 'none'
    refs = state.get('reference_images') or []
    if ref_mode == 'controlnet':
        object_info = {}
        try:
            object_info = _get('/object_info', timeout=10)
        except Exception as exc:
            _fail(state, f'Could not inspect ComfyUI custom nodes: {exc}')
            return
        missing = [n for n in workflows.IP_ADAPTER_REQUIREMENTS['nodes']
                   if n not in object_info]
        if missing or not refs:
            req = workflows.IP_ADAPTER_REQUIREMENTS
            _fail(state, 'Reference mode requires ComfyUI_IPAdapter_plus nodes '
                         f'({", ".join(missing) or "installed"}) and approved reference art. '
                         f'Approved weights: {", ".join(req["weights"])} from {req["official_url"]}. '
                         'Nothing was downloaded automatically.')
            return
        try:
            ref_name = _upload_reference(Path(refs[0]['path']))
        except Exception as exc:
            _fail(state, f'Could not upload reference image to ComfyUI: {exc}')
            return
    else:
        ref_name = ''

    output_dir = _output_files()
    output_dir.mkdir(parents=True, exist_ok=True)
    pending = [it for it in state['items'] if it['status'] in ('pending', 'error')]
    pending.sort(key=lambda it: it['page_number'])
    model_loaded = False
    first_load_seconds = None

    for item in pending:
        state = store.load()
        job = state['job']
        target = Path(item['path'])
        if target.exists():
            _record(state, item, status='done', source='existing', error='')
            continue
        job['status'] = 'running'
        job['stage'] = f'Generating page {int(item["page_number"]):04d}'
        job['current_page'] = item['page_number']
        job['error'] = ''
        job['started_at'] = job['started_at'] or time.time()
        store.save(state)
        seed = random.randrange(0, 2**31 - 1)
        try:
            if ref_mode == 'controlnet':
                graph = workflows.ip_adapter_reference(
                    preset_id, checkpoint, item['prompt'], seed,
                    item['page_number'], ref_name,
                )
            else:
                graph = workflows.text_to_image(
                    preset_id, checkpoint, item['prompt'], seed,
                    item['page_number'],
                )
            t0 = time.monotonic()
            result = _post('/prompt', {
                'prompt': graph,
                'client_id': _client_id,
                'extra_data': {'extra_pnginfo': {'page_number': item['page_number']}},
            })
            prompt_id = result.get('prompt_id')
            if not prompt_id:
                raise RuntimeError('ComfyUI did not return a prompt_id')
            image = _wait_for_prompt(prompt_id)
            generated = output_dir / image['filename']
            if not generated.exists():
                candidate = output_dir / (image.get('subfolder') or '') / image['filename']
                if candidate.exists():
                    generated = candidate
                else:
                    raise RuntimeError(f'ComfyUI output missing: {generated}')
            elapsed = time.monotonic() - t0
            # Reserve the destination atomically so an existing asset is never replaced.
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            try:
                with os.fdopen(fd, 'wb') as dst, generated.open('rb') as src:
                    shutil.copyfileobj(src, dst)
            except Exception:
                target.unlink(missing_ok=True)
                raise
            if not model_loaded:
                first_load_seconds = round(elapsed, 2)
                model_loaded = True
            w, h = store.png_dimensions(target)
            state = store.load()
            _record(state, item, status='done', error='', generation_seconds=round(elapsed, 2),
                    load_seconds=first_load_seconds, seed=seed, device=device or 'cuda',
                    width=w, height=h, source='generated')
        except Exception as exc:
            state = store.load()
            target.unlink(missing_ok=True)
            failed_item = next((it for it in state['items'] if it['page_number'] == item['page_number']), item)
            _record(state, failed_item, status='error', error=str(exc)[:1000])
            # A failed item stops the batch so the exact error can be inspected;
            # the user can retry that single page without regenerating others.
            job = state['job']
            job['status'] = 'error'
            job['stage'] = f'Failed on page {int(item["page_number"]):04d}'
            job['error'] = str(exc)[:1000]
            job['finished_at'] = time.time()
            store.save(state)
            return

    state = store.load()
    job = state['job']
    job['status'] = 'done'
    job['stage'] = 'Done'
    job['current_page'] = None
    job['error'] = ''
    job['finished_at'] = time.time()
    if first_load_seconds is not None:
        job['first_image_load_seconds'] = first_load_seconds
    store.save(state)


def _fail(state: dict, message: str) -> None:
    job = state['job']
    job['status'] = 'error'
    job['stage'] = 'Blocked'
    job['error'] = message
    job['finished_at'] = time.time()
    store.save(state)


def start_job(resume: bool = False) -> dict:
    global _thread
    with _lock:
        state = store.load()
        if state['job']['status'] in store.ACTIVE_STATUSES:
            if _thread is not None and _thread.is_alive():
                raise RuntimeError('A generation job is already running')
            # Stale in-memory status from a previous process; allow resume.
        if not resume and state['job']['status'] == 'error':
            raise RuntimeError('Resolve the job error and use Resume')
        pending = [it for it in state['items'] if it['status'] in ('pending', 'error')]
        if not pending:
            raise ValueError('All pages are already generated; add pages or retry a failed page')
        job = state['job']
        job['status'] = 'queued'
        job['stage'] = 'Starting local ComfyUI job'
        job['error'] = ''
        job['finished_at'] = None
        store.save(state)
        _thread = threading.Thread(target=_run, daemon=True, name='image-gen-job')
        _thread.start()
        return store.load()


def status() -> dict:
    state = store.load()
    if state['job']['status'] in store.ACTIVE_STATUSES and _thread is not None and not _thread.is_alive():
        job = state['job']
        if job['status'] != 'error':
            job['status'] = 'error'
            job['stage'] = 'Worker stopped unexpectedly'
            job['error'] = 'The local generation worker stopped before finishing. Resume to continue.'
            job['finished_at'] = time.time()
            store.save(state)
    return state


def cancel_job() -> dict:
    state = store.load()
    if state['job']['status'] in store.ACTIVE_STATUSES:
        job = state['job']
        job['status'] = 'cancelled'
        job['stage'] = 'Cancelled'
        job['finished_at'] = time.time()
        store.save(state)
    return store.load()

"""Durable local state for the Image Generation page.

Layout under backend/data/image_gen/:
  state.json        batch items, job status, references, manga imports
  references/       approved character reference art (copied, never modified)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import threading
import time
import uuid
from pathlib import Path

from .. import config

# config.DATA is evaluated at import time; tests override VIRALSTUDIO_DATA
# per test, so resolve the root dynamically on every access.
def _data_root() -> Path:
    return Path(os.environ.get('VIRALSTUDIO_DATA', config.DATA))

DEFAULT_OUTPUT_DIRECTORY = os.environ.get(
    'VIRALSTUDIO_IMAGE_OUTPUT_DIR',
    str(Path.home() / 'ai_videos' / 'generated_panels'),
)
PAGE_RE = re.compile(r'^\d{1,4}$')
ID_RE = re.compile(r'^[a-f0-9]{16}$')
ACTIVE_STATUSES = {'queued', 'running'}
IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp'}
_lock = threading.RLock()


def root() -> Path:
    return _data_root() / 'image_gen'


def state_path() -> Path:
    return root() / 'state.json'


def references_dir() -> Path:
    return root() / 'references'


def _now() -> float:
    return time.time()


def _default_state() -> dict:
    return {
        'id': uuid.uuid4().hex[:16],
        'created_at': _now(),
        'updated_at': _now(),
        'output_directory': DEFAULT_OUTPUT_DIRECTORY,
        'preset': 'sdxl_576x1024',
        'reference_mode': 'none',
        'reference_images': [],
        'control_net_model': '',
        'items': [],
        'job': {
            'status': 'idle', 'stage': '', 'current_page': None,
            'completed': 0, 'failed': 0, 'total': 0,
            'started_at': None, 'finished_at': None, 'error': '',
            'first_image_load_seconds': None,
            'average_generation_seconds': None,
        },
        'manga_imports': {},
    }


def load() -> dict:
    with _lock:
        path = state_path()
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8'))
            state = {**_default_state(), **data}
            state['job'] = {**_default_state()['job'], **(data.get('job') or {})}
            return state
        return _default_state()


def save(state: dict) -> dict:
    with _lock:
        state['updated_at'] = _now()
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name('.state.json.tmp')
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding='utf-8')
        tmp.replace(path)
        return state


def _validate_page_number(value) -> int:
    text = str(value or '').strip()
    if not PAGE_RE.match(text):
        raise ValueError(f'Invalid page number: {value!r} (use 1–9999)')
    return int(text)


def png_dimensions(path: Path) -> tuple[int, int]:
    with path.open('rb') as f:
        header = f.read(24)
    if len(header) < 24 or header[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('Generated file is not a PNG')
    return struct.unpack('>II', header[16:24])


def _as_9_16(width: int, height: int) -> bool:
    return abs((width / height) - (9 / 16)) < 0.005


def set_settings(patch: dict) -> dict:
    state = load()
    if 'output_directory' in patch:
        directory = str(patch['output_directory'] or '').strip()
        if not directory:
            raise ValueError('Output directory is required')
        state['output_directory'] = directory
    if 'preset' in patch:
        state['preset'] = str(patch['preset'])
    if 'reference_mode' in patch:
        mode = str(patch['reference_mode'])
        if mode not in ('none', 'controlnet'):
            raise ValueError('Reference mode must be none or controlnet')
        state['reference_mode'] = mode
    if 'control_net_model' in patch:
        state['control_net_model'] = str(patch['control_net_model'] or '')
    return save(state)


def add_reference(name: str, data: bytes) -> dict:
    """Copy an approved reference image without modifying the original."""
    ext = Path(name or '').suffix.lower()
    if ext not in IMAGE_EXTS:
        raise ValueError(f'Unsupported reference image type: {ext or "none"}')
    if not data or len(data) > 25 * 1024 * 1024:
        raise ValueError('Reference image is empty or larger than 25 MB')
    folder = references_dir()
    folder.mkdir(parents=True, exist_ok=True)
    ref_id = uuid.uuid4().hex[:16]
    path = folder / f'{ref_id}{ext}'
    # Copy bytes verbatim; the source art is never touched.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    dims = {}
    if ext == '.png':
        try:
            w, h = png_dimensions(path)
            dims = {'width': w, 'height': h}
        except ValueError:
            pass
    ref = {
        'id': ref_id, 'name': Path(name or 'reference').name[:180],
        'path': str(path), 'size': len(data), 'created_at': _now(), **dims,
    }
    state = load()
    state['reference_images'].append(ref)
    save(state)
    return ref


def remove_reference(ref_id: str) -> dict:
    state = load()
    remaining = [r for r in state['reference_images'] if r['id'] != ref_id]
    if len(remaining) == len(state['reference_images']):
        raise FileNotFoundError('Unknown reference image')
    removed = next((r for r in state['reference_images'] if r['id'] == ref_id), None)
    state['reference_images'] = remaining
    save(state)
    if removed and removed.get('path'):
        Path(removed['path']).unlink(missing_ok=True)
    return state


def create_batch(prompts: list[dict], output_directory: str | None = None,
                 preset: str | None = None, reference_mode: str | None = None,
                 reference_ids: list[str] | None = None) -> dict:
    """Queue page/prompt items. Rejects duplicates and never overwrites PNGs."""
    if not isinstance(prompts, list) or not prompts:
        raise ValueError('Provide at least one page number and prompt')
    if len(prompts) > 200:
        raise ValueError('A batch may contain at most 200 panels')
    state = load()
    if state['job']['status'] in ACTIVE_STATUSES:
        raise RuntimeError('A generation job is already running; wait for it to finish')
    seen: set[int] = set()
    prepared = []
    for row in prompts:
        if not isinstance(row, dict):
            raise ValueError('Each batch item must be an object')
        page = _validate_page_number(row.get('page_number'))
        if page in seen:
            raise ValueError(f'Duplicate page number: {page:04d}')
        seen.add(page)
        prompt = str(row.get('prompt') or '').strip()
        if not prompt:
            raise ValueError(f'Prompt is required for page {page:04d}')
        prepared.append({'page_number': page, 'prompt': prompt[:2000]})

    directory = output_directory or state['output_directory']
    if preset:
        state['preset'] = preset
    if reference_mode:
        if reference_mode not in ('none', 'controlnet'):
            raise ValueError('Reference mode must be none or controlnet')
        state['reference_mode'] = reference_mode
    state['output_directory'] = directory
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)

    ref_ids = reference_ids if reference_ids is not None else [r['id'] for r in state['reference_images']]
    known = {r['id'] for r in state['reference_images']}
    if any(r not in known for r in ref_ids):
        raise ValueError('Unknown reference image id')

    # Existing items from earlier batches are kept so progress can be resumed.
    existing_by_page = {it['page_number']: it for it in state['items']}
    added = 0
    for row in prepared:
        page = row['page_number']
        filename = f'{page:04d}.png'
        target = out / filename
        if page in existing_by_page:
            item = existing_by_page[page]
            if item['status'] == 'done' and item.get('path') == str(target):
                continue
            if item['status'] == 'done':
                raise ValueError(f'Page {filename} already generated in a different directory')
            item['status'] = 'pending'
            item['error'] = ''
            continue
        if target.exists():
            # Never overwrite an existing asset; treat it as already completed.
            try:
                w, h = png_dimensions(target)
                dims = {'width': w, 'height': h}
            except ValueError:
                dims = {'width': None, 'height': None}
            item = {
                'page_number': page, 'prompt': row['prompt'], 'status': 'done',
                'filename': filename, 'path': str(target), 'source': 'existing',
                'error': '', 'generation_seconds': None, 'load_seconds': None,
                'seed': None, 'device': '', 'reference_ids': list(ref_ids),
                'updated_at': _now(), **dims,
            }
        else:
            item = {
                'page_number': page, 'prompt': row['prompt'], 'status': 'pending',
                'filename': filename, 'path': str(target), 'source': 'generated',
                'error': '', 'generation_seconds': None, 'load_seconds': None,
                'seed': None, 'device': '', 'reference_ids': list(ref_ids),
                'updated_at': _now(), 'width': None, 'height': None,
            }
            added += 1
        state['items'].append(item)
        existing_by_page[page] = item
    state['items'].sort(key=lambda it: it['page_number'])
    save(state)
    return {'state': state, 'added': added, 'total': len(prepared)}


def item_path(item: dict) -> Path | None:
    value = item.get('path')
    return Path(value) if value else None


def get_item(page_number) -> dict:
    page = _validate_page_number(page_number)
    for item in load()['items']:
        if item['page_number'] == page:
            return item
    raise FileNotFoundError(f'Page {page:04d} not found')


def retry_page(page_number) -> dict:
    state = load()
    if state['job']['status'] in ACTIVE_STATUSES:
        raise RuntimeError('A generation job is already running; wait for it to finish')
    page = _validate_page_number(page_number)
    item = next((it for it in state['items'] if it['page_number'] == page), None)
    if item is None:
        raise FileNotFoundError(f'Page {page:04d} not found')
    target = Path(item['path'])
    if target.exists():
        raise ValueError(f'{target.name} already exists; existing assets are never overwritten')
    item['status'] = 'pending'
    item['error'] = ''
    item['updated_at'] = _now()
    save(state)
    return state


def clear_batch() -> dict:
    state = load()
    if state['job']['status'] in ACTIVE_STATUSES:
        raise RuntimeError('A generation job is already running')
    state['items'] = []
    state['manga_imports'] = {}
    state['job'] = {**_default_state()['job']}
    return save(state)

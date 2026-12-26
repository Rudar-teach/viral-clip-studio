'''Persisted manga projects: one JSON document + asset files per project.

Layout under backend/data/manga/<project-id>/:
  project.json   title, assets, scenes, settings, render status
  assets/        uploaded panels and audio (uuid names, probed on upload)
  output.mp4     last successful render
  poster.jpg     first-frame poster for the UI
'''
from __future__ import annotations

import json
import os
import re
import shutil
import string
import subprocess
import time
import uuid
from pathlib import Path

from .. import config
from ..pipeline.audio import _bin

_ID_RE = re.compile(r'^[a-f0-9]{16}$')
IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.webp'}
AUDIO_EXTS = {'.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac'}
IMAGE_MAX_BYTES = 25 * 1024 * 1024
AUDIO_MAX_BYTES = 200 * 1024 * 1024
MOTIONS = {
    'none', 'zoom_in', 'zoom_out',
    'pan_left', 'pan_right', 'pan_up', 'pan_down',
}
TRANSITIONS = {
    'none', 'fade', 'crossfade', 'fade_white',
    'slide_left', 'slide_right', 'slide_up', 'slide_down', 'zoom',
}
DEFAULT_TRANSITION = 'fade'
DEFAULT_ZOOM_AMOUNT = 0.10
CAPTION_MODES = {'manual', 'auto', 'none'}
OUTPUT_FORMATS = {'9:16', '16:9', '1:1', '4:5'}
DEFAULT_OUTPUT_FORMAT = '9:16'

DEFAULT_SETTINGS = {
    'captions_mode': 'manual',
    'fit_to_audio': True,
    'narration_asset_id': None,
    'music_asset_id': None,
    'narration_volume': 1.0,
    'music_volume': 0.18,
    'fps': 30,
    'output_format': DEFAULT_OUTPUT_FORMAT,
}

DEFAULT_RENDER = {
    'status': 'idle',
    'stage': '',
    'progress': 0,
    'error': '',
    'duration': None,
    'finished_at': None,
    'output_format': None,
    'width': None,
    'height': None,
    'cached_segments': 0,
    'total_segments': 0,
}


def _now() -> float:
    return time.time()


def _clamp(value, lo: float, hi: float, default: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def root() -> Path:
    return config.DATA / 'manga'


def project_dir(project_id: str) -> Path:
    if not _ID_RE.match(project_id or ''):
        raise ValueError('Invalid project id')
    return root() / project_id


def output_path(project_id: str) -> Path:
    return project_dir(project_id) / 'output.mp4'


def poster_path(project_id: str) -> Path:
    return project_dir(project_id) / 'poster.jpg'


def _save(project: dict) -> dict:
    project['updated_at'] = _now()
    folder = project_dir(project['id'])
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / 'project.tmp'
    tmp.write_text(json.dumps(project, indent=2, ensure_ascii=False), encoding='utf-8')
    tmp.replace(folder / 'project.json')
    return project


def create_project(title: str = '') -> dict:
    project = {
        'id': uuid.uuid4().hex[:16],
        'title': (title or '').strip()[:120] or 'Untitled manga recap',
        'created_at': _now(),
        'updated_at': _now(),
        'assets': [],
        'scenes': [],
        'settings': dict(DEFAULT_SETTINGS),
        'render': dict(DEFAULT_RENDER),
    }
    return _save(project)


def _normalize_loaded_scene(scene: dict) -> dict:
    '''Bring an older saved scene up to the current shape, in memory.'''
    scene = dict(scene)
    if scene.get('motion') not in MOTIONS:
        scene['motion'] = 'none'
    scene['zoom_amount'] = _clamp(scene.get('zoom_amount'), 0.0, 0.30, DEFAULT_ZOOM_AMOUNT)
    scene['focus_x'] = _clamp(scene.get('focus_x'), 0.0, 1.0, 0.5)
    scene['focus_y'] = _clamp(scene.get('focus_y'), 0.0, 1.0, 0.5)
    scene['duration'] = _clamp(scene.get('duration'), 0.1, 60.0, 4.0)
    scene.setdefault('caption', '')
    if scene.get('transition') not in TRANSITIONS:
        scene['transition'] = DEFAULT_TRANSITION
    return scene


def _normalize_loaded(project: dict) -> dict:
    project['scenes'] = [_normalize_loaded_scene(s)
                         for s in project.get('scenes') or [] if isinstance(s, dict)]
    project.setdefault('assets', [])
    saved_settings = project.get('settings')
    project['settings'] = {
        **DEFAULT_SETTINGS,
        **(saved_settings if isinstance(saved_settings, dict) else {}),
    }
    if project['settings'].get('output_format') not in OUTPUT_FORMATS:
        project['settings']['output_format'] = DEFAULT_OUTPUT_FORMAT
    saved_render = project.get('render')
    project['render'] = {
        **DEFAULT_RENDER,
        **(saved_render if isinstance(saved_render, dict) else {}),
    }
    return project


def get_project(project_id: str) -> dict:
    path = project_dir(project_id) / 'project.json'
    if not path.exists():
        raise FileNotFoundError('Unknown manga project')
    return _normalize_loaded(json.loads(path.read_text(encoding='utf-8')))


def list_projects() -> list[dict]:
    projects = []
    if root().exists():
        for path in root().glob('*/project.json'):
            try:
                projects.append(_normalize_loaded(json.loads(path.read_text(encoding='utf-8'))))
            except (OSError, json.JSONDecodeError):
                continue
    return sorted(projects, key=lambda p: p.get('updated_at', 0), reverse=True)


def _clean_scenes(raw, assets: list[dict]) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 200:
        raise ValueError('Scenes must be a list of at most 200 items')
    image_ids = {a['id'] for a in assets if a.get('kind') == 'image'}
    scenes = []
    for item in raw:
        if not isinstance(item, dict) or item.get('asset_id') not in image_ids:
            raise ValueError('Every scene must reference an uploaded image')
        # Missing/invalid motion and legacy static default to None.
        motion = item.get('motion') if item.get('motion') in MOTIONS else 'none'
        transition = (
            item.get('transition')
            if item.get('transition') in TRANSITIONS
            else DEFAULT_TRANSITION
        )
        raw_page = item.get('page_number')
        try:
            page_number = int(raw_page) if raw_page is not None else None
        except (TypeError, ValueError):
            page_number = None
        scenes.append({
            'id': item.get('id') if isinstance(item.get('id'), str) and item['id'] else uuid.uuid4().hex[:12],
            'asset_id': item['asset_id'],
            'duration': _clamp(item.get('duration'), 0.1, 60.0, 4.0),
            'motion': motion,
            'zoom_amount': _clamp(item.get('zoom_amount'), 0.0, 0.30, DEFAULT_ZOOM_AMOUNT),
            'caption': str(item.get('caption') or '')[:500],
            'transition': transition,
            'focus_x': _clamp(item.get('focus_x'), 0.0, 1.0, 0.5),
            'focus_y': _clamp(item.get('focus_y'), 0.0, 1.0, 0.5),
            'page_number': page_number,
        })
    return scenes


def _clean_settings(raw, assets: list[dict], old: dict | None) -> dict:
    merged = {**DEFAULT_SETTINGS, **(old or {}), **(raw or {})}
    audio_ids = {a['id'] for a in assets if a.get('kind') == 'audio'}
    mode = merged.get('captions_mode')
    fps = merged.get('fps')
    output_format = merged.get('output_format')
    return {
        'captions_mode': mode if mode in CAPTION_MODES else 'manual',
        'output_format': output_format if output_format in OUTPUT_FORMATS else DEFAULT_OUTPUT_FORMAT,
        'fit_to_audio': bool(merged.get('fit_to_audio', True)),
        'narration_asset_id': merged.get('narration_asset_id') if merged.get('narration_asset_id') in audio_ids else None,
        'music_asset_id': merged.get('music_asset_id') if merged.get('music_asset_id') in audio_ids else None,
        'narration_volume': _clamp(merged.get('narration_volume'), 0.0, 1.5, 1.0),
        'music_volume': _clamp(merged.get('music_volume'), 0.0, 1.0, 0.18),
        'fps': fps if fps in (24, 30, 60) else 30,
    }


def update_project(project_id: str, patch: dict) -> dict:
    project = get_project(project_id)
    if 'title' in patch:
        project['title'] = str(patch.get('title') or '').strip()[:120] or 'Untitled manga recap'
    if 'scenes' in patch:
        project['scenes'] = _clean_scenes(patch.get('scenes'), project['assets'])
    if 'settings' in patch:
        project['settings'] = _clean_settings(patch.get('settings'), project['assets'], project.get('settings'))
    return _save(project)


def update_render(project_id: str, **fields) -> dict:
    project = get_project(project_id)
    project.setdefault('render', {}).update(fields)
    return _save(project)


def _probe(path: Path, kind: str) -> dict:
    out = subprocess.check_output(
        [_bin('ffprobe'), '-v', 'error', '-show_streams', '-show_format',
         '-of', 'json', str(path)], text=True, timeout=60)
    data = json.loads(out)
    streams = data.get('streams') or []
    duration = float((data.get('format') or {}).get('duration') or 0)
    if kind == 'image':
        stream = next((s for s in streams if s.get('width') and s.get('height')), None)
        if not stream:
            raise ValueError('That file is not a readable image')
        return {'width': int(stream['width']), 'height': int(stream['height']), 'duration': None}
    if not any(s.get('codec_type') == 'audio' for s in streams) or duration <= 0:
        raise ValueError('That file is not readable audio')
    return {'width': None, 'height': None, 'duration': duration}


def add_asset(project_id: str, kind: str, filename: str,
              content_type: str, data: bytes) -> dict:
    if kind not in ('image', 'audio'):
        raise ValueError('Asset kind must be image or audio')
    ext = Path(filename or '').suffix.lower()
    allowed = IMAGE_EXTS if kind == 'image' else AUDIO_EXTS
    limit = IMAGE_MAX_BYTES if kind == 'image' else AUDIO_MAX_BYTES
    if ext not in allowed:
        raise ValueError(f'Unsupported {kind} file type: {ext or "none"}')
    if not data or len(data) > limit:
        raise ValueError(f'{kind.capitalize()} file is empty or too large')
    project = get_project(project_id)
    asset_id = uuid.uuid4().hex[:16]
    stored_name = asset_id + ('.jpg' if ext == '.jpeg' else ext)
    folder = project_dir(project_id) / 'assets'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / stored_name
    path.write_bytes(data)
    try:
        probed = _probe(path, kind)
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise ValueError(str(exc)) from exc
    asset = {
        'id': asset_id, 'kind': kind,
        'filename': Path(filename or stored_name).name[:180],
        'stored_name': stored_name,
        'content_type': content_type or 'application/octet-stream',
        'size': len(data), 'created_at': _now(), **probed,
    }
    project['assets'].append(asset)
    _save(project)
    return asset


def asset_path(project: dict, asset_id: str) -> Path:
    asset = next((a for a in project.get('assets', []) if a.get('id') == asset_id), None)
    if not asset:
        raise FileNotFoundError('Unknown asset')
    folder = (project_dir(project['id']) / 'assets').resolve()
    path = (folder / asset['stored_name']).resolve()
    if folder not in path.parents:
        raise ValueError('Invalid asset path')
    return path


def delete_asset(project_id: str, asset_id: str) -> dict:
    project = get_project(project_id)
    try:
        asset_path(project, asset_id).unlink(missing_ok=True)
    except FileNotFoundError:
        raise
    project['assets'] = [a for a in project['assets'] if a.get('id') != asset_id]
    project['scenes'] = [s for s in project['scenes'] if s.get('asset_id') != asset_id]
    settings = project.get('settings') or {}
    for key in ('narration_asset_id', 'music_asset_id'):
        if settings.get(key) == asset_id:
            settings[key] = None
    project['settings'] = settings
    return _save(project)


def save_drives() -> list[dict]:
    '''Available local drives for the Export save-location picker.'''
    if os.name == 'nt':
        roots = [Path(f'{letter}:\\') for letter in string.ascii_uppercase]
        roots = [root_path for root_path in roots if root_path.exists()]
    else:
        roots = [Path('/')]
    drives = []
    for root_path in roots:
        try:
            usage = shutil.disk_usage(root_path)
            free_bytes = usage.free
            total_bytes = usage.total
        except OSError:
            free_bytes = None
            total_bytes = None
        drives.append({
            'path': str(root_path),
            'label': str(root_path),
            'free_bytes': free_bytes,
            'total_bytes': total_bytes,
        })
    return drives


def default_save_directory() -> Path:
    home = Path.home()
    downloads = home / 'Downloads'
    return downloads if downloads.is_dir() else home


def list_save_location(path: str | None = None) -> dict:
    '''List drives and child folders so the UI can show C:, D:, etc.'''
    if path:
        if not isinstance(path, str):
            raise ValueError('Choose a folder path.')
        directory = Path(path).expanduser()
    else:
        directory = default_save_directory()
    if not directory.is_absolute():
        raise ValueError('Choose an absolute folder path, such as a folder on C: or D:.')
    try:
        directory = directory.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError('That folder does not exist or cannot be opened.') from exc
    if not directory.is_dir():
        raise ValueError('That path is not a folder.')
    try:
        entries = sorted(directory.iterdir(), key=lambda entry: entry.name.casefold())
    except OSError as exc:
        raise ValueError(f'Cannot read that folder: {exc}') from exc
    folders = []
    truncated = False
    for entry in entries:
        try:
            is_directory = entry.is_dir()
        except OSError:
            continue
        if not is_directory:
            continue
        if len(folders) >= 500:
            truncated = True
            break
        folders.append({'name': entry.name, 'path': str(entry)})
    parent = str(directory.parent) if directory.parent != directory else None
    return {
        'directory': str(directory),
        'parent': parent,
        'drives': save_drives(),
        'folders': folders,
        'truncated': truncated,
    }


def _safe_video_filename(filename: str, fallback: str) -> str:
    illegal = set('<>:"/' + chr(92) + '|?*')
    for candidate in (filename, fallback, 'manga-recap.mp4'):
        name = Path(str(candidate or '').strip()).name
        name = ''.join(
            '-' if char in illegal or ord(char) < 32 else char for char in name
        ).strip(' .')
        if name:
            break
    else:
        name = 'manga-recap'
    if Path(name).suffix.lower() != '.mp4':
        name = f'{name}.mp4'
    return name


def save_output_copy(project_id: str, directory: str, filename: str = '') -> dict:
    '''Copy the rendered MP4 into a user-selected local folder.'''
    project = get_project(project_id)
    source = output_path(project_id)
    if not source.exists():
        raise FileNotFoundError('No rendered video yet')
    if not isinstance(directory, str) or not directory.strip():
        raise ValueError('Choose a drive and folder first.')
    if filename and not isinstance(filename, str):
        raise ValueError('Enter a valid file name.')
    destination_dir = Path(directory).expanduser()
    if not destination_dir.is_absolute():
        raise ValueError('Choose an absolute folder path, such as a folder on C: or D:.')
    try:
        destination_dir = destination_dir.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError('That folder does not exist or cannot be opened.') from exc
    if not destination_dir.is_dir():
        raise ValueError('That path is not a folder.')
    fallback = f"{project.get('title') or 'manga-recap'}.mp4"
    destination = destination_dir / _safe_video_filename(filename, fallback)
    stem = destination.stem
    suffix = destination.suffix
    counter = 1
    while destination.exists():
        destination = destination_dir / f'{stem} ({counter}){suffix}'
        counter += 1
    temporary = destination_dir / f'.{destination.name}.{uuid.uuid4().hex}.tmp'
    try:
        shutil.copy2(source, temporary)
        temporary.replace(destination)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise ValueError(f'Could not save the video there: {exc}') from exc
    return {
        'path': str(destination),
        'directory': str(destination_dir),
        'filename': destination.name,
        'size': destination.stat().st_size,
    }


def delete_project(project_id: str) -> None:
    folder = project_dir(project_id).resolve()
    if root().resolve() not in folder.parents:
        raise ValueError('Invalid project path')
    if not folder.exists():
        raise FileNotFoundError('Unknown manga project')
    shutil.rmtree(folder)

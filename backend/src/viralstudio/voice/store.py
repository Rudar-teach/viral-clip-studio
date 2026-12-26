"""Persisted voice-generation projects.

One JSON document per project under backend/data/voice/<project-id>/.
Generated WAV files live in the user's chosen output directory (by default
~/ai_videos/audio) and are never overwritten: reserving an
output path creates the file with O_EXCL and picks a versioned name when
the preferred page-number name already exists.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path

from .. import config
from .text import DEFAULT_VOICE_DESCRIPTION, parse_script

_ID_RE = re.compile(r'^[a-f0-9]{16}$')
_THREAD_LOCK = threading.RLock()
ACTIVE_JOB_STATUSES = {'queued', 'running', 'pausing', 'cancelling'}

DEFAULT_JOB = {
    'status': 'idle',
    'mode': None,
    'page_ids': [],
    'current_page_id': None,
    'completed': 0,
    'failed': 0,
    'total': 0,
    'stage': '',
    'error': '',
    'combined_error': '',
    'pause_requested': False,
    'cancel_requested': False,
    'started_at': None,
    'finished_at': None,
    'heartbeat_at': None,
    'device': '',
    'device_name': '',
}


def root() -> Path:
    return config.DATA / 'voice'


def default_output_directory() -> str:
    configured = os.environ.get('VIRALSTUDIO_VOICE_OUTPUT_DIR', '').strip()
    if configured:
        return configured
    return str(Path.home() / 'ai_videos' / 'audio')


def _now() -> float:
    return time.time()


def _copy(value):
    return json.loads(json.dumps(value))


def _project_dir(project_id: str) -> Path:
    if not _ID_RE.match(project_id or ''):
        raise ValueError('Invalid voice project id')
    return root() / project_id


@contextlib.contextmanager
def _locked():
    """Serialize API/worker read-modify-write cycles on project.json."""
    root().mkdir(parents=True, exist_ok=True)
    with _THREAD_LOCK:
        lock_path = root() / '.lock'
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b'0')
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == 'nt':
                import msvcrt
                while True:
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _validate_output_directory(value) -> str:
    raw = str(value or '').strip() or default_output_directory()
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError('Output directory must be an absolute path')
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f'Output directory cannot be created: {exc}') from exc
    if not path.is_dir():
        raise ValueError('Output directory is not a folder')
    return str(path)


def _validate_gap(value) -> float:
    if isinstance(value, bool):
        raise ValueError('Gap must be a number of seconds')
    try:
        gap = float(value)
    except (TypeError, ValueError):
        raise ValueError('Gap must be a number of seconds')
    if not math.isfinite(gap) or gap < 0 or gap > 5:
        raise ValueError('Gap must be between 0 and 5 seconds')
    return gap


def _validate_voice_description(value) -> str:
    text = str(value or '').strip() or DEFAULT_VOICE_DESCRIPTION
    if len(text) < 10:
        raise ValueError('Voice description is too short')
    return text[:1000]


def _normalize(project: dict) -> dict:
    project.setdefault('title', 'Untitled voice project')
    project.setdefault('script', '')
    project.setdefault('created_at', _now())
    project.setdefault('updated_at', project['created_at'])
    settings = project.get('settings') if isinstance(project.get('settings'), dict) else {}
    project['settings'] = {
        'voice_description': settings.get('voice_description') or DEFAULT_VOICE_DESCRIPTION,
        'gap_seconds': settings.get('gap_seconds', 0.35),
        'output_directory': settings.get('output_directory') or default_output_directory(),
        'model_id': settings.get('model_id') or 'ai4bharat/indic-parler-tts',
    }
    pages = []
    for page in project.get('pages') or []:
        if not isinstance(page, dict):
            continue
        page = dict(page)
        page.setdefault('id', uuid.uuid4().hex[:16])
        page.setdefault('original_text', '')
        page.setdefault('spoken_text', '')
        page.setdefault('status', 'pending')
        page.setdefault('audio_path', None)
        page.setdefault('audio_filename', None)
        page.setdefault('duration', None)
        page.setdefault('sample_rate', None)
        page.setdefault('error', '')
        page.setdefault('attempts', 0)
        page.setdefault('generated_at', None)
        page.setdefault('generated_voice_description', None)
        try:
            number = int(page.get('page_number') or 0)
        except (TypeError, ValueError):
            number = 0
        page['page_number'] = number
        pages.append(page)
    project['pages'] = sorted(pages, key=lambda p: p['page_number'])
    saved_job = project.get('job') if isinstance(project.get('job'), dict) else {}
    project['job'] = {**DEFAULT_JOB, **saved_job}
    project.setdefault('combined', None)
    return project


def _load_unlocked(project_id: str) -> dict:
    path = _project_dir(project_id) / 'project.json'
    if not path.exists():
        raise FileNotFoundError('Unknown voice project')
    return _normalize(json.loads(path.read_text(encoding='utf-8')))


def _save_unlocked(project: dict) -> dict:
    project['updated_at'] = _now()
    folder = _project_dir(project['id'])
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".project.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(project, indent=2, ensure_ascii=False), encoding='utf-8')
    tmp.replace(folder / 'project.json')
    return project


def _summary(project: dict) -> dict:
    pages = project.get('pages') or []
    return {
        'id': project['id'],
        'title': project.get('title', ''),
        'created_at': project.get('created_at'),
        'updated_at': project.get('updated_at'),
        'page_count': len(pages),
        'done_count': sum(1 for p in pages if p.get('status') == 'done'),
        'failed_count': sum(1 for p in pages if p.get('status') == 'error'),
        'job': project.get('job') or dict(DEFAULT_JOB),
        'settings': project.get('settings') or {},
    }


def _build_pages(script: str, old_pages: list[dict], voice_description: str) -> list[dict]:
    old_by_key: dict[tuple[int, str], list[dict]] = {}
    for old in old_pages or []:
        key = (old.get('page_number'), old.get('spoken_text') or '')
        old_by_key.setdefault(key, []).append(old)
    pages = []
    seen_numbers: set[int] = set()
    next_fallback = 1
    for parsed in parse_script(script or ''):
        number = parsed.page_number
        if number <= 0 or number in seen_numbers:
            while next_fallback in seen_numbers:
                next_fallback += 1
            number = next_fallback
        seen_numbers.add(number)
        next_fallback = max(next_fallback, number + 1)
        matches = old_by_key.get((number, parsed.spoken_text)) or []
        old = matches.pop(0) if matches else None
        page = {
            'id': old['id'] if old else uuid.uuid4().hex[:16],
            'page_number': number,
            'original_text': parsed.original_text,
            'spoken_text': parsed.spoken_text,
            'status': 'pending',
            'audio_path': None,
            'audio_filename': None,
            'duration': None,
            'sample_rate': None,
            'error': '',
            'attempts': 0,
            'generated_at': None,
            'generated_voice_description': None,
        }
        if old and old.get('audio_path'):
            for field in ('audio_path', 'audio_filename', 'duration', 'sample_rate',
                          'attempts', 'generated_at', 'generated_voice_description'):
                page[field] = old.get(field)
            page['status'] = (
                'done'
                if old.get('generated_voice_description') == voice_description
                else 'stale'
            )
        pages.append(page)
    return pages


def create_project(title: str = '', script: str = '', voice_description=None,
                   gap_seconds=0.35, output_directory=None) -> dict:
    voice = _validate_voice_description(voice_description)
    output = _validate_output_directory(output_directory)
    pages = _build_pages(script or '', [], voice)
    if (script or '').strip() and not pages:
        raise ValueError('No narration pages were found in that script')
    project = {
        'id': uuid.uuid4().hex[:16],
        'title': (title or '').strip()[:120] or 'Untitled voice project',
        'script': script or '',
        'created_at': _now(),
        'updated_at': _now(),
        'settings': {
            'voice_description': voice,
            'gap_seconds': _validate_gap(gap_seconds),
            'output_directory': output,
            'model_id': 'ai4bharat/indic-parler-tts',
        },
        'pages': pages,
        'job': dict(DEFAULT_JOB),
        'combined': None,
    }
    with _locked():
        return _copy(_save_unlocked(project))


def list_projects() -> list[dict]:
    with _locked():
        projects = []
        if root().exists():
            for path in root().glob('*/project.json'):
                try:
                    projects.append(_normalize(json.loads(path.read_text(encoding='utf-8'))))
                except (OSError, json.JSONDecodeError):
                    continue
        projects.sort(key=lambda p: p.get('updated_at', 0), reverse=True)
        return [_summary(p) for p in projects]


def get_project(project_id: str) -> dict:
    with _locked():
        return _copy(_load_unlocked(project_id))


def delete_project(project_id: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        if project['job'].get('status') in ACTIVE_JOB_STATUSES:
            raise ValueError('Pause or cancel generation before deleting this project')
        folder = _project_dir(project_id)
        (folder / 'project.json').unlink(missing_ok=True)
        # Generated audio is intentionally kept. Remove the metadata folder
        # only when nothing else (such as a worker log) remains in it.
        try:
            folder.rmdir()
        except OSError:
            pass
        return {'ok': True, 'audio_kept': True}


def _require_idle(project: dict) -> None:
    if project['job'].get('status') in ACTIVE_JOB_STATUSES:
        raise ValueError('Voice generation is already running; pause or cancel it first')


def _mark_combined_stale(project: dict) -> None:
    if isinstance(project.get('combined'), dict):
        project['combined']['stale'] = True


def update_project(project_id: str, patch: dict) -> dict:
    patch = patch or {}
    with _locked():
        project = _load_unlocked(project_id)
        settings = dict(project['settings'])
        settings_patch = patch.get('settings') if isinstance(patch.get('settings'), dict) else {}
        # Accept settings either nested or at the top level for API ease.
        for key in ('voice_description', 'gap_seconds', 'output_directory'):
            if key in patch:
                settings_patch[key] = patch[key]
        changing_work = 'script' in patch or bool(settings_patch)
        if changing_work:
            _require_idle(project)
        if 'title' in patch:
            project['title'] = str(patch.get('title') or '').strip()[:120] or 'Untitled voice project'
        old_voice = settings['voice_description']
        if 'voice_description' in settings_patch:
            settings['voice_description'] = _validate_voice_description(settings_patch['voice_description'])
        if 'gap_seconds' in settings_patch:
            settings['gap_seconds'] = _validate_gap(settings_patch['gap_seconds'])
        if 'output_directory' in settings_patch:
            settings['output_directory'] = _validate_output_directory(settings_patch['output_directory'])
        project['settings'] = settings
        if 'script' in patch:
            script = str(patch.get('script') or '')
            pages = _build_pages(script, project.get('pages') or [], settings['voice_description'])
            if script.strip() and not pages:
                raise ValueError('No narration pages were found in that script')
            project['script'] = script
            project['pages'] = pages
            _mark_combined_stale(project)
        elif settings['voice_description'] != old_voice:
            for page in project['pages']:
                if page.get('status') == 'done':
                    page['status'] = 'stale'
            _mark_combined_stale(project)
        if 'gap_seconds' in settings_patch or 'output_directory' in settings_patch:
            _mark_combined_stale(project)
        return _copy(_save_unlocked(project))


def update_page(project_id: str, page_id: str, spoken_text: str) -> dict:
    text = str(spoken_text or '').strip()
    if not text:
        raise ValueError('Spoken text cannot be empty')
    if len(text) > 10000:
        raise ValueError('Spoken text is too long for one page')
    with _locked():
        project = _load_unlocked(project_id)
        _require_idle(project)
        page = next((p for p in project['pages'] if p['id'] == page_id), None)
        if page is None:
            raise FileNotFoundError('Unknown voice page')
        if page.get('spoken_text') != text:
            page['spoken_text'] = text
            page['status'] = 'stale' if page.get('audio_path') else 'pending'
            page['error'] = ''
            _mark_combined_stale(project)
        return _copy(_save_unlocked(project))


def _select_pages(project: dict, mode: str, page_ids) -> list[dict]:
    pages = [p for p in project['pages'] if (p.get('spoken_text') or '').strip()]
    by_id = {p['id']: p for p in pages}
    requested = [str(pid) for pid in (page_ids or [])]
    if mode == 'sample':
        if requested:
            if requested[0] not in by_id:
                raise ValueError('Unknown sample page')
            return [by_id[requested[0]]]
        return pages[:1]
    if mode == 'selected':
        if not requested:
            raise ValueError('Select at least one page to generate')
        missing = [pid for pid in requested if pid not in by_id]
        if missing:
            raise ValueError('One or more selected pages were not found')
        return [by_id[pid] for pid in dict.fromkeys(requested)]
    if mode == 'all':
        return [p for p in pages if p.get('status') != 'done']
    if mode == 'retry_failed':
        return [p for p in pages if p.get('status') == 'error']
    raise ValueError('Generation mode must be sample, selected, all, or retry_failed')


def prepare_job(project_id: str, mode: str, page_ids=None) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        _require_idle(project)
        if not project['pages']:
            raise ValueError('Import or paste a script before generating voice')
        selected = _select_pages(project, mode, page_ids)
        if not selected:
            if mode == 'all':
                raise ValueError('All pages are already generated; select pages to regenerate them')
            if mode == 'retry_failed':
                raise ValueError('There are no failed pages to retry')
            raise ValueError('No narration page is available to generate')
        for page in selected:
            page['status'] = 'queued'
            page['error'] = ''
        project['job'] = {
            **DEFAULT_JOB,
            'status': 'queued',
            'mode': mode,
            'page_ids': [p['id'] for p in selected],
            'total': len(selected),
            'stage': 'Queued',
            'started_at': _now(),
            'heartbeat_at': _now(),
        }
        return _copy(_save_unlocked(project))


def prepare_resume(project_id: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        job = project['job']
        if job.get('status') in ACTIVE_JOB_STATUSES:
            raise ValueError('Voice generation is already running')
        if job.get('status') not in ('paused', 'error', 'cancelled'):
            raise ValueError('There is no paused or interrupted generation to resume')
        by_id = {p['id']: p for p in project['pages']}
        remaining = [by_id[pid] for pid in job.get('page_ids') or []
                     if pid in by_id and by_id[pid].get('status') != 'done']
        if not remaining:
            raise ValueError('Nothing remains in that generation; use Retry failed or select pages')
        for page in remaining:
            page['status'] = 'queued'
            page['error'] = ''
        job.update({
            'status': 'queued',
            'current_page_id': None,
            'completed': max(0, int(job.get('total') or len(remaining)) - len(remaining)),
            'failed': 0,
            'stage': 'Resuming',
            'error': '',
            'combined_error': '',
            'pause_requested': False,
            'cancel_requested': False,
            'finished_at': None,
            'heartbeat_at': _now(),
        })
        project['job'] = job
        return _copy(_save_unlocked(project))


def request_pause(project_id: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        job = project['job']
        if job.get('status') not in ACTIVE_JOB_STATUSES:
            raise ValueError('Voice generation is not running')
        if not job.get('cancel_requested'):
            job['pause_requested'] = True
            job['status'] = 'pausing'
            job['stage'] = 'Pausing after the current page'
        return _copy(_save_unlocked(project))


def request_cancel(project_id: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        job = project['job']
        if job.get('status') not in ACTIVE_JOB_STATUSES:
            raise ValueError('Voice generation is not running')
        job['cancel_requested'] = True
        job['pause_requested'] = False
        job['status'] = 'cancelling'
        job['stage'] = 'Cancelling'
        return _copy(_save_unlocked(project))


def _reset_unfinished(project: dict, *, keep_queued: bool = False) -> None:
    job_ids = set(project['job'].get('page_ids') or [])
    for page in project['pages']:
        if page['id'] not in job_ids:
            continue
        if page.get('status') == 'running' or (page.get('status') == 'queued' and not keep_queued):
            page['status'] = 'queued' if keep_queued else ('stale' if page.get('audio_path') else 'pending')


def finalize_pause(project_id: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        if project['job'].get('status') not in ACTIVE_JOB_STATUSES:
            return _copy(project)
        _reset_unfinished(project, keep_queued=True)
        project['job'].update({
            'status': 'paused', 'current_page_id': None, 'stage': 'Paused',
            'pause_requested': False, 'heartbeat_at': _now(),
        })
        return _copy(_save_unlocked(project))


def finalize_cancel(project_id: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        if project['job'].get('status') not in ACTIVE_JOB_STATUSES:
            return _copy(project)
        _reset_unfinished(project)
        project['job'].update({
            'status': 'cancelled', 'current_page_id': None, 'stage': 'Cancelled',
            'pause_requested': False, 'cancel_requested': False,
            'finished_at': _now(), 'heartbeat_at': _now(),
        })
        return _copy(_save_unlocked(project))


def fail_job(project_id: str, message: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        if project['job'].get('status') not in ACTIVE_JOB_STATUSES:
            return _copy(project)
        _reset_unfinished(project)
        project['job'].update({
            'status': 'error', 'current_page_id': None, 'stage': 'Failed',
            'error': str(message)[:2000], 'pause_requested': False,
            'cancel_requested': False, 'finished_at': _now(), 'heartbeat_at': _now(),
        })
        return _copy(_save_unlocked(project))


def touch_job(project_id: str) -> None:
    with _locked():
        project = _load_unlocked(project_id)
        if project['job'].get('status') in ACTIVE_JOB_STATUSES:
            project['job']['heartbeat_at'] = _now()
            _save_unlocked(project)


def record_device(project_id: str, device: str, device_name: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        project['job']['device'] = str(device or '')
        project['job']['device_name'] = str(device_name or '')
        return _copy(_save_unlocked(project))


def set_current_page(project_id: str, page_id: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        job = project['job']
        if job.get('pause_requested'):
            return finalize_pause(project_id)
        if job.get('cancel_requested'):
            return finalize_cancel(project_id)
        if job.get('status') not in ('queued', 'running'):
            return _copy(project)
        if page_id not in (job.get('page_ids') or []):
            raise ValueError('Page is not part of the active generation job')
        page = next((p for p in project['pages'] if p['id'] == page_id), None)
        if page is None:
            raise FileNotFoundError('Unknown voice page')
        page['status'] = 'running'
        page['error'] = ''
        page['attempts'] = int(page.get('attempts') or 0) + 1
        project['job'].update({
            'status': 'running', 'current_page_id': page_id,
            'stage': f"Generating page {page.get('page_number')}",
            'heartbeat_at': _now(),
        })
        return _copy(_save_unlocked(project))


def _refresh_job_counts(project: dict) -> None:
    by_id = {p['id']: p for p in project['pages']}
    job_pages = [by_id[pid] for pid in project['job'].get('page_ids') or [] if pid in by_id]
    project['job']['completed'] = sum(1 for p in job_pages if p.get('status') in ('done', 'error'))
    project['job']['failed'] = sum(1 for p in job_pages if p.get('status') == 'error')
    project['job']['heartbeat_at'] = _now()


def record_page_audio(project_id: str, page_id: str, path: Path, duration: float,
                      sample_rate: int, voice_description: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        if (project['job'].get('status') not in ACTIVE_JOB_STATUSES
                or page_id not in (project['job'].get('page_ids') or [])):
            return _copy(project)
        page = next((p for p in project['pages'] if p['id'] == page_id), None)
        if page is None:
            raise FileNotFoundError('Unknown voice page')
        page.update({
            'status': 'done', 'audio_path': str(path), 'audio_filename': path.name,
            'duration': float(duration), 'sample_rate': int(sample_rate), 'error': '',
            'generated_at': _now(), 'generated_voice_description': voice_description,
        })
        _mark_combined_stale(project)
        _refresh_job_counts(project)
        return _copy(_save_unlocked(project))


def record_page_error(project_id: str, page_id: str, message: str) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        if (project['job'].get('status') not in ACTIVE_JOB_STATUSES
                or page_id not in (project['job'].get('page_ids') or [])):
            return _copy(project)
        page = next((p for p in project['pages'] if p['id'] == page_id), None)
        if page is None:
            raise FileNotFoundError('Unknown voice page')
        page['status'] = 'error'
        page['error'] = str(message)[:2000]
        _refresh_job_counts(project)
        return _copy(_save_unlocked(project))


def finish_job(project_id: str, combined_error: str = '') -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        job = project['job']
        if job.get('cancel_requested'):
            _reset_unfinished(project)
            job.update({'status': 'cancelled', 'stage': 'Cancelled'})
        elif job.get('pause_requested'):
            _reset_unfinished(project, keep_queued=True)
            job.update({'status': 'paused', 'stage': 'Paused'})
        else:
            _refresh_job_counts(project)
            failed = int(job.get('failed') or 0)
            if failed:
                job.update({
                    'status': 'error', 'stage': f'Finished with {failed} failed page(s)',
                    'error': f'{failed} page(s) failed. Use Retry failed after fixing the cause.',
                })
            else:
                job.update({'status': 'done', 'stage': 'Done', 'error': ''})
        job.update({
            'current_page_id': None, 'combined_error': str(combined_error or '')[:2000],
            'pause_requested': False, 'cancel_requested': False,
            'finished_at': _now(), 'heartbeat_at': _now(),
        })
        return _copy(_save_unlocked(project))


def record_combined(project_id: str, path: Path, timing_path: Path,
                    total_duration: float, page_ids: list[str],
                    revision: float) -> dict:
    with _locked():
        project = _load_unlocked(project_id)
        if project.get('updated_at') != revision:
            return _copy(project)
        project['combined'] = {
            'audio_path': str(path), 'audio_filename': path.name,
            'timing_path': str(timing_path), 'timing_filename': timing_path.name,
            'total_duration': float(total_duration), 'page_ids': list(page_ids),
            'created_at': _now(), 'stale': False,
        }
        return _copy(_save_unlocked(project))


def _safe_stem(stem: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9._-]+', '-', str(stem or 'voice')).strip('.-')
    return cleaned or 'voice'


def reserve_output_path(directory, stem: str, suffix: str = '.wav') -> Path:
    """Atomically reserve a new output file; existing audio is never replaced."""
    folder = Path(_validate_output_directory(directory))
    stem = _safe_stem(stem)
    version = 1
    while True:
        name = f'{stem}{suffix}' if version == 1 else f'{stem}-voice-{version}{suffix}'
        path = folder / name
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            version += 1
            continue
        os.close(fd)
        return path


def reserve_output_pair(directory, stem: str) -> tuple[Path, Path]:
    """Reserve matching narration WAV + timing CSV names without overwriting."""
    folder = Path(_validate_output_directory(directory))
    stem = _safe_stem(stem)
    version = 1
    while True:
        candidate = stem if version == 1 else f'{stem}-{version}'
        wav_path = folder / f'{candidate}.wav'
        timing_path = folder / f'{candidate}.csv'
        try:
            fd = os.open(wav_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
        except FileExistsError:
            version += 1
            continue
        try:
            fd = os.open(timing_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
        except FileExistsError:
            wav_path.unlink(missing_ok=True)
            version += 1
            continue
        return wav_path, timing_path

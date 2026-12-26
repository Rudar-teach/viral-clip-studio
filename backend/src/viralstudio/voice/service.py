"""Voice job orchestration: worker process, combining, and Manga handoff."""
from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import config
from . import store
from .audio import concatenate_wavs, wav_info
from .synth import load_synthesizer

_processes: dict[str, subprocess.Popen] = {}
_processes_lock = threading.Lock()


def _voice_python() -> str:
    configured = os.environ.get('VIRALSTUDIO_VOICE_PYTHON', '').strip()
    if configured:
        return configured
    candidates = [
        config.REPO / 'backend' / '.venv-voice' / 'Scripts' / 'python.exe',
        config.REPO / 'backend' / '.venv-voice' / 'bin' / 'python',
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return sys.executable


def _alive_process(project_id: str) -> subprocess.Popen | None:
    with _processes_lock:
        process = _processes.get(project_id)
        if process is not None and process.poll() is not None:
            _processes.pop(project_id, None)
            return None
        return process


def _launch(project_id: str, prefer_cpu: bool = False) -> dict:
    if os.environ.get('VIRALSTUDIO_VOICE_SYNC') == '1':
        return run_job(project_id, prefer_cpu=prefer_cpu)
    if _alive_process(project_id) is not None:
        raise RuntimeError('Voice worker is already running for this project')
    log_dir = store.root() / project_id
    log_dir.mkdir(parents=True, exist_ok=True)
    log = open(log_dir / 'worker.log', 'ab')
    env = dict(os.environ)
    # Transformers must not import the unrelated TensorFlow install: its
    # protobuf requirement conflicts with descript-audiotools in this venv.
    env.setdefault('USE_TF', '0')
    env.setdefault('TRANSFORMERS_NO_TF', '1')
    env.setdefault('TF_CPP_MIN_LOG_LEVEL', '3')
    backend_src = str(config.REPO / 'backend' / 'src')
    env['PYTHONPATH'] = backend_src + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    command = [_voice_python(), '-m', 'viralstudio.voice.worker', '--project-id', project_id]
    if prefer_cpu:
        command.append('--cpu')
    try:
        process = subprocess.Popen(
            command,
            cwd=str(config.REPO / 'backend'), env=env, stdout=log, stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
    finally:
        log.close()
    with _processes_lock:
        _processes[project_id] = process
    return store.get_project(project_id)


def start_job(project_id: str, mode: str, page_ids=None, prefer_cpu: bool = False) -> dict:
    store.prepare_job(project_id, mode, page_ids)
    try:
        return _launch(project_id, prefer_cpu=prefer_cpu)
    except Exception as exc:
        store.fail_job(project_id, f'Could not start the local voice worker: {exc}')
        raise RuntimeError(f'Could not start the local voice worker: {exc}') from exc


def resume_job(project_id: str, prefer_cpu: bool = False) -> dict:
    store.prepare_resume(project_id)
    try:
        return _launch(project_id, prefer_cpu=prefer_cpu)
    except Exception as exc:
        store.fail_job(project_id, f'Could not resume the local voice worker: {exc}')
        raise RuntimeError(f'Could not resume the local voice worker: {exc}') from exc


def pause_job(project_id: str) -> dict:
    store.request_pause(project_id)
    if _alive_process(project_id) is None:
        return store.finalize_pause(project_id)
    return store.get_project(project_id)


def cancel_job(project_id: str) -> dict:
    store.request_cancel(project_id)
    process = _alive_process(project_id)
    if process is not None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        with _processes_lock:
            _processes.pop(project_id, None)
    return store.finalize_cancel(project_id)


def _log_tail(project_id: str) -> str:
    path = store.root() / project_id / 'worker.log'
    try:
        text = path.read_text(encoding='utf-8', errors='replace')[-2000:].strip()
    except OSError:
        return ''
    return text.splitlines()[-1] if text else ''


def refresh_status(project_id: str) -> dict:
    project = store.get_project(project_id)
    job = project.get('job') or {}
    if job.get('status') not in store.ACTIVE_JOB_STATUSES:
        return project
    with _processes_lock:
        process = _processes.get(project_id)
        exited = process is not None and process.poll() is not None
        if exited:
            _processes.pop(project_id, None)
    heartbeat = job.get('heartbeat_at') or job.get('started_at') or 0
    stale = time.time() - float(heartbeat) > 45
    if process is not None and not exited:
        return project
    if not exited and not stale:
        return project
    if job.get('pause_requested'):
        return store.finalize_pause(project_id)
    if job.get('cancel_requested'):
        return store.finalize_cancel(project_id)
    detail = _log_tail(project_id)
    message = 'The local voice worker stopped before finishing. Resume to continue with the remaining pages.'
    if detail:
        message += f' Last worker message: {detail}'
    return store.fail_job(project_id, message)


class _Heartbeat:
    def __init__(self, project_id: str):
        self.project_id = project_id
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self.stop.wait(5):
            try:
                store.touch_job(self.project_id)
            except Exception:
                pass

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=1)
        return False


def run_job(project_id: str, prefer_cpu: bool = False) -> dict:
    project = store.get_project(project_id)
    page_ids = list((project.get('job') or {}).get('page_ids') or [])
    with _Heartbeat(project_id):
        try:
            synthesizer = load_synthesizer(prefer_cpu=prefer_cpu)
        except Exception as exc:
            return store.fail_job(project_id, str(exc))
    store.record_device(project_id, getattr(synthesizer, 'device', ''),
                        getattr(synthesizer, 'device_name', ''))

    for page_id in page_ids:
        project = store.get_project(project_id)
        job = project.get('job') or {}
        if job.get('cancel_requested'):
            return store.finalize_cancel(project_id)
        if job.get('pause_requested'):
            return store.finalize_pause(project_id)
        page = next((p for p in project['pages'] if p['id'] == page_id), None)
        if page is None or page.get('status') == 'done':
            continue
        store.set_current_page(project_id, page_id)
        output = None
        try:
            settings = project['settings']
            output = store.reserve_output_path(
                settings['output_directory'], f"{int(page['page_number']):04d}", '.wav',
            )
            with _Heartbeat(project_id):
                synthesizer.generate(page['spoken_text'], settings['voice_description'], output)
            info = wav_info(output)
            if info['duration'] <= 0:
                raise RuntimeError('Generated audio has zero duration')
            store.record_page_audio(
                project_id, page_id, output, info['duration'], info['sample_rate'],
                settings['voice_description'],
            )
        except Exception as exc:
            if output is not None:
                output.unlink(missing_ok=True)
            store.record_page_error(project_id, page_id, str(exc))

    project = store.get_project(project_id)
    job = project.get('job') or {}
    if job.get('cancel_requested'):
        return store.finalize_cancel(project_id)
    if job.get('pause_requested'):
        return store.finalize_pause(project_id)
    combined_error = ''
    if project['pages'] and all(p.get('status') == 'done' for p in project['pages']):
        try:
            combine_project(project_id, _allow_active=True)
        except Exception as exc:
            combined_error = f'Page audio is ready, but combining failed: {exc}'
    return store.finish_job(project_id, combined_error=combined_error)


def combine_project(project_id: str, force: bool = False, *, _allow_active: bool = False) -> dict:
    project = store.get_project(project_id)
    if (not _allow_active
            and (project.get('job') or {}).get('status') in store.ACTIVE_JOB_STATUSES):
        raise ValueError('Wait for generation to finish before combining narration')
    pages = sorted(project['pages'], key=lambda p: p['page_number'])
    if not pages:
        raise ValueError('Import or paste a script before combining narration')
    incomplete = [str(p['page_number']) for p in pages
                  if p.get('status') != 'done' or not p.get('audio_path')]
    if incomplete:
        raise ValueError(f"Generate page(s) {', '.join(incomplete)} before combining narration")
    combined = project.get('combined') or {}
    if (not force and combined and not combined.get('stale')
            and Path(combined.get('audio_path') or '').exists()
            and Path(combined.get('timing_path') or '').exists()):
        return project
    inputs = [Path(p['audio_path']) for p in pages]
    missing = [p.name for p in inputs if not p.exists()]
    if missing:
        raise ValueError(f"Generated audio file is missing: {', '.join(missing)}")
    first, last = pages[0]['page_number'], pages[-1]['page_number']
    stem = f'narration-{int(first):04d}-{int(last):04d}' if len(pages) > 1 else f'narration-{int(first):04d}'
    wav_path, timing_path = store.reserve_output_pair(
        project['settings']['output_directory'], stem,
    )
    revision = project.get('updated_at')
    try:
        gap = float(project['settings'].get('gap_seconds', 0.35))
        timings = concatenate_wavs(inputs, wav_path, gap_seconds=gap)
        total = timings[-1]['end_seconds'] if timings else 0.0
        buffer = io.StringIO(newline='')
        writer = csv.writer(buffer)
        writer.writerow([
            'page_number', 'audio_file', 'start_seconds', 'end_seconds',
            'duration_seconds', 'spoken_text',
        ])
        for page, timing in zip(pages, timings):
            writer.writerow([
                page['page_number'], page.get('audio_filename') or '',
                f"{timing['start_seconds']:.3f}", f"{timing['end_seconds']:.3f}",
                f"{timing['duration_seconds']:.3f}", page.get('spoken_text', ''),
            ])
        tmp = timing_path.with_name(f'.{timing_path.name}.{os.getpid()}.tmp')
        tmp.write_text(buffer.getvalue(), encoding='utf-8-sig', newline='')
        tmp.replace(timing_path)
        return store.record_combined(
            project_id, wav_path, timing_path, total, [p['id'] for p in pages], revision,
        )
    except Exception:
        wav_path.unlink(missing_ok=True)
        timing_path.unlink(missing_ok=True)
        raise


def use_in_manga(project_id: str, manga_project_id: str) -> dict:
    if not manga_project_id:
        raise ValueError('Choose a Manga project first')
    project = combine_project(project_id)
    combined = project.get('combined') or {}
    path = Path(combined.get('audio_path') or '')
    if not path.exists():
        raise ValueError('Combined narration is missing; combine it again')
    from ..manga import store as manga_store
    data = path.read_bytes()
    if len(data) > manga_store.AUDIO_MAX_BYTES:
        raise ValueError('Combined narration is too large for a Manga audio asset')
    asset = manga_store.add_asset(
        manga_project_id, 'audio', path.name, 'audio/wav', data,
    )
    updated = manga_store.update_project(manga_project_id, {
        'settings': {'narration_asset_id': asset['id'], 'fit_to_audio': True},
    })
    return {'asset': asset, 'project': updated, 'combined': combined}

"""Authenticated /api/voice routes for local Hindi narration generation."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from . import service, store
from .hf_login import router as hf_login_router
from ..api.auth import require_auth
from ..api.limiter import limiter

router = APIRouter(prefix='/api/voice', tags=['voice'],
                   dependencies=[Depends(require_auth)])


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))


@router.get('/projects')
def list_projects() -> list:
    projects = store.list_projects()
    for summary in projects:
        if summary.get('job', {}).get('status') in store.ACTIVE_JOB_STATUSES:
            summary['job'] = service.refresh_status(summary['id']).get('job', summary['job'])
    return projects


@router.post('/projects')
def create_project(body: dict | None = None) -> dict:
    body = body or {}
    return _call(
        store.create_project,
        body.get('title', ''), body.get('script', ''),
        body.get('voice_description'), body.get('gap_seconds', 0.35),
        body.get('output_directory'),
    )


@router.get('/projects/{project_id}')
def get_project(project_id: str) -> dict:
    return _call(service.refresh_status, project_id)


@router.patch('/projects/{project_id}')
def update_project(project_id: str, body: dict) -> dict:
    return _call(store.update_project, project_id, body or {})


@router.delete('/projects/{project_id}')
def delete_project(project_id: str) -> dict:
    return _call(store.delete_project, project_id)


@router.patch('/projects/{project_id}/pages/{page_id}')
def update_page(project_id: str, page_id: str, body: dict) -> dict:
    return _call(store.update_page, project_id, page_id, (body or {}).get('spoken_text', ''))


@limiter.limit('60/hour')
@router.post('/projects/{project_id}/generate')
def generate(request: Request, project_id: str, body: dict | None = None) -> dict:
    body = body or {}
    return _call(service.start_job, project_id, body.get('mode', 'sample'),
                 body.get('page_ids'), bool(body.get('prefer_cpu')))


@router.post('/projects/{project_id}/pause')
def pause(project_id: str) -> dict:
    return _call(service.pause_job, project_id)


@limiter.limit('60/hour')
@router.post('/projects/{project_id}/resume')
def resume(request: Request, project_id: str, body: dict | None = None) -> dict:
    return _call(service.resume_job, project_id, bool((body or {}).get('prefer_cpu')))


@router.post('/projects/{project_id}/cancel')
def cancel(project_id: str) -> dict:
    return _call(service.cancel_job, project_id)


@limiter.limit('60/hour')
@router.post('/projects/{project_id}/retry-failed')
def retry_failed(request: Request, project_id: str) -> dict:
    return _call(service.start_job, project_id, 'retry_failed')


@router.post('/projects/{project_id}/combine')
def combine(project_id: str, body: dict | None = None) -> dict:
    return _call(service.combine_project, project_id, bool((body or {}).get('force')))


@router.post('/projects/{project_id}/use-in-manga')
def use_in_manga(project_id: str, body: dict | None = None) -> dict:
    return _call(service.use_in_manga, project_id, (body or {}).get('manga_project_id', ''))


def _file(path_value, filename, media_type: str) -> FileResponse:
    path = Path(path_value or '')
    if not path.exists() or not path.is_file():
        raise HTTPException(404, 'Generated file is missing')
    return FileResponse(path, media_type=media_type, filename=filename or path.name)


@router.get('/projects/{project_id}/pages/{page_id}/audio')
def page_audio(project_id: str, page_id: str) -> FileResponse:
    project = _call(store.get_project, project_id)
    page = next((p for p in project['pages'] if p['id'] == page_id), None)
    if page is None:
        raise HTTPException(404, 'Unknown voice page')
    return _file(page.get('audio_path'), page.get('audio_filename'), 'audio/wav')


@router.get('/projects/{project_id}/combined/audio')
def combined_audio(project_id: str) -> FileResponse:
    project = _call(store.get_project, project_id)
    combined = project.get('combined') or {}
    return _file(combined.get('audio_path'), combined.get('audio_filename'), 'audio/wav')


@router.get('/projects/{project_id}/combined/timing')
def combined_timing(project_id: str) -> FileResponse:
    project = _call(store.get_project, project_id)
    combined = project.get('combined') or {}
    return _file(combined.get('timing_path'), combined.get('timing_filename'), 'text/csv')

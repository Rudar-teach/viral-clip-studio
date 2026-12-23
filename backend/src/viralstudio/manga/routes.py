'''Authenticated /api/manga routes. The Shorts routes stay untouched.'''
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from . import render as manga_render
from . import store
from ..api.auth import require_auth
from ..api.limiter import limiter

router = APIRouter(prefix='/api/manga', tags=['manga'],
                   dependencies=[Depends(require_auth)])


def _project_or_404(project_id: str) -> dict:
    try:
        return store.get_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, 'Unknown manga project')
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get('/projects')
def list_projects() -> list:
    return store.list_projects()


@router.post('/projects')
def create_project(body: dict | None = None) -> dict:
    return store.create_project((body or {}).get('title', ''))


@router.get('/projects/{project_id}')
def get_project(project_id: str) -> dict:
    return _project_or_404(project_id)


@router.patch('/projects/{project_id}')
def update_project(project_id: str, body: dict) -> dict:
    _project_or_404(project_id)
    try:
        return store.update_project(project_id, body or {})
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete('/projects/{project_id}')
def delete_project(project_id: str) -> dict:
    try:
        store.delete_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, 'Unknown manga project')
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {'ok': True}


@router.post('/projects/{project_id}/assets')
async def upload_asset(project_id: str, kind: str = Form(...),
                       file: UploadFile = File(...)) -> dict:
    _project_or_404(project_id)
    if kind not in ('image', 'audio'):
        raise HTTPException(400, 'Asset kind must be image or audio')
    limit = store.IMAGE_MAX_BYTES if kind == 'image' else store.AUDIO_MAX_BYTES
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f'{kind.capitalize()} file is too large')
    try:
        asset = store.add_asset(project_id, kind, file.filename or '',
                                file.content_type or '', data)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {'asset': asset, 'project': store.get_project(project_id)}


@router.delete('/projects/{project_id}/assets/{asset_id}')
def delete_asset(project_id: str, asset_id: str) -> dict:
    _project_or_404(project_id)
    try:
        return store.delete_asset(project_id, asset_id)
    except FileNotFoundError:
        raise HTTPException(404, 'Unknown asset')


@router.get('/projects/{project_id}/assets/{asset_id}/file')
def asset_file(project_id: str, asset_id: str) -> FileResponse:
    project = _project_or_404(project_id)
    asset = next((a for a in project['assets'] if a['id'] == asset_id), None)
    if not asset:
        raise HTTPException(404, 'Unknown asset')
    path = store.asset_path(project, asset_id)
    if not path.exists():
        raise HTTPException(404, 'Asset file is missing')
    return FileResponse(path, media_type=asset.get('content_type') or 'application/octet-stream')


@limiter.limit('10/hour')
@router.post('/projects/{project_id}/render')
def start_render(request: Request, project_id: str) -> dict:
    _project_or_404(project_id)
    try:
        return {'render': manga_render.start_render(project_id)}
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.get('/projects/{project_id}/render')
def render_status(project_id: str) -> dict:
    _project_or_404(project_id)
    return {'render': manga_render.get_render_status(project_id)}


@router.get('/projects/{project_id}/output')
def output_file(project_id: str) -> FileResponse:
    project = _project_or_404(project_id)
    path = store.output_path(project_id)
    if not path.exists():
        raise HTTPException(404, 'No rendered video yet')
    filename = (project.get('title') or 'manga-recap').strip().replace('/', '-') + '.mp4'
    return FileResponse(path, media_type='video/mp4', filename=filename)


@router.get('/save-locations')
def save_locations(path: str | None = None) -> dict:
    try:
        return store.list_save_location(path)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post('/projects/{project_id}/save-output')
def save_output(project_id: str, body: dict | None = None) -> dict:
    _project_or_404(project_id)
    try:
        return store.save_output_copy(
            project_id,
            (body or {}).get('directory', ''),
            (body or {}).get('filename', ''),
        )
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get('/projects/{project_id}/poster')
def poster_file(project_id: str) -> FileResponse:
    _project_or_404(project_id)
    path = store.poster_path(project_id)
    if not path.exists():
        raise HTTPException(404, 'No poster yet')
    return FileResponse(path, media_type='image/jpeg')

"""Authenticated /api/image-gen routes (local ComfyUI only)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from . import comfy, service, store, workflows
from ..api.auth import require_auth
from ..api.limiter import limiter

router = APIRouter(prefix='/api/image-gen', tags=['image-gen'],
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


@router.get('/status')
def get_status() -> dict:
    local = comfy.status()
    state = service.status()
    return {
        'comfy': local,
        'state': state,
        'reference_requirements': workflows.IP_ADAPTER_REQUIREMENTS,
    }


@router.patch('/settings')
def update_settings(body: dict) -> dict:
    return _call(store.set_settings, body or {})


@router.post('/references')
async def add_reference(request: Request) -> dict:
    """Accept raw PNG/JPEG bytes or multipart form upload; copy, never modify."""
    content_type = request.headers.get('content-type', '')
    if 'multipart/form-data' in content_type:
        form = await request.form()
        upload = form.get('file')
        if upload is None:
            raise HTTPException(400, 'Missing file field')
        data = await upload.read()
        name = getattr(upload, 'filename', '') or 'reference.png'
    else:
        data = await request.body()
        name = request.query_params.get('name') or 'reference.png'
    return {'reference': _call(store.add_reference, name, data), 'state': store.load()}


@router.delete('/references/{ref_id}')
def delete_reference(ref_id: str) -> dict:
    return {'state': _call(store.remove_reference, ref_id)}


@router.get('/references/{ref_id}/file')
def reference_file(ref_id: str) -> FileResponse:
    ref = next((r for r in store.load()['reference_images'] if r['id'] == ref_id), None)
    if not ref:
        raise HTTPException(404, 'Unknown reference image')
    path = Path(ref['path'])
    if not path.exists():
        raise HTTPException(404, 'Reference file is missing')
    return FileResponse(path, media_type='image/png')


@router.post('/batch')
def create_batch(body: dict) -> dict:
    body = body or {}
    return _call(
        store.create_batch,
        body.get('items') or body.get('prompts') or [],
        body.get('output_directory'),
        body.get('preset'),
        body.get('reference_mode'),
        body.get('reference_ids'),
    )


@router.delete('/batch')
def clear_batch() -> dict:
    return {'state': _call(store.clear_batch)}


@router.post('/generate')
def generate(body: dict | None = None) -> dict:
    return {'state': _call(service.start_job, bool((body or {}).get('resume')))}


@router.post('/cancel')
def cancel() -> dict:
    return {'state': service.cancel_job()}


@router.post('/pages/{page_number}/retry')
def retry_page(page_number: int) -> dict:
    return {'state': _call(store.retry_page, page_number)}


@router.get('/pages/{page_number}/image')
def page_image(page_number: int) -> FileResponse:
    item = _call(store.get_item, page_number)
    path = Path(item.get('path') or '')
    if not path.exists():
        raise HTTPException(404, 'Generated PNG is missing')
    return FileResponse(path, media_type='image/png', filename=path.name)


@router.post('/pages/{page_number}/use-in-manga')
def use_in_manga(page_number: int, body: dict | None = None) -> dict:
    """Import one panel by page number without touching narration/timing.

    An occupied slot requires explicit replace=true.
    """
    body = body or {}
    item = _call(store.get_item, page_number)
    path = Path(item.get('path') or '')
    if not path.exists():
        raise HTTPException(404, 'Generated PNG is missing')
    manga_project_id = str(body.get('manga_project_id') or '')
    if not manga_project_id:
        raise HTTPException(400, 'Choose a Manga project first')
    from ..manga import store as manga_store

    project = manga_store.get_project(manga_project_id)
    # Match existing manga scenes by caption containing the page number marker,
    # or by the imported asset filename used by earlier imports.
    marker = f'Page {int(page_number):04d}'
    index = next((i for i, s in enumerate(project.get('scenes') or [])
                  if marker in (s.get('caption') or '')), None)
    if index is None:
        index = next((i for i, s in enumerate(project.get('scenes') or [])
                      if (s.get('page_number') == int(page_number))), None)
    occupied = index is not None
    if occupied and not body.get('replace'):
        raise HTTPException(409, f'Manga slot for page {int(page_number):04d} is occupied; '
                                 'pass replace=true to replace it')

    data = path.read_bytes()
    if len(data) > manga_store.IMAGE_MAX_BYTES:
        raise HTTPException(413, 'Panel is too large for a Manga image asset')
    asset = manga_store.add_asset(
        manga_project_id, 'image', path.name, 'image/png', data,
    )
    scenes = [dict(s) for s in (project.get('scenes') or [])]
    new_scene = {
        'asset_id': asset['id'], 'duration': 4.0, 'motion': 'none',
        'caption': marker, 'transition': 'fade',
        'page_number': int(page_number),
    }
    if occupied:
        scenes[index] = {**scenes[index], **new_scene}
    else:
        scenes.append(new_scene)
        scenes.sort(key=lambda s: (s.get('page_number', 99999), s.get('id', '')))
    updated = manga_store.update_project(manga_project_id, {'scenes': scenes})
    state = store.load()
    state['manga_imports'][f'{int(page_number):04d}'] = {
        'manga_project_id': manga_project_id, 'asset_id': asset['id'],
        'scene_caption': marker, 'replaced': occupied, 'updated_at': store._now(),
    }
    store.save(state)
    return {'asset': asset, 'project': updated, 'replaced': occupied}

"""Unit tests for local ComfyUI integration, durable batches and Manga import."""
from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from viralstudio.image_gen import comfy, routes as image_routes, service, store, workflows  # noqa: E402
from viralstudio.manga import store as manga_store  # noqa: E402


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (struct.pack('>I', len(data)) + kind + data
            + struct.pack('>I', zlib.crc32(kind + data)))


def _png(width: int, height: int) -> bytes:
    """A real, ffprobe-readable 9:16 PNG."""
    return (b'\x89PNG\r\n\x1a\n'
            + _chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))
            + _chunk(b'IDAT', zlib.compress(b'\x00' * 4096))
            + _chunk(b'IEND', b''))


@pytest.fixture
def image_env(tmp_path, monkeypatch):
    monkeypatch.setenv('VIRALSTUDIO_DATA', str(tmp_path / 'data'))
    yield tmp_path


def test_status_reports_official_requirements_and_no_auto_install(image_env, monkeypatch):
    monkeypatch.setattr(comfy, '_find_comfy_root', lambda: None)
    monkeypatch.setattr(comfy, 'list_checkpoints', lambda root: [])
    monkeypatch.setattr(comfy, '_nvidia_free_vram_gb', lambda: None)
    monkeypatch.setattr(comfy, '_gpu_name', lambda: '')

    def unavailable(*args, **kwargs):
        raise OSError('ComfyUI unavailable in test')

    monkeypatch.setattr(comfy, '_http_json', unavailable)
    monkeypatch.setattr(comfy.socket, 'create_connection', unavailable)
    status = comfy.status()
    assert status['comfy_url'] == 'http://127.0.0.1:8188'
    sdxl = status['setup_requirements']['sdxl_base_1_0']
    assert sdxl['size_bytes'] > 6_000_000_000
    assert 'CreativeML Open RAIL++-M' in sdxl['license']
    assert 'huggingface.co' in sdxl['official_url']
    assert 'ComfyUI is not running' in ' '.join(status['blockers'])


def test_text_to_image_workflow_is_9_16_without_captions():
    graph = workflows.text_to_image('sdxl_576x1024', 'sd_xl_base_1.0.safetensors',
                                    'A quiet corridor', 42, 7)
    assert graph['4']['inputs']['width'] == 576
    assert graph['4']['inputs']['height'] == 1024
    assert graph['1']['inputs']['ckpt_name'] == 'sd_xl_base_1.0.safetensors'
    assert graph['2']['inputs']['text'] == 'A quiet corridor'
    assert 'caption' in graph['3']['inputs']['text'].lower()
    assert graph['5']['inputs']['seed'] == 42


def test_reference_workflow_actually_conditions_on_image():
    graph = workflows.ip_adapter_reference('sdxl_576x1024', 'sd_xl_base_1.0.safetensors',
                                           'Aarav and Maya in a corridor', 42, 7,
                                           'aarav.png')
    assert graph['8']['class_type'] == 'LoadImage'
    assert graph['8']['inputs']['image'] == 'aarav.png'
    assert graph['10']['class_type'] == 'IPAdapter'
    assert graph['10']['inputs']['image'] == ['8', 0]
    assert graph['5']['inputs']['model'] == ['10', 0]
    assert 'aarav.png' not in graph['2']['inputs']['text']


def test_resolve_checkpoint_reports_download_details():
    with pytest.raises(ValueError) as err:
        workflows.resolve_checkpoint('sdxl_576x1024', [])
    msg = str(err.value)
    assert 'sd_xl_base_1.0.safetensors' in msg
    assert '6.46 GiB' in msg
    assert 'CreativeML Open RAIL++-M' in msg


def test_batch_rejects_duplicates_and_never_overwrites(image_env):
    out = image_env / 'panels'
    out.mkdir()
    (out / '0002.png').write_bytes(_png(576, 1024))
    res = store.create_batch([
        {'page_number': '0001', 'prompt': 'First scene'},
        {'page_number': 2, 'prompt': 'Existing scene'},
    ], output_directory=str(out))
    state = res['state']
    assert res['added'] == 1
    by_page = {it['page_number']: it for it in state['items']}
    assert by_page[1]['status'] == 'pending'
    assert by_page[2]['status'] == 'done'
    assert by_page[2]['source'] == 'existing'
    with pytest.raises(ValueError, match='Duplicate page number'):
        store.create_batch([
            {'page_number': 1, 'prompt': 'A'},
            {'page_number': '0001', 'prompt': 'B'},
        ])
    with pytest.raises(ValueError, match='never overwritten'):
        store.retry_page(2)


def test_reference_copy_does_not_modify_source(image_env):
    original = image_env / 'aarav.png'
    data = _png(576, 1024)
    original.write_bytes(data)
    ref = store.add_reference(str(original), data)
    assert Path(ref['path']).read_bytes() == data
    assert original.read_bytes() == data
    assert ref['width'] == 576 and ref['height'] == 1024


class _FakeResponse:
    def __init__(self, data: dict):
        self._data = json.dumps(data).encode('utf-8')

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_service_generates_one_panel_and_imports_to_manga(image_env, monkeypatch):
    out = image_env / 'panels'
    out.mkdir()
    comfy_output = image_env / 'comfy_output'
    comfy_output.mkdir()
    store.create_batch([{'page_number': '0005', 'prompt': 'Maya and Aarav on a shuttle'}],
                       output_directory=str(out))
    fake_stats = {
        'devices': [{'type': 'cuda', 'name': 'NVIDIA GeForce RTX 4060 Laptop GPU',
                     'comfyui_path': str(image_env / 'ComfyUI')}],
        'system': {'comfyui_version': 'test'},
    }
    monkeypatch.setattr(comfy, '_find_comfy_root', lambda: image_env / 'ComfyUI')
    monkeypatch.setattr(comfy, '_http_json', lambda path, timeout=5.0: (
        fake_stats if path == '/system_stats' else
        {'input': {'required': {'ckpt_name': [['sd_xl_base_1.0.safetensors']]}}}
        if path == '/object_info/CheckpointLoaderSimple' else {}
    ))
    monkeypatch.setattr(comfy, '_nvidia_free_vram_gb', lambda: 8.0)
    monkeypatch.setattr(comfy, '_gpu_name', lambda: 'NVIDIA GeForce RTX 4060 Laptop GPU')

    def fake_post(path, payload, timeout=30.0):
        assert path == '/prompt'
        assert payload['prompt']['4']['inputs']['width'] == 576
        assert payload['prompt']['4']['inputs']['height'] == 1024
        (comfy_output / 'VS_out.png').write_bytes(_png(576, 1024))
        return {'prompt_id': 'abc123'}

    def fake_get(path, timeout=10.0):
        if path == '/history/abc123':
            return {'abc123': {'status': {'status_str': 'success', 'completed': True},
                               'outputs': {'7': {'images': [{'filename': 'VS_out.png'}]}}}}
        return {}

    monkeypatch.setattr(service, '_post', fake_post)
    monkeypatch.setattr(service, '_get', fake_get)
    monkeypatch.setattr(service, '_output_files', lambda: comfy_output)
    state = service.start_job()
    assert state['job']['status'] in ('queued', 'running')
    service._thread.join(timeout=10)
    state = store.load()
    assert state['job']['status'] == 'done'
    item = state['items'][0]
    assert item['status'] == 'done'
    assert item['width'] == 576 and item['height'] == 1024
    assert Path(item['path']).name == '0005.png'

    # Manga import preserves existing narration and timing.
    project = manga_store.create_project('Voice handoff test')
    audio_ref = {'id': 'aaaaaaaaaaaaaaaa', 'kind': 'audio', 'filename': 'narration.wav',
                 'stored_name': 'aaaaaaaaaaaaaaaa.wav', 'content_type': 'audio/wav',
                 'size': 100, 'created_at': 0, 'duration': 123.45}
    project['assets'].append(audio_ref)
    project['settings']['narration_asset_id'] = audio_ref['id']
    manga_store._save(project)
    result = image_routes.use_in_manga(5, {'manga_project_id': project['id']})
    assert result['replaced'] is False
    assert result['project']['settings']['narration_asset_id'] == audio_ref['id']
    assert len(result['project']['scenes']) == 1
    assert result['project']['scenes'][0]['page_number'] == 5
    # Occupied slot requires explicit replace.
    with pytest.raises(Exception) as err:
        image_routes.use_in_manga(5, {'manga_project_id': project['id']})
    assert getattr(err.value, 'status_code', None) == 409

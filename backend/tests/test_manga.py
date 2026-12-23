'''Unit tests for manga project storage and render helpers.'''
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from viralstudio import config
from viralstudio.manga import render, store


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA', tmp_path)
    return tmp_path


def _project_with_image():
    project = store.create_project('Chapter 1')
    project['assets'] = [{
        'id': 'img1', 'kind': 'image', 'filename': 'p1.png',
        'stored_name': 'img1.png', 'content_type': 'image/png',
        'size': 10, 'width': 800, 'height': 1200, 'duration': None,
    }]
    return store._save(project)


def test_create_and_update_sanitizes_scenes_and_settings(data_dir):
    project = _project_with_image()
    updated = store.update_project(project['id'], {
        'title': '  Chapter One  ',
        'scenes': [{'asset_id': 'img1', 'duration': 999, 'motion': 'bogus',
                    'caption': 'It begins.', 'focus_x': 4}],
        'settings': {'captions_mode': 'auto', 'narration_asset_id': 'img1',
                     'music_volume': 5, 'fps': 12, 'output_format': '16:9'},
    })
    assert updated['title'] == 'Chapter One'
    scene = updated['scenes'][0]
    assert scene['duration'] == 60.0
    assert scene['motion'] == 'none'
    assert scene['zoom_amount'] == 0.1
    assert scene['focus_x'] == 1.0
    assert updated['settings']['narration_asset_id'] is None
    assert updated['settings']['music_volume'] == 1.0
    assert updated['settings']['fps'] == 30
    assert updated['settings']['output_format'] == '16:9'
    updated = store.update_project(project['id'], {
        'settings': {'output_format': 'bogus'},
    })
    assert updated['settings']['output_format'] == '9:16'


def test_scene_must_reference_uploaded_image(data_dir):
    project = store.create_project()
    with pytest.raises(ValueError):
        store.update_project(project['id'], {'scenes': [{'asset_id': 'nope'}]})


def test_invalid_project_id_rejected(data_dir):
    with pytest.raises(ValueError):
        store.get_project('../outside')


def test_scaled_durations_fit_narration():
    scenes = [{'duration': 2}, {'duration': 3}]
    assert render.scaled_durations(scenes, 10) == [4.0, 6.0]
    assert render.scaled_durations(scenes, None) == [2.0, 3.0]


def test_manual_srt_uses_scene_timing(tmp_path):
    scenes = [{'caption': 'First panel'}, {'caption': ''}, {'caption': 'Last'}]
    out = render.manual_srt(scenes, [2.0, 3.0, 1.5], tmp_path / 'captions.srt')
    text = out.read_text(encoding='utf-8')
    assert '00:00:00,000 --> 00:00:02,000' in text
    assert '00:00:05,000 --> 00:00:06,500' in text
    assert 'First panel' in text and 'Last' in text


def test_legacy_scene_motion_defaults_to_none(data_dir):
    project = _project_with_image()
    path = store.project_dir(project['id']) / 'project.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    data['scenes'] = [
        {'id': 'a', 'asset_id': 'img1', 'duration': 2, 'motion': 'pan_left',
         'caption': '', 'transition': 'crossfade', 'focus_x': 0.5, 'focus_y': 0.5},
        {'id': 'b', 'asset_id': 'img1', 'duration': 2, 'motion': 'static',
         'zoom_amount': 0.2, 'caption': '', 'transition': 'bogus',
         'focus_x': 0.5, 'focus_y': 0.5},
        {'id': 'c', 'asset_id': 'img1', 'duration': 2},
    ]
    path.write_text(json.dumps(data), encoding='utf-8')
    loaded = store.get_project(project['id'])
    assert [s['motion'] for s in loaded['scenes']] == ['pan_left', 'none', 'none']
    assert [s['transition'] for s in loaded['scenes']] == ['crossfade', 'fade', 'fade']
    assert [s['zoom_amount'] for s in loaded['scenes']] == [0.1, 0.2, 0.1]
    assert loaded['scenes'][2]['focus_x'] == 0.5
    assert loaded['scenes'][2]['focus_y'] == 0.5
    assert loaded['settings']['output_format'] == '9:16'
    assert loaded['render']['cached_segments'] == 0
    assert loaded['render']['total_segments'] == 0


def test_scene_filter_zoom_and_pan_directions_and_focal_crop():
    asset = {'width': 1600, 'height': 1200}
    base = {'zoom_amount': 0.1, 'transition': 'fade',
            'focus_x': 0.75, 'focus_y': 0.25}
    zoom_in = render.scene_filter({**base, 'motion': 'zoom_in'}, 4.0, 30, asset)
    assert 'zoompan=' in zoom_in
    assert 's=1080x1920' in zoom_in
    assert "z='1+0.1000*((on/119)" in zoom_in
    assert '(3-2*(on/119))' in zoom_in
    assert 'crop=2160:3840:x=floor(0.539' in zoom_in
    # Transitions are applied between segments during final assembly, not
    # baked into cached panel segments.
    assert 'fade=t=' not in zoom_in
    zoom_out = render.scene_filter({**base, 'motion': 'zoom_out'}, 4.0, 30, asset)
    assert "z='1+0.1000*(1-((on/119)" in zoom_out
    pan_left = render.scene_filter({**base, 'motion': 'pan_left'}, 4.0, 30, asset)
    assert "z='1+0.1000':x=" in pan_left
    assert '0.1000*(0.5-((on/119)' in pan_left
    pan_right = render.scene_filter({**base, 'motion': 'pan_right'}, 4.0, 30, asset)
    assert '0.1000*(((on/119)' in pan_right and '-0.5)' in pan_right
    pan_up = render.scene_filter({**base, 'motion': 'pan_up'}, 4.0, 30, asset)
    assert ":y='min(max(ih*(" in pan_up
    assert '0.1000*(0.5-((on/119)' in pan_up
    pan_down = render.scene_filter({**base, 'motion': 'pan_down'}, 4.0, 30, asset)
    assert ":y='min(max(ih*(" in pan_down
    assert '0.1000*(((on/119)' in pan_down and '-0.5)' in pan_down
    none = render.scene_filter({**base, 'motion': 'none'}, 4.0, 30, asset)
    assert "z='1':x=" in none


def test_scaled_durations_are_exactly_proportional():
    scenes = [{'duration': 0.5}, {'duration': 9.5}]
    assert render.scaled_durations(scenes, 5) == [0.25, 4.75]


def test_frame_counts_preserve_cumulative_cuts():
    assert render.frame_counts([0.51, 0.51, 0.51], 30) == [15, 16, 15]
    counts = render.frame_counts([2.3456, 2.6544], 30)
    assert counts == [70, 80]
    assert abs(counts[0] / 30 - 2.3456) < 1 / 30


def test_transition_frame_counts_are_centred_on_cuts():
    scenes = [
        {'transition': 'fade'},
        {'transition': 'crossfade'},
        {'transition': 'none'},
        {'transition': 'slide_left'},
    ]
    # 0.5s at 30fps is 15 frames; short neighbours cap the transition.
    assert render.transition_frame_counts(scenes, [30, 30, 30, 30], 30) == [15, 0, 15]
    assert render.transition_frame_counts(scenes, [30, 9, 30, 30], 30) == [9, 0, 15]
    assert render.transition_frame_counts(scenes[:1], [30], 30) == []


def test_validate_project_rejects_invalid_timing_and_motion():
    project = {
        'assets': [{'id': 'img1', 'kind': 'image', 'width': 800, 'height': 1200}],
        'scenes': [{'asset_id': 'img1', 'duration': 0, 'motion': 'none',
                    'focus_x': 0.5, 'focus_y': 0.5, 'zoom_amount': 0.1}],
        'settings': dict(store.DEFAULT_SETTINGS),
    }
    with pytest.raises(ValueError, match='invalid duration'):
        render.validate_project(project)
    project['scenes'][0]['duration'] = 2
    project['scenes'][0]['motion'] = 'spin'
    with pytest.raises(ValueError, match='invalid motion'):
        render.validate_project(project)
    project['scenes'][0]['motion'] = 'pan_right'
    project['scenes'][0]['transition'] = 'spin'
    with pytest.raises(ValueError, match='invalid transition'):
        render.validate_project(project)


def test_scene_filter_uses_selected_output_format():
    asset = {'width': 1600, 'height': 1200}
    scene = {'motion': 'zoom_in', 'zoom_amount': 0.1, 'transition': 'none',
             'focus_x': 0.5, 'focus_y': 0.5}
    expected = {
        '9:16': (1080, 1920),
        '16:9': (1920, 1080),
        '1:1': (1080, 1080),
        '4:5': (1080, 1350),
    }
    for output_format, (width, height) in expected.items():
        vf = render.scene_filter(scene, 2.0, 30, asset,
                                 output_format=output_format)
        assert f's={width}x{height}' in vf
        assert f'scale={width * 2}:{height * 2}' in vf
    assert render.output_dimensions('bogus') == (1080, 1920)


def test_validate_project_rejects_invalid_output_format():
    project = {
        'assets': [{'id': 'img1', 'kind': 'image', 'width': 800, 'height': 1200}],
        'scenes': [{'asset_id': 'img1', 'duration': 2, 'motion': 'none',
                    'focus_x': 0.5, 'focus_y': 0.5, 'zoom_amount': 0.1}],
        'settings': {**store.DEFAULT_SETTINGS, 'output_format': '21:9'},
    }
    with pytest.raises(ValueError, match='Invalid output format'):
        render.validate_project(project)


def test_segment_cache_key_ignores_captions_but_tracks_framing():
    asset = {'id': 'img1', 'stored_name': 'img1.png', 'size': 10,
             'width': 800, 'height': 1200}
    scene = {'asset_id': 'img1', 'motion': 'zoom_in', 'zoom_amount': 0.1,
             'focus_x': 0.75, 'focus_y': 0.25, 'transition': 'fade',
             'caption': 'First'}
    key = render.segment_cache_key(scene, asset, 60, 30, '9:16')
    assert key == render.segment_cache_key(
        {**scene, 'caption': 'Changed'}, asset, 60, 30, '9:16')
    assert key == render.segment_cache_key(
        {**scene, 'transition': 'slide_left'}, asset, 60, 30, '9:16')
    assert key != render.segment_cache_key(
        {**scene, 'focus_x': 0.25}, asset, 60, 30, '9:16')
    assert key != render.segment_cache_key(scene, asset, 60, 30, '16:9')
    assert key != render.segment_cache_key(scene, asset, 61, 30, '9:16')


def test_render_reuses_cached_segments_until_shot_changes(data_dir, monkeypatch):
    project = _project_with_image()
    asset_file = store.asset_path(project, 'img1')
    asset_file.parent.mkdir(parents=True, exist_ok=True)
    asset_file.write_bytes(b'panel')
    project = store.update_project(project['id'], {
        'scenes': [{'asset_id': 'img1', 'duration': 1, 'motion': 'zoom_in',
                    'focus_x': 0.75}],
        'settings': {'captions_mode': 'none', 'fit_to_audio': False,
                     'fps': 24, 'output_format': '16:9'},
    })
    segment_calls = []

    def fake_segment(image, scene, duration, fps, out, asset=None,
                     frames=None, output_format='9:16'):
        segment_calls.append((frames, fps, output_format))
        out.write_bytes(b'cached-segment')

    def fake_run(cmd):
        Path(cmd[-1]).write_bytes(b'output')

    monkeypatch.setattr(render, '_render_segment', fake_segment)
    monkeypatch.setattr(render, '_run', fake_run)

    first = render.render_project(project['id'])
    assert (first['width'], first['height']) == (1920, 1080)
    assert first['cached_segments'] == 0
    assert first['total_segments'] == 1
    assert segment_calls == [(24, 24, '16:9')]

    second = render.render_project(project['id'])
    assert second['cached_segments'] == 1
    assert segment_calls == [(24, 24, '16:9')]

    store.update_project(project['id'], {
        'scenes': [{'asset_id': 'img1', 'duration': 1, 'motion': 'zoom_in',
                    'focus_x': 0.25}],
    })
    third = render.render_project(project['id'])
    assert third['cached_segments'] == 0
    assert len(segment_calls) == 2


def test_hardware_profile_bounds_workers_and_encoder_args(monkeypatch):
    monkeypatch.setattr(render, '_nvenc_available', lambda: True)
    gpu = render._hardware_profile()
    assert gpu['encoder'] == 'h264_nvenc'
    assert gpu['workers'] == 2
    assert gpu['chunk_size'] == 4
    assert 'h264_nvenc' in render._video_encoder_args(gpu['encoder'], final=True)

    monkeypatch.setattr(render, '_nvenc_available', lambda: False)
    cpu = render._hardware_profile()
    assert cpu['encoder'] == 'libx264'
    assert 1 <= cpu['workers'] <= 4
    assert cpu['chunk_size'] == cpu['workers'] * 2
    assert 'libx264' in render._video_encoder_args(cpu['encoder'])


def test_render_panels_in_bounded_parallel_chunks(data_dir, monkeypatch):
    project = _project_with_image()
    asset_file = store.asset_path(project, 'img1')
    asset_file.parent.mkdir(parents=True, exist_ok=True)
    asset_file.write_bytes(b'panel')
    project = store.update_project(project['id'], {
        'scenes': [{'asset_id': 'img1', 'duration': 1, 'motion': 'zoom_in',
                    'focus_x': focus} for focus in (0.2, 0.4, 0.6, 0.8)],
        'settings': {'captions_mode': 'none', 'fit_to_audio': False, 'fps': 24},
    })
    lock = threading.Lock()
    active = 0
    max_active = 0
    calls = 0

    def fake_segment(image, scene, duration, fps, out, asset=None,
                     frames=None, output_format='9:16'):
        nonlocal active, max_active, calls
        with lock:
            active += 1
            calls += 1
            max_active = max(max_active, active)
        try:
            time.sleep(0.05)
            out.write_bytes(b'segment')
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(render, '_render_segment', fake_segment)
    monkeypatch.setattr(render, '_run', lambda cmd: Path(cmd[-1]).write_bytes(b'output'))
    monkeypatch.setattr(render, '_hardware_profile', lambda: {
        'cpu_count': 8, 'encoder': 'h264_nvenc', 'workers': 2,
        'chunk_size': 2, 'threads': 4,
    })

    first = render.render_project(project['id'])
    assert first['cached_segments'] == 0
    assert first['total_segments'] == 4
    assert calls == 4
    assert max_active == 2

    second = render.render_project(project['id'])
    assert second['cached_segments'] == 4
    assert calls == 4


def test_render_final_assembly_uses_between_shot_transitions(data_dir, monkeypatch):
    project = _project_with_image()
    asset_file = store.asset_path(project, 'img1')
    asset_file.parent.mkdir(parents=True, exist_ok=True)
    asset_file.write_bytes(b'panel')
    project = store.update_project(project['id'], {
        'scenes': [
            {'asset_id': 'img1', 'duration': 1, 'motion': 'pan_left',
             'transition': 'fade'},
            {'asset_id': 'img1', 'duration': 1, 'motion': 'none',
             'transition': 'crossfade'},
            {'asset_id': 'img1', 'duration': 1, 'motion': 'pan_right',
             'transition': 'none'},
        ],
        'settings': {'captions_mode': 'none', 'fit_to_audio': False, 'fps': 30},
    })
    commands = []

    def fake_segment(image, scene, duration, fps, out, asset=None,
                     frames=None, output_format='9:16'):
        out.write_bytes(b'segment')

    def fake_run(cmd):
        commands.append(cmd)
        Path(cmd[-1]).write_bytes(b'output')

    monkeypatch.setattr(render, '_render_segment', fake_segment)
    monkeypatch.setattr(render, '_run', fake_run)

    result = render.render_project(project['id'])
    assert result['duration'] == 3
    assert result['cached_segments'] == 0
    assert result['total_segments'] == 3

    final = commands[0]
    filter_complex = final[final.index('-filter_complex') + 1]
    # Three segment inputs plus the generated silent-audio input.
    assert final.count('-i') == 4
    assert 'stop_duration=0.266667' in filter_complex
    assert 'start_duration=0.233333' in filter_complex
    assert ('xfade=transition=fade:duration=0.500000:offset=0.766667'
            in filter_complex)
    assert 'concat=n=2:v=1:a=0' in filter_complex
    assert '[3:a]atrim=0:3.000' in filter_complex


def test_save_location_lists_drives_and_folders(data_dir, tmp_path, monkeypatch):
    folder = tmp_path / 'chosen'
    child = folder / 'Videos'
    child.mkdir(parents=True)
    (folder / 'notes.txt').write_text('not a folder', encoding='utf-8')
    monkeypatch.setattr(store, 'save_drives', lambda: [
        {'path': 'C:/', 'label': 'C:', 'free_bytes': 123, 'total_bytes': 456},
        {'path': 'D:/', 'label': 'D:', 'free_bytes': 789, 'total_bytes': 1011},
    ])

    location = store.list_save_location(str(folder))

    assert location['directory'] == str(folder.resolve())
    assert location['parent'] == str(tmp_path.resolve())
    assert [drive['label'] for drive in location['drives']] == ['C:', 'D:']
    assert location['folders'] == [{'name': 'Videos', 'path': str(child.resolve())}]
    assert location['truncated'] is False
    with pytest.raises(ValueError, match='absolute'):
        store.list_save_location('relative/folder')
    with pytest.raises(ValueError, match='does not exist'):
        store.list_save_location(str(tmp_path / 'missing'))


def test_save_output_copy_uses_selected_folder_and_avoids_overwrite(data_dir, tmp_path):
    project = _project_with_image()
    output = store.output_path(project['id'])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b'video-bytes')
    destination = tmp_path / 'D-drive' / 'Videos'
    destination.mkdir(parents=True)
    (destination / 'Chapter- 1.mp4').write_bytes(b'old video')

    saved = store.save_output_copy(project['id'], str(destination), 'Chapter: 1')
    second = store.save_output_copy(project['id'], str(destination), 'Chapter: 1')

    assert saved['filename'] == 'Chapter- 1 (1).mp4'
    assert saved['directory'] == str(destination.resolve())
    assert saved['size'] == len(b'video-bytes')
    assert Path(saved['path']).read_bytes() == b'video-bytes'
    assert second['filename'] == 'Chapter- 1 (2).mp4'
    with pytest.raises(ValueError, match='absolute'):
        store.save_output_copy(project['id'], 'relative/folder', 'video.mp4')

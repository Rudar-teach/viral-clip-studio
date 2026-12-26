"""Tests for local Hindi voice generation."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from viralstudio import config
from viralstudio.manga import store as manga_store
from viralstudio.voice import service, store
from viralstudio.voice.synth import split_chunks
from viralstudio.voice.text import clean_spoken_text, parse_script


@pytest.fixture()
def voice_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA', tmp_path / 'data')
    monkeypatch.setenv('VIRALSTUDIO_VOICE_FAKE', '1')
    monkeypatch.setenv('VIRALSTUDIO_VOICE_SYNC', '1')
    output = tmp_path / 'audio'
    output.mkdir()
    return output


def test_parse_script_markers_and_cleaning():
    script = (
        '# Page 1\n'
        '[00:01] Narrator: **आरव** ने दरवाज़ा खोला। 0001.png\n\n'
        'Page 2: Maya: Phir woh bola, chalo!\n'
        '003.png - तीसरा पेज।\n'
    )
    pages = parse_script(script)
    assert [page.page_number for page in pages] == [1, 2, 3]
    assert pages[0].spoken_text == 'आरव ने दरवाज़ा खोला।'
    assert pages[1].spoken_text == 'Phir woh bola, chalo!'
    assert pages[2].spoken_text == 'तीसरा पेज।'
    blocks = parse_script('पहला ब्लॉक।\n\nदूसरा ब्लॉक।')
    assert [page.spoken_text for page in blocks] == ['पहला ब्लॉक।', 'दूसरा ब्लॉक।']
    assert clean_spoken_text('[00:02] Narrator: Hello **world**. scene.png') == 'Hello world.'


def test_parse_structured_manga_headers():
    script = (
        '# Every Time He Saves His Wife, the Universe Resets\n\n'
        '### PAGE 0001 | PART 1 | 0001.png | 00:00:00–00:00:07 (estimated)\n\n'
        '**Narrator:** “Aarav ne Maya ka haath pakad liya.”\n\n'
        '### PAGE 0574 | PART 1 | 0574.png | 03:52:42–03:53:07 (estimated)\n\n'
        '**Aarav:** “Toh Part 1 yahin khatam?”\n\n'
        '**Next:** PAGE 0575 | PART 1 | 0575.png | 03:53:07 se continue hoga.\n'
    )
    pages = parse_script(script)
    assert [page.page_number for page in pages] == [1, 574]
    assert pages[0].spoken_text == '“Aarav ne Maya ka haath pakad liya.”'
    assert pages[1].spoken_text == '“Toh Part 1 yahin khatam?”'
    for page in pages:
        assert 'PART 1' not in page.spoken_text
        assert '(estimated)' not in page.spoken_text
        assert '.png' not in page.spoken_text


def test_split_chunks_respects_limit():
    chunks = split_chunks('एक। ' * 80, max_chars=40)
    assert len(chunks) > 1
    assert all(len(chunk) <= 40 for chunk in chunks)


def test_reserve_output_path_never_overwrites(voice_env):
    existing = voice_env / '0001.wav'
    existing.write_bytes(b'old audio')
    reserved = store.reserve_output_path(voice_env, '0001', '.wav')
    assert reserved.name == '0001-voice-2.wav'
    assert existing.read_bytes() == b'old audio'
    assert reserved.exists()


def test_fake_generation_sample_all_combine_and_regenerate(voice_env):
    project = store.create_project(
        'Chapter',
        'Page 1\nपहला पेज।\n\nPage 2\nदूसरा पेज।',
        output_directory=str(voice_env),
    )
    sampled = service.start_job(project['id'], 'sample')
    assert sampled['job']['status'] == 'done'
    assert [page['status'] for page in sampled['pages']] == ['done', 'pending']

    completed = service.start_job(project['id'], 'all')
    assert [page['status'] for page in completed['pages']] == ['done', 'done']
    assert completed['job']['status'] == 'done'
    assert completed['job']['combined_error'] == ''
    assert completed['combined'] is not None
    with Path(completed['combined']['timing_path']).open(
        encoding='utf-8-sig', newline=''
    ) as handle:
        timing = list(csv.DictReader(handle))
    assert completed['combined']['timing_filename'].endswith('.csv')
    assert [row['page_number'] for row in timing] == ['1', '2']
    assert float(timing[1]['start_seconds']) > float(timing[0]['end_seconds'])
    assert completed['job']['device'] == 'test'

    old_path = Path(completed['pages'][0]['audio_path'])
    old_bytes = old_path.read_bytes()
    regenerated = service.start_job(
        project['id'], 'selected', [completed['pages'][0]['id']]
    )
    new_path = Path(regenerated['pages'][0]['audio_path'])
    assert new_path != old_path
    assert old_path.read_bytes() == old_bytes

    updated = store.update_page(
        project['id'], regenerated['pages'][0]['id'], 'बदला हुआ पहला पेज।'
    )
    assert updated['pages'][0]['status'] == 'stale'
    assert updated['combined']['stale'] is True


def test_pause_resume_and_cancel_states(voice_env):
    project = store.create_project(
        'Pause test', 'Page 1\nपहला पेज।', output_directory=str(voice_env)
    )
    prepared = store.prepare_job(project['id'], 'all')
    assert prepared['job']['status'] == 'queued'
    assert prepared['pages'][0]['status'] == 'queued'
    assert store.request_pause(project['id'])['job']['status'] == 'pausing'
    paused = store.finalize_pause(project['id'])
    assert paused['job']['status'] == 'paused'
    assert paused['pages'][0]['status'] == 'queued'
    assert store.prepare_resume(project['id'])['job']['status'] == 'queued'
    assert store.request_cancel(project['id'])['job']['status'] == 'cancelling'
    cancelled = store.finalize_cancel(project['id'])
    assert cancelled['job']['status'] == 'cancelled'
    assert cancelled['pages'][0]['status'] == 'pending'


def test_use_in_manga_sets_narration(voice_env, monkeypatch):
    monkeypatch.setattr(
        manga_store,
        '_probe',
        lambda path, kind: {'width': None, 'height': None, 'duration': 1.0},
    )
    voice = store.create_project(
        'Voice', 'Page 1\nपहला पेज।', output_directory=str(voice_env)
    )
    service.start_job(voice['id'], 'sample')
    manga = manga_store.create_project('Manga')
    result = service.use_in_manga(voice['id'], manga['id'])
    assert result['asset']['kind'] == 'audio'
    assert result['project']['settings']['narration_asset_id'] == result['asset']['id']
    assert result['project']['settings']['fit_to_audio'] is True


def test_invalid_voice_settings(voice_env):
    with pytest.raises(ValueError):
        store.create_project('Bad', 'Page 1\nText', output_directory='relative/path')
    with pytest.raises(ValueError):
        store.create_project(
            'Bad', 'Page 1\nText', gap_seconds=6, output_directory=str(voice_env)
        )

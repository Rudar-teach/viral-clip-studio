'''Render a manga project to an MP4 in the selected output format.

Each panel becomes a short segment (cover-crop + zoom/pan motion via
zoompan). Completed segments are kept in a per-project cache with a
manifest, so an interrupted render can resume without re-rendering
unchanged shots. Segments are then joined with the selected between-shot
transitions, narration and music are mixed, and captions are burned with
the SRT `subtitles` filter - the same reliable burn path the Shorts
pipeline uses.
'''
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import store
from ..pipeline import captions as caption_builder
from ..pipeline.audio import _bin
from ..pipeline.render import _subtitles_filter
from ..pipeline.transcribe import transcribe

OUTPUT_DIMENSIONS = {
    '9:16': (1080, 1920),
    '16:9': (1920, 1080),
    '1:1': (1080, 1080),
    '4:5': (1080, 1350),
}
OUT_W, OUT_H = OUTPUT_DIMENSIONS[store.DEFAULT_OUTPUT_FORMAT]


def output_dimensions(output_format: str | None) -> tuple[int, int]:
    return OUTPUT_DIMENSIONS.get(output_format or '', (OUT_W, OUT_H))


TRANSITION_SECONDS = 0.5
XFADE_TRANSITIONS = {
    # The editor's Fade is the old fade-through-black; Crossfade is a
    # direct dissolve between the two panels.
    'fade': 'fadeblack',
    'crossfade': 'fade',
    'fade_white': 'fadewhite',
    'slide_left': 'slideleft',
    'slide_right': 'slideright',
    'slide_up': 'slideup',
    'slide_down': 'slidedown',
    'zoom': 'zoomin',
}


def transition_type(scene: dict) -> str:
    transition = scene.get('transition', store.DEFAULT_TRANSITION)
    return transition if transition in store.TRANSITIONS else store.DEFAULT_TRANSITION


def transition_frame_counts(scenes: list[dict], counts: list[int], fps: int) -> list[int]:
    '''Frame counts for transitions centred on each cut.

    The incoming shot owns the transition. Final assembly adds cloned
    handles to both neighbours, so xfade overlap does not shorten the
    timeline or move captions and audio.
    '''
    max_frames = max(0, round(TRANSITION_SECONDS * fps))
    result: list[int] = []
    for i in range(max(0, len(scenes) - 1)):
        if transition_type(scenes[i + 1]) == 'none':
            result.append(0)
            continue
        frames = min(max_frames, counts[i], counts[i + 1])
        result.append(max(0, frames))
    return result


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or 'FFmpeg failed')[-3000:]
        raise RuntimeError(tail)


def scaled_durations(scenes: list[dict], target: float | None) -> list[float]:
    '''Shot durations on the narration timeline.

    Scaling is exactly proportional (no per-shot floor) so a cut set at a
    playhead timestamp stays where the editor put it; validate_project
    rejects shots too short to render instead of silently moving cuts.
    '''
    durations = [float(s.get('duration') or 4.0) for s in scenes]
    if not target or target <= 0 or not durations or sum(durations) <= 0:
        return durations
    factor = target / sum(durations)
    return [d * factor for d in durations]


def frame_counts(durations: list[float], fps: int) -> list[int]:
    '''Frames per shot from cumulative rounding, so cut times do not drift.

    Rounding each shot independently lets boundary error accumulate across
    shots; rounding cumulative start/end times keeps every cut within half
    a frame of its timeline position.
    '''
    counts: list[int] = []
    start = 0.0
    for duration in durations:
        end = start + duration
        counts.append(max(1, round(end * fps) - round(start * fps)))
        start = end
    return counts


def validate_project(project: dict) -> None:
    '''Re-validate persisted timing/motion before rendering.'''
    scenes = project.get('scenes') or []
    if not scenes:
        raise ValueError('Add at least one panel before rendering')
    assets = {a['id']: a for a in project.get('assets', [])}
    settings = {**store.DEFAULT_SETTINGS, **(project.get('settings') or {})}
    if settings.get('output_format') not in store.OUTPUT_FORMATS:
        raise ValueError(f"Invalid output format: {settings.get('output_format')!r}")
    fps = int(settings.get('fps') or 30)
    narration = assets.get(settings.get('narration_asset_id') or '')
    target = None
    if narration and settings.get('fit_to_audio'):
        target = float(narration.get('duration') or 0) or None
    durations = scaled_durations(scenes, target)
    for i, (scene, duration) in enumerate(zip(scenes, durations), start=1):
        asset = assets.get(scene.get('asset_id') or '')
        if not asset or asset.get('kind') != 'image':
            raise ValueError(f'Shot {i} does not reference an uploaded image')
        raw = scene.get('duration')
        if not isinstance(raw, (int, float)) or not (0 < float(raw) <= 60):
            raise ValueError(f'Shot {i} has an invalid duration: {raw!r}')
        if duration < 1.0 / fps:
            raise ValueError(f'Shot {i} is shorter than one frame at {fps} fps')
        if scene.get('motion') not in store.MOTIONS:
            raise ValueError(f'Shot {i} has an invalid motion: {scene.get("motion")!r}')
        if scene.get('transition', store.DEFAULT_TRANSITION) not in store.TRANSITIONS:
            raise ValueError(
                f'Shot {i} has an invalid transition: {scene.get("transition")!r}')
        for key in ('focus_x', 'focus_y'):
            value = scene.get(key, 0.5)
            if not isinstance(value, (int, float)) or not (0.0 <= float(value) <= 1.0):
                raise ValueError(f'Shot {i} has an invalid {key}: {value!r}')
        amount = scene.get('zoom_amount', store.DEFAULT_ZOOM_AMOUNT)
        if not isinstance(amount, (int, float)) or not (0.0 <= float(amount) <= 0.30):
            raise ValueError(f'Shot {i} has an invalid zoom amount: {amount!r}')


def _srt_ts(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def manual_srt(scenes: list[dict], durations: list[float], out_path: Path) -> Path | None:
    lines: list[str] = []
    cursor = 0.0
    index = 0
    for scene, duration in zip(scenes, durations):
        text = str(scene.get('caption') or '').strip().replace('{', '').replace('}', '')
        if text:
            index += 1
            lines += [str(index), f'{_srt_ts(cursor)} --> {_srt_ts(cursor + duration)}', text, '']
        cursor += duration
    if not lines:
        return None
    out_path.write_text('\n'.join(lines), encoding='utf-8')
    return out_path


_nvenc_cache: bool | None = None


def _nvenc_available() -> bool:
    '''Whether the bundled FFmpeg exposes NVIDIA H.264 encoding (probed once).'''
    global _nvenc_cache
    if _nvenc_cache is None:
        try:
            result = subprocess.run(
                [_bin('ffmpeg'), '-hide_banner', '-encoders'],
                capture_output=True, text=True, timeout=5, check=False)
            _nvenc_cache = 'h264_nvenc' in result.stdout
        except Exception:
            _nvenc_cache = False
    return _nvenc_cache


def _hardware_profile() -> dict:
    '''Bounded parallelism for panel rendering on this machine.

    NVENC gets two concurrent encodes (consumer GPUs cap encode sessions and
    the zoompan filter is still CPU work); CPU x264 gets at most four. Work
    is submitted in chunks of twice the worker count so a long project does
    not queue hundreds of FFmpeg processes or temporary files at once.
    '''
    cpu_count = os.cpu_count() or 2
    encoder = 'h264_nvenc' if _nvenc_available() else 'libx264'
    workers = 2 if encoder == 'h264_nvenc' else min(4, max(1, cpu_count // 2))
    return {
        'cpu_count': cpu_count,
        'encoder': encoder,
        'workers': workers,
        'chunk_size': workers * 2,
        'threads': max(1, cpu_count // workers),
    }


def _video_encoder_args(encoder: str, final: bool = False) -> list[str]:
    if encoder == 'h264_nvenc':
        return ['-c:v', 'h264_nvenc', '-preset', 'p5' if final else 'p4',
                '-cq', '20', '-b:v', '0', '-pix_fmt', 'yuv420p']
    return ['-c:v', 'libx264', '-preset', 'medium' if final else 'veryfast',
            '-crf', '20', '-pix_fmt', 'yuv420p']


def _base_crop(asset: dict | None, fx: float, fy: float,
               out_w: int = OUT_W, out_h: int = OUT_H) -> tuple[float, float, float, float]:
    '''Cover-crop window at zoom 1, mirroring cropWindow() in the frontend.

    Returns (ox, oy, fx_in_crop, fy_in_crop): the crop origin in normalized
    image coordinates (clamped so no blank area shows) and the focal point
    re-expressed inside that crop, which is what zoompan then zooms toward.
    '''
    width = float((asset or {}).get('width') or out_w)
    height = float((asset or {}).get('height') or out_h)
    aspect = width / height if height > 0 else out_w / out_h
    out_aspect = out_w / out_h
    if aspect > out_aspect:
        vw, vh = out_aspect / aspect, 1.0
    else:
        vw, vh = 1.0, aspect / out_aspect
    ox = min(max(fx - vw / 2, 0.0), 1.0 - vw)
    oy = min(max(fy - vh / 2, 0.0), 1.0 - vh)
    return ox, oy, (fx - ox) / vw, (fy - oy) / vh


def scene_filter(scene: dict, duration: float, fps: int, asset: dict | None = None,
                 frames: int | None = None,
                 output_format: str = store.DEFAULT_OUTPUT_FORMAT) -> str:
    frames = frames or max(1, round(duration * fps))
    den = max(frames - 1, 1)
    out_w, out_h = output_dimensions(output_format)
    motion = scene.get('motion') if scene.get('motion') in store.MOTIONS else 'none'
    amount = float(scene.get('zoom_amount', store.DEFAULT_ZOOM_AMOUNT))
    amount = min(max(amount, 0.0), 0.30)
    fx = min(max(float(scene.get('focus_x', 0.5)), 0.0), 1.0)
    fy = min(max(float(scene.get('focus_y', 0.5)), 0.0), 1.0)
    ox, oy, fxc, fyc = _base_crop(asset, fx, fy, out_w, out_h)
    # Smoothstep easing over the shot: e = p*p*(3-2p), p = on/den.
    ease = f'((on/{den})*(on/{den})*(3-2*(on/{den})))'
    offset_x = '0'
    offset_y = '0'
    if motion == 'zoom_in':
        z = f'1+{amount:.4f}*{ease}'
    elif motion == 'zoom_out':
        z = f'1+{amount:.4f}*(1-{ease})'
    elif motion.startswith('pan_'):
        # Hold the crop at the selected amount so the frame can travel.
        z = f'1+{amount:.4f}'
        if motion == 'pan_left':
            offset_x = f'{amount:.4f}*(0.5-{ease})'
        elif motion == 'pan_right':
            offset_x = f'{amount:.4f}*({ease}-0.5)'
        elif motion == 'pan_up':
            offset_y = f'{amount:.4f}*(0.5-{ease})'
        elif motion == 'pan_down':
            offset_y = f'{amount:.4f}*({ease}-0.5)'
    else:
        z = '1'
    # Pan offsets are visible-frame fractions; inside the base crop the
    # visible width is 1/zoom of the crop, hence offset/zoom.
    x = f'min(max(iw*({fxc:.6f}+({offset_x})/zoom)-iw/zoom/2,0),iw-iw/zoom)'
    y = f'min(max(ih*({fyc:.6f}+({offset_y})/zoom)-ih/zoom/2,0),ih-ih/zoom)'
    return (f'scale={out_w * 2}:{out_h * 2}:force_original_aspect_ratio=increase,'
            f'crop={out_w * 2}:{out_h * 2}:x=floor({ox:.6f}*iw):y=floor({oy:.6f}*ih),'
            f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={out_w}x{out_h}:fps={fps},"
            'setsar=1,format=yuv420p')


def _render_segment(image: Path, scene: dict, duration: float, fps: int, out: Path,
                    asset: dict | None = None, frames: int | None = None,
                    output_format: str = store.DEFAULT_OUTPUT_FORMAT) -> None:
    frames = frames or max(1, round(duration * fps))
    ffmpeg = _bin('ffmpeg')
    profile = _hardware_profile()

    def command(encoder: str) -> list[str]:
        return [ffmpeg, '-y', '-i', str(image),
                '-vf', scene_filter(scene, frames / fps, fps, asset,
                                    frames=frames, output_format=output_format),
                '-frames:v', str(frames), '-r', str(fps), '-an',
                *_video_encoder_args(encoder),
                '-threads', str(profile['threads']), str(out)]

    try:
        _run(command(profile['encoder']))
    except Exception:
        if profile['encoder'] != 'h264_nvenc':
            raise
        # Driver/session failure should not lose the render: retry on CPU.
        _run(command('libx264'))


def segment_cache_key(scene: dict, asset: dict | None, frames: int, fps: int,
                      output_format: str) -> str:
    '''Stable identity for one rendered shot segment.

    The key covers everything that can change the segment's pixels or
    timing. Captions, audio, and transitions are deliberately excluded:
    they are applied during final assembly, so editing them does not
    invalidate panels.
    '''
    motion = scene.get('motion') if scene.get('motion') in store.MOTIONS else 'none'
    payload = {
        # Version 2: transitions moved out of cached segments into final
        # assembly, and pan motions were added.
        'version': 2,
        'output_format': output_format,
        'fps': fps,
        'frames': frames,
        'scene': {
            'asset_id': scene.get('asset_id'),
            'motion': motion,
            'zoom_amount': float(scene.get('zoom_amount', store.DEFAULT_ZOOM_AMOUNT)),
            'focus_x': float(scene.get('focus_x', 0.5)),
            'focus_y': float(scene.get('focus_y', 0.5)),
        },
        'asset': {
            'id': (asset or {}).get('id'),
            'stored_name': (asset or {}).get('stored_name'),
            'size': (asset or {}).get('size'),
            'width': (asset or {}).get('width'),
            'height': (asset or {}).get('height'),
        },
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _load_segment_manifest(cache_dir: Path) -> dict:
    try:
        data = json.loads((cache_dir / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_segment_manifest(cache_dir: Path, manifest: dict) -> None:
    tmp = cache_dir / 'manifest.tmp'
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding='utf-8')
    tmp.replace(cache_dir / 'manifest.json')


def _cached_segment(cache_dir: Path, manifest: dict, key: str, frames: int,
                    fps: int, out_w: int, out_h: int) -> Path | None:
    entry = manifest.get(key)
    path = cache_dir / f'segment-{key}.mp4'
    if not isinstance(entry, dict) or not path.is_file():
        return None
    expected = {'frames': frames, 'fps': fps, 'width': out_w, 'height': out_h}
    if any(entry.get(name) != value for name, value in expected.items()):
        return None
    size = path.stat().st_size
    if size <= 0 or entry.get('size') != size:
        return None
    return path


def _record_cached_segment(cache_dir: Path, manifest: dict, key: str, path: Path,
                           frames: int, fps: int, out_w: int, out_h: int) -> None:
    manifest[key] = {
        'frames': frames,
        'fps': fps,
        'width': out_w,
        'height': out_h,
        'size': path.stat().st_size,
        'completed_at': time.time(),
    }
    _save_segment_manifest(cache_dir, manifest)


def render_project(project_id: str, progress=None) -> dict:
    def report(stage: str, pct: int) -> None:
        if progress:
            progress(stage, pct)

    project = store.get_project(project_id)
    validate_project(project)
    scenes = project.get('scenes') or []
    settings = {**store.DEFAULT_SETTINGS, **(project.get('settings') or {})}
    assets = {a['id']: a for a in project.get('assets', [])}
    output_format = settings.get('output_format') or store.DEFAULT_OUTPUT_FORMAT
    out_w, out_h = output_dimensions(output_format)
    fps = int(settings.get('fps') or 30)
    narration = assets.get(settings.get('narration_asset_id') or '')
    music = assets.get(settings.get('music_asset_id') or '')
    target = None
    if narration and settings.get('fit_to_audio'):
        target = float(narration.get('duration') or 0) or None
    durations = scaled_durations(scenes, target)
    total = sum(durations)
    if total > 3600:
        raise ValueError('Rendered video would exceed 60 minutes')

    folder = store.project_dir(project_id)
    work = folder / 'work' / uuid.uuid4().hex[:12]
    work.mkdir(parents=True, exist_ok=True)
    cache_dir = folder / 'render-cache'
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest = _load_segment_manifest(cache_dir)
    reused_segments = 0
    try:
        counts = frame_counts(durations, fps)
        segments: list[Path | None] = [None] * len(scenes)
        jobs: dict[str, dict] = {}
        completed_scenes = 0
        for i, (scene, duration, frames) in enumerate(zip(scenes, durations, counts)):
            asset = assets.get(scene['asset_id'])
            key = segment_cache_key(scene, asset, frames, fps, output_format)
            segment = _cached_segment(cache_dir, manifest, key, frames, fps, out_w, out_h)
            if segment is not None:
                segments[i] = segment
                reused_segments += 1
                completed_scenes += 1
            elif key in jobs:
                # Identical shots share one render, exactly as the old
                # sequential cache hit did, without parallel file races.
                jobs[key]['count'] += 1
                segments[i] = jobs[key]['segment']
                reused_segments += 1
            else:
                job = {
                    'key': key, 'scene': scene, 'duration': duration,
                    'frames': frames, 'asset': asset, 'count': 1,
                    'segment': cache_dir / f'segment-{key}.mp4',
                }
                jobs[key] = job
                segments[i] = job['segment']

        def panel_stage() -> str:
            return (f'Rendering panels ({reused_segments} reused)'
                    if reused_segments else 'Rendering panels')

        def panel_progress() -> int:
            return 5 + round(60 * completed_scenes / len(scenes))

        report(panel_stage(), panel_progress())
        profile = _hardware_profile()
        pending = list(jobs.values())

        def render_job(job: dict) -> dict:
            tmp_segment = cache_dir / f".segment-{job['key']}.{uuid.uuid4().hex[:12]}.tmp.mp4"
            try:
                _render_segment(store.asset_path(project, job['scene']['asset_id']),
                                job['scene'], job['duration'], fps, tmp_segment,
                                asset=job['asset'], frames=job['frames'],
                                output_format=output_format)
                tmp_segment.replace(job['segment'])
            finally:
                tmp_segment.unlink(missing_ok=True)
            return job

        # Hardware-aware chunks: bounded workers, bounded queued work, and
        # manifest writes stay on this thread as each segment completes.
        for start in range(0, len(pending), profile['chunk_size']):
            chunk = pending[start:start + profile['chunk_size']]
            with ThreadPoolExecutor(max_workers=profile['workers'],
                                    thread_name_prefix='manga-segment') as pool:
                futures = {pool.submit(render_job, job): job for job in chunk}
                try:
                    for future in as_completed(futures):
                        job = future.result()
                        _record_cached_segment(
                            cache_dir, manifest, job['key'], job['segment'],
                            job['frames'], fps, out_w, out_h)
                        completed_scenes += job['count']
                        report(panel_stage(), panel_progress())
                except Exception:
                    for future in futures:
                        future.cancel()
                    raise
        segments = [segment for segment in segments if segment is not None]
        if len(segments) != len(scenes):
            raise RuntimeError('Panel rendering did not produce every segment')

        transition_frames = transition_frame_counts(scenes, counts, fps)
        use_transitions = any(transition_frames)
        concat_list = work / 'segments.txt'
        if not use_transitions:
            concat_list.write_text(
                ''.join(f"file '{p.as_posix()}'\n" for p in segments),
                encoding='utf-8')

        srt_path = None
        mode = settings.get('captions_mode')
        if mode == 'auto' and narration:
            report('Transcribing narration', 70)
            wav = work / 'narration16k.wav'
            _run([_bin('ffmpeg'), '-y', '-i', str(store.asset_path(project, narration['id'])),
                  '-ar', '16000', '-ac', '1', '-sample_fmt', 's16', str(wav)])
            transcript = transcribe(str(wav))
            candidate = work / 'captions.srt'
            caption_builder.build_srt(transcript.words, 0.0, total, candidate,
                                      language=transcript.language)
            if candidate.exists() and candidate.stat().st_size > 0:
                srt_path = candidate
        elif mode == 'manual':
            srt_path = manual_srt(scenes, durations, work / 'captions.srt')
        if srt_path:
            shutil.copyfile(srt_path, folder / 'captions.srt')

        report('Mixing audio and captions', 82)
        ffmpeg = _bin('ffmpeg')
        cmd = [ffmpeg, '-y']
        if use_transitions:
            for segment in segments:
                cmd += ['-i', str(segment)]
            next_idx = len(segments)
        else:
            cmd += ['-f', 'concat', '-safe', '0', '-i', str(concat_list)]
            next_idx = 1
        narration_idx = music_idx = silent_idx = None
        if narration:
            cmd += ['-i', str(store.asset_path(project, narration['id']))]
            narration_idx, next_idx = next_idx, next_idx + 1
        if music:
            cmd += ['-stream_loop', '-1', '-i', str(store.asset_path(project, music['id']))]
            music_idx, next_idx = next_idx, next_idx + 1
        if not narration and not music:
            cmd += ['-f', 'lavfi', '-t', f'{total:.3f}',
                    '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000']
            silent_idx, next_idx = next_idx, next_idx + 1

        filters: list[str] = []
        if use_transitions:
            # Clone handles supply the overlap xfade consumes. For a
            # transition of D frames centred on a cut, floor(D/2) frames
            # run before the cut and ceil(D/2) after it: the incoming
            # segment gets the pre-cut part as a start handle and the
            # outgoing segment gets the post-cut part as a stop handle.
            # That preserves total duration and audio sync.
            for i in range(len(segments)):
                start_frames = transition_frames[i - 1] // 2 if i > 0 else 0
                stop_frames = (
                    (transition_frames[i] + 1) // 2
                    if i < len(transition_frames) else 0)
                filters.append(
                    f'[{i}:v]tpad=start_mode=clone:'
                    f'start_duration={start_frames / fps:.6f}:'
                    f'stop_mode=clone:stop_duration={stop_frames / fps:.6f},'
                    'setpts=PTS-STARTPTS,settb=AVTB,format=yuv420p,setsar=1'
                    f'[seg{i}]')
            current = 'seg0'
            elapsed_frames = counts[0]
            for i, frames in enumerate(transition_frames):
                label = 'vjoined' if i == len(transition_frames) - 1 else f'x{i}'
                if frames:
                    transition = XFADE_TRANSITIONS[transition_type(scenes[i + 1])]
                    offset = (elapsed_frames - frames // 2) / fps
                    filters.append(
                        f'[{current}][seg{i + 1}]xfade=transition={transition}:'
                        f'duration={frames / fps:.6f}:offset={offset:.6f},'
                        f'settb=AVTB[{label}]')
                else:
                    filters.append(
                        f'[{current}][seg{i + 1}]concat=n=2:v=1:a=0,'
                        f'settb=AVTB[{label}]')
                current = label
                elapsed_frames += counts[i + 1]
        else:
            current = '0:v'
        video_filter = (f'[{current}]{_subtitles_filter(srt_path, out_w, out_h)}[vout]'
                        if srt_path else f'[{current}]null[vout]')
        filters.append(video_filter)
        labels = []
        if narration_idx is not None:
            vol = float(settings.get('narration_volume', 1.0))
            filters.append(f'[{narration_idx}:a]aresample=48000,volume={vol:.3f},'
                           f'apad,atrim=0:{total:.3f},asetpts=PTS-STARTPTS[na]')
            labels.append('[na]')
        if music_idx is not None:
            vol = float(settings.get('music_volume', 0.18))
            fade_start = max(total - 2.0, 0.0)
            fade_len = min(2.0, total)
            filters.append(f'[{music_idx}:a]aresample=48000,volume={vol:.3f},'
                           f'atrim=0:{total:.3f},asetpts=PTS-STARTPTS,'
                           f'afade=t=out:st={fade_start:.3f}:d={fade_len:.3f}[ma]')
            labels.append('[ma]')
        if len(labels) == 2:
            filters.append('[na][ma]amix=inputs=2:duration=longest:normalize=0[aout]')
        elif labels:
            filters[-1] = filters[-1].rsplit('[', 1)[0] + '[aout]'
        else:
            filters.append(
                f'[{silent_idx}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS[aout]')

        tmp_out = folder / 'output.tmp.mp4'
        profile = _hardware_profile()

        def final_command(encoder: str) -> list[str]:
            return cmd + ['-filter_complex', ';'.join(filters),
                          '-map', '[vout]', '-map', '[aout]',
                          *_video_encoder_args(encoder, final=True),
                          '-threads', str(profile['threads']), '-r', str(fps),
                          '-c:a', 'aac', '-b:a', '192k',
                          '-movflags', '+faststart',
                          '-t', f'{total:.3f}', str(tmp_out)]

        try:
            _run(final_command(profile['encoder']))
        except Exception:
            if profile['encoder'] != 'h264_nvenc':
                raise
            _run(final_command('libx264'))
        tmp_out.replace(store.output_path(project_id))

        report('Making poster', 96)
        tmp_poster = folder / 'poster.tmp.jpg'
        _run([ffmpeg, '-y', '-ss', f'{min(0.5, total / 2):.3f}',
              '-i', str(store.output_path(project_id)),
              '-frames:v', '1', '-q:v', '3', str(tmp_poster)])
        tmp_poster.replace(store.poster_path(project_id))
        report('Done', 100)
        return {
            'duration': total,
            'output': 'output.mp4',
            'poster': 'poster.jpg',
            'output_format': output_format,
            'width': out_w,
            'height': out_h,
            'cached_segments': reused_segments,
            'total_segments': len(scenes),
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------- jobs
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='manga-render')
_active: set[str] = set()
_lock = threading.Lock()


def _job(project_id: str) -> None:
    try:
        store.update_render(project_id, status='running', stage='Preparing',
                            progress=1, error='')
        result = render_project(
            project_id,
            progress=lambda stage, pct: store.update_render(
                project_id, status='running', stage=stage, progress=pct))
        store.update_render(project_id, status='done', stage='Done', progress=100,
                            error='', duration=result['duration'],
                            finished_at=time.time(),
                            output_format=result['output_format'],
                            width=result['width'], height=result['height'],
                            cached_segments=result['cached_segments'],
                            total_segments=result['total_segments'])
    except Exception as exc:  # persisted for the UI; never crash the server
        try:
            store.update_render(project_id, status='error', stage='Failed',
                                error=f'{type(exc).__name__}: {exc}'[-3000:],
                                finished_at=time.time())
        except Exception:
            pass
    finally:
        with _lock:
            _active.discard(project_id)


def start_render(project_id: str) -> dict:
    project = store.get_project(project_id)
    validate_project(project)
    with _lock:
        if project_id in _active:
            raise ValueError('A render is already running for this project')
        _active.add(project_id)
    try:
        settings = {**store.DEFAULT_SETTINGS, **(project.get('settings') or {})}
        updated = store.update_render(
            project_id, status='queued', stage='Queued', progress=0, error='',
            output_format=settings.get('output_format'),
            cached_segments=0,
            total_segments=len(project.get('scenes') or []))
        _executor.submit(_job, project_id)
        return updated['render']
    except Exception:
        with _lock:
            _active.discard(project_id)
        raise


def get_render_status(project_id: str) -> dict:
    project = store.get_project(project_id)
    render = project.get('render') or {}
    with _lock:
        active = project_id in _active
    if render.get('status') in ('queued', 'running') and not active:
        project = store.update_render(
            project_id, status='error', stage='Interrupted',
            error=('Render was interrupted by a server restart. Completed panels '
                   'are cached; resume to reuse unchanged shots.'))
        render = project['render']
    return render

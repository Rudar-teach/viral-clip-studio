"""Top-level pipeline driver.

    viralstudio run <url> [--limit 20] [--date 2026-01-01]

Stages, in order:
  download -> audio -> transcribe -> score -> per-clip: crop+captions+render
              -> metadata -> queue
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from .. import config
from . import download, audio, transcribe, scoring, crop, captions, render, metadata, queue
from .scoring import Segment


def _progress(msg: str, cb: Callable[[str], None] | None) -> None:
    print(f"  {msg}")
    if cb:
        cb(msg)


def run(url: str,
        clip_limit: int | None = None,
        publish_date: str | None = None,
        progress: Callable[[str], None] | None = None,
        auto_publish: bool = False) -> dict:
    """Run the full pipeline. Returns a result dict with batch + clips.

    `auto_publish` gates the upload steps: False (default) renders and
    queues only - nothing is uploaded. The CLI `run` command passes True
    to keep today's behavior; the MCP `generate_reels` tool keeps it False
    and uploads separately via the explicit `publish` tool.
    """
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    config.OUT_DIR.joinpath("subs").mkdir(exist_ok=True)

    # 1. Download
    _progress(f"downloading {url}", progress)
    dl = download.download(url, config.CACHE_DIR)
    master: str = dl["master"]
    info = dl.get("info", {})
    source_title = info.get("title", "Untitled")
    duration = audio.duration_seconds(master)
    _progress(f"master {Path(master).name} ({duration:.1f}s), title '{source_title[:60]}'", progress)

    # 2. Decode to 16k mono
    _progress("decoding 16 kHz mono audio", progress)
    wav = audio.decode_to_wav(master, config.CACHE_DIR / dl["video_id"] / "audio16k.wav")

    # 3. Transcribe
    _progress(f"transcribing ({config.WHISPER_MODEL} on {config.WHISPER_DEVICE})", progress)
    tr = transcribe.transcribe(str(wav))
    _progress(f"transcribed {len(tr.words)} words, language={tr.language}", progress)

    # 3b. Translate captions (default target: English)
    from . import translate
    target = translate.should_translate()
    if target and target != tr.language:
        _progress(f"translating captions to {target}", progress)
        tr = translate.translate_transcript(tr, target)
        _progress(
            ("captions in " + target + " (" + tr.original_language + " source)")
            if tr.translated
            else f"translation unavailable - captions stay in {tr.original_language or tr.language} ({tr.note})",
            progress,
        )

    # 3c. Mine the video's top comments for viewer call-out moments ("go to
    # 2:07:00"). Best-effort + cached per video: a private/live/comment-off
    # video yields empty heat and the pipeline continues unchanged.
    from . import comments
    heat = None
    try:
        _progress("reading top comments for hot moments", progress)
        heat = comments.build_heat(url, duration)
        if heat.ok and heat.hotspots:
            top_ts = ", ".join(
                f"{h.moment // 60:.0f}:{h.moment % 60:02.0f}" for h in heat.hotspots[:3])
            _progress(f"comment heat: {heat.mentions} timecode mentions in "
                      f"{heat.comment_count} comments -> "
                      f"{len(heat.hotspots)} hotspots (top: {top_ts})", progress)
        else:
            _progress("no comment hotspots found - using heuristics + AI only", progress)
    except Exception as e:
        _progress(f"NOTE: comment heat unavailable ({e}); continuing without it", progress)
        heat = None

    # 4. Score
    min_n = min(config.CLIP_MIN, max(1, int(duration // 60) * 2 + 3))  # scale with length
    max_n = clip_limit or config.CLIP_MAX
    min_n = min(min_n, max_n)
    _progress(f"scoring {len(tr.words)} words -> {min_n}-{max_n} candidates", progress)
    segments: list[Segment] = scoring.select_segments(
        tr, str(wav), duration, source_title,
        min_n=min_n, max_n=max_n, heat=heat,
    )
    _progress(f"{len(segments)} segments chosen", progress)

    # 4a. Record the full heat curve for this video (cheap, offline) so the
    # timeline strip can render it, then apply the user's pins/skips.
    from . import video_state
    vid = dl["video_id"]
    try:
        _cands = scoring.candidates(tr, duration)
        _scored = scoring.score(_cands, str(wav), tr.words, heat=heat)
        video_state.record_heat(vid, _scored)
        # Also store the viewer call-out moments so the timeline can show them.
        if heat and heat.hotspots:
            vst = video_state.load(vid)
            vst["comment_heat"] = [h.as_dict() for h in heat.hotspots]
            video_state.save(vst)
    except Exception as e:  # heat is best-effort; never block the pipeline
        _progress(f"NOTE: heat curve not recorded ({e})", progress)
    vstate = video_state.load(vid)
    if vstate.get("pins") or vstate.get("skips"):
        segments, rport = video_state.apply_pins_skips(segments, vstate, duration, max_n)
        video_state.save(vstate)
        _progress(f"pins/skips: {rport['pinned_in']} pinned in, "
                  f"{rport['skipped']} skipped, {rport['dropped_for_cap']} capped",
                  progress)
        _progress(f"{len(segments)} final segments", progress)

    # 5. Render each clip. Media lives under out/<batch_id>/ so two videos
    # run the same day never overwrite each other's c00.mp4.
    batch = queue.new_batch(url, source_title, tr.language, config.PUBLISH_TIME)
    batch["video_id"] = dl["video_id"]     # keys the timeline heat/pins/skips
    batch["duration"] = round(duration, 1)
    # Persist the transcript words (slim form) so a single clip can be
    # re-rendered / trimmed later without re-transcribing the whole video.
    media_dir = config.OUT_DIR / batch["batch_id"]
    media_dir.mkdir(parents=True, exist_ok=True)
    words_path = media_dir / "words.json"
    words_path.write_text(json.dumps([
        {"text": w.text, "start": round(w.start, 3), "end": round(w.end, 3)}
        for w in tr.words
    ]), encoding="utf-8")
    # Render in parallel (NVENC handles several encodes at once; each clip is
    # an ffmpeg subprocess, so a thread pool gives a near-linear speedup).
    # The queue save stays serial in clip order - it writes shared JSON.
    import os
    from concurrent.futures import ThreadPoolExecutor

    def _render_one(i: int, seg: Segment) -> dict:
        seg_d = seg.as_dict()
        seg_d["language"] = tr.language   # so the renderer picks the SRT style
        _progress(f"rendering clip {i+1}/{len(segments)}  [{seg_d['start']:.0f}-{seg_d['end']:.0f}s]", progress)
        slug = seg_d["id"]  # already "c00", "c01", ... -> out/<bid>/c00.mp4
        srt_path = media_dir / "subs" / f"{slug}.srt"
        srt_path.parent.mkdir(parents=True, exist_ok=True)
        # SRT is the burn path: this ffmpeg/libass build silently drops ASS
        # events (verified) but renders SRT via subtitles= reliably.
        captions.build_srt(
            [w for w in tr.words if w.end > seg_d["start"] and w.start < seg_d["end"]],
            seg_d["start"], seg_d["end"], srt_path,
            language=tr.language,
            out_w=config.OUT_W, out_h=config.OUT_H,
        )
        out_mp4 = media_dir / f"{slug}.mp4"
        out_thumb = media_dir / f"{slug}.webp"   # _make_thumb writes .webp
        render.render_clip(
            master, seg_d, srt_path, out_mp4,
            layout=config.CROP_MODE, thumb_path=out_thumb,
        )
        # 6. Metadata + IG bundle (per-batch, so bundles don't mix videos)
        meta = metadata.make_metadata(seg_d, source_title, tr.language, media_dir)
        seg_d.update(meta)
        # Absolute paths: publish can run from any cwd (incl. the scheduler)
        seg_d["file"] = str(out_mp4)
        seg_d["thumb"] = str(out_thumb)
        return seg_d

    workers = max(1, int(os.environ.get("RENDER_WORKERS", "4")))
    _progress(f"rendering {len(segments)} clips ({workers} at a time)", progress)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_render_one, i, seg)
                   for i, seg in enumerate(segments)]
        for fut in futures:  # clip order: keep the batch's clips c00..cNN
            seg_d = fut.result()
            queue.add_clip(batch, seg_d)
            queue._save(batch)  # incremental so a crash doesn't lose progress

    # 7. IG readme + zip (per-batch, so a second video's bundle can't mix
    # in another video's clips)
    metadata.write_ig_readme(media_dir, batch["clips"])
    zpath = metadata.bundle_zip(media_dir / "ig_bundle", media_dir)
    batch["ig_bundle"] = str(zpath) if zpath else None
    batch["media_dir"] = str(media_dir)
    batch["publish_date"] = publish_date or batch["date"]

    # 8. Write the pending queue (one file per batch - a second video the
    # same day gets its own file + index entry, never clobbering this one)
    qp = queue.write_pending(batch)
    _progress(f"batch written to {qp.name} ({len(batch['clips'])} clips)", progress)

    # 9. Pattern B: do the private inserts now, leave the flip to 5 PM.
    # Gated on auto_publish so "generate reels" never uploads behind the
    # user's back (the CLI `run` passes auto_publish=True; the MCP tool
    # keeps it False and uploads via the explicit `publish` tool).
    # A missing YouTube token (first run, before `setup-auth`) must not crash
    # the pipeline - the clips simply stay queued and get uploaded later.
    if auto_publish and config.PUBLISH_PATTERN == "B":
        from ..yt import publish
        _progress("Pattern B: inserting clips as PRIVATE (flip at publish time)", progress)
        try:
            publish.insert_batch(batch, private=True)
        except RuntimeError as e:
            _progress(f"NOTE: {e} - clips stay queued as 'pending'; "
                      "run `viralstudio setup-auth` then "
                      "`viralstudio publish` to upload them", progress)
            for c in batch["clips"]:
                c["status"] = "pending"
            queue._save(batch)
    elif not auto_publish:
        _progress("uploads SKIPPED (staging mode) - run `viralstudio publish` "
                  "(or the MCP publish tool) to upload the batch", progress)

    # 10. Instagram Reels (professional accounts only; off by default).
    # Personal accounts get the manual ig_bundle.zip written in step 7 instead.
    if auto_publish and config.IG_ENABLED:
        from ..ig import publish as ig_publish
        _progress("Instagram: publishing Reels (professional account)", progress)
        try:
            base = f"http://127.0.0.1:{config.PORT}"
            ig_res = ig_publish.publish_batch(batch, base)
            ok = sum(1 for r in ig_res if r.get("status") == "public")
            _progress(f"Instagram: {ok}/{len(batch['clips'])} reels published", progress)
        except Exception as e:
            _progress(f"NOTE: Instagram publish failed ({e}) - the manual "
                      f"ig_bundle.zip is still at {zpath}", progress)

    return {
        "batch": batch,
        "segments": [asdict(s) for s in segments],
        "pending_file": str(qp),
        "ig_bundle": batch["ig_bundle"],
        "count": len(batch["clips"]),
    }

"use client";

import { useMemo } from "react";

/** A deterministic waveform bar generated from the clip id.
    Looks real but doesn't need to decode audio — this is what
    production tools (TikTok, Reels) actually show before play. */
export function WaveformBar({ clipId, score }: { clipId: string; score?: number }) {
  const bars = useMemo(() => {
    // seed a simple PRNG from the clip id
    let seed = 0;
    for (let i = 0; i < clipId.length; i++) seed = ((seed << 5) - seed + clipId.charCodeAt(i)) | 0;
    const rand = () => {
      seed = (seed * 16807 + 0) % 2147483647;
      return (seed & 0xffff) / 0xffff;
    };
    const n = 40;
    const arr: number[] = [];
    for (let i = 0; i < n; i++) {
      // speech-shaped envelope: louder in the middle
      const envelope = 0.4 + 0.6 * Math.sin((i / n) * Math.PI);
      arr.push(0.15 + rand() * 0.85 * envelope);
    }
    return arr;
  }, [clipId]);

  const intensity = (score ?? 0.5);

  return (
    <div className="flex items-end gap-px" style={{ height: 20 }}>
      {bars.map((v, i) => (
        <div
          key={i}
          className="w-full rounded-full bg-cyan/60"
          style={{
            height: `${Math.max(3, v * 16 * Math.min(1, intensity * 1.4))}px`,
            opacity: 0.4 + v * 0.6,
          }}
        />
      ))}
    </div>
  );
}

"""Entry point for the dedicated local voice worker process."""
from __future__ import annotations

import argparse
import sys

from .service import run_job


def main() -> int:
    parser = argparse.ArgumentParser(description='Generate manga narration locally')
    parser.add_argument('--project-id', required=True)
    parser.add_argument('--cpu', action='store_true', help='Explicit CPU fallback when CUDA fails')
    args = parser.parse_args()
    try:
        project = run_job(args.project_id, prefer_cpu=args.cpu)
    except Exception as exc:
        print(f'Voice worker failed: {exc}', file=sys.stderr, flush=True)
        return 1
    job = project.get('job') or {}
    print(f"Voice job {job.get('status')}: {job.get('stage')}", flush=True)
    return 0 if job.get('status') in ('done', 'paused', 'cancelled') else 1


if __name__ == '__main__':
    raise SystemExit(main())

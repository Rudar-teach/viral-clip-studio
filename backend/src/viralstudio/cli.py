"""Command-line entry point.

    python -m viralstudio.cli run <url> [--limit N] [--dry-run]
    python -m viralstudio.cli publish [--date YYYY-MM-DD] [--dry-run]
    python -m viralstudio.cli status [--date YYYY-MM-DD]
    python -m viralstudio.cli setup-auth
    python -m viralstudio.cli set-password
    python -m viralstudio.cli schedule

The `publish` command is the one Windows Task Scheduler fires at your chosen
time (5 PM by default). It is fully headless: it reads the day's pending
queue, refreshes the YouTube token from token.json, and publishes - no
browser, no GUI, no prompts.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date

from . import config
from .pipeline import hashtags as hashtags_mod
from .pipeline import queue, run as pipeline_run


def _print_progress(line: str) -> None:
    print(line, flush=True)


def cmd_run(args) -> int:
    print(f"Starting pipeline for: {args.url}")
    result = pipeline_run.run(
        args.url, clip_limit=args.limit, progress=_print_progress,
        auto_publish=not args.stage_only,
    )
    print(f"\nDone. {result['count']} clips written to {config.OUT_DIR}")
    print(f"Pending queue: {result['pending_file']}")
    if result.get("ig_bundle"):
        print(f"Instagram bundle: {config.REPO / result['ig_bundle']}")
    return 0


def cmd_publish(args) -> int:
    from .yt import publish
    day = args.date if args.date != "today" else None
    res = publish.publish_now(day, dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
    if not args.dry_run:
        print(f"\nWrote results to {config.QUEUE_DIR / 'published' / f'results_{res['date']}.json'}")
    return 0


def cmd_status(args) -> int:
    day = args.date if args.date != "today" else None
    batch = queue.read_pending(day)
    if not batch:
        print(f"No pending batch for {day or date.today().isoformat()}")
        return 1
    print(json.dumps({k: batch[k] for k in
                      ("batch_id", "date", "source_url", "source_title",
                       "language", "publish_time", "publish_pattern", "ig_bundle")
                       if k in batch}, indent=2))
    print(f"\n{len(batch['clips'])} clips:")
    for c in batch["clips"]:
        print(f"  [{c.get('status', 'pending'):>8}] {c.get('id'):>4}  "
              f"{c.get('video_id', '-'):>12}  {c.get('title', '')[:50]}")
    return 0


def cmd_setup_auth(_args) -> int:
    from .yt import auth
    auth.setup_auth()
    return 0


def cmd_resolve_ig(args) -> int:
    """Print the IG user id for the configured token, or a clear setup guide."""
    from .ig import publish as ig
    try:
        ig_user = ig.resolve_ig_user_id(getattr(args, "token", None))
    except ig.InstagramNotConfigured as e:
        print(str(e))
        return 1
    print(f"instagram_user_id = {ig_user}")
    print("Put it in .env as  IG_PAGE_ID=<that id>  (it is the ig-user id, not the FB page).")
    return 0


def cmd_publish_ig(args) -> int:
    """Publish the day's batch as Instagram Reels (professional account)."""
    from .ig import publish as ig
    from .pipeline import queue as batchq
    day = args.date if args.date != "today" else None
    batch = batchq.read_pending(day)
    if not batch:
        print(f"No pending batch for {day or 'today'} - run the pipeline first.")
        return 1
    base = f"http://{args.host}:{args.port}"
    if args.dry_run:
        res = ig.publish_batch(batch, base, dry_run=True)
        for r in res:
            print(f"  [{r['status']:>8}] clip #{r['index']}")
        print(f"\nDry-run: {len(res)} clips would be published to Instagram.")
        print("For a real publish the clips must be reachable as https URLs -")
        print("see the note in docs/public-deployment-checklist.md.")
        return 0
    res = ig.publish_batch(batch, base)
    ok = sum(1 for r in res if r.get("status") == "public")
    print(f"Instagram: {ok}/{len(batch['clips'])} reels published.")
    return 0 if ok == len(batch["clips"]) else 1


def cmd_set_password(_args) -> int:
    import getpass
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError  # noqa: F401

    pw1 = getpass.getpass("Choose a password for the web panel: ")
    pw2 = getpass.getpass("Confirm it: ")
    if pw1 != pw2:
        print("Passwords do not match.")
        return 1
    if len(pw1) < 8:
        print("Password must be at least 8 characters.")
        return 1
    ph = PasswordHasher()
    h = ph.hash(pw1)
    env = config.REPO / ".env"
    line = f"ADMIN_PASSWORD_HASH={h}\n"
    if env.exists():
        text = env.read_text(encoding="utf-8")
        lines = [l for l in text.splitlines() if not l.startswith("ADMIN_PASSWORD_HASH=")]
        env.write_text("\n".join(lines) + "\n" + line, encoding="utf-8")
    else:
        env.write_text(line, encoding="utf-8")
    print(f"Wrote ADMIN_PASSWORD_HASH to {env}")
    return 0


def cmd_mcp_server(_args) -> int:
    """Run the MCP server over stdio (blocking). An MCP client launches this."""
    from .mcp_server import main as mcp_main
    mcp_main()
    return 0


def cmd_retag(args) -> int:
    """Refresh the trending-aware hashtags on a pending batch (no re-encode)."""
    from .pipeline import metadata
    day = args.date if args.date != "today" else None
    batch = queue.read_pending(day)
    if not batch:
        print(f"No pending batch for {day or date.today().isoformat()} - "
              f"run the pipeline first (`viralstudio run <url>`).")
        return 1
    n = metadata.retag_batch(batch, config.OUT_DIR, geo=args.geo)
    print(f"Retagged {n} clips for batch {batch.get('batch_id')} "
          f"(geo={args.geo}). Rewrote hashtags.txt, IG README, bundle zip, queue.")
    for c in batch.get("clips", []):
        print(f"  [{c.get('status', 'pending'):>8}] {c.get('id', '?'):>4}  "
              f"{hashtags_mod.to_hashtag_line(c.get('hashtags', []))}")
    return 0


def cmd_schedule(_args) -> int:
    """Register the daily Windows Task Scheduler entry for the publish step."""
    import shutil
    import subprocess
    from pathlib import Path

    import platform
    if platform.system() != "Windows":
        print("Task Scheduler scheduling is Windows-only.")
        return 1

    hh, mm = config.PUBLISH_TIME.split(":")
    venv_py = Path(__file__).resolve().parents[2] / ".venv" / "Scripts" / "python.exe"
    task_dir = config.REPO / "tasks"
    task_dir.mkdir(exist_ok=True)
    xml = task_dir / "viralstudio_publish.xml"
    xml.write_text(
        f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>
    Viral Clip Studio: publish the day's clips to YouTube.
  </Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T{config.PUBLISH_TIME}:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <WakeToRun>true</WakeToRun>
    <StartWhenAvailable>true</StartWhenAvailable>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
  </Settings>
  <Actions>
    <Exec>
      <Command>{venv_py}</Command>
      <Arguments>-m viralstudio.cli publish --date today</Arguments>
      <WorkingDirectory>{config.REPO / 'backend'}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>""", encoding="utf-16")
    r = subprocess.run(
        ["schtasks", "/Create", "/TN", "ViralStudio Publish",
         "/XML", str(xml), "/F"],
        text=True, capture_output=True,
    )
    if r.returncode == 0:
        print(f"Task 'ViralStudio Publish' registered to run daily at {config.PUBLISH_TIME}:\n"
              f"  {venv_py} -m viralstudio.cli publish --date today\n\n"
              f"Query with:  schtasks /Query /TN \"ViralStudio Publish\" /XML\n"
              f"Remove with:  schtasks /Delete /TN \"ViralStudio Publish\" /F")
    else:
        print(f"Could not create task (run terminal as Administrator):\n{r.stderr}")
    return 0 if r.returncode == 0 else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="viralstudio", description=__doc__)
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("run", help="run the full pipeline on a YouTube URL")
    s.add_argument("url")
    s.add_argument("--limit", type=int, default=None, help="max clips (default from config)")
    s.add_argument("--stage-only", action="store_true",
                   help="render + queue only, skip the upload steps "
                        "(upload later with `viralstudio publish`)")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("publish", help="publish the day's pending clips now")
    s.add_argument("--date", default="today")
    s.add_argument("--dry-run", action="store_true",
                   help="log intended API calls without making them")
    s.set_defaults(fn=cmd_publish)

    s = sub.add_parser("status", help="show the pending batch for a date")
    s.add_argument("--date", default="today")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("setup-auth", help="one-time browser OAuth for YouTube")
    s.set_defaults(fn=cmd_setup_auth)

    s = sub.add_parser("set-password", help="set the web panel password in .env")
    s.set_defaults(fn=cmd_set_password)

    s = sub.add_parser("schedule", help="register the daily Task Scheduler task")
    s.set_defaults(fn=cmd_schedule)

    s = sub.add_parser("resolve-ig", help="print the Instagram user id for IG_PAGE_ID")
    s.add_argument("--token", default=None,
                   help="use this token instead of IG_TOKEN from .env")
    s.set_defaults(fn=cmd_resolve_ig)

    s = sub.add_parser("publish-ig", help="publish the day's batch as Instagram Reels")
    s.add_argument("--date", default="today")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    s.set_defaults(fn=cmd_publish_ig)

    s = sub.add_parser("retag",
                      help="refresh trending-aware hashtags on a pending batch (no re-encode)")
    s.add_argument("--date", default="today")
    s.add_argument("--geo", default="US",
                   help="Google Trends geo for the live tier (US, GB, IN, ...)")
    s.set_defaults(fn=cmd_retag)

    s = sub.add_parser("mcp-server",
                      help="run the MCP server over stdio (connects Claude to this tool)")
    s.set_defaults(fn=cmd_mcp_server)

    args = p.parse_args(argv)
    if not getattr(args, "fn", None):
        p.print_help()
        return 1
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

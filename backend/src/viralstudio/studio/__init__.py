"""Studio helpers: per-clip operations that run on top of a saved batch.

These are the fast, re-encode-only / no-encode actions the web UI offers:
reroll (new LLM packaging), edit, single-clip re-render (trim), and the
cross-batch learning weights. None of them re-run the pipeline.
"""

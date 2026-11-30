"""Thin wrapper around ``dms eval``, kept for existing command lines.

The comparison moved into the package (``dream_memory_store/evaluate.py``). This script runs
``dms eval`` from a checkout without installing it; the options are those of ``dms eval``:

  python3 scripts/eval/compare.py --questions my-questions.json --systems dms,rag \
      --mcp-python <python with agentic_rag> --runs 2 --out results.json

The stores are looked up in DMS_HOME (or ``--home`` before the options) by the questions'
``domain``; ``--store-map domain=store`` maps a domain to a differently named store.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dream_memory_store.cli import main  # noqa: E402

if __name__ == "__main__":
    argv = sys.argv[1:]
    home = []
    if argv[:1] == ["--home"] and len(argv) > 1:
        home, argv = argv[:2], argv[2:]
    raise SystemExit(main([*home, "eval", *argv]))

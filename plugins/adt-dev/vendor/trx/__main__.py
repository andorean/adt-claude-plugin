"""Allow invoking the CLI directory directly via `python3 trx2/cmd/pycli <command>`."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from trxcli.cli import main  # noqa: E402

if __name__ == "__main__":
    main()

"""TRX2 Python CLI package (`trx2/cmd/pycli`)."""

from __future__ import annotations

from .cli import main, run
from .errors import CLIError, VERSION

__all__ = ["CLIError", "VERSION", "main", "run"]

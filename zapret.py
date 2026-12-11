#!/usr/bin/env python3
"""Точка входа. Без аргументов — curses-интерфейс; с аргументами — CLI (см. --help)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from botyarazapret.cli import main
if __name__ == "__main__":
    raise SystemExit(main())

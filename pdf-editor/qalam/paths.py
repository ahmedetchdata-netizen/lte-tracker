"""Locations of bundled files, both from source and from the frozen exe."""
import sys
from pathlib import Path


def resource(*parts) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath("assets", *parts)

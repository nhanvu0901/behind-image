"""The default style is the source of shared visual limits."""
import json
from pathlib import Path

POINTER_SHOWN_MIN_S = 2.5

DEFAULT_STYLE = json.loads((Path(__file__).resolve().parents[1] / "style/gae/style.json").read_text(encoding="utf-8"))

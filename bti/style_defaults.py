"""The default style is the source of shared visual limits."""
import json
from pathlib import Path

DEFAULT_STYLE = json.loads((Path(__file__).resolve().parents[1] / "style/gae/style.json").read_text(encoding="utf-8"))

# The one pointer-time rule: every pointer (ring or dim) is shown fully drawn at least this long (style compose block).
POINTER_SHOWN_MIN_S = float(DEFAULT_STYLE["compose"]["pointer_shown_min_s"])

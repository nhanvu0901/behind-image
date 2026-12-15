import math
from hashlib import sha256
from unittest.mock import Mock

import cv2
import numpy as np

from bti.engine import guard, scene, vfx
from bti.engine.techniques import camera


def _legacy_matte(img, cx, cy, zoom, ow, oh, shadow=True, *, allow_u8=False):
    """The pre-X1 float32 compositor, including its order of operations."""
    assert not allow_u8
    x0, y0, x1, y1 = img.rect(cx, cy, zoom, ow, oh)
    ix0, ix1 = max(0, math.floor(x0) - 1), min(ow, math.ceil(x1) + 1)
    iy0, iy1 = max(0, math.floor(y0) - 1), min(oh, math.ceil(y1) + 1)
    out, alpha, _ = img.view(cx, cy, zoom, ow, oh, region=(ix0, iy0, max(ix1, ix0), max(iy1, iy0)))
    bg = vfx.backdrop(ow, oh)
    if x0 <= 0 and y0 <= 0 and x1 >= ow and y1 >= oh:
        return out.astype(np.float32)
    if shadow:
        sh = np.zeros((oh // 4, ow // 4), np.float32)
        cv2.rectangle(sh, (int((x0 + 10) / 4), int((y0 + 22) / 4)),
                      (int((x1 + 10) / 4), int((y1 + 22) / 4)), 1.0, -1)
        sh = cv2.GaussianBlur(sh, (0, 0), max(3.0, 11 * min(zoom, .6) / .17 / 4 * .5 + 3))
        sh *= -.75
        sh += 1
        bg = bg * cv2.resize(sh, (ow, oh), interpolation=cv2.INTER_LINEAR)[:, :, None]
    else:
        bg = bg.copy()
    if ix1 > ix0 and iy1 > iy0:
        sl = (slice(iy0, iy1), slice(ix0, ix1))
        reg = out[sl].astype(np.float32)
        reg -= bg[sl]
        reg *= alpha
        reg += bg[sl]
        bg[sl] = reg
    return bg


def test_render_range_matches_legacy_frames(tiny_project, tmp_path, monkeypatch):
    def shot(start, tid, keys, *, overlays=(), transition=None, shadow=True):
        return {
            "id": f"s{start}", "start": {"t": start}, "technique": tid, "intent": "establish",
            "slots": {"image": {"asset": "A"}},
            "params": {"shadow": shadow, "camera": [
                {"at": {"t": t}, "cx": 400, "cy": 600, "zoom": z} for t, z in keys
            ]},
            "overlays": list(overlays), "transition_in": transition, "source": "import",
        }

    def overlay(tid, t, dur, **params):
        return {"id": tid, "technique": tid, "start": {"t": t}, "dur": dur,
                "params": params, "source": "import", "intent": "point_at"}

    sb = tiny_project.storyboard()
    sb["shots"] = [
        shot(0, "STATIC-01", [(0, 3)]),
        shot(1, "STATIC-01", [(1, 3)]),  # same camera, new shot
        shot(2, "STATIC-01", [(2, .75)]),
        shot(4, "CAM-01", [(4, .83), (5.5, 3.1)], shadow=False,
             transition={"technique": "TR-01", "dur": .75, "params": {}}),
        shot(6, "STATIC-01", [(6, 3)], overlays=[
            overlay("HI-01", 6.5, 2.0, at="FACE", rx=160, ry=160, ramp_in=.25, ramp_out=.25),
            overlay("AN-01", 6.5, 2.0, at=[400, 500], radius=50, draw_s=.5, hold_s=.5, fade_s=.5),
            overlay("X-ANN-01", 6.5, 2.0, text="A Name", pop_in_s=.25, fade_out_s=.25),
        ]),
        shot(9, "ID-BRAND-04", [(9, 3)]),
        shot(13, "STATIC-01", [(13, 3)]),
    ]
    sb["end"] = {"t": 15, "fade_s": 1}
    tiny_project.use_draft(sb)
    graph = tiny_project._scene()
    fps = 8
    n = 15 * fps
    expected = []
    with monkeypatch.context() as legacy, guard.limited():
        legacy.setattr(camera, "compose_matte", _legacy_matte)
        for i in range(n):
            expected.append(sha256(vfx.to_u8(graph.frame_float(i / fps))).digest())

    # Collect every frame exactly where the encoder receives it.
    received = []
    encoder = Mock()
    encoder.stdin.write.side_effect = lambda data: received.append(sha256(data).digest())
    encoder.wait.return_value = 0
    monkeypatch.setattr(scene.subprocess, "Popen", Mock(return_value=encoder))
    draw = Mock(wraps=graph.frame_at)
    monkeypatch.setattr(graph, "frame_at", draw)
    progress = []
    tiny_project.render_range(0, 15, tmp_path / "raw-sink.mp4", width=1920, fps=fps, on_progress=progress.append)

    assert len(received) == n
    for i, (actual, reference) in enumerate(zip(received, expected)):
        assert actual == reference, f"frame {i} at {i / fps:.3f}s"
    assert progress[-1] == 1.0
    drawn = {call.args[0] for call in draw.call_args_list}
    assert {0.0, 1.0, 2.0, 4.125, 5.0, 6.625, 6.875, 9.125, 14.125} <= drawn
    assert drawn.isdisjoint({.125, 1.125, 2.125, 5.875, 7.125})

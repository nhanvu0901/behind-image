"""Motion that should glide: the pyramid level switch during a zoom, and layers that follow the sub-pixel camera."""
import math

import numpy as np
import pytest

from bti.engine import vfx


def test_level_mix_matches_the_nearest_level_away_from_a_switch_and_fades_across_it():
    n = 6
    for lg in (0.0, 0.2, 0.34, 0.66, 1.0, 1.2, 2.8):
        k, k2, w = vfx.level_mix(2 ** -lg, n)
        assert w == 0.0 and k == k2 == min(int(round(lg)), n - 1)
    ws = [vfx.level_mix(2 ** -(0.36 + i * 0.28 / 50), n) for i in range(51)]
    assert all(k == 0 and k2 == 1 for k, k2, _ in ws)
    weights = [w for _, _, w in ws]
    assert weights == sorted(weights) and weights[0] < 0.05 and weights[-1] > 0.95
    assert max(b - a for a, b in zip(weights, weights[1:])) < 0.05          # no step


def test_level_mix_never_reaches_past_the_last_level():
    assert vfx.level_mix(2 ** -3.5, 3) == (2, 2, 0.0)
    assert vfx.level_mix(2.0, 3) == (0, 0, 0.0)


@pytest.mark.parametrize('width,height', [(1024, 1024), (1025, 1027)])
def test_pyramid_levels_sample_the_same_source_coordinates(width, height):
    y, x = np.indices((height, width), dtype=np.float32)
    img = vfx.Img(np.stack((x, y, x + y), axis=-1), "coordinate ramps")
    zoom = 2 ** -0.5
    fine = img._warp_level(0, 768, 700, zoom, 320, 180)
    coarse = img._warp_level(1, 768, 700, zoom, 320, 180)
    # Averaging across the crop avoids measuring cubic interpolation's subpixel ripple.
    np.testing.assert_allclose((coarse - fine).mean(axis=(0, 1)), 0, atol=0.05)


def _sharpness(frame):
    frame = frame.astype(np.float32)
    return float(np.sqrt(sum(np.mean(np.diff(frame, axis=axis) ** 2) for axis in (0, 1))))


def test_a_zoom_across_the_level_switch_does_not_jump_in_sharpness():
    rng = np.random.RandomState(3)
    img = vfx.Img(rng.randint(0, 256, (1024, 1024, 3)).astype(np.uint8), "noise")
    cx = cy = 512.0
    z_lo, z_hi = 2 ** -0.49, 2 ** -0.51               # either side of the old round() switch, 0.02 octave apart
    a = img._warp(cx, cy, z_lo, 320, 180)
    b = img._warp(cx, cy, z_hi, 320, 180)
    lv0 = img._warp_level(0, cx, cy, z_hi, 320, 180)
    lv1 = img._warp_level(1, cx, cy, z_hi, 320, 180)
    # Zoom changes which noise samples land at each output pixel, even at a fixed level.
    # Spatial gradient energy measures frame sharpness without comparing different source points.
    level_gap = abs(_sharpness(lv0) - _sharpness(lv1))
    assert level_gap > 5                                # the two levels really differ on noise
    assert abs(_sharpness(a) - _sharpness(b)) < 0.25 * level_gap


def _alpha_centroid_x(frame):
    col = frame[:, :, 0].sum(axis=0)
    return float((col * np.arange(col.size)).sum() / col.sum())


def test_layer_moves_by_quarter_pixels():
    rgba = np.zeros((6, 6, 4), np.uint8)
    rgba[2:4, 2:4] = 255
    layer = vfx.Layer(rgba, 10, 10)
    xs = []
    for dx in (0.0, 0.25, 0.5, 0.75, 1.0):
        f = np.zeros((30, 40, 3), np.float32)
        layer.apply(f, 1.0, dx, 0)
        xs.append(_alpha_centroid_x(f))
    steps = [b - a for a, b in zip(xs, xs[1:])]
    assert all(math.isclose(s, 0.25, abs_tol=0.03) for s in steps), steps


def test_layer_at_whole_pixels_is_unchanged():
    rgba = np.zeros((4, 4, 4), np.uint8)
    rgba[1:3, 1:3] = (200, 100, 50, 128)
    layer = vfx.Layer(rgba, 3, 2)
    f = np.full((12, 12, 3), 40.0, np.float32)
    g = f.copy()
    layer.apply(f, 0.7, 2, 1)
    a = rgba[:, :, 3:4].astype(np.float32) / 255 * 0.7
    g[3:7, 5:9] = g[3:7, 5:9] * (1 - a) + rgba[:, :, :3][:, :, ::-1].astype(np.float32) * a
    assert np.allclose(f, g)

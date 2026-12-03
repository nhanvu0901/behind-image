from types import SimpleNamespace
from bti.scorecard.metrics import _camera_motion_metrics


def test_counts_turn_back_and_repeated_neighbour_view():
    def key(y): return {'cx': 1920, 'cy': y, 'zoom': .5}
    shots = [{'params': {'camera': [key(2400), key(1700), key(3000)]}},
             {'params': {'camera': [key(3000), key(2000)]}}]
    ctx = SimpleNamespace(shots=shots, assets={'main': {'width': 3840, 'height': 5253}},
                          primary=lambda i: 'main', sid=lambda i: f's{i}')
    metrics = {m['key']: m for m in _camera_motion_metrics(ctx, 'main')}
    assert metrics['camera_turn_backs']['value'] == 1
    assert metrics['camera_repeated_views']['value'] == 1


def test_chained_shots_with_different_mean_views_are_not_repeats():
    def key(y): return {'cx': 1920, 'cy': y, 'zoom': .5}
    shots = [{'params': {'camera': [key(1080), key(1600)]}},
             {'params': {'camera': [key(1600), key(4000)]}}]
    ctx = SimpleNamespace(shots=shots, assets={'main': {'width': 3840, 'height': 5253}},
                          primary=lambda i: 'main', sid=lambda i: f's{i}')
    metrics = {m['key']: m for m in _camera_motion_metrics(ctx, 'main')}
    assert metrics['camera_repeated_views']['value'] == 0

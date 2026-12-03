from bti.engine.camera_motion import turn_backs, view_overlap, same_view, mean_pose


def test_detects_turn_back_and_ignores_small_drift():
    keys = [{'cx': 0, 'cy': y, 'zoom': 0.5} for y in (2000, 1000, 3000)]
    assert turn_backs(keys)['cy']['count'] == 1
    assert turn_backs([{'cx': 0, 'cy': y, 'zoom': 0.5} for y in (1000, 1010, 1005)])['cy']['count'] == 0


def test_overlap_is_share_of_second_frame():
    assert view_overlap((1920, 2000, .5), (1920, 2000, .5), 3840, 5253) == 1
    assert view_overlap((1920, 1080, .5), (1920, 3240, .5), 3840, 5253) == 0


def test_same_view_uses_mean_pose_and_zoom_change():
    a = mean_pose([{'cx': 1920, 'cy': y, 'zoom': .5} for y in (1100, 3000)])
    b = mean_pose([{'cx': 1920, 'cy': y, 'zoom': .5} for y in (3000, 3200)])
    assert not same_view(a, b, 3840, 5253)[0]
    assert not same_view((1920, 2000, .5), (1920, 2000, .7), 3840, 5253)[0]


def test_mean_pose_weights_time_between_keys():
    keys = [{'at': {'rel': t}, 'cx': 1920, 'cy': y, 'zoom': .5}
            for t, y in ((0, 1000), (.2, 2000), (1, 2000))]
    assert mean_pose(keys)[1] == 1900


def test_turn_back_is_measured_at_tight_zoom_not_wide_start():
    keys = [{'cx': x, 'cy': 1000, 'zoom': z} for x, z in ((0, .2), (600, 2), (400, 2))]
    assert turn_backs(keys)['cx']['count'] == 1

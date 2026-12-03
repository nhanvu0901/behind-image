"""One test per confirmed fault of the camcalm review (faults 1-5 and 12): each fails on the code the review read."""
from bti.draft.camera import build_main_camera, head_cut
from bti.engine.camera_motion import turn_backs, turned_back
from bti.engine.viewchecks import box_inside_frame, camera_at, cover_zoom, region_point_box

W, H = 3840, 5253


def kpose(k):
    return (k['cx'], k['cy'], k['zoom'])


def path_of(keys, dur):
    return [(k['at']['rel'] * dur, k['cx'], k['cy'], k['zoom'], k.get('ease', 'linear')) for k in keys]


def test_1_person_figure_from_below_goes_up_to_the_head_and_stays():
    a = {'width': W, 'height': H, 'regions': {
        'JAN_FIGURE': {'x': 1900, 'y': 2600, 'rx': 900, 'ry': 2300},
        'JAN_HEAD': {'x': 1900, 'y': 900, 'rx': 300, 'ry': 300}}}
    head = region_point_box(a['regions']['JAN_HEAD'])
    feet = (1900, 4100, .5)
    for kwargs in ({}, {'heads': [head], 'person': True}):
        keys = build_main_camera('CAM-05', 'JAN_FIGURE', 'previous', a, None, feet, 0, 12, **kwargs)
        assert not turned_back(keys), keys
        assert kpose(keys[0]) == feet                          # it starts where the camera is
        path = path_of(keys, 12)
        # The head arrives in frame and is never lost again (the review's path ended at the feet).
        arrived = next(t / 10 for t in range(0, 121) if box_inside_frame(head, *camera_at(path, t / 10))[0])
        assert arrived <= 12 * 0.55
        assert all(box_inside_frame(head, *camera_at(path, t / 10))[0] for t in range(int(arrived * 10), 121))


def test_2_big_region_after_a_tight_detail_is_held_at_cover_zoom():
    a = {'width': W, 'height': H, 'regions': {'ROOM': {'x': 1920, 'y': 2626, 'rx': 1900, 'ry': 1900}}}
    z_cov = cover_zoom(W, H)
    # A pull from the dog at 1.24 steps back to the room at cover zoom and holds there (one way, never back in).
    keys = build_main_camera('CAM-03', 'ROOM', 'previous', a, None, (1920, 4100, 1.24), 0, 8, heads=[])
    assert keys[-1]['zoom'] <= z_cov * 1.03
    assert not turn_backs(keys)['zoom']['count']
    held = [k for k in keys if k['at']['rel'] >= 0.45]
    assert held and all(abs(k['zoom'] - keys[-1]['zoom']) < 0.02 for k in held)
    # A hold after a small patch at the top shows the room at cover zoom from its first frame.
    keys = build_main_camera('STATIC-01', 'ROOM', None, a, None, (1920, 600, 2.0), 0, 8, heads=[])
    assert all(z_cov - 1e-6 <= k['zoom'] <= z_cov * 1.03 for k in keys)


def test_3_head_merely_touching_the_region_keeps_cover_zoom():
    a = {'width': W, 'height': H, 'regions': {
        'TABARD': {'x': 1108, 'y': 2714, 'rx': 844, 'ry': 1414},
        'MAN_HEAD': {'x': 1091, 'y': 943, 'rx': 438, 'ry': 372},
        'WOMAN_FIGURE': {'x': 2926, 'y': 3025, 'rx': 912, 'ry': 2111},
        'WOMAN_HEAD': {'x': 3032, 'y': 1266, 'rx': 342, 'ry': 365}}}
    heads = [region_point_box(a['regions'][n]) for n in ('MAN_HEAD', 'WOMAN_HEAD')]
    z_cov = cover_zoom(W, H)
    for region, person in (('TABARD', False), ('WOMAN_FIGURE', False)):
        keys = build_main_camera('STATIC-01', region, None, a, None, None, 0, 8, heads=heads, person=person)
        assert all(k['zoom'] >= z_cov - 1e-6 for k in keys), (region, keys)          # no black bars
        assert not any(head_cut(h, kpose(k)) for h in heads for k in keys), (region, keys)
    # The woman's figure, held, keeps her head (it lies inside the region) rather than its middle.
    keys = build_main_camera('STATIC-01', 'WOMAN_FIGURE', None, a, None, None, 0, 8, heads=heads, person=False)
    assert all(box_inside_frame(heads[1], *kpose(k))[0] for k in keys)


def test_4_pull_out_arrives_early_and_is_not_a_zoom_turn_back():
    a = {'width': W, 'height': H, 'regions': {'MIRROR': {'x': 1939, 'y': 1569, 'rx': 306, 'ry': 310}}}
    keys = build_main_camera('CAM-05', 'MIRROR', 'previous', a, None, (1900, 2600, 2.5), 0, 12)
    assert len(keys) >= 3 and keys[1]['at']['rel'] <= 0.5        # arrives before the end, then holds
    assert not turn_backs(keys)['zoom']['count']
    # The deliberate 4% "arrive early, then push" step is not a turn-back; a 10% one is.
    step = [{'cx': 1900, 'cy': 2600, 'zoom': 2.5}, {'cx': 1939, 'cy': 1569, 'zoom': 1.073}, {'cx': 1939, 'cy': 1569, 'zoom': 1.116}]
    assert not turn_backs(step)['zoom']['count']
    step[-1]['zoom'] = 1.18
    assert turn_backs(step)['zoom']['count'] == 1


def test_5_ordered_pointers_after_an_unaligned_view_are_visited_in_order():
    a = {'width': W, 'height': H, 'regions': {
        'TALL': {'x': 1800, 'y': 2500, 'rx': 600, 'ry': 2000},
        'TOP': {'x': 1800, 'y': 1100, 'rx': 100, 'ry': 100},
        'BOTTOM': {'x': 1800, 'y': 3900, 'rx': 100, 'ry': 100}}}
    keys = build_main_camera('CAM-05', 'TALL', 'previous', a, None, (2000, 2600, 2.0), 0, 8,
                             heads=[], points=[('TOP', 2), ('BOTTOM', 6)])
    assert not turned_back(keys)
    path = path_of(keys, 8)
    for name, t in (('TOP', 1.7), ('TOP', 2), ('BOTTOM', 5.7), ('BOTTOM', 6), ('BOTTOM', 8)):
        assert box_inside_frame(region_point_box(a['regions'][name]), *camera_at(path, t), tol=0)[0], (name, t, keys)


def test_12_a_clock_face_is_not_a_head():
    a = {'width': W, 'height': H, 'regions': {
        'ROOM': {'x': 1920, 'y': 2500, 'rx': 1800, 'ry': 2400},
        'CLOCK_FACE': {'x': 1800, 'y': 400, 'rx': 200, 'ry': 200}}}
    # No cast person: nothing is a head, whatever its name, so the hold stays where the camera is.
    keys = build_main_camera('STATIC-01', 'ROOM', None, a, None, (1920, 3000, .5), 0, 8, heads=[])
    assert keys[0]['cy'] == 3000
    # Without the cast, the head finder alone decides; it finds no person in a room either.
    keys = build_main_camera('STATIC-01', 'ROOM', None, a, None, (1920, 3000, .5), 0, 8)
    assert keys[0]['cy'] == 3000

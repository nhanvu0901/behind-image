"""Calm views (worker camcalm): big regions are held where the camera is, one way, with the people's heads whole."""
from bti.draft.camera import build_main_camera, head_cut, settled_view
from bti.engine.camera_motion import turned_back
from bti.engine.viewchecks import box_inside_frame, cover_zoom, region_point_box

W, H = 3840, 5253
ARNOLFINI = {'width': W, 'height': H, 'regions': {
    'ROOM_FURNISHINGS': {'x': 1374, 'y': 2167, 'rx': 1374, 'ry': 1981},
    'ROOM_BACK': {'x': 2622, 'y': 1744, 'rx': 1218, 'ry': 1584},
    'RUG': {'x': 2034, 'y': 3690, 'rx': 350, 'ry': 350},
    'MAN_HEAD': {'x': 1091, 'y': 943, 'rx': 438, 'ry': 372},
    'WOMAN_HEAD': {'x': 3032, 'y': 1266, 'rx': 342, 'ry': 365},
    'JOINED_HANDS': {'x': 2144, 'y': 2140, 'rx': 219, 'ry': 188}}}
HEADS = [region_point_box(ARNOLFINI['regions'][n]) for n in ('MAN_HEAD', 'WOMAN_HEAD')]


def kpose(k):
    return (k['cx'], k['cy'], k['zoom'])


def test_arnolfini_rooms_are_one_held_view_with_both_heads_then_one_push_to_the_rug():
    # 3:59.8 the room after the whole painting, 4:04.3 the back of the room, 4:09.7 the rug (video of 2026-12-02).
    room = settled_view('ROOM_FURNISHINGS', ARNOLFINI, None, heads=HEADS)
    back = settled_view('ROOM_BACK', ARNOLFINI, None, heads=HEADS)
    from bti.engine.camera_motion import same_view
    assert same_view(room, back, W, H)[0]
    whole = (1920, 2626.5, 0.19634)
    keys = build_main_camera('CAM-01', 'ROOM_FURNISHINGS', 'previous', ARNOLFINI, None, whole, 0, 9.9,
                             heads=HEADS, keep=HEADS)
    assert kpose(keys[0]) == whole and not turned_back(keys)
    for k in keys[1:]:
        assert k['zoom'] >= cover_zoom(W, H) - 1e-6
        for box in HEADS + [region_point_box(ARNOLFINI['regions']['JOINED_HANDS'])]:
            assert box_inside_frame(box, *kpose(k), tol=0)[0], (box, k)
    rug = build_main_camera('CAM-01', 'RUG', 'previous', ARNOLFINI, None, kpose(keys[-1]), 0, 5.3,
                            heads=HEADS, prev_region='ROOM_FURNISHINGS')
    assert not turned_back(rug) and rug[-1]['cy'] > keys[-1]['cy']


def test_travel_from_the_region_shown_before_starts_where_the_camera_is():
    held = (1920, 1585.7, .5)
    keys = build_main_camera('CAM-05', 'ROOM_BACK', 'ROOM_FURNISHINGS', ARNOLFINI, None, held, 0, 5.4,
                             heads=HEADS, prev_region='ROOM_FURNISHINGS')
    assert kpose(keys[0]) == held and not turned_back(keys)


def test_person_figure_without_a_head_region_travels_head_end_first_one_way():
    asset = {'width': W, 'height': H, 'regions': {'WOMAN': {'x': 1500, 'y': 2500, 'rx': 500, 'ry': 1800}}}
    keys = build_main_camera('CAM-05', 'WOMAN', None, asset, None, None, 0, 8, heads=[], person=True)
    assert keys[0]['cy'] < asset['regions']['WOMAN']['y'] and not turned_back(keys)


def test_a_held_room_never_cuts_a_head_and_keeps_those_inside_it():
    for prev in ((1920, 2626.5, .5), (1920, 4100, .5), None):
        keys = build_main_camera('STATIC-01', 'ROOM_FURNISHINGS', None, ARNOLFINI, None, prev, 0, 10, heads=HEADS)
        for k in keys:
            assert k['zoom'] >= cover_zoom(W, H) - 1e-6
            assert not any(head_cut(h, kpose(k)) for h in HEADS), (prev, k)
            assert box_inside_frame(HEADS[0], *kpose(k), tol=0)[0]           # the man's head lies inside the room
            assert k['cy'] - 540 / k['zoom'] <= 571 - 30                        # with room above his hat


def test_heads_that_cannot_share_a_covering_view_keep_cover_zoom_and_are_never_cut():
    asset = {'width': W, 'height': H, 'regions': {
        'LARGE': {'x': 1920, 'y': 2626, 'rx': 1900, 'ry': 2600},
        'FIRST_HEAD': {'x': 1000, 'y': 700, 'rx': 200, 'ry': 200},
        'SECOND_HEAD': {'x': 2800, 'y': 4500, 'rx': 200, 'ry': 200}}}
    heads = [region_point_box(asset['regions'][n]) for n in ('FIRST_HEAD', 'SECOND_HEAD')]
    keys = build_main_camera('CAM-01', 'LARGE', 'previous', asset, None, (1920, 2600, .5), 0, 8, heads=heads)
    assert all(k['zoom'] >= cover_zoom(W, H) - 1e-6 for k in keys)
    assert not any(head_cut(h, kpose(k)) for h in heads for k in keys)
    assert any(box_inside_frame(h, *kpose(keys[-1]))[0] for h in heads)


def test_mirror_pose_keeps_the_mirror_and_does_not_cut_cast_heads():
    from bti.draft.camera import head_safe_pose
    from bti.visual.views import cast_heads

    asset = {**ARNOLFINI, 'regions': {**ARNOLFINI['regions'],
                                     'MIRROR': {'x': 1940, 'y': 1558, 'rx': 298, 'ry': 296}}}
    cast = {'man': {'kind': 'person', 'shown_by': [{'region': 'MAN_HEAD'}]},
            'woman': {'kind': 'person', 'shown_by': [{'region': 'WOMAN_HEAD'}]}}
    painting = (0, 0, W, H)
    heads = cast_heads(cast, asset, painting)
    mirror = region_point_box(asset['regions']['MIRROR'])
    pose = (1940, 1558, 1.13108)
    assert any(head_cut(h, pose) for h in heads)
    safe = head_safe_pose(pose, painting, heads, [mirror])
    assert safe is not None and box_inside_frame(mirror, *safe, tol=0)[0]
    assert not any(head_cut(h, safe) for h in heads)
    assert head_safe_pose(safe, painting, heads, [mirror]) == safe


def test_head_clearance_can_refuse_a_change_that_would_break_an_overlay_fit():
    from bti.draft.camera import head_safe_pose

    pose = (1940, 1558, 1.13108)
    assert head_safe_pose(pose, (0, 0, W, H), HEADS, [], accept=lambda candidate: candidate == pose) is None

from bti.visual.review import review_and_repair


def test_restless_review_requests_view_or_move_repair():
    rows = [{'id': 's1', 'moment': 'm1', 'words': 'words'}]
    instructions = []
    def review(ids):
        return {'shots': [{'id': 's1', 'problems': [{'code': 'camera_restless', 'detail': 'Máy quay đổi hướng'}]}]}
    def edit(ids, instruction):
        instructions.append(instruction)
        return {'changed': []}
    result = review_and_repair(lambda: rows, review, edit)
    assert 'hold' in instructions[0] and 'move' in instructions[0]
    assert result['warnings'][0]['code'] == 'review_camera_restless'


def test_camera_line_wording():
    from bti.visual.review import camera_line
    def key(cy, zoom=0.5, cx=1920.0): return {'cx': cx, 'cy': cy, 'zoom': zoom}
    assert camera_line([key(1000), key(1000)]) == 'holds'
    assert camera_line([key(1000, 1.0), key(1000, 1.3)]) == 'pushes in 30%'
    assert camera_line([key(1000), key(1100)]).startswith('drifts down')
    line = camera_line([key(2167), key(1093), key(3240)])
    assert line == 'moves up 50% then down 99% (turns back)'
    # Same view: the mean poses overlap by 70% or more at a similar zoom.
    assert 'same view as the shot before (shares 81%)' in camera_line([key(1080), key(2420)], [key(2167), key(1093), key(3240)], (3840, 5253))
    # A shot that starts where the last ended but pulls out to the whole is not the same view.
    assert 'same view' not in camera_line([key(2500, 0.5), key(2500, 0.15)], [key(2500, 0.5)], (3840, 5253))
    assert 'same view' not in camera_line([key(1080, 1.0), key(1080, 1.0)], [key(1080, 0.5)], (3840, 5253))
    # After a large push, the last pose can differ substantially from the preceding shot's mean.
    assert camera_line([key(1080, 1.0)], [key(1080, 0.2), key(1080, 1.0)], (3840, 5253),
                       planned_hold=True) == 'holds; continues the view of the shot before'


def test_sheet_camera_line_continues_only_a_planned_hold(tmp_path):
    import numpy as np
    from bti.visual.review import prepare_sheets

    moments = [
        {'id': 'm1', 'show': {'whole': True}, 'move': 'push'},
        {'id': 'm2', 'show': {'whole': True}, 'move': 'hold'},
        {'id': 'm3', 'show': {'whole': True}, 'move': 'push'},
        {'id': 'm4', 'show': {'region': 'r1'}, 'move': 'hold'},
    ]
    def key(zoom):
        return {'cx': 1920, 'cy': 2500, 'zoom': zoom}

    cameras = [[key(0.5), key(0.6)], [key(0.6)], [key(0.6), key(0.63)], [key(0.63)]]
    shots = [{'id': f's{i}', 'moment': moment['id'], '_t0': i * 4.0, '_t1': (i + 1) * 4.0,
              'slots': {'image': {'asset': 'a'}}, 'params': {'camera': keys}}
             for i, (moment, keys) in enumerate(zip(moments, cameras), start=1)]

    class Project:
        def timing(self): return {}
        def resolve(self): return {'shots': shots}
        def frame_at(self, t, width): return np.zeros((360, 640, 3), dtype=np.uint8)

    visual = {'moments': moments}
    storyboard = {'assets': {'a': {'width': 3840, 'height': 5253}}}
    rows, _ = prepare_sheets(Project(), visual, storyboard, tmp_path)
    assert rows[0]['camera'] == 'pushes in 20%'
    assert rows[1]['camera'] == 'holds; continues the view of the shot before'
    assert rows[2]['camera'].startswith('pushes in 5%; same view as the shot before (shares ')
    assert rows[3]['camera'].startswith('holds; same view as the shot before (shares ')

    # A targeted review still compares with the actual preceding shot.
    rows, _ = prepare_sheets(Project(), visual, storyboard, tmp_path, ids=['s2', 's4'])
    assert rows[0]['camera'] == 'holds; continues the view of the shot before'
    assert rows[1]['camera'].startswith('holds; same view as the shot before (shares ')


def test_sheet_rows_hold_three_small_movement_frames_and_a_full_size_named_frame(tmp_path):
    import numpy as np
    from PIL import Image
    from bti.visual.review import prepare_sheets
    shots = [{'id': f's{i}', 'moment': 'm1', '_t0': i * 4.0, '_t1': i * 4.0 + 4} for i in range(7)]
    class Project:
        def timing(self): return {'words': [{'w': 'x', 's': 0.1, 'e': 0.4}]}
        def resolve(self): return {'shots': shots}
        def frame_at(self, t, width): return np.zeros((360, 640, 3), dtype=np.uint8)
    rows, sheets = prepare_sheets(Project(), {'moments': [{'id': 'm1'}]}, {}, tmp_path)
    assert len(sheets) == 2                                   # six shots, then one
    assert [len(r['frames']) for r in rows] == [3] * 7
    assert [round(f['time'], 3) for f in rows[0]['frames']] == [0.6, 2.0, 3.4] and all(r['camera'] == 'holds' for r in rows)
    assert rows[6]['frames'][0]['sheet'] == 'sheet-002.jpg' and rows[0]['frames'][1]['box'] == [426, 32, 426, 240]
    with Image.open(sheets[0]) as sheet:
        assert sheet.size == (1280, 272 * 6)


def test_a_named_moment_frame_keeps_640_by_360(tmp_path):
    import numpy as np
    from bti.visual.review import prepare_sheets
    class Project:
        def timing(self): return {'words': [{'w': 'candle', 's': 1.0, 'e': 1.4}]}
        def resolve(self): return {'shots': [{'id': 's1', 'moment': 'm1', '_t0': 0, '_t1': 4, 'overlays': [{'technique': 'HI-01', '_t0': 0.9, '_t1': 1.3}]}]}
        def frame_at(self, t, width): return np.zeros((360, 640, 3), dtype=np.uint8)
    rows, _ = prepare_sheets(Project(), {'moments': [{'id': 'm1'}]}, {}, tmp_path)
    frames = rows[0]['frames']
    assert [f['box'][2:] for f in frames[:3]] == [[426, 240]] * 3
    assert len(frames) == 4 and frames[3]['box'] == [0, 272 + 32, 640, 360]

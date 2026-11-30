from bti.scorecard.audit import measure_frame


def test_measure_frame_reports_screen_facts_at_sample_time():
    regions = {'A': {'x': 100, 'y': 100, 'rx': 20, 'ry': 20}, 'B': {'x': 500, 'y': 500, 'rx': 20, 'ry': 20}}
    camera = [{'at': {'t': 0}, 'cx': 100, 'cy': 100, 'zoom': 2}]
    shot = {'id': 's', 'start': {'t': 0}, 'slots': {'image': {'asset': 'main'}}, 'params': {'camera': camera},
            'overlays': [{'technique': 'X-HI-01', 'start': {'t': 0}, 'dur': 5, 'params': {'at': 'B', 'radius': 30}}]}
    sb = {'shots': [shot]}
    result = measure_frame(sb, {'duration': 5}, 'main', regions, ['A'], 1)
    assert result == {'size_frame_height': round(80 / 1080, 4), 'in_frame': True, 'darkened': True}
    assert measure_frame(sb, {'duration': 5}, 'main', regions, ['missing'], 1)['in_frame'] is None


def test_borrowed_picture_cannot_be_measured_using_painting_regions():
    sb = {'shots': [{'start': {'t': 0}, 'slots': {'image': {'asset': 'other'}}}]}
    regions = {'A': {'x': 100, 'y': 100, 'rx': 20, 'ry': 20}}
    assert measure_frame(sb, {'duration': 5}, 'main', regions, ['A'], 1) == {
        'size_frame_height': None, 'in_frame': None, 'darkened': None}

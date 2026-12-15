from bti.visual.repair import _cast_without_text


def test_repair_may_change_only_sub_and_strip_in_the_cast():
    before = [{'id': 'c1', 'kind': 'person', 'name': 'Saint John', 'also': [], 'strip': True,
               'sub': 'the apostle, brother of James, author of a gospel', 'shown_by': [{'region': 'john'}]}]
    shorter = [{**before[0], 'sub': 'the apostle', 'strip': False}]
    renamed = [{**before[0], 'name': 'John'}]
    assert _cast_without_text(shorter) == _cast_without_text(before)
    assert _cast_without_text(renamed) != _cast_without_text(before)

"""The run-stopping checks read a time axis and a tree for what they are (fix 8)."""
from bti.engine.viewchecks import subject_visible_at


def _tree():
    return {"technique": "TREE-01", "params": {"nodes": [{"id": "a", "name": "Ada Lind"}, {"id": "b", "name": "Bo"}, {"id": "c", "name": "Cy"}],
                                              "edges": []}}


def test_a_tree_shows_a_person_by_name_and_never_hides_another_subject():
    kw = dict(main="A", assets={}, subjects=[], bundle=None, keys_fn=lambda p: None)
    person = {"id": "ada", "kind": "person", "name": "Ada Lind", "where": {"region": "FACE"}}
    assert subject_visible_at(_tree(), (40.0, 48.0), 41.0, person, **kw) is True
    river = {"id": "river", "kind": "thing", "name": "river", "where": {"region": "RIVER"}}
    assert subject_visible_at(_tree(), (40.0, 48.0), 41.0, river, **kw) is None
    axis = {"technique": "TIME-01", "params": {"items": []}}
    assert subject_visible_at(axis, (40.0, 48.0), 41.0, river, **kw) is None

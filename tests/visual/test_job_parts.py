import pytest

from bti.visual.job import search_requests, apply_choices, missing_sentences


def test_search_is_once_per_wanted_even_if_pool_already_has_it():
    doc = {'cast': [{'id': 'city', 'name': 'Bruges'}], 'wanted': [{'id': 'w1', 'subject': 'city', 'kind': 'place', 'search': 'Bruges old view', 'alt': ['Bruges engraving'], 'period': 'then'}], 'moments': [{'line': 'b0001', 'show': {'want': 'w1', 'else': {'whole': True}}}, {'line': 'b0002', 'show': {'want': 'w1', 'else': {'whole': True}}}]}
    wants = search_requests(doc)
    assert len(wants) == 1 and wants[0]['search'] == 'Bruges old view' and wants[0]['alt'] == ['Bruges engraving']


def test_choice_found_and_missing_record_searches():
    doc = {'wanted': [{'id': 'w1', 'subject': 'a', 'search': 'castle'}, {'id': 'w2', 'subject': 'b', 'search': 'town'}]}
    found = {'w1': {'status': 'found', 'picture': 'B'}, 'w2': {'status': 'none'}}
    search = {'wants': {'w1': {'tried_queries': ['castle']}, 'w2': {'tried_queries': ['town', 'old town']}}}
    out = apply_choices(doc, found, search)
    assert out['wanted'][0]['picture'] == 'B' and out['wanted'][0]['status'] == 'found'
    assert out['wanted'][1]['picture'] is None and out['wanted'][1]['tried'] == ['town', 'old town']
    assert 'town' in missing_sentences(out)[0] and 'old town' in missing_sentences(out)[0]


def test_choice_validation_requires_known_candidate_and_metadata():
    from bti.visual.job import choice_errors
    visual = {'cast': [{'id': 'a'}], 'wanted': [{'id': 'w1'}]}
    search = {'wants': {'w1': {'candidates': [{'n': 1}]}}}
    assert choice_errors({'w1': {'pick': 9, 'caption': '', 'shows': ['missing'], 'period': 'then'}}, visual, search)
    assert not choice_errors({'w1': {'pick': 1, 'caption': 'The old town', 'shows': ['a'], 'period': 'then'}}, visual, search)
    assert not choice_errors({'w1': {'pick': None}}, visual, search)


def test_choice_lacking_the_required_detail_is_not_imported():
    from bti.visual.job import choice_errors, usable_choices
    visual = {'cast': [], 'wanted': [{'id': 'w1', 'must_show': "a carpet at the Virgin's feet"}]}
    search = {'wants': {'w1': {'candidates': [{'n': 1}]}}}
    choices = {'w1': {'pick': 1, 'shows_it': False}}
    assert not choice_errors(choices, visual, search)
    assert usable_choices(visual, choices)['w1']['pick'] is None
    assert choice_errors({'w1': {'pick': None, 'shows_it': 'false'}}, visual, search)
    assert apply_choices(visual, {'w1': {'status': 'found', 'picture': 'A', 'shows_it': False}}, search)['wanted'][0]['status'] == 'none'


def test_maps_create_osm_requests_and_attach_found_key():
    from bti.visual.job import map_requests, apply_maps
    doc = {'moments': [{'id': 'm1', 'line': 'b0001', 'show': {'map': {'places': ['Lucca, Italy', 'Bruges, Belgium']}, 'else': {'whole': True}}}]}
    req = map_requests(doc)
    assert req[0]['type'] == 'map' and req[0]['places'] == ['Lucca, Italy', 'Bruges, Belgium']
    out = apply_maps(doc, {req[0]['id']: 'MAP1'})
    assert out['moments'][0]['show']['map']['picture'] == 'MAP1'
    assert 'picture' not in doc['moments'][0]['show']['map']


def test_missing_concrete_subject_records_why_fallback_is_used():
    doc = {'wanted': [{'id': 'w', 'subject': 'person', 'search': 'portrait'}], 'moments': [{'about': 'person', 'show': {'want': 'w', 'else': {'whole': True}}}]}
    resolved = apply_choices(doc, {'w': {'status': 'none'}}, {'wants': {'w': {'tried_queries': ['portrait']}}})
    assert resolved['moments'][0]['about_not_shown']


def test_missing_sentence_does_not_claim_a_failed_download_was_not_found():
    rows = missing_sentences({'wanted': [{'id': 'w', 'status': 'none', 'search': 'portrait', 'tried': ['portrait']}]})
    assert 'Chưa có hình dùng được' in rows[0]


def test_missing_fallback_reason_is_true_after_an_import_failure():
    doc = {'wanted': [{'id': 'w', 'subject': 'p', 'search': 'portrait'}], 'moments': [{'about': 'p', 'show': {'want': 'w', 'else': {'whole': True}}}]}
    out = apply_choices(doc, {'w': {'status': 'none'}}, {'wants': {}})
    assert 'chưa có hình dùng được' in out['moments'][0]['about_not_shown'].lower()


def test_missing_want_does_not_claim_subject_is_hidden_if_other_pair_picture_shows_it():
    doc = {'cast': [{'id': 'p', 'shown_by': [{'picture': 'B'}]}],
           'wanted': [{'id': 'w', 'subject': 'p', 'search': 'portrait'}],
           'moments': [{'about': 'p', 'show': {'pair': [{'picture': 'B'}, {'want': 'w', 'else': {'whole': True}}]}}]}
    out = apply_choices(doc, {'w': {'status': 'none'}}, {'wants': {}})
    assert 'about_not_shown' not in out['moments'][0]


def test_map_places_keep_script_names_and_order():
    from bti.visual.maps import resolve_places
    class Geocoder:
        def search(self, query):
            return {"Lucca, Italy": [{"_lon": 10.5, "_lat": 43.8}],
                    "Bruges, Belgium": [{"_lon": 3.2, "_lat": 51.2}]}[query]
    places, missing = resolve_places(["Lucca, Italy", "Bruges, Belgium"], Geocoder())
    assert [p["name"] for p in places] == ["Lucca", "Bruges"]
    assert [p["lonlat"] for p in places] == [[10.5, 43.8], [3.2, 51.2]]
    assert missing == []


def test_resolve_project_updates_existing_map_record_and_recomposes(tmp_path, monkeypatch):
    import json
    from bti.picks import doc
    from bti.visual import maps, store
    from bti.compose import api as compose_api
    project = tmp_path / 'demo'
    project.mkdir()
    from PIL import Image
    Image.new('RGB', (10, 10)).save(project / 'a.jpg')
    Image.new('RGB', (10, 10)).save(project / 'map.jpg')
    picks = doc.empty()
    picks['assets'] = {'A': {'file': 'a.jpg', 'kind': 'image', 'width': 10, 'height': 10},
                       'oldmap': {'file': 'map.jpg', 'kind': 'image', 'width': 10, 'height': 10,
                                  'title': 'Bản đồ Brugge'}}
    picks['main_asset'] = 'A'
    doc.save(project, picks)
    visual = {'schema': 'bti.visual/1', 'cast': [], 'wanted': [], 'moments': [
        {'id': 'm1', 'line': 'b0001', 'show': {'map': {'places': ['Lucca, Italy', 'Bruges, Belgium'], 'picture': 'oldmap'}, 'else': {'whole': True}}}]}
    store.save(project, visual, base_rev=None, compose=False)
    monkeypatch.setattr(compose_api, 'compose_project', lambda p: {'project': p.name})
    class Source:
        def search(self, q):
            return [{'_lon': 10.5, '_lat': 43.8}] if q.startswith('Lucca') else [{'_lon': 3.2, '_lat': 51.2}]
    result = maps.resolve_project(project, 'cli:test', source=Source())
    changed = store.load(project)
    record = doc.load(project)['assets'][changed['moments'][0]['show']['map']['picture']]
    assert [p['name'] for p in record['places']] == ['Lucca', 'Bruges']
    assert result['compose'] == {'project': 'demo'}


def test_resolution_does_not_hide_a_network_refusal():
    import pytest
    from bti.media.errors import RealModelsOff
    from bti.visual.maps import resolve_places
    class Source:
        def search(self, query):
            raise RealModelsOff('geocoding')
    with pytest.raises(RealModelsOff):
        resolve_places(['Lucca, Italy'], Source())


def test_state_offers_map_resolution_only_for_unresolved_records(tmp_path):
    from types import SimpleNamespace
    from bti.editor.state_api import b_visual_resolve_maps
    from bti.visual import store
    from bti.picks import doc
    project = tmp_path / 'demo'
    project.mkdir()
    view = {'schema': 'bti.visual/1', 'cast': [], 'wanted': [], 'moments': [
        {'id': 'm1', 'line': 'b0001', 'show': {'map': {'places': ['Lucca', 'Bruges']}, 'else': {'whole': True}}}]}
    store.save(project, view, base_rev=None, compose=False)
    context = SimpleNamespace(d=project, agent_busy=lambda role: False, actor=lambda role: 'cli:test')
    assert b_visual_resolve_maps(context)['advances'] is True
    picks = doc.empty()
    picks['assets'] = {'map': {'file': 'map.jpg', 'width': 10, 'height': 10, 'places': [
        {'id': 'p1', 'name': 'Lucca', 'lonlat': [10, 43]}, {'id': 'p2', 'name': 'Bruges', 'lonlat': [3, 51]}]}}
    doc.save(project, picks)
    revision = store.revision(view)
    view['moments'][0]['show']['map']['picture'] = 'map'
    store.save(project, view, base_rev=revision, compose=False)
    assert b_visual_resolve_maps(context) is None


def test_repair_can_set_clear_and_preserve_picture_credit():
    from bti.visual.repair import captioned_picks

    picks = {'assets': {'B': {'caption': 'Silk damask', 'caption_by': 'Italy, about 1500'}}}
    assert captioned_picks({'captions': {'B': 'Silk damask'}}, picks) == (picks, [])
    updated, ops = captioned_picks({'captions': {'B': {'title': 'Silk damask', 'by': ''}}}, picks)
    assert updated['assets']['B']['caption_by'] == ''
    assert ops == [{'op': 'set_caption', 'asset': 'B', 'caption': 'Silk damask', 'caption_by': ''}]
    assert picks['assets']['B']['caption_by'] == 'Italy, about 1500'


def test_caption_batch_propagates_other_operation_errors():
    from types import SimpleNamespace
    from bti.ops import OpError
    from bti.visual.repair import send_caption_batch

    error = OpError('invalid_field', 'bad asset', op_index=0, fields=[{'path': 'ops[0].asset'}])

    def send(ops, note):
        raise error

    refused = []
    with pytest.raises(OpError) as raised:
        send_caption_batch(SimpleNamespace(send=send), [{'op': 'set_caption', 'asset': 'missing', 'caption': 'A portrait'}],
                           'Repair caption', refused=refused.append)
    assert raised.value is error
    assert not refused


def test_wants_of_the_same_subject_must_choose_distinct_source_pictures():
    from bti.visual.job import choice_errors, duplicate_choices

    visual = {"cast": [{"id": "keeper"}, {"id": "town"}],
              "wanted": [{"id": "w1", "subject": "keeper"}, {"id": "w2", "subject": "keeper"}, {"id": "w3", "subject": "town"}]}
    picture = {"source": "commons", "source_id": "one"}
    search = {"wants": {wid: {"candidates": [{**picture, "n": pick}]} for wid, pick in [("w1", 1), ("w2", 2), ("w3", 1)]}}
    choices = {wid: {"pick": pick, "caption": "A photo", "shows": [], "period": None}
               for wid, pick in [("w1", 1), ("w2", 2), ("w3", 1)]}
    assert duplicate_choices(visual, choices, search) == {"w2": "w1"}
    assert len(choice_errors(choices, visual, search)) == 1
    search["wants"]["w2"]["candidates"][0]["source_id"] = "two"
    assert choice_errors(choices, visual, search) == []


@pytest.mark.parametrize('box', [
    None, [0, 0, 1], [0, 0, 1, 1, 1], [False, 0, 1, 1], ['0', 0, 1, 1],
    [0, 0, float('nan'), 1], [0, 0, float('inf'), 1], [-.001, 0, 1, 1],
    [0, 0, 1.001, 1], [.5, 0, .5, 1], [0, .7, 1, .2],
])
def test_choice_box_rejects_invalid_coordinates(box):
    from bti.visual.validate import valid_choice_box
    assert not valid_choice_box(box)
    assert valid_choice_box([0, 0, 1, 1])
    assert valid_choice_box([.5, .5, .50001, .50001])


def test_search_requests_normalizes_and_synthesizes_wider():
    from bti.visual.schema import VALIDATOR

    doc = {
        'schema': 'bti.visual/1',
        'made_from': {'narration': 'n', 'timing': 't'},
        'cast': [
            {'id': 's1', 'kind': 'thing', 'name': 'Charter', 'also': [], 'strip': False, 'sub': '', 'shown_by': []},
            {'id': 's2', 'kind': 'place', 'name': 'Bruges', 'also': [], 'strip': False, 'sub': '', 'shown_by': []},
            {'id': 's3', 'kind': 'work', 'name': 'Foundry', 'also': [], 'strip': False, 'sub': '', 'shown_by': []},
        ],
        'wanted': [
            {'id': 'w1', 'subject': 's1', 'kind': 'document', 'search': 'guild statutes', 'alt': [], 'period': 'then',
             'status': 'open', 'picture': None, 'tried': [], 'wider': ['medieval charter manuscript', {'step': 3, 'search': 'guild seal museum', 'kind': 'object'}]},
            {'id': 'w2', 'subject': 's2', 'kind': 'place', 'search': 'Bruges old canal view', 'alt': ['Bruges canal engraving'], 'period': 'then',
             'status': 'open', 'picture': None, 'tried': []},
            {'id': 'w3', 'subject': 's3', 'kind': 'clip', 'search': 'casting metal', 'alt': [], 'period': None,
             'status': 'open', 'picture': None, 'tried': []},
        ],
        'moments': [],
    }
    assert list(VALIDATOR.iter_errors(doc)) == []
    reqs = {r['id']: r for r in search_requests(doc)}
    assert reqs['w1']['wider'] == [
        {'step': 2, 'search': 'medieval charter manuscript', 'kind': 'document', 'what': 'Charter'},
        {'step': 3, 'search': 'guild seal museum', 'kind': 'object', 'what': 'Charter'},
    ]
    assert reqs['w2']['wider'] == [
        {'step': 2, 'search': 'Bruges', 'kind': 'place', 'what': 'Bruges'},
    ]
    assert 'wider' not in reqs['w3']

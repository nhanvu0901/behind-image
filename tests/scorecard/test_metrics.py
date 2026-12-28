from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from bti.scorecard import DEFAULT_TARGETS, compute_metrics, load_targets


def _metric_map(sc: dict) -> dict[str, dict]:
    return {m["key"]: m for m in sc["metrics"]}


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def _make_image(path: Path, w: int, h: int, color=(80, 90, 100)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (w, h), color).save(path)


def test_load_targets_reads_gae_quality_block():
    t = load_targets("gae")
    assert t["small_painting_max_share"] == 0.06
    assert t["small_painting_cover_threshold"] == 0.70
    assert t["marks_per_min_max"] == 3.0
    assert t["mark_max_height_pct"] == 0.30
    assert t["identity_fill_min_cover"] == 0.95
    assert t["loudness_target_lufs"] == -15.0
    assert len(t) == len(DEFAULT_TARGETS)


def test_compute_metrics_legacy_storyboard_all_twelve_metrics(tmp_path: Path):
    pdir = tmp_path / "proj"
    # Narrow tall main painting: full shot covers width ~ 600*1080/1600/1920 = 0.21 (< 0.6)
    _make_image(pdir / "assets" / "main.png", 600, 1600)
    _make_image(pdir / "assets" / "ext.png", 1920, 1080)

    _write_json(
        pdir / "picks.json",
        {
            "main_asset": "painting_a",
            "regions": {
                "WOMAN_FACE": {"label": "Gương mặt", "cx": 0.5, "cy": 0.4, "w": 0.2, "h": 0.2},
                "DOG": {"label": "Con chó", "cx": 0.5, "cy": 0.8, "w": 0.15, "h": 0.15},
            },
            "subjects": [
                {"id": "MAN", "name": "Giovanni Arnolfini", "kind": "person", "where": {"region": "WOMAN_FACE"}},
                {"id": "PHILIP", "name": "Philip the Good", "also": ["Duke of Burgundy"], "kind": "person", "where": {"region": "WOMAN_FACE"}},
                {"id": "THING_HAT", "name": "Hat", "kind": "thing", "where": {"region": "DOG"}},
            ],
        },
    )
    _write_json(
        pdir / "timing.json",
        {
            "duration": 60.0,
            "words": [
                {"w": "Welcome", "s": 0.0, "e": 1.0},
                {"w": "Giovanni", "s": 6.0, "e": 7.0},
                {"w": "Arnolfini", "s": 7.0, "e": 8.0},
                {"w": "stood", "s": 8.0, "e": 9.0},
                {"w": "And", "s": 18.0, "e": 19.0},
                {"w": "dog", "s": 22.0, "e": 23.0},
                {"w": "sleeps", "s": 34.0, "e": 35.0},
            ],
        },
    )
    sb = {
        "schema": "bti.storyboard/1",
        "title": "Test",
        "timing": "timing.json",
        "end": {"t": 60.0},
        "assets": {
            "painting_a": {
                "file": "assets/main.png",
                "width": 600,
                "height": 1600,
                "regions": {
                    "WOMAN_FACE": {"cx": 0.5, "cy": 0.4, "w": 0.2, "h": 0.2},
                    "DOG": {"cx": 0.5, "cy": 0.8, "w": 0.15, "h": 0.15},
                },
            },
            "ext_pic": {"file": "assets/ext.png", "width": 1920, "height": 1080},
        },
        "shots": [
            {
                "id": "s01",
                "start": {"t": 0.0},
                "technique": "ID-MARK-01",
                "slots": {"image": {"asset": "painting_a"}},
                "params": {
                    "title": "I. Mở đầu",
                    "camera": [
                        {"at": {"t": 0.0}, "cx": 300, "cy": 800, "zoom": 0.675, "ease": "linear"},
                        {"at": {"t": 6.0}, "cx": 300, "cy": 800, "zoom": 0.675, "ease": "linear"},
                    ],
                },
            },
            {
                "id": "s02",
                "start": {"t": 6.0},
                "technique": "CAM-01",
                "slots": {"image": {"asset": "painting_a"}},
                "params": {
                    "camera": [
                        {"at": {"t": 6.0}, "cx": 300, "cy": 800, "zoom": 0.675, "ease": "linear"},
                        {"at": {"t": 18.0}, "cx": 300, "cy": 800, "zoom": 0.675, "ease": "linear"},
                    ]
                },
                "overlays": [
                    {"technique": "AN-01", "params": {"at": "WOMAN_FACE", "radius": 300}},
                    {"technique": "X-ANN-01", "params": {"text": "Giovanni Arnolfini", "sub": "Giovanni Arnolfini"}},
                ],
            },
            {
                "id": "s03",
                "start": {"t": 18.0},
                "technique": "CAM-05",
                "slots": {"image": {"asset": "painting_a"}},
                "params": {"region": "DOG"},
            },
            {
                "id": "s04",
                "start": {"t": 20.0},
                "technique": "X-LAY-01",
                "slots": {"image": {"asset": "ext_pic"}},
            },
            {
                "id": "s05",
                "start": {"t": 22.0},
                "technique": "CAM-05",
                "slots": {"image": {"asset": "painting_a"}},
                "params": {"region": "DOG"},
                "overlays": [
                    {"technique": "HI-01", "params": {"at": "DOG", "ry": 80}},
                    {"technique": "X-ANN-01", "params": {"text": "Philip the Good", "sub": "Duke of Burgundy"}},
                    {"technique": "X-ANN-01", "params": {"text": "Hat", "sub": "Unknown detail"}},
                ],
            },
            {
                "id": "s06",
                "start": {"t": 34.0},
                "technique": "CAM-05",
                "slots": {"image": {"asset": "painting_a"}},
                "params": {"region": "WOMAN_FACE"},
            },
        ],
    }
    _write_json(pdir / "storyboard.json", sb)

    sc = compute_metrics(
        pdir,
        audio={"loudness": {"lufs": -15.2, "lra": 3.0, "true_peak": -1.5}, "pause_vs_speech": {"diff_db": 12.0}},
        exported=True,
    )
    assert sc["schema"] == "bti.scorecard/1"
    m = _metric_map(sc)
    assert len(m) == 18
    assert {"camera_turn_backs", "camera_repeated_views", "head_cut_views"} <= set(m)
    assert m["head_cut_views"]["target"] == 0

    # s02 full tall painting (12 s, cov ~0.21 < 0.6) -> 12/60 = 0.2 > 0.06
    assert m["small_painting_share"]["ok"] is False
    assert m["small_painting_share"]["shot_count"] >= 1

    # 1 ring (AN-01) + 1 spotlight (HI-01) in 60 s = 2.0/min <= 3.0
    assert m["marks_per_minute"]["ok"] is True
    assert m["marks_per_minute"]["rings"] == 1
    assert m["marks_per_minute"]["spotlights"] == 1

    # AN-01 radius=300 * 2 / 1080 = 0.556 > 0.30
    assert m["biggest_mark"]["ok"] is False
    assert m["biggest_mark"]["over_30_count"] >= 1

    # AN-01 on WOMAN_FACE (person) -> marks_on_person == 1
    assert m["marks_on_person"]["ok"] is False
    assert m["marks_on_person"]["value"] == 1

    # X-ANN-01 repeating sub ("Giovanni Arnolfini") + alias ok ("Duke of Burgundy") + thing strip ("Hat")
    assert m["name_strips"]["ok"] is False
    assert m["name_strips"]["value"]["count"] == 3
    assert m["name_strips"]["value"]["sub_repeats"] == 1
    assert m["name_strips"]["value"]["on_thing"] == 1

    # borrowed picture s04 is 2.0 s (< 3.0 s)
    assert m["borrowed_pictures"]["ok"] is False
    assert m["borrowed_pictures"]["value"]["count"] == 1
    assert m["borrowed_pictures"]["value"]["under_3s_count"] == 1
    assert m["borrowed_pictures"]["value"]["unnamed_count"] == 1
    # An intro card names the picture even without its own caption strip.
    sb["shots"][3]["overlays"] = [{"technique": "X-ANN-01", "params": {"text": "Philip the Good"}}]
    _write_json(pdir / "storyboard.json", sb)
    named = _metric_map(compute_metrics(pdir))["borrowed_pictures"]
    assert named["value"]["unnamed_count"] == 0

    # s03 is 2.0 s non-program shot (< 2.5 s)
    assert m["short_shots"]["ok"] is False
    assert m["short_shots"]["value"] >= 1

    # unfilled_identity: s01 covs=[0.6, 0.6] < 0.95
    assert m["unfilled_identity"]["ok"] is False
    assert m["unfilled_identity"]["value"] == 1

    # identity_text_dropped (BRIEF-1 C.3): measured from the engine's layout, every card line placed here
    assert m["identity_text_dropped"]["key"] == "identity_text_dropped" and m["identity_text_dropped"]["target"] == 0
    assert m["identity_text_dropped"]["ok"] is True and m["identity_text_dropped"]["value"] == 0

    # audio metrics evaluated
    assert m["loudness"]["ok"] is True
    assert m["pause_vs_speech"]["ok"] is True


def test_compute_metrics_supports_visual_json_contract(tmp_path: Path):
    pdir = tmp_path / "vis_proj"
    _make_image(pdir / "assets" / "portrait.png", 1200, 1080)
    _write_json(
        pdir / "timing.json",
        {
            "duration": 30.0,
            "words": [
                {"w": "Look", "s": 0.0, "e": 1.0},
                {"w": "at", "s": 1.0, "e": 2.0},
                {"w": "him", "s": 2.0, "e": 3.0},
            ],
        },
    )
    _write_json(
        pdir / "visual.json",
        {
            "schema": "bti.visual/1",
            "main_asset": "portrait",
            "cast": [
                {
                    "id": "SAINT",
                    "name": "Saint Eligius",
                    "kind": "person",
                    "shown_by": [{"region": "SAINT_FACE"}],
                },
                {
                    "id": "RING",
                    "name": "Gold ring",
                    "kind": "thing",
                    "strip": True,
                    "shown_by": [{"region": "GOLD_RING"}],
                },
            ],
            "moments": [
                {"id": "m1", "start": {"t": 0.0}, "about": "SAINT", "show": {"region": "BACKGROUND"}},
                {"id": "m2", "start": {"t": 15.0}, "about": "RING", "show": {"region": "GOLD_RING"}},
            ],
        },
    )
    _write_json(
        pdir / "storyboard.json",
        {
            "schema": "bti.storyboard/1",
            "title": "Visual Demo",
            "timing": "timing.json",
            "end": {"t": 30.0},
            "assets": {
                "portrait": {
                    "file": "assets/portrait.png",
                    "width": 1200,
                    "height": 1080,
                    "regions": {
                        "BACKGROUND": {"cx": 0.2, "cy": 0.2, "w": 0.2, "h": 0.2},
                        "SAINT_FACE": {"cx": 0.5, "cy": 0.4, "w": 0.2, "h": 0.2},
                        "GOLD_RING": {"cx": 0.6, "cy": 0.7, "w": 0.15, "h": 0.15},
                    },
                }
            },
            "shots": [
                {
                    "id": "v01",
                    "start": {"t": 0.0},
                    "technique": "CAM-05",
                    "slots": {"image": {"asset": "portrait"}},
                    "params": {"region": "BACKGROUND"},
                    "overlays": [{"technique": "HI-01", "params": {"at": "SAINT_FACE"}}],
                },
                {
                    "id": "v02",
                    "start": {"t": 15.0},
                    "technique": "CAM-05",
                    "slots": {"image": {"asset": "portrait"}},
                    "params": {"region": "GOLD_RING"},
                },
            ],
        },
    )

    sc = compute_metrics(pdir)
    assert sc["source"] == "visual"
    m = _metric_map(sc)
    assert m["marks_on_person"]["value"] == 1
    assert m["marks_on_person"]["ok"] is False
    assert m["subject_not_shown"]["value"] == 1
    assert m["subject_not_shown"]["ok"] is False
    assert m["loudness"]["ok"] is None
    assert m["pause_vs_speech"]["ok"] is None


def test_scorecard_ignores_old_narration_names_and_stale_moments(tmp_path: Path):
    from bti.scorecard.visual import moments_subject_not_shown
    pdir = tmp_path / "proj_stale"
    _make_image(pdir / "assets" / "main.png", 1200, 1080)
    _write_json(pdir / "picks.json", {
        "main_asset": "main",
        "assets": {"main": {"file": "assets/main.png", "width": 1200, "height": 1080,
                            "regions": {"STALE_NAME_FACE": {"x": 500, "y": 400, "rx": 50, "ry": 50},
                                        "CUR_THING": {"x": 200, "y": 200, "rx": 40, "ry": 40}}}},
        "names": [{"name": "Old Person", "line": "b0130", "where": {"region": "STALE_NAME_FACE"}, "sure": True, "words": ""}],
    })
    timing = {"duration": 10.0, "words": [{"w": "hello", "s": 0.0, "e": 1.0}],
              "beats": [{"id": "b0264", "w0": 0, "w1": 1, "start": 0.0, "end": 10.0}]}
    _write_json(pdir / "timing.json", timing)
    visual = {
        "schema": "bti.visual/1",
        "cast": [{"id": "old", "kind": "person", "name": "Old", "shown_by": [{"region": "OLD_FACE"}]}],
        "wanted": [],
        "moments": [
            {"id": "m_old", "line": "b0130", "w0": 0, "w1": 1, "about": "old", "show": {"region": "CUR_THING"}},
            {"id": "m_cur", "line": "b0264", "w0": 0, "w1": 1, "about": None, "show": {"region": "CUR_THING"}},
        ],
    }
    _write_json(pdir / "visual.json", visual)
    _write_json(pdir / "storyboard.json", {
        "schema": "bti.storyboard/1", "title": "T", "timing": "timing.json", "end": {"t": 10.0},
        "assets": {"main": {"file": "assets/main.png", "width": 1200, "height": 1080}},
        "shots": [{"id": "s1", "moment": "m_cur", "start": {"t": 0.0}, "technique": "STATIC-01",
                   "slots": {"image": {"asset": "main"}}, "params": {},
                   "overlays": [{"technique": "AN-01", "params": {"at": "STALE_NAME_FACE", "radius": 20}}]}],
    })
    assert moments_subject_not_shown(visual, timing) == []
    sc = compute_metrics(pdir)
    m = _metric_map(sc)
    assert m["marks_on_person"]["value"] == 0
    assert m["subject_not_shown"]["value"] == 0


def test_vietnamese_on_screen_metric_detects_storyboard_text(tmp_path):
    sb = {'style': 'gae', 'end': {'t': 5}, 'assets': {}, 'shots': [
        {'id': 's1', 'start': {'t': 0}, 'technique': 'MAP-01', 'slots': {},
         'params': {'places': [{'id': 'p1', 'name': 'Bản đồ', 'lonlat': [3, 51]}]}, 'overlays': []}]}
    metric = _metric_map(compute_metrics(tmp_path, sb=sb, picks={}, timing={'duration': 5, 'words': []}))['vietnamese_on_screen']
    assert metric['value'] == 1 and metric['target'] == 0 and metric['ok'] is False


def test_screen_text_scanner_covers_other_technique_labels():
    from bti.compose.text_guard import violations
    sb = {'shots': [{'id': 's1', 'technique': 'DIA-01', 'params': {
        'from_label': 'Địa điểm', 'label_a': 'Nước', 'source_text': 'Nguồn',
        'anchor_caption_sub': 'Chú thích', 'swap_captions': ['Một', 'Two']}}]}
    assert {str(item['field']) for item in violations(sb)} == {'from_label', 'label_a', 'source_text', 'anchor_caption_sub', '0'}


def test_shot_floors_come_from_compose_even_if_old_quality_values_exist(tmp_path):
    _write_json(tmp_path / 'sample' / 'style.json', {'compose': {'shot_min_s': 4, 'borrowed_min_s': 6},
        'quality': {'short_shot_min_s': 1, 'borrowed_min_s': 2}})
    targets = load_targets('sample', tmp_path)
    assert targets['short_shot_min_s'] == 4 and targets['borrowed_min_s'] == 6


def test_borrowed_pair_counts_each_missing_caption_and_intro_counts_as_named(tmp_path):
    from bti.engine import registry
    from bti.scorecard.metrics import _ctx_for, _metric_borrowed_pictures

    sb = {'assets': {'main': {}, 'a': {}, 'b': {}}, 'end': {'t': 10}, 'shots': [
        {'id': 'pair', 'start': {'t': 0}, 'technique': 'LAY-01',
         'slots': {'left': {'asset': 'a'}, 'right': {'asset': 'b'}},
         'params': {'caption_left': 'Tapestry', 'caption_right': ''}, 'overlays': []},
        {'id': 'intro', 'start': {'t': 5}, 'technique': 'X-LAY-01',
         'slots': {'image': {'asset': 'a'}}, 'params': {},
         'overlays': [{'technique': 'X-ANN-01', 'params': {'text': 'Philip the Good'}}]},
    ]}
    ctx = _ctx_for(tmp_path, sb, {'duration': 10, 'words': []}, registry.load_bundle('gae'))
    metric = _metric_borrowed_pictures(ctx, 'main', load_targets('gae'))
    assert metric['value']['unnamed_count'] == 1
    assert metric['items'][1]['unnamed'] is False
    sb['shots'][0]['params']['caption_left'] = ''
    ctx = _ctx_for(tmp_path, sb, {'duration': 10, 'words': []}, registry.load_bundle('gae'))
    assert _metric_borrowed_pictures(ctx, 'main', load_targets('gae'))['value']['unnamed_count'] == 2


def test_thing_card_requires_a_later_chapter_mention(tmp_path):
    sb = {'style': 'gae', 'assets': {}, 'end': {'t': 10}, 'shots': [
        {'id': 's1', 'start': {'t': 0}, 'technique': 'STATIC-01', 'slots': {}, 'params': {},
         'overlays': [{'technique': 'X-ANN-01', 'params': {'text': 'Settle'}}]}]}
    visual = {'cast': [{'id': 'settle', 'kind': 'thing', 'name': 'Settle', 'strip': True, 'shown_by': [{'region': 'BENCH'}]}],
              'moments': [{'line': 'b1', 'show': {'region': 'BENCH'}, 'say': [{'intro': 'settle', 'word': 0}]}]}
    timing = {'duration': 10, 'words': [{'w': 'settle', 's': 0, 'e': 1}, {'w': 'settle', 's': 5, 'e': 6}],
              'chapters': [{'id': 'c1'}, {'id': 'c2'}],
              'beats': [{'id': 'b1', 'chapter': 'c1', 'w0': 0, 'w1': 1}, {'id': 'b2', 'chapter': 'c2', 'w0': 1, 'w1': 2}]}
    metric = lambda: _metric_map(compute_metrics(tmp_path, sb=sb, picks={}, timing=timing, visual=visual))['name_strips']
    assert metric()['value']['on_thing'] == 0
    timing['words'][1]['w'] = 'bench'
    assert metric()['value']['on_thing'] == 1


def test_borrowed_picture_returns_counts_consecutive_shots_once(tmp_path):
    photo = {"asset": "photo"}
    main = {"asset": "main"}
    slots = [{"image": photo}, {"image": photo}, {"image": main},
             {"left": {"asset": "sketch"}, "right": photo}, {"image": main}, {"image": photo}]
    shots = [{"id": f"s{i}", "start": {"t": i * 4}, "slots": slot, "params": {},
              "technique": "LAY-01" if "left" in slot else "CAM-01"} for i, slot in enumerate(slots)]
    duration = 4 * len(shots)
    sb = {"assets": {"main": {}, "photo": {}, "sketch": {}}, "shots": shots, "end": {"t": duration}}
    sc = compute_metrics(tmp_path, sb=sb, timing={"duration": duration}, picks={"main_asset": "main"})
    metric = _metric_map(sc)["borrowed_picture_returns"]
    assert metric["value"] == 1 and metric["ok"] is False
    item, = metric["items"]
    assert item["asset"] == "photo" and item["count"] == 3
    assert item["shots"] == ["s0", "s3", "s5"] and item["times"] == [0, 12, 20]


def test_small_painting_exempts_opening_identity_and_magnifier(tmp_path):
    from bti.engine.registry import load_bundle
    from bti.engine.techniques.layout import LOCATOR_MAGNIFIER_ID
    from bti.scorecard.metrics import _ctx_for, _metric_small_painting
    from bti.scorecard.render import _fmt_value

    def shot(sid, start, technique="CAM-01", zoom=0.675, asset="main"):
        return {
            "id": sid, "start": {"t": start}, "technique": technique,
            "slots": {"image": {"asset": asset}},
            "params": {"camera": [
                {"at": {"rel": 0}, "cx": 300, "cy": 800, "zoom": zoom},
                {"at": {"rel": 1}, "cx": 300, "cy": 800, "zoom": zoom},
            ]},
        }

    magnifier = shot("detail", 19, LOCATOR_MAGNIFIER_ID)
    magnifier["params"] = {"at": "detail", "reading": ""}
    sb = {
        "assets": {"main": {"width": 600, "height": 1600}},
        "end": {"t": 30},
        "shots": [
            shot("s0000", 0),
            shot("cold", 2),
            shot("bridge", 8),
            shot("program_c02_title", 10, "ID-BRAND-04"),
            shot("body", 13),
            shot("chapter_card", 17, "ID-MARK-01"),
            magnifier,
            shot("large", 22, zoom=3.2),
        ],
    }
    timing = {
        "duration": 30, "words": [{"w": "Opening", "s": 2.35}],
        "chapters": [
            {"role": "cold_open", "start": 0, "end": 8, "lead": {"kind": "plain"}},
            {"role": "ground", "start": 8, "end": 30, "lead": {"kind": "title", "start": 8, "end": 13}},
        ],
    }
    ctx = _ctx_for(tmp_path, sb, timing, load_bundle("gae"))
    metric = _metric_small_painting(ctx, "main", load_targets("gae"))
    assert metric["seconds"] == 4
    assert metric["value"] == 0.1333
    assert metric["target"] == 0.06
    assert metric["ok"] is False
    assert metric["items"] == [{"shot": "body", "time": 13, "seconds": 4, "min_cover": 0.211}]
    assert metric["excluded_seconds"] == 18
    assert metric["excluded"] == [
        {"shot": "s0000", "time": 0, "seconds": 2, "reason": "opening"},
        {"shot": "cold", "time": 2, "seconds": 6, "reason": "opening"},
        {"shot": "bridge", "time": 8, "seconds": 2, "reason": "opening"},
        {"shot": "program_c02_title", "time": 10, "seconds": 3, "reason": "opening"},
        {"shot": "chapter_card", "time": 17, "seconds": 2, "reason": "identity"},
        {"shot": "detail", "time": 19, "seconds": 3, "reason": "magnifier"},
    ]
    assert "Miễn tính 18" in _fmt_value(metric)
    # A saved legacy storyboard can still show the title without chapter roles.
    timing["chapters"] = []
    ctx = _ctx_for(tmp_path, sb, timing, load_bundle("gae"))
    assert _metric_small_painting(ctx, "main", load_targets("gae")) == metric


def test_scorecard_report_displays_excluded_end_screen_seconds():
    from bti.scorecard.render import scorecard_md

    card = {"project": "demo", "source": "visual", "shots": 10, "duration_s": 100,
            "excluded_seconds": 7, "summary": {}, "metrics": []}
    assert "Màn hình kết thúc miễn tính 7" in scorecard_md(card)
    card["excluded_seconds"] = 0
    assert "Màn hình kết thúc miễn tính" not in scorecard_md(card)


def test_borrowed_pictures_exempts_uncaptioned_animation_and_stock_footage(tmp_path):
    from bti.engine import registry
    from bti.scorecard.metrics import _ctx_for, _metric_borrowed_pictures

    sb = {
        "assets": {
            "main": {},
            "anim_src": {"credit": {"source": "animation"}},
            "anim_gen": {"credit": {"source": "generated_animation"}},
            "anim_origin": {"origin": "animation"},
            "pexels_clip": {"credit": {"source": "pexels"}},
            "pixabay_clip": {"credit": {"source": "pixabay"}},
            "commons_clip": {"credit": {"source": "commons"}},
            "museum_pic": {"credit": {"source": "met"}},
            "pexels_still": {"credit": {"source": "pexels"}},
        },
        "end": {"t": 32},
        "shots": [
            {"id": "s1", "start": {"t": 0}, "technique": "FOOT-01", "slots": {"footage": {"asset": "anim_src"}}, "params": {}, "overlays": []},
            {"id": "s2", "start": {"t": 2}, "technique": "FOOT-01", "slots": {"footage": {"asset": "anim_gen"}}, "params": {}, "overlays": []},
            {"id": "s3", "start": {"t": 6}, "technique": "FOOT-01", "slots": {"footage": {"asset": "anim_origin"}}, "params": {}, "overlays": []},
            {"id": "s4", "start": {"t": 10}, "technique": "FOOT-01", "slots": {"footage": {"asset": "pexels_clip"}}, "params": {}, "overlays": []},
            {"id": "s5", "start": {"t": 14}, "technique": "FOOT-01", "slots": {"footage": {"asset": "pixabay_clip"}}, "params": {}, "overlays": []},
            {"id": "s6", "start": {"t": 18}, "technique": "FOOT-01", "slots": {"footage": {"asset": "commons_clip"}}, "params": {}, "overlays": []},
            {"id": "s7", "start": {"t": 22}, "technique": "X-LAY-01", "slots": {"image": {"asset": "museum_pic"}}, "params": {}, "overlays": []},
            {"id": "s8", "start": {"t": 27}, "technique": "X-LAY-01", "slots": {"image": {"asset": "pexels_still"}}, "params": {}, "overlays": []},
        ],
    }
    ctx = _ctx_for(tmp_path, sb, {"duration": 32, "words": []}, registry.load_bundle("gae"))
    metric = _metric_borrowed_pictures(ctx, "main", load_targets("gae"))
    by_id = {it["shot"]: it for it in metric["items"]}

    for sid in ("s1", "s2", "s3", "s4", "s5"):
        assert by_id[sid]["unnamed"] is False, sid
        assert by_id[sid]["unnamed_count"] == 0, sid
    # Duration checks remain active for uncaptioned animations/stock clips.
    assert by_id["s1"]["under_3s"] is True
    # Non-stock FOOT-01 and X-LAY-01 stills without captions still count as unnamed.
    for sid in ("s6", "s7", "s8"):
        assert by_id[sid]["unnamed"] is True, sid
        assert by_id[sid]["unnamed_count"] == 1, sid
    assert metric["value"]["unnamed_count"] == 3
    assert metric["ok"] is False

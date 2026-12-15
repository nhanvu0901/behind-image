"""Worker fixdraft: where the viewer checks of the storyboard (bti/engine/viewchecks.py) stand in the quality bar of an automatic run."""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import pytest  # noqa: E402

from bti.auto_run import checks                       # noqa: E402
from bti.engine import storyboard as SB               # noqa: E402
from bti.engine import viewchecks as VC               # noqa: E402

VI = re.compile(r"[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]", re.I)
CATALOGUE = {"device_wrong_kind", "device_too_little", "figure_on_wrong_picture", "outside_on_painting", "outside_picture_small"}       # worker catalogue: what the kinds of a line call for
STOPPING = {"upright_whole_share", "highlight_off_frame", "highlight_too_dark", "caption_placeholder", "caption_repeats", "text_not_in_narration",
            "asset_not_in_lines", "explainer_early"} | CATALOGUE | {"frame_off_painting", "small_detail_not_lit", "highlight_nothing_to_dim", "text_too_brief",
                                                                    "subject_not_on_screen", "borrowed_without_caption", "camera_off_region", "thing_arrives_late", "name_not_shown", "strip_without_light", "year_already_on_screen",
                                                                    "outside_picture_brief", "outside_picture_dropped"}            # panelbox + boxcam + namefirst + idfix + pictime + subjvis


def issue(code, **kw):
    return {"level": "warn", "code": code, "path": "shots[3]", "message": "English", "args": {}, **kw}


def test_every_viewer_code_is_sorted_into_one_of_the_two_lists_of_the_storyboard_gate():
    assert set(VC.CODES) == STOPPING | {"shot_short"}
    stops, ok = checks.STOPS["storyboard"], checks.TOLERATED["storyboard"]
    for code in VC.CODES:
        assert (code in stops) != (code in ok), "exactly one list: %s" % code
    assert set(stops) & set(VC.CODES) == STOPPING and ok & set(VC.CODES) == {"shot_short"}


def test_a_code_that_stops_says_why_in_english_and_in_vietnamese():
    for code in STOPPING:
        en, vi = checks.STOPS["storyboard"][code]
        assert len(en) > 40 and VI.search(vi) and not VI.search(en), code


def test_a_stopping_warning_stops_the_run_with_its_sentence_and_the_flicker_does_not():
    verdict, stopping, tolerated = checks.vet("storyboard", [issue("shot_short"), issue("upright_whole_share")])
    assert verdict == "warning" and [s["code"] for s in stopping] == ["upright_whole_share"] and stopping[0]["why_vi"] and [t["code"] for t in tolerated] == ["shot_short"]
    assert checks.vet("storyboard", [issue("shot_short")])[0] == "ok"
    for code in STOPPING:
        v, rows, _ = checks.vet("storyboard", [issue(code)])
        assert v == "warning" and rows[0]["code"] == code and rows[0]["why"], code


def test_the_codes_are_warnings_in_the_engines_list_so_the_sorting_test_of_the_run_finds_them():
    for code in VC.CODES:
        assert "(warning)" in SB.ISSUE_CODES[code], code


def test_model_viewer_findings_stop_storyboard_approval():
    from bti.draft.review import ISSUE_CODES
    for code in ISSUE_CODES.values():
        verdict, stopping, _ = checks.vet("storyboard", [issue(code)])
        assert verdict == "warning" and stopping[0]["code"] == code
        assert VI.search(stopping[0]["why_vi"])


def test_visual_scorecard_hard_lines_ignore_other_quality_targets():
    from bti.auto_run.checks import visual_scorecard
    metrics = [
        {"key": "vietnamese_on_screen", "value": 0, "ok": True, "items": []},
        {"key": "marks_on_person", "value": 1, "items": [{"shot": "s1"}]},
        {"key": "biggest_mark", "over_30_count": 1, "items": [{"shot": "s2"}]},
        {"key": "short_shots", "value": 1, "items": [{"shot": "s3"}]},
        {"key": "borrowed_pictures", "value": {"under_3s_count": 1}, "items": [{"shot": "s4", "under_3s": True}]},
        {"key": "name_strips", "value": {"sub_repeats": 1, "on_thing": 0}, "items": [{"shot": "s5", "sub_repeats": True}]},
        {"key": "small_painting_share", "ok": False, "items": [{"shot": "s6"}]},
    ]
    metrics += [{"key": key, "ok": True, "value": 0} for key in ("pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn")]
    hard, other = visual_scorecard({"metrics": metrics})
    assert {x["metric"] for x in hard} == {"marks_on_person", "biggest_mark", "short_shots", "borrowed_pictures", "name_strips"}
    assert all(x["code"] == "validation_failed" and VI.search(x["why_vi"]) for x in hard)
    assert any(x["code"] == "small_painting_share" for x in other)


def test_visual_scorecard_cannot_pass_when_hard_metrics_are_missing():
    hard, _ = checks.visual_scorecard({"metrics": []})
    assert hard and hard[0]["code"] == "validation_failed"
    assert VI.search(hard[0]["why_vi"])


def test_visual_scorecard_hard_count_without_details_still_stops():
    metrics = [
        {"key": "vietnamese_on_screen", "value": 0, "ok": True, "items": []},
        {"key": "marks_on_person", "value": 1, "items": []},
        {"key": "biggest_mark", "over_30_count": 0, "items": []},
        {"key": "short_shots", "value": 0, "items": []},
        {"key": "borrowed_pictures", "value": {"under_3s_count": 0}, "items": []},
        {"key": "name_strips", "value": {"sub_repeats": 0}, "items": []},
    ]
    hard, _ = checks.visual_scorecard({"metrics": metrics})
    assert any(i["metric"] == "marks_on_person" for i in hard)


def test_vietnamese_on_screen_stops_storyboard_gate():
    metrics = [{"key": "vietnamese_on_screen", "value": 1, "ok": False, "items": [{"shot": "s1"}]}]
    hard, _ = checks.visual_scorecard({"metrics": metrics})
    assert any(i["code"] == "vietnamese_on_screen" and VI.search(i["why_vi"]) for i in hard)


def test_pointer_scorecard_failure_blocks_storyboard():
    from bti.auto_run.checks import visual_scorecard
    keys = ["pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn"]
    for key in keys:
        metrics = [{"key": k, "ok": k != key, "value": int(k == key), "items": []} for k in keys]
        hard, _ = visual_scorecard({"source": "visual", "metrics": metrics})
        assert any(x.get("metric") == key for x in hard)


def test_visual_gate_rejects_missing_pointer_checks_even_without_source_field():
    hard, _ = checks.visual_scorecard({"metrics": []})
    assert {x.get("metric") for x in hard} >= {"pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn"}


def test_c6_large_dim_is_not_rejected_as_oversized_ring():
    metrics = [{"key": k, "ok": True, "value": 0, "items": []} for k in ("pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn")]
    metrics.append({"key": "biggest_mark", "ok": False, "over_30_count": 1, "items": [{"shot": "s1", "technique": "X-HI-01", "height_share": 0.4}]})
    hard, _ = checks.visual_scorecard({"source": "visual", "metrics": metrics})
    assert not any(x.get("metric") == "biggest_mark" for x in hard)


def test_review_aliases_share_policy_and_counts():
    from bti.auto_run import checks
    issues = [{'level': 'warn', 'code': code} for code in ('review_picture_mismatch', 'review_named_not_seen')]
    result = checks.judge('storyboard', issues)
    assert [row['code'] for row in result['stopping']] == ['review_picture_mismatch'] * 2


def test_camera_restless_review_finding_is_a_known_stop_with_a_reason():
    result = checks.judge('storyboard', [{'level': 'warn', 'code': 'review_camera_restless'}])
    assert [row['code'] for row in result['stopping']] == ['review_camera_restless']
    assert result['stopping'][0]['why'] != checks.UNKNOWN_WHY[0]


def test_mark_unneeded_review_finding_is_a_known_stop_with_a_reason():
    result = checks.judge('storyboard', [{'level': 'warn', 'code': 'review_mark_unneeded'}])
    assert [row['code'] for row in result['stopping']] == ['review_mark_unneeded']
    assert result['stopping'][0]['why'] != checks.UNKNOWN_WHY[0]
    assert VI.search(result['stopping'][0]['why_vi'])


def test_a_card_line_that_finds_no_place_stops_both_storyboard_gates():
    """BRIEF-1 C.3: The Fortune Teller's channel card lost its three lines and only the export log said so."""
    v = checks.judge("storyboard", [issue("identity_text_does_not_fit", shot="program_c02_title")])
    assert [s["code"] for s in v["stopping"]] == ["identity_text_does_not_fit"] and VI.search(v["stopping"][0]["why_vi"])
    assert "identity_text_does_not_fit" not in checks.TOLERATED["storyboard"]
    ok = [{"key": k, "ok": True, "value": 0, "items": []} for k in ("vietnamese_on_screen", "marks_on_person", "short_shots",
                                                                     "pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn")]
    ok += [{"key": "biggest_mark", "over_30_count": 0, "items": []}, {"key": "borrowed_pictures", "value": {"under_3s_count": 0}, "items": []},
           {"key": "name_strips", "value": {"sub_repeats": 0}, "items": []}]
    assert checks.visual_scorecard({"metrics": ok})[0] == []                       # an older scorecard without the measure says nothing
    dropped = {"key": "identity_text_dropped", "value": 1, "ok": False,
               "items": [{"code": "identity_text_does_not_fit", "shot": "program_c02_title", "technique": "ID-BRAND-04", "field": "text"}]}
    hard, _ = checks.visual_scorecard({"metrics": ok + [dropped]})
    assert [h["code"] for h in hard] == ["identity_text_does_not_fit"] and VI.search(hard[0]["why_vi"])


def test_head_cut_metric_is_optional_but_blocks_with_time_when_present():
    assert checks.head_cut_issues({}) == []
    assert checks.head_cut_issues({"metrics": [{"key": "head_cut_views", "value": 0, "ok": True}]}) == []
    hard, _ = checks.visual_scorecard({"metrics": [{"key": "head_cut_views", "value": 1, "ok": False,
                                                    "items": [{"shot": "s7", "time": 73.25, "region": "guest"}]}]})
    finding, = [i for i in hard if i["code"] == "head_cut_views"]
    assert finding["time"] == "01:13.25" and finding["shot"] == "s7" and VI.search(finding["why_vi"])


def test_previously_accepted_picture_mismatch_remains_an_automatic_export_blocker(tmp_path):
    from bti.draft.review import _revision, save_report
    from bti.editor.export_api import _require_owner_for_export_faults
    from bti.editor.common import ApiError
    from bti.visual import leftovers

    (tmp_path / "storyboard.json").write_text('{"shots":[]}', encoding="utf-8")
    report = {"revision": _revision(tmp_path), "review_kind": "visual", "run_id": "fake", "warnings": [],
              "standing": [{"shot": "s1", "code": "picture_mismatch", "detail": "Sai thành phố.", "row": {"start": 12}},
                           {"shot": "s2", "code": "text_wrong", "detail": "Chữ lặp.", "row": {"start": 15}}]}
    save_report(tmp_path, report)
    leftovers.accept(tmp_path)
    assert leftovers.wait_reason(tmp_path) is None
    items = checks.export_stoppers(tmp_path)
    assert [i["code"] for i in items] == ["picture_mismatch"]
    assert items[0]["time"] == "00:12.00" and "Sai thành phố." in items[0]["why_vi"]
    with pytest.raises(ApiError) as refused:
        _require_owner_for_export_faults(tmp_path)
    assert refused.value.status == 403 and refused.value.extra["issues"] == items

    report["standing"].pop(0)
    save_report(tmp_path, report)
    _require_owner_for_export_faults(tmp_path)

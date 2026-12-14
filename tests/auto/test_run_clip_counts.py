"""Brief 9: the closing line of an automatic run says how many clips were asked for, found and shown."""
from bti.auto_run import reasons


def test_the_run_end_says_clips_asked_found_and_shown():
    result = reasons.add_clips({"sentence": "Đã xong.", "detail": "done."}, {"asked": 3, "found": 2, "shown": 1})
    assert result["clips"] == {"asked": 3, "found": 2, "shown": 1}
    assert result["sentence"] == "Đã xong. Clip: 3 yêu cầu, 2 tìm được, 1 đưa vào video."
    assert result["detail"] == "done. clips: 3 asked, 2 found, 1 shown."


def test_a_project_without_a_visual_script_has_no_clip_line():
    assert reasons.add_clips({"sentence": "Đã xong."}, None) == {"sentence": "Đã xong."}
    assert reasons.add_clips({"sentence": "Đã xong."}, {"asked": 1}) == {"sentence": "Đã xong."}

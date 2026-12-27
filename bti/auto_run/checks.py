"""The quality bar of an automatic run: what it looks at before it approves a gate, and which warnings stop it.

A careful person who is about to press "Duyệt" reads the checks the page shows for that document: the list "Kiểm tra" of the outline and of the
narration (`issues` of GET .../outline and .../narration), the "Cảnh báo" of the picks (`issues` of GET .../picks) and the issues of the storyboard
(`issues` of GET /api/projects/{pid}). The approval routes already refuse error-level issues (and, for the storyboard, an item that cannot be drawn);
the run looks first, so it stops with the sentence of the problem and nothing is sent.

    * an ERROR-level issue always stops the run (`quality_error`).
    * a warning stops it when it is in STOPS of that gate: it is about the substance (a fact without a source, a line with no picture, a length that
      is off the promise) or it would spoil an expensive step that follows (the voice is about an hour, the export 25 minutes).
    * a warning in TOLERATED is style or housekeeping: the run goes on, and the log keeps the warning with its count.
    * a warning in SHARE_LIMITS stops the run only when MORE than that share of the lines of the document has it (a line with no picture: more than a
      quarter of the narration stops; at or below a quarter the run goes on, the storyboard draft shows the main painting there, and the run says how many).
      The share of `outside_no_picture` (a line about something outside the painting that shows only the main painting) is of the lines about something
      outside the painting (`outside.lines` of GET .../picks), not of all the lines: more than 34% of them stops, at or below it the run goes on and says how many.
    * a warning that is in neither list STOPS (a new check somebody adds is looked at by the owner until it is sorted into one of the lists).
    * `info` issues are never looked at.

Every code in STOPS has a short reason, in English for an agent and in Vietnamese for the page. The lists are the decision; change them here.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from ..script.limits import BUDGET_WINDOW

_WINDOW_PCT = round(BUDGET_WINDOW * 100)

ERROR_LEVELS = ("error",)
WARN_LEVELS = ("warning", "warn")           # the script documents say `warning`, the storyboard engine says `warn`

# gate -> {code: (why in English, why in Vietnamese)}
STOPS: dict[str, dict[str, tuple[str, str]]] = {
    "outline": {
        "fact_no_source": ("a fact cites no source paragraph, so nothing in the books backs it", "có dữ kiện chưa ghi nguồn sách"),
        "unknown_source_id": ("a fact cites a paragraph that is not in the brief", "có dữ kiện ghi nguồn không có trong sách"),
        "source_excluded": ("a fact leans on a source the owner excluded", "có dữ kiện dựa vào nguồn bạn đã loại"),
        "unknown_fact": ("a chapter uses a fact that is not in the fact table", "có chương dùng dữ kiện không có trong bảng dữ kiện"),
        "disputed_no_conflict": ("a disputed fact has no conflict described, so the narration would state it as certain",
                                 "có dữ kiện còn tranh cãi nhưng chưa nói rõ chỗ tranh cãi"),
        # worker fixscript: the narration is written FROM the fact table, so a remark to the owner left in a fact gets spoken (it did, twice, in the first video made end
        # to end); taking it out is a ten-second edit before the gate, finding it after the voice is an hour of machine time
        "fact_for_owner": ("a fact's text holds a remark for the owner or an instruction, and the narration is written from it: it would be spoken",
                           "có dữ kiện chứa lời nhắn cho bạn, lời dẫn viết từ đó có thể đọc to lời nhắn ấy"),
        "off_line_share": ("the outline plans too many words for asides and background",
                           "dàn ý dành quá nhiều từ cho phần bên lề và bối cảnh"),
        "ground_mark_elsewhere": ("a fact marked as ground is outside the cold open and ground",
                                  "có dữ kiện nền nằm ngoài phần mở đầu và phần Nền"),
        "cold_open_side_fact": ("the cold open uses an aside or background fact", "phần mở đầu có dữ kiện bên lề hoặc bối cảnh"),
        # fix 4-B (2026-12-12): the engine draws no title on a chapter card whose title does not fit even when shrunk; a shorter title is a ten-second edit now
        "chapter_title_dropped": ("a chapter title is too long for the chapter card even when shrunk, so the card would show no title",
                                  "có tên chương quá dài, thẻ chương sẽ không hiện tên"),
    },
    "narration": {
        # worker ground: a ground fact must not be retold before voice generation.
        "ground_told_again": ("a later line retells a ground fact", "có dòng kể lại dữ kiện của phần nền"),
        # worker saytwice: repetition must be resolved before expensive voice generation.
        "fact_said_too_often": ("a fact is cited more than twice", "có dữ kiện được nhắc quá hai lần"),
        "return_same_words": ("a return repeats the original wording", "có lần nhắc lại dùng cùng lời"),
        "sentence_repeated": ("words repeat across narration lines", "có câu chữ bị lặp giữa các dòng"),
        "words_off_target": (f"the narration is more than {_WINDOW_PCT}% away from the sum of the outline’s chapter budgets",
                             f"số từ lời dẫn lệch quá {_WINDOW_PCT}% so với dàn ý"),
        # owner 2026-12-03: the video ends on the meaning of the whole picture; a close that ends elsewhere is cheap to fix now and an hour of voice later
        "closing_last_not_view": ("the close does not end on its reserved view", "đoạn kết chưa khép lại bằng nhận định dành cho nó"),
        "unknown_fact": ("a line cites a fact that is not in the outline", "có dòng nhắc dữ kiện không có trong dàn ý"),
        # worker fixscript: the voice that follows is about an hour of machine time and says every word of the line, so a name or a remark that should not be
        # spoken is cheap to take out now and an hour to take out later; the viewer has never heard of the books, and these two read like a review of three books
        "source_author_named": ("a line names the author of a source book, and the voice would say it (the viewer has never heard of the books)",
                                "có dòng nêu tên tác giả sách nguồn, giọng đọc sẽ đọc to tên đó"),
        "source_talk": ("a line speaks about the sources themselves (the books, a passage, a doubt about a source) or carries a remark meant for the owner, and the voice would read it aloud",
                        "có dòng nói về chính các sách nguồn hoặc mang lời nhắn dành cho chủ kênh"),
        # worker introrules: cold-open hook and naming rules
        "cold_open_missing_name": ("the cold open does not speak both the painting's name and the painter's name in ordinary speech outside quotations",
                                   "mở đầu chưa đọc tên bức tranh hoặc tên họa sĩ ngoài ngoặc kép"),
        "cold_open_no_closing_question": ("the cold open does not end with the video's core question",
                                          "mở đầu chưa kết thúc bằng câu hỏi cốt lõi"),
        "cold_open_bridge_missing": ("the cold open ends on a question without a short closing invitation",
                                     "mở đầu kết thúc bằng câu hỏi nhưng thiếu lời mời cuối"),
        "bridge_repeats": ("the cold open's closing invitation repeats an earlier video's exact line",
                           "lời mời cuối mở đầu trùng nguyên văn với video trước"),
        "cold_open_roadmap": ("the cold open uses a plan-of-the-video phrase instead of opening inside the painting and puzzle",
                              "mở đầu nói câu giới thiệu kế hoạch video thay vì đi thẳng vào tranh"),
        # worker voiceplain (2026-11-22): literature-review attribution phrases read aloud by the voice
        "attribution_phrase": ("a line attributes a claim to historians, scholars, critics or another reading instead of speaking in the channel's own voice, and the voice would read it aloud",
                               "có dòng quy nhận định cho học giả, nhà phê bình hoặc cách đọc khác thay vì kể bằng giọng của kênh"),
    },
    "picks": {
        "beat_no_pick": ("more than a quarter of the lines of the narration have no picture (up to a quarter the run goes on: the draft shows the main painting there)",
                         "hơn một phần tư số dòng lời dẫn chưa có hình"),
        "beat_unknown": ("a picture is attached to a line that is not in the narration any more", "có hình gắn vào dòng không còn trong lời dẫn"),
        # worker linekinds: the owner's first test video showed the painting for 86% of the time although half of the narration spoke of things that are not in it
        "outside_no_picture": ("more than 34% of the lines about something outside the painting show only the main painting, because no picture of the thing itself was found "
                               "(up to 34% the run goes on: the draft shows the main painting there)",
                               "hơn 34% số dòng nói về thứ ngoài bức tranh chỉ có tranh chính, chưa tìm được hình của chính thứ đó"),
    },
    "storyboard": {
        # worker viewreview: the viewer model found a remaining substantive issue.
        "review_main_painting_partial": ("the main image shows only part of the painting", "ảnh tranh chính chỉ chụp một phần tác phẩm"),
        "review_picture_mismatch": ("the picture does not show the spoken subject", "hình chưa cho thấy điều lời dẫn đang nói"),
        "review_text_wrong": ("on-screen text is wrong, duplicated, or says nothing the voice and the picture do not", "chữ trên hình sai, lặp hoặc không thêm thông tin"),
        "review_context_missing": ("a name or detail lacks its introduction or meaning", "tên hoặc chi tiết chưa được giới thiệu rõ"),
        "review_picture_repeated": ("a picture repeats for unrelated lines", "hình bị lặp ở những câu không liên quan"),
        "review_mark_unneeded": ("a ring, a dimmed frame or a label that the viewer does not need", "vòng tròn, vùng làm tối hoặc nhãn chữ mà người xem không cần"),
        "review_mark_missing": ("a small named detail needs a mark or writing needs a reading", "thiếu dấu chỉ hoặc chữ đọc"),
        "review_camera_restless": ("the camera turns back on itself, repeats a view or moves too fast to follow", "máy quay đổi hướng, lặp lại một góc nhìn hoặc chuyển động quá nhanh"),
        "audio_missing": ("the audio file does not exist", "thiếu tệp âm thanh"),
        "asset_size_mismatch": ("a picture's recorded size differs from its file: regions and camera keys are in the wrong space",
                                "kích thước ghi của một hình khác kích thước thật"),
        "first_shot_late": ("the first shot does not start at 0 s: the beginning is not covered", "cảnh đầu không bắt đầu ở giây 0"),
        "label_without_position": ("a label has no position and is not drawn", "có nhãn chưa có vị trí nên không được vẽ"),
        "end_after_audio": ("the video would end after the voice", "video dài hơn giọng đọc"),
        "canvas_not_1080p": ("the canvas is not 1920x1080", "khung hình không phải 1920x1080"),
        "map_view_coarse": ("a map is zoomed in too close: it has no detail there", "có bản đồ phóng quá gần, không có chi tiết"),
        "identity_technique_mismatch": ("a title or chapter shot does not follow the chosen identity style", "cảnh mở đầu hoặc thẻ chương không theo kiểu đã chọn"),
        "incomplete": ("an item is not filled in yet", "còn mục chưa điền đủ"),
        # --- fixdraft: what a viewer would see (bti/engine/viewchecks.py). Each of these is a look the owner rejected in the first video made end to end with a
        # real model, and the export that follows takes 15 to 25 minutes of machine time, so the run stops and the owner asks for the fix with one request.
        "upright_whole_share": ("the main painting is shown small between two black bars for more than 6% of the video (41 of 109 shots in the first real draft): "
                                "the video looks dark and the same", "bức tranh chính hiện nhỏ giữa hai dải đen quá lâu: video sẽ tối và đơn điệu"),
        "highlight_off_frame": ("a spotlight points outside the frame or at its edge: everything else is dimmed and nothing is lit",
                                "có vùng sáng nằm ngoài khung hình: tranh tối đi mà không sáng chỗ nào"),
        "highlight_too_dark": ("a spotlight leaves the frame almost black (mean luma under 32 on the 16 to 235 scale): the first export had three such stretches of five seconds",
                               "có vùng sáng làm cả khung hình gần như đen"),
        "caption_placeholder": ("a caption on the screen is a placeholder, a note to the reader or only the picture file's artist and year (\"UNKNOWN AUTHOR UNKNOWN AUTHOR, 1950\")",
                                "có dòng chữ trên hình là chữ giữ chỗ hoặc không ai viết"),
        "caption_repeats": ("a caption on the screen says the same words twice", "có dòng chữ trên hình bị lặp hai lần"),
        "text_not_in_narration": ("a place, label, figure or name on the screen is not in the narration: it may be a guess, and the owner's rule is that facts come only from the narration",
                                  "có tên, nhãn hoặc con số trên hình mà lời dẫn không nói"),
        "asset_not_in_lines": ("a shot shows a picture that no line of the narration has: the owner took it out of every line", "có cảnh dùng hình mà không dòng lời dẫn nào chọn"),
        "explainer_early": ("a diagram on its own background (map, time axis, tree, two-state picture) fills part of the first half minute: the painting leaves the screen as the viewer arrives",
                            "có sơ đồ nền riêng che mất bức tranh trong nửa phút đầu"),
        # --- catalogue (worker catalogue, 2026-11-20): what the kinds of a line call for (bti/engine/viewchecks.py); silent on a line without `kinds`
        "device_wrong_kind": ("a device (map, time axis, large figure, lit line, perspective lines, tree, two panels) is used on a line whose kind does not call for it: the owner's first video put "
                              "maps on towns that were only mentioned and a figure over the wrong picture", "có hiệu ứng (bản đồ, trục thời gian, con số lớn...) đặt vào câu không thuộc loại cần đến nó"),
        "device_too_little": ("a device has too little to show (a map with one place, a time axis with one or two dates, a key with fewer than two labels, or a tree with fewer than three entries)",
                              "có hiệu ứng chỉ có một hai mục để hiện nên không có ý nghĩa"),
        "figure_on_wrong_picture": ("a large figure is laid over another picture although the picks of its line hold the picture of the thing counted (the first video laid 42 ships over the saint)",
                                    "có con số lớn nằm trên hình không phải thứ được đếm"),
        # worker subjdraft: a named subject must be visible.
        # worker subjvis: outside image without a usable caption record.
        "borrowed_without_caption": ("a borrowed picture has no usable record for a caption", "có hình mượn chưa có thông tin để ghi chú"),
        "subject_not_on_screen": ("the named subject is not visible when spoken", "có chủ thể chưa hiện khi lời dẫn nhắc đến"),
        # pointfix: a viewer needs to locate details and read labels.
        "name_not_shown": ("a first-presented person has no on-screen name", "có người được giới thiệu nhưng chưa hiện tên"),
        "year_already_on_screen": ("a large year is already visible in a simultaneous label or caption", "năm đã hiện trong nhãn"),
        "small_detail_not_lit": ("a small named detail in the painting has no visual pointer", "có chi tiết nhỏ chưa được rọi sáng"),
        "highlight_nothing_to_dim": ("a spotlight covers so much of the frame that little can be darkened", "có vùng sáng chiếm quá nhiều khung hình"),
        "text_too_brief": ("on-screen text is not fully visible for long enough to read", "có chữ hiện quá nhanh"),
        "outside_on_painting": ("a line about something outside the painting has its picture but shows the painting for most of the line (the picture is on screen for less than 45% of it, 25% when the line has two kinds, or for less than 3.5 seconds): the viewer never sees what the narrator speaks of",
                                "có dòng nói về thứ ngoài tranh, đã có hình, nhưng vẫn chỉ hiện bức tranh"),
        "outside_picture_small": ("a picture that is not the painting is drawn smaller than 80% of its default fit: it sits small between black bars", "có hình ngoài tranh hiện nhỏ lọt thỏm giữa hai dải đen"),
        # --- panelbox (2026-11-20): the camera never leaves the painted surface of the main painting (bti/media/contentbox.py, bti/engine/viewchecks.py)
        "frame_off_painting": ("a camera key of a shot on the main painting shows more than 1% of the frame outside the painted area of the picture: a band of the museum photograph's black ground, "
                               "or of the matte past the picture's edge, stands at a side of the frame (the first test video had about a dozen such shots, the close-ups of the mirror)",
                               "có cảnh máy quay trượt ra ngoài mặt tranh: một dải đen của nền ảnh bảo tàng hiện ở mép khung hình"),
        # --- boxcam (2026-11-21): a named region must stay wholly inside the frame and arrive early enough to be seen (bti/engine/viewchecks.py)
        "camera_off_region": ("at the end of a main-painting shot pointing at a region, that region's box extends outside the frame so the viewer cannot see all of it",
                              "cuối cảnh chỉ vào một vùng của tranh chính nhưng vùng đó bị cắt mép ra ngoài khung hình"),
        "thing_arrives_late": ("a named region stays wholly inside the frame for less than 2 seconds and less than 55% of the shot, so the camera arrives too late",
                               "chi tiết được gọi tên chỉ nằm gọn trong khung quá muộn và quá ngắn nên người xem không kịp thấy"),
        # --- idfix (2026-11-21): a non-cast strip on the main painting needs a light unless its region covers > 60% of the frame (bti/engine/viewchecks.py)
        "strip_without_light": ("an X-ANN-01 strip naming a non-cast thing on the main painting has no HI-01, X-HI-01, or AN-01 on screen during the strip",
                                "nhãn gọi tên vật trên tranh chính chưa có đèn rọi hay vòng tròn cùng xuất hiện trong lúc hiện nhãn"),
        # --- pictime (2026-11-26): borrowed pictures and MAP-01 must stay on screen at least 3.0 s
        "outside_picture_brief": ("a borrowed picture or map stays on screen for less than 3.0 seconds, so the viewer barely sees it",
                                  "có hình ngoài tranh hoặc bản đồ hiện quá ngắn (dưới 3 giây), người xem chưa kịp nhìn"),
        # BRIEF-1 C.3 (2026-12-15): The Fortune Teller's channel card dropped the channel name and both title lines and the run exported it; only the export log said so
        "identity_text_does_not_fit": ("a line of the channel card or of another title card finds no place on the picture and would not be drawn (the channel name, the title or the label line)",
                                       "có dòng chữ trên thẻ tên kênh hoặc thẻ tiêu đề không có chỗ nên sẽ không hiện"),
        "outside_picture_dropped": ("a narration line with several outside pictures could not hold all of them at 3.0 seconds each, so one picture had to be dropped",
                                    "có dòng nhiều hình ngoài tranh nhưng không đủ thời lượng nên phải bỏ bớt một hình"),
    },
}
# gate -> codes that never stop the run (they stay in the log)
STOPS["picks"]["main_painting_partial"] = ("the main image shows only part of the painting",
                                         "ảnh tranh chính chỉ chụp một phần tác phẩm")
TOLERATED: dict[str, frozenset[str]] = {
    # outline_note (worker fixscript): the model's own remark to the owner (a NOTE line, never part of a fact or of the narration). The page shows it among the checks and the
    # run log keeps it with its count; it does not stop the run, because the narration never sees it and the outline already handled the thing it talks about
    "outline": frozenset({"fact_unused", "facts_overlap", "no_hook_choice", "outline_short", "outline_note", "views_none", "view_in_ground", "closing_no_view", "closing_extra_facts", "answer_budget_high", "closing_budget_high",
                          "cold_open_too_many_facts", "cold_open_budget"}),
    "narration": frozenset({
        "spoken_chars", "beat_too_long", "long_sentence", "case_ear_limits", "ear_limits", "no_show", "chapter_off_budget",
        "cold_open_late_name", "cold_open_first_line_long", "cold_open_word_count",
    }),
    # a flagged picture (size, licence or the like) is not a reason to stop: the owner said copyright is not a blocker, and a picture from the owner's own books always carries
    # the flag "unknown". The run goes on and writes the count into its log.
    # panelbox: the painted area of the main painting was not sure (`content_box_unsure`): the whole picture is used, which is the old behaviour; the warning stays in the log
    "picks": frozenset({"asset_flag", "content_box_unsure", "whole_unverified", "main_painting_mismatch"}),
    # fixdraft: `shot_short` (under 2.5 s) is a flash, not a defect of substance: the video is still watchable and the owner sees it in the list
    "storyboard": frozenset({"project_name_differs", "unknown_source", "unknown_intent", "first_shot_transition", "shot_short"}),
}
# gate -> {code: share}: the warning stops the run only when MORE than this share of the lines of the document has it (the code is also in STOPS, for the sentence)
NO_PICK_LIMIT = 0.25
OUTSIDE_NO_PICTURE_LIMIT = 0.34          # worker linekinds: of the lines about something outside the painting (kinds `outside` or `compare`), not of all lines
SHARE_LIMITS: dict[str, dict[str, float]] = {"picks": {"beat_no_pick": NO_PICK_LIMIT, "outside_no_picture": OUTSIDE_NO_PICTURE_LIMIT}}
# the number a share is of: "lines" (the lines of the narration, the default) or "outside" (the lines about something outside the painting)
SHARE_OF: dict[str, str] = {"outside_no_picture": "outside"}
# worker reviewfix: report incomplete review without stopping automatic runs.
# worker narrcheck: measure on multiple paintings before considering a gate.
TOLERATED["narration"] = TOLERATED["narration"] | frozenset({
    "softener_density", "softener_stack", "ledger_words", "instruction_echo",
    "too_many_things", "beats_too_thin", "opener_repeated", "look_invites", "i_too_few", "closing_too_long", "answer_too_long", "ending_too_long", "i_without_view", "view_unused", "fact_untold",
})

# worker echofix: observational narrator I measures remain warnings.
TOLERATED["narration"] = TOLERATED["narration"] | frozenset({"i_in_ground", "i_concludes_nothing"})

TOLERATED["storyboard"] = TOLERATED["storyboard"] | frozenset({"review_incomplete"})
# worker ground: legacy outlines and budget deviations remain warnings.
TOLERATED["outline"] = TOLERATED["outline"] | frozenset({"ground_missing", "ground_budget"})
# fix 4-B: a title the engine shrinks still shows, only smaller than the others; the log keeps the count
TOLERATED["outline"] = TOLERATED["outline"] | frozenset({"chapter_title_shrunk"})
# worker pointseq: measure named_not_seen first without blocking automatic runs.
# worker echofix: observational narrator I measures remain warnings.
TOLERATED["narration"] = TOLERATED["narration"] | frozenset({"i_in_ground", "i_concludes_nothing"})

TOLERATED["storyboard"] = TOLERATED["storyboard"] | frozenset({"review_named_not_seen"})
# worker endcard: the close against the ending card's do-not-use list. The narration's repair round has already tried to fix `close_on_do_not_use`; both stay
# in the run log with their counts and the page shows them (move them to STOPS once they are measured on a few paintings)
TOLERATED["outline"] = TOLERATED["outline"] | frozenset({"closing_on_do_not_use"})
TOLERATED["narration"] = TOLERATED["narration"] | frozenset({"close_on_do_not_use"})
TOLERATED["narration"] = TOLERATED["narration"] | frozenset({
    "off_line_over", "reader_chapter_adds_nothing", "reader_lost", "reader_answer_unprepared",
})
# New script measures are warnings. Older projects can still run with their original script structure.
TOLERATED["outline"] |= frozenset({"outro_missing"})
TOLERATED["narration"] |= frozenset({
    "cold_open_bridge_length",
    "outro_two_asks", "outro_banned", "outro_tells_fact", "outro_repeats", "hard_words",
})
UNKNOWN_WHY = ("a check the run does not know yet", "có cảnh báo mới mà chạy tự động chưa biết")

def document_path(approve_path: str, gate: str) -> str:
    """The GET route of the document of `gate`, from the path of its approval action (`.../outline/approve` -> `.../outline`; the storyboard's is
    `POST /api/projects/{pid}/approve`, its document `GET /api/projects/{pid}`)."""
    base = approve_path[: -len("/approve")] if approve_path.endswith("/approve") else approve_path
    return base


def _level(issue: dict) -> str:
    return str(issue.get("level") or "")


def share_base(code: str, lines: int | None, outside: int | None) -> int | None:
    """The number of lines the share of a warning `code` is of: `outside` for a warning of the lines about something outside the painting, else `lines`."""
    return outside if SHARE_OF.get(code) == "outside" else lines


def judge(gate: str, issues: Any, lines: int | None = None, outside: int | None = None) -> dict:
    """{errors: [...], stopping: [...], tolerated: [...]} for the issues of the document of `gate`. Each entry is the issue with `why` (English) and
    `why_vi` added (a stopping warning) or as it is (an error: its own message). `lines`: how many lines the document has (the narration's, for the picks);
    `outside`: how many of them are about something outside the painting (`outside.lines` of GET .../picks). A warning of SHARE_LIMITS passes while it is on
    no more than that share of them (unknown number of lines: it stops, the safe side)."""
    errors, stopping, tolerated = [], [], []
    stops, ok, limits = STOPS.get(gate, {}), TOLERATED.get(gate, frozenset()), SHARE_LIMITS.get(gate, {})
    rows = [i for i in (issues if isinstance(issues, list) else []) if isinstance(i, dict)]
    counts = Counter(str(i.get("code") or "") for i in rows if _level(i) in WARN_LEVELS)
    for i in rows:
        lv, code = _level(i), str(i.get("code") or "")
        if lv in ERROR_LEVELS:
            errors.append({**_brief(i), "why": str(i.get("message") or code), "why_vi": "có lỗi trong tài liệu này"})
        elif lv in WARN_LEVELS:
            base = share_base(code, lines, outside)
            if code in ok or (code in limits and isinstance(base, int) and base > 0 and counts[code] <= limits[code] * base + 1e-9):
                tolerated.append(_brief(i))
            else:
                why, why_vi = stops.get(code, UNKNOWN_WHY)
                stopping.append({**_brief(i), "why": why, "why_vi": why_vi})
    return {"errors": errors, "stopping": stopping, "tolerated": tolerated}


def _brief(i: dict) -> dict:
    out = {"code": str(i.get("code") or ""), "level": _level(i), "message": str(i.get("message") or "")[:200]}
    for k in ("chapter", "beat", "fact", "asset", "path", "shot"):
        if i.get(k) not in (None, ""):
            out[k] = i[k]
    return out


def tally(tolerated: list[dict]) -> dict[str, int]:
    """{code: how many} of the warnings the run let through (what the run log and the end of the run say)."""
    return dict(Counter(str(t.get("code") or "") for t in tolerated))


def vet(gate: str, issues: Any, lines: int | None = None, outside: int | None = None) -> tuple[str, list[dict], list[dict]]:
    """('error' | 'warning' | 'ok', the entries that stop the run, the warnings it let through)."""
    v = judge(gate, issues, lines, outside)
    if v["errors"]:
        return "error", v["errors"], v["tolerated"] + v["stopping"]
    if v["stopping"]:
        return "warning", v["stopping"], v["tolerated"]
    return "ok", [], v["tolerated"]


# worker pipewire: only these individual scorecard findings block visual exports.
def _time(value):
    if isinstance(value, (int, float)) and 0 <= value < float("inf"):
        minutes, seconds = divmod(value, 60)
        return f"{int(minutes):02d}:{seconds:05.2f}"
    return value if isinstance(value, str) and value else None


def head_cut_issues(scorecard: dict) -> list[dict]:
    """Older scorecards may omit the metric."""
    metric = next((m for m in scorecard.get("metrics") or [] if isinstance(m, dict) and m.get("key") == "head_cut_views"), {})
    items = [i for i in metric.get("items") or [] if isinstance(i, dict)]
    count = metric.get("value")
    if not items and (metric.get("ok") is False or isinstance(count, (int, float)) and count > 0):
        items = [{}]
    reason = "Khung hình cắt mất một phần đầu người."
    return [{"code": "head_cut_views", "metric": "head_cut_views", "level": "warning",
             "message": reason, "why": "the frame cuts off part of a person's head", "why_vi": reason,
             "shot": i.get("shot"), "region": i.get("region"),
             "time": _time(next((i[key] for key in ("time", "start", "at", "t0") if i.get(key) is not None), None))} for i in items]


def export_stoppers(project_dir):
    """The three faults that an agent cannot accept, even with prior approvals."""
    from bti.draft.review import _revision, load_report
    from bti.picks import doc
    from bti.scorecard.build import is_stale, load_scorecard
    from bti.visual.leftovers import items_for_project, partial_main_finding
    from .reasons import _is_vietnamese

    issues = []
    main = doc.main_whole_issue(doc.load(project_dir))
    if main and main["code"] == "main_painting_partial":
        issues.append({**main, "why_vi": main["message"], "time": _time(0)})
    try:
        report = load_report(project_dir, _revision(project_dir))
    except (OSError, ValueError, TypeError):
        report = None
    items = []
    if report:
        items = (items_for_project(project_dir, report=report) if report.get("review_kind") == "visual"
                 else report.get("warnings") or [])
    mismatches = [i for i in items if partial_main_finding(i) or i.get("code") in (
        "picture_mismatch", "named_not_seen", "review_picture_mismatch", "review_named_not_seen")]
    shots = {}
    if any(not i.get("time") and (i.get("row") or {}).get("start") is None and i.get("shot") for i in mismatches):
        from bti.engine.api import open_project
        from bti.engine.errors import DataError
        try:
            shots = {s["id"]: s.get("_t0") for s in open_project(project_dir).resolve().get("shots", [])}
        except (OSError, ValueError, KeyError, DataError):
            pass
    for item in mismatches:
        row = item.get("row") or {}
        detail = item.get("detail") or item.get("finding") or item.get("message")
        crop = partial_main_finding(item)
        code = "main_painting_partial" if crop else "picture_mismatch"
        reason = "Ảnh tranh chính chỉ chụp một phần tác phẩm." if crop else "Hình không khớp với nội dung lời dẫn."
        why = "the main image shows only part of the painting" if crop else "the picture contradicts the narration"
        if detail and _is_vietnamese(detail):
            reason += " " + detail
        issues.append({"code": code, "level": "warning", "shot": item.get("shot"),
                       "moment": item.get("moment"), "time": _time(item.get("time")) or _time(row.get("start", shots.get(item.get("shot")))),
                       "message": reason, "why": why, "why_vi": reason, "detail": detail})
    scorecard = load_scorecard(project_dir)
    if scorecard and not is_stale(project_dir, scorecard):
        issues.extend(head_cut_issues(scorecard))
    return issues


def visual_scorecard(scorecard: dict) -> tuple[list[dict], list[dict]]:
    hard, other = [], []
    labels = {
        "marks_on_person": ("a mark is on a person", "có dấu chỉ đặt lên người"),
        "biggest_mark": ("a mark exceeds the size limit", "có dấu chỉ lớn quá giới hạn"),
        "short_shots": ("a shot is shorter than the floor", "có cảnh ngắn hơn thời lượng tối thiểu"),
        "borrowed_pictures": ("a borrowed picture lasts less than three seconds", "có hình mượn hiện dưới ba giây"),
        "name_strips": ("a name strip subtitle repeats the name", "có dòng phụ lặp lại tên trên nhãn"),
    }
    metrics = scorecard.get("metrics")
    metrics = [m for m in metrics if isinstance(m, dict)] if isinstance(metrics, list) else []
    # pointrule: a valid dimming shape is not an oversized white ring.
    adjusted = []
    for metric in metrics:
        if metric.get("key") == "biggest_mark":
            items = metric.get("items") or []
            dimmed = [item for item in items if item.get("technique") in ("HI-01", "X-HI-01")]
            if dimmed:
                metric = {**metric, "items": [item for item in items if item not in dimmed],
                          "over_30_count": max(0, (metric.get("over_30_count") or 0) - len(dimmed))}
        adjusted.append(metric)
    metrics = adjusted
    missing = set(labels) - {m.get("key") for m in metrics}
    if missing:
        hard.append({"code": "validation_failed", "level": "warning", "metric": "scorecard",
                     "message": "Missing scorecard metrics: " + ", ".join(sorted(missing)),
                     "why": "the scorecard is missing required measurements", "why_vi": "bảng chấm điểm thiếu số đo bắt buộc"})
    for metric in metrics:
        key = metric.get("key")
        value = metric.get("value")
        items = metric.get("items") or []
        if key == "borrowed_picture_returns":
            other.extend({"code": key, "level": "warning", "message": str(item),
                          "why_vi": "Có hình mượn xuất hiện từ ba lượt."} for item in items)
            continue
        count = 0
        if key == "marks_on_person" or key == "short_shots":
            selected = items if value else []
            count = value
        elif key == "biggest_mark":
            selected = items if metric.get("over_30_count") else []
            count = metric.get("over_30_count")
        elif key == "borrowed_pictures":
            selected = [item for item in items if item.get("under_3s")]
            count = value.get("under_3s_count") if isinstance(value, dict) else 0
        elif key == "name_strips":
            selected = [item for item in items if item.get("sub_repeats")]
            count = value.get("sub_repeats") if isinstance(value, dict) else 0
        else:
            selected = []
        if isinstance(count, (int, float)) and count > len(selected):
            selected = [*selected, {"count_without_details": count - len(selected)}]
        hard.extend({"code": "validation_failed", "metric": key, "level": "warning", "message": str(item),
                     "why": labels[key][0], "why_vi": labels[key][1]} for item in selected)
        if not selected and metric.get("ok") is False:
            other.append({"code": key, "level": "warning", "message": str(value)})
    # BRIEF-1 C.3: a line of a title card that finds no place is never drawn. An older scorecard without the metric says nothing.
    card = next((m for m in metrics if m.get("key") == "identity_text_dropped"), None)
    if card is not None:
        for item in card.get("items") or []:
            hard.append({"code": "identity_text_does_not_fit", "metric": "identity_text_dropped", "level": "warning",
                         "message": str(item), "why": STOPS["storyboard"]["identity_text_does_not_fit"][0],
                         "why_vi": STOPS["storyboard"]["identity_text_does_not_fit"][1]})
    # mapnames: every visual scorecard must prove there is no Vietnamese text.
    text_metric = next((m for m in metrics if m.get("key") == "vietnamese_on_screen"), None)
    if text_metric is None or text_metric.get("ok") is not True or text_metric.get("value") != 0:
        hard.append({"code": "vietnamese_on_screen", "metric": "vietnamese_on_screen", "level": "warning",
                     "message": "Vietnamese text is visible or has not been checked.",
                     "why": "Vietnamese text is visible or has not been checked",
                     "why_vi": "Có chữ tiếng Việt trên màn hình hoặc chưa kiểm tra."})
    # pointrule: each C6 scorecard line is a storyboard gate.
    descriptions = {
        "pointer_not_enclosing": "Vòng tròn chưa bao hết vùng được chỉ.",
        "pointer_off_word": "Dấu chỉ lệch thời điểm đọc.",
        "pointers_asked_vs_drawn": "Có dấu chỉ được yêu cầu nhưng chưa được vẽ.",
    }
    by_key = {m.get("key"): m for m in metrics}
    for key, description in descriptions.items():
        metric = by_key.get(key)
        if metric is None or metric.get("ok") is not True:
            hard.append({"code": "validation_failed", "metric": key, "level": "warning",
                         "message": description, "why": key, "why_vi": description})
    return [*hard, *head_cut_issues(scorecard)], other

# worker unifycode: both historical spellings have the same automatic-run policy.
# worker echofix: observational narrator I measures remain warnings.
TOLERATED["narration"] = TOLERATED["narration"] | frozenset({"i_in_ground", "i_concludes_nothing"})

TOLERATED["storyboard"] = TOLERATED["storyboard"] - frozenset({"review_named_not_seen"})

# worker unifycode: combine the historical spelling in automatic-run counts.
_unifycode_judge = judge
def judge(gate: str, issues: Any, lines: int | None = None, outside: int | None = None) -> dict:
    if isinstance(issues, list):
        issues = [{**item, "code": "review_picture_mismatch"} if isinstance(item, dict) and item.get("code") == "review_named_not_seen" else item for item in issues]
    return _unifycode_judge(gate, issues, lines, outside)

# worker leftgate: register the leftovers gate in STOPS and TOLERATED.
STOPS["leftovers"] = {}
TOLERATED["leftovers"] = frozenset()

# worker cardhold: conversational narration checks are observational warnings.
TOLERATED["narration"] = TOLERATED["narration"] | frozenset({"i_bookish", "view_form_repeated"})
# brief 7: what a two-version narration job says about itself (bti/script/versions.py). None of them is about the text of the narration that was kept:
# The run goes on and its log keeps the count.
TOLERATED["narration"] |= frozenset({"judge_failed", "second_version_failed", "judge_pick_not_stored", "second_writer_unavailable"})

import json

import pytest

from bti.script import generate, prompting, reader, store
from bti.script.providers import mock
from bti.script.runner import JobError
from bti.script.validate import validate_narration
from script_helpers import make_narration
from test_jobs import MOCK, approved, run  # noqa: F401


def test_reader_prompt_shows_numbered_spoken_text_only(tproj):
    n = make_narration(sizes=(20, 20), per_chapter=1)
    n.chapters[1].title = "The Room"
    n.chapters[0].beats[0].text = "Look at the mirror."
    n.chapters[1].beats[0].text = "Two figures stand there."
    p = prompting.build_prompt("reader", tproj, narration=n)
    assert p["system"].startswith("You watch documentary videos about paintings")
    assert p["user"].startswith("PHASE: reader")
    assert "c01 COLD OPEN\n[1] Look at the mirror.\n\nc02 THE ROOM\n[2] Two figures stand there." in p["user"]
    assert not any(s in p["user"] for s in ("{{NARRATION}}", "f01", "b0001", ">> facts:", "PAY-01"))


def test_reader_parser_takes_first_object_and_filters_unknown_ids():
    from bti.script.reader import parse_reader

    n = make_narration(sizes=(20, 20), per_chapter=1)
    n.chapters[0].beats[0].text = "They handed out Leaflets and a prayer book."
    data = dict(question="What is it?", answer="A mirror.", follows="no", missing="A reflection",
                chapters=[{"id": "c02", "adds": "nothing"}, {"id": "c09", "adds": "unknown"}],
                lost=[0, 2, 3, True, "1", 2], unexplained=["The frame", 9],
                words=[" Leaflets ", "LEAFLETS", "prayer book", "leaflet", "booklet", 2, ""])
    answer = parse_reader("Before {broken} ```json\n" + json.dumps(data) + "\n``` After {}", n)
    assert answer == dict(question="What is it?", answer="A mirror.", follows=False, missing="A reflection",
                          chapters={"c02": "nothing"}, lost=[2, 1], unexplained=["The frame"],
                          words=["Leaflets", "prayer book"])
    assert parse_reader('{"follows": true}', n)["chapters"] == {}


def test_reader_parser_rejects_broken_json():
    from bti.script.reader import parse_reader

    with pytest.raises(ValueError):
        parse_reader("I could not answer. {", make_narration())


def test_reader_does_not_warn_when_cold_open_and_closing_add_nothing():
    n = make_narration()
    n.reader_review = {"rev": n.rev(), "answer": {"follows": True, "chapters": {"c01": "nothing", "c03": "nothing"}}}
    assert [i["chapter"] for i in reader.review_issues(n) if i["code"] == "reader_chapter_adds_nothing"] == []


def _read_job(approved):
    jobs, pdir = approved
    return run(jobs, "narration", pdir, lambda job: generate.run_narration(job, pdir, MOCK))


def _editor_calls():
    return [c for c in mock.CALLS if c["user"].startswith("PHASE: narration_editor")]


def _propose(monkeypatch, approved, edits, **review):
    _, pdir = approved
    complete = mock.complete
    prompts = []

    def respond(spec, system, user, **kwargs):
        if not user.startswith("PHASE: narration_editor"):
            return complete(spec, system, user, **kwargs)
        prompts.append(user)
        return json.dumps({"ops": edits(store.load_narration(pdir)), "unresolved": [],
                           "review": {"follows": True, "missing": "", "lost": [], **review}})

    monkeypatch.setattr(mock, "complete", respond)
    job = _read_job(approved)
    assert job.state == "done", job.error
    assert len(prompts) == 1 and not [c for c in mock.CALLS if c["retry"]]
    return job, prompts[0]


def _edit(b, old, new):
    return {"op": "replace_text", "beat": b.id, "old": old, "new": new}


def test_editor_preserves_reader_issues_on_final_revision(approved, monkeypatch):
    def edits(n):
        return [_edit(n.chapter("c03").beats[0], "Look closely", "Look carefully")]

    job, _ = _propose(monkeypatch, approved, edits, question="What does the mirror show?", answer="Two figures.",
                      follows=False, missing="What makes them witnesses.", chapters=[{"id": "c04", "adds": "nothing"}],
                      lost=[1], unexplained=["The frame"])
    assert job.result["reader"]["question"] == "What does the mirror show?"
    _, pdir = approved
    n = store.load_narration(pdir)
    o = store.load_outline(pdir)
    assert job.result["reader_repaired"] == ["c03"]
    assert reader.current_review(n)["ops"][0]["beat"] == n.chapter("c03").beats[0].id
    issues = {i["code"]: i for i in validate_narration(n, o) if i["code"].startswith("reader_")}
    assert issues["reader_question"]["args"]["answer"] == "Two figures."
    assert issues["reader_chapter_adds_nothing"]["chapter"] == "c04"
    assert issues["reader_lost"]["beat"] == n.chapters[0].beats[0].id
    assert issues["reader_answer_unprepared"]["args"]["missing"] == "What makes them witnesses."
    assert issues["reader_unexplained"]["args"]["unexplained"] == ["The frame"]
    n.chapters[0].beats[0].text += " Look again."
    store.save_narration(pdir, n)
    assert not any(i["code"].startswith("reader_") for i in validate_narration(store.load_narration(pdir), o))


def test_editor_receives_all_chapters_in_order_and_preserves_facts(approved, monkeypatch):
    job, prompt = _propose(monkeypatch, approved, lambda n: [], lost=[1, 2, 3],
                           chapters=[{"id": cid, "adds": "nothing"} for cid in ("c05", "c04", "c03")])
    n = store.load_narration(approved[1])
    positions = [prompt.index(b.id) for c in n.chapters for b in c.beats]
    assert positions == sorted(positions)
    assert job.result["reader"]["lost"] == [1, 2, 3]
    assert [i["chapter"] for i in job.result["issues"] if i["code"] == "reader_chapter_adds_nothing"] == ["c03","c04","c05"]
    assert "Preserve order, beat IDs, facts, show" in prompt


@pytest.mark.parametrize("fail", ["call", "parse"])
def test_reader_failure_is_an_info_issue_and_the_job_still_finishes(approved, monkeypatch, fail):
    call_model = generate.call_model

    def call(spec, system, user, job, **kw):
        if user.startswith("PHASE: narration_editor"):
            if fail == "call":
                raise JobError("http", "mock reader call failed")
            return "invalid response"
        return call_model(spec, system, user, job, **kw)

    monkeypatch.setattr(generate, "call_model", call)
    job = _read_job(approved)
    assert job.state == "done", job.error
    _, pdir = approved
    issues = validate_narration(store.load_narration(pdir), store.load_outline(pdir))
    assert any(i["level"] == "info" and i["code"] == "reader_skipped" for i in issues)


def test_reader_waits_until_all_chapters_are_written(approved):
    jobs, pdir = approved
    job = run(jobs, "narration", pdir, lambda j: generate.run_narration(j, pdir, MOCK, chapters=["c01"]))
    assert job.state == "done", job.error
    assert not _editor_calls()


def test_reader_feedback_never_overwrites_a_concurrent_owner_edit(approved, monkeypatch):
    _, pdir = approved
    call_model = generate.call_model
    first_text = "The owner changed this paragraph."

    def call(spec, system, user, job, **kw):
        if user.startswith("PHASE: narration_editor"):
            with store.script_lock(pdir):
                current = store.load_narration(pdir)
                op = _edit(current.chapter("c02").beats[0], "Look closely", "Look carefully")
                current.chapter("c03").beats[0].text = first_text
                store.save_narration(pdir, current)
            return json.dumps({"ops": [op], "unresolved": [], "review": {"follows": True, "lost": [], "missing": ""}})
        return call_model(spec, system, user, job, **kw)

    monkeypatch.setattr(generate, "call_model", call)
    job = _read_job(approved)
    assert job.state == "done", job.error
    current = store.load_narration(pdir)
    assert current.chapter("c03").beats[0].text == first_text
    assert current.chapter("c02").beats[0].text.startswith("Look closely")
    assert "reader" not in job.result
    assert not any(i["code"].startswith("reader_") for i in validate_narration(current, store.load_outline(pdir)))


def test_word_notes_reach_every_chapter_and_merge_with_other_findings():
    from script_helpers import make_outline

    n = make_narration(sizes=(20, 20, 20), per_chapter=1)
    o = make_outline()
    n.chapters.append(store.NChapter("c04", "outro", beats=[store.Beat("b0004", "Did you see the leaflets?")]))
    o.chapters.append(store.OChapter("c04", "outro"))
    for chapter in n.chapters[:3]:
        chapter.beats[0].text = "The leaflets have arrived."
    answer = reader.parse_reader(json.dumps({"words": ["leaflets"], "lost": [2]}), n)
    notes = reader.rewrite_notes(answer, n, o)
    note = ("A listener whose English is at an upper-intermediate level (B2, about IELTS 6.5) did not understand "
            "these words at first hearing: leaflets. Say the same things with everyday words in their place. "
            "When a thing has no everyday name, keep its name and explain it in a brief phrase or short follow-up "
            "sentence without bloating a long sentence. Change only the sentences that hold these words; "
            "keep every fact (never drop a fact that identifies who a figure is or explains a cause), the order of the sentences, the budget and the voice rules.")
    assert notes["c01"] == note + " Keep the painting and painter names within the first 72 words, the core question, and the closing invitation."
    assert notes["c03"] == note
    assert notes["c04"] == note + " Keep its one ask."
    assert note in notes["c02"] and "At the paragraph that begins" in notes["c02"]
    n.reader_review = {"rev": n.rev(), "answer": answer}
    warning, = [i for i in reader.review_issues(n) if i["code"] == "hard_words"]
    assert warning == {"level": "warning", "code": "hard_words", "word": "leaflets",
                       "chapter": "c01", "beat": "b0001",
                       "message": "The first-time viewer did not understand 'leaflets'."}


def test_word_findings_are_capped_after_filtering():
    n = make_narration(sizes=(20,), per_chapter=1)
    words = [f"word{i}" for i in range(23)]
    n.chapters[0].beats[0].text = " ".join(words)
    assert reader.parse_reader(json.dumps({"words": ["absent", *words]}), n)["words"] == words[:20]


def test_hard_words_in_protected_lines_are_reported_without_a_second_read(approved, monkeypatch):
    original = mock._mock_script

    def respond(user, retry, cut=False):
        return (original(user, retry, cut).replace("does this painting actually show?", "do these wall leaflets show?")
                .replace("that quiet room", "that labyrinth").replace("saw this room", "saw this labyrinth"))

    monkeypatch.setattr(mock, "_mock_script", respond)
    def edits(n):
        return [_edit(n.chapters[0].beats[-1], "leaflets", "notes"),
                _edit(n.chapters[-1].beats[0], "labyrinth", "room")]

    job, _ = _propose(monkeypatch, approved, edits, words=["leaflets", "labyrinth"])
    assert len(job.result["unresolved"]) == 2
    warnings = [i for i in job.result["issues"] if i["code"] == "hard_words"]
    assert [(i["chapter"], i["word"]) for i in warnings] == [("c01", "leaflets"), ("c07", "labyrinth")]


@pytest.mark.parametrize("mark", ["ground", "aside", "background", "step", "other"])
def test_missing_fact_severity_uses_only_current_viewer_rewrite(mark):
    from script_helpers import make_outline

    o = make_outline()
    o.facts[1].does = mark
    n = make_narration()
    n.reader_review = {"rev": n.rev(), "rewritten": ["c02"]}
    issues = validate_narration(n, o)
    missing, = [i for i in issues if i.get("fact") == "f02" and i["code"] in {"fact_untold", "fact_left_out_for_viewer"}]
    if mark in {"ground", "aside", "background"}:
        assert (missing["code"], missing["level"]) == ("fact_left_out_for_viewer", "info")
    else:
        assert (missing["code"], missing["level"]) == ("fact_untold", "warning")
    n.chapters[1].beats[0].text += " The owner changed it."
    assert any(i["code"] == "fact_untold" and i.get("fact") == "f02" for i in validate_narration(n, o))


def test_unexplained_with_paragraph_and_missing_answer_reach_rewrite_notes():
    from script_helpers import make_outline

    n = make_narration(sizes=(20, 20, 20), per_chapter=1)
    o = make_outline()
    n.chapters[0].beats[0].text = "First line in cold open."
    n.chapters[1].beats[0].text = "A sudden detail without context appears here."
    n.chapters[2].beats[0].text = "Closing sentence."
    raw = json.dumps({
        "question": "Why is it painted this way?",
        "answer": "To suit an unnamed buyer.",
        "follows": "no",
        "missing": "Earlier chapters never explained who commissioned the panel.",
        "chapters": [{"id": "c02", "adds": "Shows the detail."}],
        "lost": [],
        "unexplained": [
            {"paragraph": 2, "what": "why the detail appears here"},
            {"paragraph": 99, "what": "out of range still kept in unexplained"},
            "legacy string entry",
        ],
        "words": [],
    })
    answer = reader.parse_reader(raw, n)
    assert answer["unexplained"] == [
        "why the detail appears here",
        "out of range still kept in unexplained",
        "legacy string entry",
    ]
    assert answer["unexplained_at"] == [{"paragraph": 2, "what": "why the detail appears here"}]
    notes = reader.rewrite_notes(answer, n, o)
    assert "c02" in notes and "c01" not in notes and "c03" not in notes
    assert "A first-time viewer found these places unclear or unexplained:" in notes["c02"]
    assert "why the detail appears here" in notes["c02"]
    assert "A first-time viewer felt the answer did not follow from the earlier chapters." in notes["c02"]
    assert "Earlier chapters never explained who commissioned the panel." in notes["c02"]


@pytest.mark.parametrize("bad, code", [
    ("Historians argue that the light marks a quiet warning.", "attribution_phrase"),
    ("Another figure sits on a quiet wooden stool beside the narrow window in silence.", "sentence_repeated"),
])
def test_editor_drops_new_repetition_or_attribution_without_rewriting(approved, monkeypatch, bad, code):
    original = mock._mock_script
    overlap = "a quiet wooden stool beside the narrow window"

    def respond(user, retry, cut=False):
        text = original(user, retry, cut)
        if "Chapters to write now: c02" in user:
            return text.replace("Look closely and you will see it.", f"There is {overlap} in this room.", 1)
        return text

    monkeypatch.setattr(mock, "_mock_script", respond)
    def edits(n):
        return [_edit(n.chapter("c03").beats[0], "Look closely and you will see it.", bad)]

    job, _ = _propose(monkeypatch, approved, edits)
    assert job.result["unresolved"][0]["reason"] in {code, "return_same_words"}
    n = store.load_narration(approved[1])
    issues = validate_narration(n, store.load_outline(approved[1]))
    assert not [i for i in issues if i["code"] == code and (code == "attribution_phrase" or "quiet wooden stool" in i["words"])]


def test_initial_attribution_reaches_editor_and_is_removed(approved, monkeypatch):
    from bti.script.sourcenames import find_attribution
    original = mock._mock_script
    line = "Historians argue that the mirror reflects a second guest."

    def respond(user, retry, cut=False):
        text = original(user, retry, cut)
        if "Chapters to write now: c02" in user:
            return text.replace("Look closely and you will see it.", line, 1)
        return text

    monkeypatch.setattr(mock, "_mock_script", respond)
    def edits(n):
        return [_edit(n.chapter("c02").beats[0], line, "The mirror reflects a second guest.")]

    job, prompt = _propose(monkeypatch, approved, edits)
    assert "attribution_phrase" in prompt and line in prompt
    assert "c02" in job.result["reader_repaired"]
    n = store.load_narration(approved[1])
    assert not [b.id for c in n.chapters for b in c.beats if find_attribution(b.text)]


def test_parse_reader_validates_sentence_issues_and_rejects_hallucinations():
    n = make_narration(sizes=(20, 20), per_chapter=1)
    s1 = "Luxury prayer books showed these scenes."
    s2 = "That fire outside the inn places this snowy scene inside a calendar of the year."
    n.chapters[0].beats[0].text = "First opening sentence. Second opening sentence?"
    n.chapters[1].beats[0].text = f"{s1} {s2}"
    raw = json.dumps({
        "follows": "yes",
        "sentence_issues": [
            # Valid with extra whitespace -> matched verbatim
            {
                "paragraph": 2,
                "sentence": "That fire outside the inn   places this snowy scene inside a calendar of the year.",
                "kind": "redundant_conclusion",
                "action": "delete",
                "reason": "The preceding sentences already establish the calendar link.",
            },
            # Duplicate of the same paragraph+sentence -> dropped
            {
                "paragraph": 2,
                "sentence": s2,
                "kind": "filler",
                "action": "delete",
                "reason": "Duplicate entry.",
            },
            # Hallucinated / paraphrased sentence not in paragraph 2 -> rejected
            {
                "paragraph": 2,
                "sentence": "The fire places the scene in a calendar.",
                "kind": "redundant_conclusion",
                "action": "delete",
                "reason": "Paraphrased sentence.",
            },
            # Out-of-range paragraph -> rejected
            {"paragraph": 99, "sentence": s1, "kind": "filler", "action": "delete", "reason": "OOB."},
            {"paragraph": 0, "sentence": s1, "kind": "filler", "action": "delete", "reason": "Zero."},
            {"paragraph": True, "sentence": s1, "kind": "filler", "action": "delete", "reason": "Bool."},
            # Invalid kind -> rejected
            {"paragraph": 2, "sentence": s1, "kind": "bogus_kind", "action": "rewrite", "reason": "Bad kind."},
            # Invalid action -> rejected
            {"paragraph": 2, "sentence": s1, "kind": "unnatural", "action": "expand", "reason": "Bad action."},
            # Empty reason -> rejected
            {"paragraph": 2, "sentence": s1, "kind": "logic", "action": "rewrite", "reason": "   "},
        ],
    })
    parsed = reader.parse_reader(raw, n)
    assert parsed["sentence_issues"] == [{
        "paragraph": 2,
        "sentence": s2,
        "kind": "redundant_conclusion",
        "action": "delete",
        "reason": "The preceding sentences already establish the calendar link.",
    }]


def test_sentence_issues_rewrite_notes_and_review_issues():
    from script_helpers import make_outline

    o = make_outline()
    n = make_narration(sizes=(20, 20, 20), per_chapter=1)
    s_del = "That fire outside the inn places this snowy scene inside a calendar of the year."
    s_merge = "It repeats the same point."
    s_rew = "The folds misunderstand the drapery."
    n.chapters[0].beats[0].text = "Opening sentence."
    n.chapters[1].beats[0].text = f"Prayer books matched each month to work. {s_del} {s_merge}"
    n.chapters[2].beats[0].text = f"{s_rew} Closing thought."

    raw = json.dumps({
        "follows": "yes",
        "sentence_issues": [
            {"paragraph": 2, "sentence": s_del, "kind": "redundant_conclusion", "action": "delete", "reason": "Already established."},
            {"paragraph": 2, "sentence": s_merge, "kind": "repetition", "action": "merge", "reason": "Repeats prior line."},
            {"paragraph": 3, "sentence": s_rew, "kind": "logic", "action": "rewrite", "reason": "Folds cannot misunderstand."},
        ],
    })
    answer = reader.parse_reader(raw, n)
    notes = reader.rewrite_notes(answer, n, o)
    assert set(notes) == {"c02", "c03"}
    assert reader.is_targeted_rewrite(answer, n, o, "c02") is True
    assert reader.is_targeted_rewrite(answer, n, o, "c03") is True
    assert f'Remove the sentence "{s_del}"' in notes["c02"]
    assert f'Merge the sentence "{s_merge}"' in notes["c02"]
    assert f'Rewrite the sentence "{s_rew}"' in notes["c03"]
    assert "Leave all unaffected beats untouched" in notes["c02"]
    assert "Write this chapter again" not in notes["c02"]

    n.reader_review = {"rev": n.rev(), "answer": answer}
    issues = reader.review_issues(n)
    logic_issue = next(i for i in issues if i["code"] == "reader_sentence_logic")
    assert logic_issue["level"] == "warning"
    assert logic_issue["chapter"] == "c03" and logic_issue["beat"] == n.chapters[2].beats[0].id
    assert logic_issue["sentence"] == s_rew
    sent_issues = [i for i in issues if i["code"] == "reader_sentence_issue"]
    assert len(sent_issues) == 2
    by_kind = {i["kind"]: i for i in sent_issues}
    assert by_kind["redundant_conclusion"]["level"] == "warning"
    assert by_kind["repetition"]["level"] == "info"


def test_sentence_issues_appear_once_in_rewrite_notes():
    from script_helpers import make_outline

    o = make_outline()
    n = make_narration(sizes=(20, 20, 20), per_chapter=1)
    s_del = "That fire outside the inn places this snowy scene inside a calendar of the year."
    s_rew = "The folds misunderstand the drapery."
    n.chapters[0].beats[0].text = "Opening sentence."
    n.chapters[1].beats[0].text = f"Prayer books showed the leaflets. {s_del} {s_rew}"
    n.chapters[2].beats[0].text = "Closing thought."

    raw = json.dumps({
        "question": "Why is it painted this way?",
        "follows": "yes",
        "chapters": [{"id": "c02", "adds": "nothing"}],
        "lost": [2],
        "words": ["leaflets"],
        "sentence_issues": [
            {"paragraph": 2, "sentence": s_del, "kind": "redundant_conclusion", "action": "delete", "reason": "Already established."},
            {"paragraph": 2, "sentence": s_rew, "kind": "logic", "action": "rewrite", "reason": "Folds cannot misunderstand."},
        ],
    })
    answer = reader.parse_reader(raw, n)
    notes = reader.rewrite_notes(answer, n, o)
    note = notes["c02"]
    assert note.count("A first-time viewer flagged these specific sentences:") == 1
    assert note.count(s_del) == 1
    assert note.count(s_rew) == 1
    assert note.count("Edit only these flagged sentences") == 1
    assert "they said that it told them nothing the answer needs." in note
    assert "they could not tell why they were being told this." in note
    assert "leaflets" in note


def test_editor_sees_original_beats_and_cannot_remove_citations(approved, monkeypatch):
    def edits(n):
        b = n.chapter("c03").beats[0]
        return [{"op": "set_facts", "beat": b.id, "facts": []}, _edit(b, b.text, "")]

    job, prompt = _propose(monkeypatch, approved, edits)
    chapter = store.load_narration(approved[1]).chapter("c03")
    assert all(b.id in prompt and b.text in prompt and ", ".join(b.facts) in prompt for b in chapter.beats)
    assert "Never rewrite a chapter" in prompt
    assert "c03" not in job.result.get("reader_repaired", [])
    assert len(job.result["unresolved"]) == 2 and chapter.beats[0].facts


def test_targeted_delete_succeeds_when_required_facts_are_preserved(approved, monkeypatch):
    original = mock._mock_script
    redundant = "That fire outside the inn places this snowy scene inside a calendar of the year."

    def respond(user, retry, cut=False):
        text = original(user, retry, cut)
        if "Chapters to write now: c03" in user:
            return text.replace("\n>> facts:", f" {redundant}\n>> facts:", 1)
        return text

    monkeypatch.setattr(mock, "_mock_script", respond)
    def edits(n):
        return [_edit(n.chapter("c03").beats[0], redundant, "")]

    job, prompt = _propose(monkeypatch, approved, edits)
    assert redundant in prompt
    assert "c03" in job.result.get("reader_repaired", [])
    n = store.load_narration(approved[1])
    assert all(redundant not in b.text for b in n.chapter("c03").beats)

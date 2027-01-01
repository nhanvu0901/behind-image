import pytest

from bti.script import prompting, store
from bti.script.brief import build_brief, save_options
from bti.script.prompting import PromptError, build_prompt, render_outline
from bti.script.parse import parse_outline
from script_helpers import make_narration, make_outline


def test_outline_prompt_demands_citations_and_conflicts(tproj):
    t = build_prompt("outline", tproj, notes="Focus on the mirror.")["text"]
    assert t.startswith("PHASE: outline")
    for must in ("[PAY-01]", "cite", "FLAG EVERY CONFLICT", "certainty", "established", "disputed", "OUTLINE", "TARGET WORDS",
                 "OWNER NOTES FOR THIS RUN", "Focus on the mirror.", "ORIENT BEFORE INTRIGUE", "THE GROUND", "the two possibilities",
                 "say what each source says"):
        assert must.lower() in t.lower(), must
    assert "{{" not in t and "<!--" not in t
    assert "unreliable edition" not in t                                  # low trust text is withheld unless ticked


def test_low_trust_is_marked_in_the_prompt_when_ticked(tproj):
    save_options(tproj, {"include_low": ["grovier_nws"]})
    t = build_prompt("outline", tproj)["text"]
    assert "unreliable edition" in t and "LOW TRUST" in t


def test_every_prompt_that_speaks_of_low_trust_also_gives_the_restored_rule(tproj):
    """The prompts of the script step are outline.md and script.md; both speak of LOW TRUST sources, so both carry the RESTORED case.
    It keeps the substance of the note of the brief: a reading, never an established fact, no number, date or quotation without another source, a […] mark is
    never guessed; and it is spoken as a reading, never in the author's name (the old rule said "named once" and "say whose they are")."""
    from bti.script.brief import restored_note
    texts = {"outline": build_prompt("outline", tproj)["text"],
             "script": build_prompt("script", tproj, outline=make_outline(approved=True))["text"]}
    note = restored_note().lower()
    for name, t in texts.items():
        assert "{{" not in t and "<!--" not in t, name
        assert "Sources marked LOW TRUST" in t, name                                  # the rule for low sources is still there
        assert t.count("Sources marked RESTORED") == 1, name
        rule = t[t.index("Sources marked RESTORED"):].split("\n")[0].lower()           # the sentence(s) on that line
        assert "number, date or quotation" in rule and "never guess what a […] mark hides" in rule, name
        for word in ("established fact", "number", "date", "quotation", "another source", "[…]", "guess", "possibilities"):
            assert word in rule and word in note, (name, word)                       # the prompt and the brief's note say the same things
        assert "one reading among others" not in rule and "one reading among others" not in note, name
        assert "never in the author's name" in note and "named once" not in rule and "as the author's own" not in rule and "say whose" not in rule, name


OLD_RULES = ("name them by author", "say whose they are", "with the author named when it matters", "who says what", "name both authors",
             "with its owner and its weak point", "as the author's own", "none over 28", "within about 20 percent", "say \"{who} argues\"")


def test_the_old_rule_of_naming_the_authors_is_gone_from_every_prompt_file_and_note(tproj):
    """The cause of 95 author names in 2,060 words was in the prompts themselves: no wording of the old rule may be left in any of them."""
    from bti.script import brief as brief_mod
    texts = {f: (prompting.PROMPTS / f).read_text(encoding="utf-8") for f in ("outline.md", "script.md", "rules_voice.md", "rules_format.md")}
    texts["brief.py notes"] = brief_mod.RESTORED_NOTE + brief_mod.CARE_NOTE
    texts["built outline prompt"] = build_prompt("outline", tproj)["text"]
    texts["built script prompt"] = build_prompt("script", tproj, outline=make_outline(approved=True))["text"]
    for where, t in texts.items():
        for old in OLD_RULES:
            assert old.lower() not in t.lower(), (where, old)
    assert "Payne notes" not in texts["rules_voice.md"] and "Hodge points out" not in texts["rules_voice.md"]
    assert "says whose claim it is" not in brief_mod.CARE_NOTE and "whose claim" not in brief_mod.CARE_NOTE


def test_the_script_prompt_tells_a_narrator_not_a_reviewer(tproj):
    t = build_prompt("script", tproj, outline=make_outline(approved=True))["text"]
    for must in ("Follow the six voice principles", "NEVER speak the name of an author of a source", "\"the books\"", "\"both books\"", "\"the sources\"",
                 "\"that passage\"", "\"the book says\"", "follow HOW SURE YOU SOUND",
                 "Name a person only when that person belongs to the story itself", "Never speak a remark meant for the owner",
                 "Leave the fact out of the narration instead", "THE VIEWER HAS NEVER HEARD OF YOUR SOURCES", "not a review of books"):
        assert must in t, must
    for old_rule in ("tell the disagreement as two readings", "tell their ideas as one reading among others",
                     "one historian argues", "some historians think", "Panofsky in 1934", "most historians accept"):
        assert old_rule not in t, old_rule
    assert "{{" not in t and "<!--" not in t
    assert "NOTE:" not in t.split("YOUR TASK")[0].split("THE APPROVED OUTLINE")[1]          # the narrator is not shown the notes to the owner


def test_the_voice_rules_keep_the_fact_table_attributions_out_of_the_spoken_text():
    v = (prompting.PROMPTS / "rules_voice.md").read_text(encoding="utf-8")
    for principle in ("THE SIX PRINCIPLES", "1. ORIENT BEFORE INTRIGUE.", "2. ONE NARRATOR, THE CHANNEL'S OWN VOICE.",
                      "3. THE FIRST TIME YOU POINT AT A GESTURE, OBJECT OR SIGN, SAY IN THE SAME OR NEXT SENTENCE WHAT IT IS OR MEANS.",
                      "4. PLAIN, COMPLETE SENTENCES UNDERSTOOD AT FIRST HEARING.",
                      "5. SAY EACH POINT ONCE. RETURN TO IT AT MOST ONCE, IN NEW WORDS, FOR A NEW REASON.",
                      "6. FEELING COMES FROM THINGS, AND THE REASONING STAYS SILENT."):
        assert principle in v, principle
    assert "Every art-historical interpretation or verdict still comes from a fact the table marks `view`" in v
    own_voice = v.split("2. ONE NARRATOR,", 1)[1].split("3. THE FIRST TIME", 1)[0]
    assert "NEVER speak the name of an author of a source" in own_voice
    assert "none in the cold open or the ground, never two views in one beat" in v
    assert 'you cannot decide' in v
    assert 'THE CLOSE is your last word, at most {{CLOSING_MAX_WORDS}} words' in v   # the number comes from the code (REVIEW-main B4)
    assert 'as "I" or as a plain statement' in v and 'at most {{MAX_SENTENCE_WORDS}} words' in v
    assert 'THE TURN BACK' in v and 'WHAT THE WORK COMES TO' in v and 'THE ENDING CARD.' in v
    assert '{{ENDING_MIN_WORDS}} to {{ENDING_MAX_WORDS}} words together' in v and 'not the two possibilities' in v
    assert "what is known" in v and "never as what a book says" in v and "the channel's own voice" in v
    assert "Never quote a book about the painting" in v
    assert not __import__("re").search(r"\bat most six\b", v)                         # no count that only fits one video
    for gone in ("told as a reading", "it has been read as ... and as ...", "most historians accept"):
        assert gone not in v, gone


def test_the_outline_prompt_keeps_exact_attributions_for_the_fact_table_and_keeps_remarks_out_of_them(tproj):
    t = build_prompt("outline", tproj)["text"]
    assert "the fact table keeps the exact attributions for the owner" in t
    assert "A conflict is never a remark to the owner or an instruction" in t and "a remark placed there gets spoken" in t
    assert "put it on a NOTE line" in t and "the narrator never sees them" in t and "do not build a fact on it" in t
    assert "never plan a chapter as a comparison of the books" in t
    assert "A budget is your estimate, and the narration may run up to 30 percent under or over it" in t and "ceiling" not in t
    fmt = (prompting.PROMPTS / "rules_format.md").read_text(encoding="utf-8")
    assert "NOTE: one sentence for the owner" in prompting._format_section("outline", None)
    assert "NOTE lines" in fmt and "note: one short sentence" in prompting._format_section("script", None)


def test_the_chapter_budget_is_a_window_in_the_task_and_in_the_rules(tproj):
    o = make_outline(approved=True)                                  # c01 cold open 100, c02 the answer 200 (right before the closing), c03 closing 100
    t = build_prompt("script", tproj, outline=o)["text"]
    assert "- c01 COLD OPEN: about 100 words (70 to 90)" in t
    assert "- c02 THE ROOM: at most 80 words" in t and "- c03 CLOSING: at most 80 words" in t
    assert "Each chapter's budget is a guide, not a wall: a chapter may run up to 30 percent under or over it" in t
    assert "comes to about 400 words" in t and "{{" not in t and "aim for" not in t and "CEILING" not in t
    o.chapters[2].role = "chapter"                                   # no closing: c02 is a body chapter
    t = build_prompt("script", tproj, outline=o, chapters=["c02"])["text"]
    assert "- c02 THE ROOM: about 200 words (140 to 260)" in t


def test_the_budget_window_is_filled_in_both_prompts_and_no_placeholder_is_left(tproj):
    for t in (build_prompt("outline", tproj)["text"], build_prompt("script", tproj, outline=make_outline(approved=True))["text"]):
        assert "{{" not in t and "}}" not in t and "30 percent under or over" in t


def test_off_line_limit_is_in_the_outline_prompt(tproj):
    from bti.script.limits import OFF_LINE_MAX

    assert OFF_LINE_MAX == 1 / 3
    text = build_prompt("outline", tproj)["text"]
    assert f"at most {round(OFF_LINE_MAX * 100)} percent of the words" in text


def test_the_window_of_each_kind_of_chapter():
    from bti.script.prompting import word_range
    o = make_outline()
    cold, answer, closing = o.chapters
    assert word_range(o, cold) == (70, 90)
    cold.word_budget = 40
    assert word_range(o, cold) == (35, 52)
    cold.word_budget = 20
    assert word_range(o, cold) == (35, 35)                           # clipped to the cold open's own limits
    cold.word_budget = 200
    assert word_range(o, cold) == (90, 90)
    assert word_range(o, answer) == (0, 80)                          # the answer: at most 80
    answer.word_budget = 30
    assert word_range(o, answer) == (0, 39)
    assert word_range(o, closing) == (0, 80)                         # the closing: at most 80
    closing.word_budget = 30
    assert word_range(o, closing) == (0, 39)
    closing.role = "chapter"
    answer.word_budget = 250
    assert word_range(o, answer) == (175, 325) and word_range(o, closing) == (21, 39)


def test_one_sentence_limit_in_the_prompts_and_the_checks(tproj):
    from bti.script import stats, validate
    limit = str(stats.MAX_SENTENCE_WORDS)
    for t in (build_prompt("script", tproj, outline=make_outline(approved=True))["text"], build_prompt("outline", tproj)["text"]):
        assert "{{" not in t and f"none over {limit}" in t and "none over 28" not in t
    for f in ("outline.md", "script.md", "rules_voice.md", "rules_format.md"):
        raw = (prompting.PROMPTS / f).read_text(encoding="utf-8")
        assert "28" not in raw.replace("12 to 28 words", "") and "none over 25" not in raw                          # the number is said once, through the word MAX_SENTENCE_WORDS
    n = make_narration()
    n.chapters[0].beats[0].text = " ".join(["Word"] * (stats.MAX_SENTENCE_WORDS + 1)) + "."
    assert f"more than {limit}" in [i for i in validate.validate_narration(n, make_outline(approved=True)) if i["code"] == "long_sentence"][0]["message"]
def test_a_restored_source_reaches_the_prompt_with_its_note_and_its_text(tmp_path):
    from test_brief_trust import RESTORED_TEXT, project
    d, lib = project(tmp_path, [("grovier_nws", "restored", RESTORED_TEXT), ("hodge_aid", "low", "# Low\n\nThe lamp was lit, says this unreliable edition.\n")])
    from bti.script.brief import build_brief
    t = build_prompt("outline", d, brief=build_brief(d, library_root=lib))["text"]
    assert "[RESTORED: restored and reviewed rendering" in t and "=== SOURCE GRO: A New Way of Seeing (grovier_nws/001) [RESTORED] ===" in t
    assert "Bosch's triptych" in t and "[…]" in t and "NO FULLY TRUSTED SOURCE" in t
    assert "unreliable edition" not in t and "[LOW TRUST:" in t                       # the low text is withheld and its mark stays


def test_script_prompt_layout_rules_and_context(tproj):
    o = make_outline(approved=True)
    n = make_narration()
    p = build_prompt("script", tproj, outline=o, narration=n, chapters=["c02"])
    t = p["text"]
    assert t.startswith("PHASE: script") and p["user"] == t and p["system"]
    for must in ("FINAL SCRIPT", ">> facts:", "Chapters to write now: c02", "THE APPROVED OUTLINE", "spoken words only",
                 "THE CHAPTERS ALREADY WRITTEN", "## c01 COLD OPEN", "## c03 CLOSING", "SPOKEN TEXT RULES"):
        assert must in t, must
    assert "## c02 THE ROOM\nword" not in t.split("YOUR TASK")[0].split("THE CHAPTERS ALREADY WRITTEN")[1]    # c02 is not given as context
    whole = build_prompt("script", tproj, outline=o, narration=None)["text"]
    assert "Chapters to write now: c01, c02, c03" in whole and "THE CHAPTERS ALREADY WRITTEN\n" not in whole


def test_retry_message_is_appended(tproj):
    t = build_prompt("script", tproj, outline=make_outline(True), chapters=["c01"], retry_message="beat b1 has markup")["text"]
    assert t.rstrip().splitlines()[-2].startswith(prompting.RETRY_MARK) and "beat b1 has markup" in t


def test_task_quotes_written_cold_open_for_matching_outline_facts(tproj):
    o = make_outline()
    o.chapters[1].facts = ['f01']
    n = make_narration(per_chapter=1)
    turn = 'His first wife, Costanza, died in 1433.'
    cold = n.chapters[0]
    cold.beats[0].text = turn
    cold.beats.append(store.Beat(n.new_beat_id(), 'Who is standing here?', ['f02']))

    def task(chapters, narration=n):
        prompt = build_prompt('script', tproj, outline=o, narration=narration, chapters=chapters)['text']
        return prompt.split('YOUR TASK', 1)[1]

    later = task(['c02'])
    assert turn in later and 'f01' in later and 'Who is standing here?' not in later
    assert 'in full here in new words' in later and 'no run of four words' in later
    assert 'except names, numbers and dates' in later
    assert turn not in task(['c03'])
    assert turn not in task(['c01', 'c02'])
    assert turn not in task(['c02'], None)


def test_errors(tproj):
    with pytest.raises(PromptError):
        build_prompt("script", tproj, outline=None)
    with pytest.raises(PromptError):
        build_prompt("script", tproj, outline=make_outline(), chapters=["c42"])
    with pytest.raises(PromptError):
        build_prompt("nope", tproj)


def test_rendered_outline_is_readable_by_the_parser():
    o = make_outline()
    o.facts[0].does = "ground"
    o.hook_options = [store.Hook("h1", "Look at it."), store.Hook("h2", "Or this.")]
    o.hook_choice = "h2"
    o.chapters[-2].word_budget = 60
    o.chapters[-1].word_budget = 40
    text = render_outline(o)
    assert "f01 | ground | established | PAY-01" in text
    assert "f02 | disputed | PAY-02" in text
    r = parse_outline(text)
    assert r.ok
    back = r.outline
    assert back.thesis == o.thesis and back.hook_choice == "h2" and [h.text for h in back.hook_options] == ["Look at it.", "Or this."]
    assert [(c.id, c.title, c.word_budget, c.role, c.card, c.facts) for c in back.chapters] == \
           [(c.id, c.title, c.word_budget, c.role, c.card, c.facts) for c in o.chapters]
    assert back.facts == o.facts
    assert back.target_words == o.budget_total


def test_templates_on_disk_have_all_sections():
    for name in ("outline.md", "script.md", "rules_voice.md", "rules_format.md"):
        assert (prompting.PROMPTS / name).is_file()
    assert prompting._format_section("outline", None).startswith("OUTPUT LAYOUT FOR THE OUTLINE")
    assert prompting._format_section("script", None).startswith("OUTPUT LAYOUT FOR THE NARRATION")


def test_real_project_prompt(real_project):
    t = build_prompt("outline", real_project)["text"]
    assert "[PAY-01]" in t and "D5 THE MIRROR" in t and len(t) > 10000


def test_sentence_length_targets_and_split_examples(tproj):
    o = make_outline(approved=True)
    p = build_prompt("script", tproj, outline=o, narration=None)
    t = p["text"]
    # Check target numbers: 10 to 20 words, none over the one limit (25), one idea per sentence
    assert "10 to 20" in t
    assert "none over 25" in t
    assert "one idea per sentence" in t.lower()
    # Check that examples of split sentences are present
    assert "split" in t.lower() or "splitting" in t.lower()



def test_ground_prompt_contract():
    outline = (prompting.PROMPTS / "outline.md").read_text(encoding="utf-8")
    voice = (prompting.PROMPTS / "rules_voice.md").read_text(encoding="utf-8")
    fmt = (prompting.PROMPTS / "rules_format.md").read_text(encoding="utf-8")
    assert "second chapter is the ground" in outline and "{{GROUND_MIN}} to {{GROUND_MAX}} percent" in outline
    assert "never in a late chapter" in outline
    assert "THE GROUND comes straight after the cold open (ROLE: ground" in voice
    assert "Later chapters use the ground in a clause, never tell it again" in voice
    assert "cold_open, ground, chapter, closing or outro" in fmt
    assert "the last two are the closing and the outro" in fmt


def test_unified_cold_open_and_answer_rules_are_in_one_place():
    voice = (prompting.PROMPTS / "rules_voice.md").read_text(encoding="utf-8")
    outline = (prompting.PROMPTS / "outline.md").read_text(encoding="utf-8")
    script = (prompting.PROMPTS / "script.md").read_text(encoding="utf-8")
    card = (prompting.PROMPTS / "ending_card.md").read_text(encoding="utf-8")
    assert "THE COLD OPEN ({{COLD_OPEN_MIN_WORDS}} to {{COLD_OPEN_MAX_WORDS}} words" in voice and "NO artificial suspense" in voice and "core question" in voice
    assert "{{RULES_VOICE}}" in outline and "{{RULES_VOICE}}" in script
    assert "either-or" in voice and "why, a what or a who" in voice
    assert all("Then two strange things" not in text for text in (voice, outline, script, card))
    assert '"first_sight"' in card and '"opening"' in card


def test_instruction_limits_use_placeholders(tproj):
    from bti.script.limits import GROUND_TARGET, LOOK_INVITES_MAX, SOFTENERS_PER_1000, WORDS_PER_THING
    voice = (prompting.PROMPTS / "rules_voice.md").read_text(encoding="utf-8")
    script = (prompting.PROMPTS / "script.md").read_text(encoding="utf-8")
    outline = (prompting.PROMPTS / "outline.md").read_text(encoding="utf-8")
    assert "10 to 15 percent" not in voice + outline and "at least eight words" not in voice
    assert "More than nine in a thousand" not in script
    for phase in ("outline", "script"):
        text = build_prompt(phase, tproj, outline=make_outline(approved=True))["text"]
        assert f"{GROUND_TARGET[0]} to {GROUND_TARGET[1]} percent" in text
        assert f"at least {WORDS_PER_THING} words" not in text
        assert f"at most {LOOK_INVITES_MAX} in a script" in text
        if phase == "script":
            assert f"More than {SOFTENERS_PER_1000} in a thousand" not in text
            assert "Keep certainty on the exact claim" in text
        n = prompting.number_placeholders()
        assert "THE COLD OPEN (%s to %s words" % (n["COLD_OPEN_MIN_WORDS"], n["COLD_OPEN_MAX_WORDS"]) in text
        assert "THE CLOSE is your last word, at most %s words" % n["CLOSING_MAX_WORDS"] in text
        assert "{{" not in text


def test_requested_length_is_an_optional_outline_note(tproj):
    from bti.script.brief import save_options

    assert "The owner asks for about" not in build_prompt("outline", tproj)["text"]
    save_options(tproj, {"target_words": 1450})
    text = build_prompt("outline", tproj)["text"]
    assert text.count("The owner asks for about 1450 words.") == 1
    o = make_outline()
    o.target_words = 2000
    assert f"The whole narration comes to about {o.budget_total} words" in build_prompt("script", tproj, outline=o)["text"]
    save_options(tproj, {"target_words": None})
    assert "The owner asks for about" not in build_prompt("outline", tproj)["text"]


def test_b1_role_scoped_shapes_for_single_chapter_and_full_for_whole_script(tproj):
    o = store.Outline(
        "Why does this room hold two visitors?",
        [],
        None,
        [
            store.OChapter("c01", "cold_open", "COLD OPEN", False, "Open.", 75, ["f01"]),
            store.OChapter("c02", "ground", "THE GROUND", True, "Ground.", 180, ["f01"]),
            store.OChapter("c03", "chapter", "THE MIRROR", True, "Step.", 200, ["f02"]),
            store.OChapter("c04", "chapter", "THE ANSWER", False, "Answer.", 60, ["f02"]),
            store.OChapter("c05", "closing", "THE CLOSE", False, "Close.", 70, ["f01"]),
            store.OChapter("c06", "outro", "THE OUTRO", False, "Subscribe.", 20, []),
        ],
        [
            store.Fact("f01", "Fact one.", ["PAY-01"], "ground", "established"),
            store.Fact("f02", "Fact two.", ["HOD-01"], "step", "established"),
        ],
        605,
    )
    o.approval = {"approved": True, "sha1": o.rev(), "approved_at": "2026-12-20T00:00:00"}

    # Whole-script prompt keeps every shape section
    whole = build_prompt("script", tproj, outline=o)["text"]
    for heading in ("THE COLD OPEN (", "Three opening cues", "THE GROUND comes straight",
                    "THE CHAPTERS between the ground", "THE ANSWER is the chapter",
                    "THE CLOSE is your last word", "THE OUTRO comes after the close", "THE ENDING CARD."):
        assert heading in whole, heading
    assert "<!--" not in whole

    # Body step c03 keeps ONLY THE CHAPTERS and drops Cold Open, Ground, Answer, Close, Outro, Ending Card
    body = build_prompt("script", tproj, outline=o, chapters=["c03"])["text"]
    assert "THE CHAPTERS between the ground" in body
    assert "<!--" not in body
    for excluded in ("THE COLD OPEN (", "Three opening cues", "THE GROUND comes straight",
                     "THE ANSWER is the chapter", "THE CLOSE is your last word",
                     "THE OUTRO comes after the close", "THE ENDING CARD."):
        assert excluded not in body, excluded

    # Cold open c01 keeps Cold Open + worked examples only
    cold = build_prompt("script", tproj, outline=o, chapters=["c01"])["text"]
    assert "THE COLD OPEN (" in cold and "Three opening cues" in cold
    assert "THE GROUND comes straight" not in cold and "THE CHAPTERS between the ground" not in cold and "THE CLOSE is your last word" not in cold

    # Ground c02 keeps Ground only
    ground = build_prompt("script", tproj, outline=o, chapters=["c02"])["text"]
    assert "THE GROUND comes straight" in ground
    assert "THE COLD OPEN (" not in ground and "THE CHAPTERS between the ground" not in ground

    # Answer c04 keeps Answer + Ending Card, drops Close & Outro
    ans = build_prompt("script", tproj, outline=o, chapters=["c04"])["text"]
    assert "THE ANSWER is the chapter" in ans and "THE ANSWER AND THE CLOSE" in ans and "THE ENDING CARD." in ans
    assert "THE CLOSE is your last word" not in ans and "THE OUTRO comes after the close" not in ans

    # Closing c05 keeps Close + Ending Card, drops Answer & Outro
    clo = build_prompt("script", tproj, outline=o, chapters=["c05"])["text"]
    assert "THE CLOSE is your last word" in clo and "THE ANSWER AND THE CLOSE" in clo and "THE ENDING CARD." in clo
    assert "THE ANSWER is the chapter" not in clo and "THE OUTRO comes after the close" not in clo

    # Outro c06 keeps Outro only
    outro = build_prompt("script", tproj, outline=o, chapters=["c06"])["text"]
    assert "THE OUTRO comes after the close" in outro and "THE OUTRO (chapter with ROLE: outro)" in outro
    assert "THE COLD OPEN (" not in outro and "THE CLOSE is your last word" not in outro


def test_b2_chapter_scoped_brief_keeps_only_cited_paragraphs_and_preserves_metadata(tproj):
    o = store.Outline(
        "What is in the mirror?",
        [],
        None,
        [
            store.OChapter("c01", "cold_open", "COLD OPEN", False, "Open.", 75, ["f01"]),
            store.OChapter("c02", "chapter", "THE MIRROR", True, "Step.", 200, ["f02"]),
            store.OChapter("c03", "outro", "THE OUTRO", False, "Subscribe.", 20, []),
        ],
        [
            store.Fact("f01", "Fact citing PAY-01.", ["PAY-01"], "ground", "established"),
            store.Fact("f02", "Fact citing HOD-01.", ["HOD-01"], "step", "established"),
        ],
        295,
    )
    o.approval = {"approved": True, "sha1": o.rev(), "approved_at": "2026-12-20T00:00:00"}

    # Whole script keeps all included paragraphs
    whole = build_prompt("script", tproj, outline=o)["text"]
    assert "[PAY-01]" in whole and "[PAY-02]" in whole and "[HOD-01]" in whole

    # Single chapter c02 keeps HOD-01 only (and still keeps THE PAINTING, SOURCES, NAMED DETAILS)
    c02 = build_prompt("script", tproj, outline=o, chapters=["c02"])["text"]
    brief_part = c02.split("THE APPROVED OUTLINE")[0]
    assert "THE PAINTING" in brief_part and "SOURCES (code = source work)" in brief_part
    assert "[HOD-01]" in brief_part
    assert "[PAY-01]" not in brief_part and "[PAY-02]" not in brief_part and "[HOD-02]" not in brief_part

    # Outro has no facts -> zero source paragraph dumps, still has THE PAINTING header
    outro = build_prompt("script", tproj, outline=o, chapters=["c03"])["text"]
    outro_brief = outro.split("THE APPROVED OUTLINE")[0]
    assert "THE PAINTING" in outro_brief
    assert "[PAY-01]" not in outro_brief and "[HOD-01]" not in outro_brief and "=== SOURCE " not in outro_brief

    # Fallback: a non-outro chapter whose facts cite no paragraphs still gets the full brief
    o.facts[1].sources = []
    c02_fallback = build_prompt("script", tproj, outline=o, chapters=["c02"])["text"]
    assert "[PAY-01]" in c02_fallback.split("THE APPROVED OUTLINE")[0]

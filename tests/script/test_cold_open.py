"""Cold-open rules and validation checks (`bti/script/cold_open.py`, `bti/script/validate.py`, `prompts/`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bti.editor.script_api import make_router
from bti.script import cold_open, store, validate
from bti.script.store import Beat, Fact, NChapter, Narration, OChapter, Outline
from script_helpers import make_project

ARNOLFINI_BRIEF = {
    "painting": {
        "title": "The Arnolfini Portrait",
        "artist": "Jan van Eyck",
        "year": "1434",
        "meta": {},
    },
    "sources": [],
}

# Verbatim current Arnolfini cold open from .scratch/agy_tasks/introresearch/data/arnolfini_narration.md (chapter c01)
CURRENT_ARNOLFINI_C01 = [
    ("b0001", "Look at the back wall of this room, just above the round mirror. There, in ornate Latin script, a line of writing runs across the wall. In English it says, Jan van Eyck was here, 1434."),
    ("b0002", "So the painter tells us, in his own lettering, that he stood in this room in that year. But another date sits uneasily beside it."),
    ("b0003", "The woman most often named as the wife in green is Costanza Trenta, first wife of the merchant Giovanni Arnolfini. She died in 1433, a full year before the date on the wall."),
    ("b0004", "This small panel is crowded with detail, and repeated close looking has not settled what it means. So which is it, a wedding happening in front of us, or a memory of a woman already gone?"),
    ("b0005", "Let your eye drop from the lettering, past the mirror, to the two people standing in the room below."),
]

# Verbatim rewrite from docs/research/2026-11-21-openings-of-art-videos.md section 5
STUDY_REWRITE_C01 = [
    ("b0001", "Look at the ornate Latin writing on the back wall of this room, right above the round mirror."),
    ("b0002", "In The Arnolfini Portrait of 1434, Jan van Eyck wrote his own name across the wall in Latin. In English the line says, Jan van Eyck was here, 1434."),
    ("b0003", "So the painter tells us he stood in this room in that year. Yet another date sits uneasily beside it."),
    ("b0004", "The woman most often named as the wife in green is Costanza Trenta, first wife of the merchant Giovanni Arnolfini. She died in 1433, a full year before the date on the wall."),
    ("b0005", "Repeated close looking at this small panel has still not settled what it means. Is this a wedding happening before our eyes, or a memory of a woman already gone?"),
]


def _cold_doc(beats: list[tuple[str, str]], c01_role: str = "cold_open") -> tuple[Narration, Outline]:
    c1_words = max(100, sum(len(t.split()) for _, t in beats))
    o = Outline(
        "What does this panel actually record?",
        [],
        None,
        [
            OChapter("c01", c01_role, "COLD OPEN", False, "Hook the viewer.", c1_words, ["f01"]),
            OChapter("c02", "chapter", "THE ROOM", True, "Examine the figures.", 200, ["f01"]),
        ],
        [Fact("f01", "The inscription reads 1434.", ["PAY-01"], "established")],
        c1_words + 200,
    )
    o.approval = {"approved": True, "sha1": o.rev(), "approved_at": "2026-11-21T00:00:00"}
    n = Narration("t", "The Arnolfini Portrait", "en")
    c1 = NChapter("c01", c01_role, "COLD OPEN", False, [Beat(bid, txt, ["f01"], ["the mirror"]) for bid, txt in beats])
    body = " ".join(["Detail sentence about the green gown."] * 33)
    c2 = NChapter("c02", "chapter", "THE ROOM", True, [Beat("b0010", body, ["f01"], ["the green dress"])])
    n.chapters = [c1, c2]
    return n, o


def _warn_codes(n: Narration, o: Outline, brief: dict | None = ARNOLFINI_BRIEF) -> list[str]:
    iss = validate.validate_narration(n, o, brief=brief)
    return sorted(i["code"] for i in iss if i["level"] == "warning" and i["code"].startswith("cold_open_"))


def test_real_texts_current_arnolfini_warns_and_study_rewrite_warns():
    n_bad, o_bad = _cold_doc(CURRENT_ARNOLFINI_C01)
    bad_codes = set(_warn_codes(n_bad, o_bad))
    assert {
        "cold_open_missing_name",
        "cold_open_bridge_length",
        "cold_open_word_count",
    } <= bad_codes
    assert "cold_open_first_sentence_names" not in bad_codes

    n_ok, o_ok = _cold_doc(STUDY_REWRITE_C01)
    ok_codes = set(_warn_codes(n_ok, o_ok))
    assert "cold_open_first_sentence_names" not in ok_codes
    assert "cold_open_roadmap" not in ok_codes
    assert "cold_open_bridge_missing" in ok_codes


def test_trimmed_stock_phrases_allow_ordinary_prose_and_catch_roadmap_phrases():
    for prose in (
        "Look at the ornate gold frame around the altarpiece.",
        "Another date sits uneasily beside the signature.",
        "Close looking at the canvas reveals two sketches beneath the paint.",
        "Layers of glaze uncover an earlier portrait underneath.",
        "The triptych stands as a landmark of northern painting.",
    ):
        assert cold_open.find_roadmap(prose) == [], prose

    for stock in (
        "In this video we examine the hidden workshop.",
        "Today we look at three details.",
        "Let's dive into the background.",
        "Scholars looked for hidden meaning in the table.",
        "A rich tapestry of symbols fills the room.",
    ):
        assert cold_open.find_roadmap(stock), stock


def test_today_allows_historical_contrast_and_catches_presenter_openings():
    for prose in (
        "Today, The Hunters in the Snow is probably the most popular non-religious old painting on Christmas cards.",
        "Today, it hangs in Vienna.",
        "Today, visitors still crowd around the small oak panel.",
    ):
        assert cold_open.find_roadmap(prose) == [], prose

    for opener in (
        "Today we look at three details.",
        "Today, we're looking at the mirror.",
        "Today we'll examine the signature.",
        "Today I want to point out the shoe.",
        "Today, I'm starting with the window.",
        "Today let's start in the corner.",
        "Today, let's follow the light.",
    ):
        assert cold_open.find_roadmap(opener), opener


def test_missing_name_and_quotation_and_translated_inscription_filtering():
    # Painter named ONLY inside quotes or translated inscription still fails; sitter surname ("Arnolfini") alone is not title.
    beats = [
        ("b0001", "Look closely at the writing on the back wall."),
        ("b0002", 'In English it says, Jan van Eyck was here, 1434. Also someone wrote "Jan van Eyck". Costanza died a year earlier, but Giovanni Arnolfini commissioned the work.'),
        ("b0003", "Every object in the room waits to be inspected carefully. Look at the amber beads on the wall beside the round convex mirror right now. Is it a wedding?"),
    ]
    n, o = _cold_doc(beats)
    iss = [i for i in validate.validate_narration(n, o, brief=ARNOLFINI_BRIEF) if i["code"] == "cold_open_missing_name"]
    assert len(iss) == 1 and set(iss[0]["args"]["missing"]) == {"title", "artist"}


def test_late_name_warning_when_both_spoken_after_72_words():
    filler = " ".join(["Careful detail of the velvet sleeve here."] * 10)  # 70 words without title or painter
    beats = [
        ("b0001", "Look closely at the green sleeve near the mirror, yet hold your first assumption."),
        ("b0002", filler),
        ("b0003", "Only now do we reveal The Arnolfini Portrait by Jan van Eyck, painted in 1434. What does this double portrait mean?"),
    ]
    n, o = _cold_doc(beats)
    assert "cold_open_late_name" in _warn_codes(n, o) and "cold_open_missing_name" not in _warn_codes(n, o)


def test_first_line_length_boundary_25_vs_26_words():
    ok_first = " ".join(["Word"] * 24) + " end."  # 25 words
    bad_first = " ".join(["Word"] * 25) + " end."  # 26 words
    rest = [
        ("b0002", "In The Arnolfini Portrait of 1434, Jan van Eyck painted this puzzle, but no single detail settles why he dated the wall so late."),
        ("b0003", "Look at the shoes, the mirror, the single burning candle, and the quiet faces in front of us. Is this a wedding or a memorial?"),
    ]
    n_ok, o_ok = _cold_doc([("b0001", ok_first)] + rest)
    assert "cold_open_first_line_long" not in _warn_codes(n_ok, o_ok)
    n_bad, o_bad = _cold_doc([("b0001", bad_first)] + rest)
    assert "cold_open_first_line_long" in _warn_codes(n_bad, o_bad)


def test_closing_question_and_invitation_checks():
    only_q = [
        ("b0001", "Look closely at the round mirror hanging behind them."),
        ("b0002", "In The Arnolfini Portrait of 1434, Jan van Eyck placed a chandelier above the centre of this quiet Netherlandish interior room."),
        ("b0003", "Every texture on the panel draws our eye back to the inscriptions above the silvered glass. Is this a wedding or a memory?"),
    ]
    n1, o1 = _cold_doc(only_q)
    assert "cold_open_no_closing_question" not in _warn_codes(n1, o1)
    assert "cold_open_bridge_missing" in _warn_codes(n1, o1)

    no_q = [
        ("b0001", "Look closely at the mirror on the back wall."),
        ("b0002", "In The Arnolfini Portrait, Jan van Eyck wrote 1434, yet Costanza died in 1433 before the date."),
        ("b0003", "Every object around them sharpens the tension between the ledger entry and the Latin writing above the convex mirror on the back wall."),
    ]
    n2, o2 = _cold_doc(no_q)
    assert "cold_open_no_closing_question" in _warn_codes(n2, o2)
    assert "cold_open_bridge_missing" not in _warn_codes(n2, o2)
    assert cold_open.inspect(n2.chapters[0], ARNOLFINI_BRIEF)["bridge"] == ""

    full = [
        ("b0001", "Look closely at the round mirror hanging behind them."),
        ("b0002", "In The Arnolfini Portrait of 1434, Jan van Eyck placed a chandelier above the centre of this quiet room."),
        ("b0003", "Is this a wedding or a memory? Let's find out."),
    ]
    n3, o3 = _cold_doc(full)
    codes3 = _warn_codes(n3, o3)
    assert "cold_open_no_closing_question" not in codes3
    assert "cold_open_bridge_missing" not in codes3
    assert "cold_open_roadmap" not in codes3


def test_roadmap_phrase_check():
    beats = [
        ("b0001", "In this video, look at the round mirror."),
        ("b0002", "In The Arnolfini Portrait, Jan van Eyck painted two quiet figures, yet their dates collide across the room right in front of us."),
        ("b0003", "Notice how the light crosses the bedframe, the slippers, and the beads. Today we will explore every detail. What happened in 1434?"),
    ]
    n, o = _cold_doc(beats)
    iss = [i for i in validate.validate_narration(n, o, brief=ARNOLFINI_BRIEF) if i["code"] == "cold_open_roadmap"]
    assert len(iss) == 2 and iss[0]["beat"] == "b0001" and iss[1]["beat"] == "b0003"


def test_word_count_bounds_35_to_90():
    for words, warns in ((34, True), (35, False), (90, False), (91, True)):
        n, o = _cold_doc([("b0001", " ".join(["word"] * words) + "?")])
        assert ("cold_open_word_count" in _warn_codes(n, o)) is warns


def test_no_cold_open_chapter_in_outline_skips_cold_open_checks():
    n, o = _cold_doc(CURRENT_ARNOLFINI_C01, c01_role="chapter")
    assert _warn_codes(n, o) == []


def test_painter_epithets_and_accents():
    brief = {"painting": {"title": "Girl with a Pearl Earring", "artist": "Hans Holbein the Younger", "year": ""}, "sources": []}
    assert cold_open.painter_surnames("Hans Holbein the Younger") == ["holbein"]
    assert cold_open.painter_spoken("Holbein's line cuts sharply across the oak panel.", "Hans Holbein the Younger")
    assert cold_open.title_spoken("In Girl with a Pearl Earring, light turns soft.", brief["painting"]["title"])


def test_narration_api_surfaces_cold_open_issues(tmp_path):
    d = make_project(tmp_path, "arn")
    o = Outline(
        "Thesis?",
        [],
        None,
        [OChapter("c01", "cold_open", "COLD OPEN", False, "p", 100, ["f01"]), OChapter("c02", "chapter", "BODY", True, "p", 100, ["f01"])],
        [Fact("f01", "Fact.", ["PAY-01"], "established")],
        200,
    )
    store.save_outline(d, o)
    store.approve(d, "outline", o.rev())

    app = FastAPI()
    app.include_router(make_router(tmp_path, library_root=tmp_path / "no_lib"))
    client = TestClient(app)

    bad_text = "## c01 COLD OPEN\nToday we will look at this big painting in detail.\n>> facts: f01 | show: mirror\n\n## c02 BODY\nBody words.\n>> facts: f01 | show: whole\n"
    r = client.post("/api/projects/arn/narration/import", json={"text": bad_text})
    assert r.status_code == 200
    codes = {i["code"] for i in client.get("/api/projects/arn/narration").json()["issues"]}
    assert {"cold_open_missing_name", "cold_open_roadmap", "cold_open_word_count", "cold_open_no_closing_question"} <= codes


def test_new_open_and_first_sentence_name_checks():
    text = ("This is the Arnolfini Portrait, painted by Jan van Eyck in 1434. "
            "It seems to show Giovanni Arnolfini, an Italian merchant, standing beside his wife Costanza. "
            "But Costanza died in 1433, the year before the date on the wall. "
            "So is this a wedding, or a memory of a woman already gone? Start with these two people and see what they share.")
    n, o = _cold_doc([("b0001", text)])
    assert _warn_codes(n, o) == []
    n, o = _cold_doc([("b0001", '"The Arnolfini Portrait, by Jan van Eyck." It shows two people, but what is their story?')])
    assert "cold_open_missing_name" in _warn_codes(n, o)
    assert "cold_open_first_sentence_names" not in _warn_codes(n, o)


def test_cold_open_missing_question_or_invitation_warns_and_stops_auto_run():
    from bti.auto_run import checks

    text = (
        "Blue pigment ground from lapis lazuli once cost as much as gold. "
        "Around 1658, Johannes Vermeer spent it on a kitchen maid's apron in The Milkmaid. "
        "Nothing dramatic happens here: a woman pours milk from a clay jug into a bowl. "
        "That precious blue turns a quiet chore into something unforgettable."
    )
    brief = {"painting": {"title": "The Milkmaid", "artist": "Johannes Vermeer", "year": "1658", "meta": {}}, "sources": []}
    n, o = _cold_doc([("b0001", text)])
    issues = validate.validate_narration(n, o, brief=brief)
    cold_warnings = [i for i in issues if i["level"] == "warning" and i["code"].startswith("cold_open_")]
    assert {i["code"] for i in cold_warnings} == {"cold_open_no_closing_question"}
    assert cold_open.inspect(n.chapters[0], brief)["bridge"] == ""
    verdict, stopping, _ = checks.vet("narration", cold_warnings)
    assert verdict == "warning" and [i["code"] for i in stopping] == ["cold_open_no_closing_question"]

    n2, o2 = _cold_doc([("b0001", text + " Why did he spend so much on a maid's apron?")])
    cold_warnings2 = [i for i in validate.validate_narration(n2, o2, brief=brief) if i["level"] == "warning" and i["code"].startswith("cold_open_")]
    assert {i["code"] for i in cold_warnings2} == {"cold_open_bridge_missing"}
    verdict2, stopping2, _ = checks.vet("narration", cold_warnings2)
    assert verdict2 == "warning" and [i["code"] for i in stopping2] == ["cold_open_bridge_missing"]


def test_stock_phrases_and_prompt_list_agree():
    voice = Path("prompts/rules_voice.md").read_text().lower()
    for phrase in cold_open.STOCK_PHRASES:
        assert phrase in voice
        assert cold_open.find_roadmap("This " + phrase.upper() + " is here.")


def test_first_sentence_can_span_beats():
    n, o = _cold_doc([("b0001", "This is the Arnolfini Portrait,"), ("b0002", "painted by Jan van Eyck in 1434. But what happened here?")])
    assert "cold_open_first_sentence_names" not in _warn_codes(n, o)
    assert "cold_open_first_line_long" not in _warn_codes(n, o)


def test_possessive_titles_and_painter_names():
    # Exact Belshazzar regression: curly possessive title vs straight or curly spoken title, and painter Rembrandt van Rijn.
    assert cold_open.title_tokens("Belshazzar’s Feast") == ["belshazzar", "feast"]
    assert cold_open.title_tokens("Belshazzar's Feast") == ["belshazzar", "feast"]
    assert cold_open.title_spoken("This is Belshazzar's Feast, painted by Rembrandt van Rijn around 1635.", "Belshazzar’s Feast")
    assert cold_open.title_spoken("This is Belshazzar’s Feast, painted by Rembrandt van Rijn around 1635.", "Belshazzar’s Feast")
    assert not cold_open.title_spoken("Look at the glowing Hebrew letters painted on the dark banquet wall.", "Belshazzar’s Feast")

    # Full validation check on the real Belshazzar opening sentence.
    belshazzar_brief = {
        "painting": {"title": "Belshazzar’s Feast", "artist": "Rembrandt van Rijn", "year": "c. 1635", "meta": {}},
        "sources": [],
    }
    text = (
        "This is Belshazzar's Feast, painted by Rembrandt van Rijn around 1635. "
        "The king turns in shock toward glowing Hebrew letters floating on the dark banquet wall while wine spills from a vessel. "
        "Why does the writing run downward instead of across? Look at the wall where the king sees those letters."
    )
    n, o = _cold_doc([("b0001", text)])
    assert _warn_codes(n, o, brief=belshazzar_brief) == []

    # Unspoken title still fails cold_open_missing_name.
    missing_text = (
        "Painted by Rembrandt van Rijn around 1635, this dark canvas shows a startled king at a crowded banquet table. "
        "Wine pours from a tipped gold vessel as glowing letters appear on the wall behind him. "
        "Why does the writing run downward instead of across?"
    )
    n_miss, o_miss = _cold_doc([("b0001", missing_text)])
    miss_codes = set(_warn_codes(n_miss, o_miss, brief=belshazzar_brief))
    assert "cold_open_missing_name" in miss_codes
    assert "cold_open_first_sentence_names" not in miss_codes

    # No-possessive title ("The Ambassadors") and plural possessive ("The Ambassadors'").
    assert cold_open.title_tokens("The Ambassadors") == ["ambassadors"]
    assert cold_open.title_spoken("This is The Ambassadors, painted by Hans Holbein the Younger in 1533.", "The Ambassadors")
    assert cold_open.title_spoken("In The Ambassadors' foreground stretches a strange grey shape.", "The Ambassadors")
    assert not cold_open.title_spoken("Two men stand beside a double-tiered table in 1533.", "The Ambassadors")

    # Parenthetical alternate title: "Venus at her Mirror (The Rokeby Venus)".
    rokeby = "Venus at her Mirror (The Rokeby Venus)"
    assert cold_open.title_spoken("This is Venus at her Mirror, painted by Diego Velázquez.", rokeby)
    assert cold_open.title_spoken("This is The Rokeby Venus, painted by Diego Velázquez.", rokeby)
    assert cold_open.title_spoken("This is Venus’s Mirror, painted by Diego Velázquez.", rokeby)
    assert not cold_open.title_spoken("A reclining figure looks into a glass held by Cupid.", rokeby)
    assert not cold_open.title_spoken("Venus reclines on a dark silk cloth in Velázquez's canvas.", rokeby)

    # Painter "Rembrandt van Rijn" spoken as "Rembrandt's" (straight and curly) and trailing s' possessives.
    assert "rembrandt" in cold_open.painter_surnames("Rembrandt van Rijn")
    assert cold_open.painter_spoken("Rembrandt's light catches the tipped goblet in mid-air.", "Rembrandt van Rijn")
    assert cold_open.painter_spoken("Rembrandt’s light catches the tipped goblet in mid-air.", "Rembrandt van Rijn")
    assert not cold_open.painter_spoken("A Dutch master painted the banquet in Amsterdam.", "Rembrandt van Rijn")
    assert cold_open.painter_spoken("Rubens' brushwork sweeps across the oak panel.", "Peter Paul Rubens")
    assert cold_open.painter_spoken("Rubens’s brushwork sweeps across the oak panel.", "Peter Paul Rubens")
    assert cold_open.painter_spoken("O'Keeffe's petals fill the frame.", "Georgia O’Keeffe")


@pytest.mark.parametrize("title, spoken", [
    ("St. Eligius", "Saint Eligius"),
    ("St Eligius", "Saint Eligius"),
    ("Ste. Catherine", "Sainte Catherine"),
    ("Sainte Catherine", "Ste. Catherine"),
])
def test_saint_titles_with_or_without_the_library_abbreviation(title, spoken):
    brief = {"painting": {"title": title, "artist": "Petrus Christus"}, "sources": []}
    name_codes = {"cold_open_missing_name"}
    n, o = _cold_doc([("b0001", f"This is {spoken}, painted by Petrus Christus in 1449.")])
    assert name_codes.isdisjoint(_warn_codes(n, o, brief=brief))

    n, o = _cold_doc([("b0001", "This is Saint Barbara, painted by Petrus Christus in 1449.")])
    assert name_codes <= set(_warn_codes(n, o, brief=brief))

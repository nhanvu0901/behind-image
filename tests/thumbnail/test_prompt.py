import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "output"))

from output_helpers import Project

from bti.editor.app import create_app
from bti.output import hooks
from bti.picks.auto import session
from bti.thumbnail import helper, job, store

PROMPT = """Attach a photograph of the painting if the image model accepts uploads.
Create a YouTube thumbnail at 1280 x 720 pixels with a 16:9 aspect ratio and leave the lower right clear for the duration. Use The Dutch Portrait by Jan Vermeer, 1665. Enlarge the mirror above the woman's shoulder on the left two thirds of the frame. Keep the rest as the darkest background from the same painting. Set “Nobody Knows Her” on two lines in warm white serif lettering with Knows larger. Keep the original colours and brushwork. Use no extra text, arrows, red circles, logos, or figures."""
ANSWER = {"detail": "MIRROR", "detail_words": "the mirror above the woman's shoulder", "headline": "Nobody Knows Her",
          "key": "Knows", "lines": ["b0002"], "prompt": PROMPT, "why": "Chi tiết đến từ lời dẫn."}


KICKER = "A room in Delft"
PROMPT_K = PROMPT.replace("with Knows larger.", "with Knows larger, and “%s” small on one line below it." % KICKER)
ANSWER_K = {**ANSWER, "kicker": KICKER, "lines": ["b0002", "b0003"], "prompt": PROMPT_K}
THUMB = {"regions": [{"name": "MIRROR", "what": "A mirror"}], "youtube_title": "Who Is Beside the Mirror?"}
LINES = {"b0002": "Nobody knows her name.", "b0003": "The room is in Delft, in 1665, and 3 people lived there."}


def test_the_limits_are_the_briefs_and_live_in_constants():
    assert (helper.MIN_WORDS, helper.MAX_WORDS, helper.MAX_CHARS) == (3, 6, 44)
    assert (helper.KICKER_MIN_WORDS, helper.KICKER_MAX_WORDS, helper.KICKER_MAX_CHARS) == (2, 6, 40)
    assert "kicker" in helper.OPTIONAL_TEXT_FIELDS and "kicker" not in helper.TEXT_FIELDS       # an answer without the field is still an answer


def with_headline(headline, key, base=ANSWER):
    return {**base, "headline": headline, "key": key, "prompt": base["prompt"].replace("Nobody Knows Her", headline)}


def test_the_headline_is_three_to_six_words_and_at_most_44_characters():
    def ok(a):
        return helper.check_answer(a, LINES, THUMB)
    assert ok(with_headline("Nobody ever knew her own name", "name"))["headline"] == "Nobody ever knew her own name"      # six words
    long44 = "Nobodyyy remembered whatever happened afterw"          # 4 words, 44 characters
    assert len(long44) == 44 and ok(with_headline(long44, "afterw"))["headline"] == long44
    for bad, key in (("Nobody Knows", "Knows"),                                              # two words: the old minimum
                     ("Nobody ever knew her own real name", "name"),                         # seven words
                     (long44 + "s", "afterws"),                                              # 45 characters
                     ("Nobody Knows\nHer", "Knows")):                                        # two lines in the field (the two lines are the image's)
        with pytest.raises(helper.PromptError):
            ok(with_headline(bad, key))


def test_a_kicker_is_optional_and_is_kept_in_the_answer():
    assert helper.check_answer(ANSWER, LINES, THUMB) == {**ANSWER, "kicker": ""}             # no field: none
    assert helper.check_answer({**ANSWER, "kicker": "  "}, LINES, THUMB)["kicker"] == ""
    assert helper.check_answer(ANSWER_K, LINES, THUMB) == ANSWER_K
    assert helper.check_answer({**ANSWER_K, "kicker": " %s \n" % KICKER}, LINES, THUMB)["kicker"] == KICKER
    straight = {**ANSWER_K, "prompt": PROMPT_K.replace("“%s”" % KICKER, '"%s"' % KICKER)}
    assert helper.check_answer(straight, LINES, THUMB)["kicker"] == KICKER                   # the headline's quote rule: either kind of quotation mark
    with pytest.raises(helper.PromptError, match="kicker as text"):
        helper.check_answer({**ANSWER_K, "kicker": 7}, LINES, THUMB)


def kick(kicker, **more):
    return {**ANSWER_K, "kicker": kicker, "prompt": PROMPT_K.replace(KICKER, kicker), **more}


@pytest.mark.parametrize("kicker,says", [
    ("Delft", "2 to 6 words"),                                                               # one word
    ("A small room in Delft long ago", "2 to 6 words"),                                      # seven words
    ("Somewhere near the Oudekerk in Delftttttt", "40 characters"),                          # 41 characters
    ("A room\nin Delft", "one line"),
    ("A secret in Delft", "without bait"),
    ("In Delft!", "without bait"),
    ("Delft \u2728 room", "without bait"),
    ("Beside the canal", "chosen YouTube title"),                                            # a content word of the title
    ("Mirrors of Delft", "chosen YouTube title"),                                            # the same word in another form
    ("Nobody in Delft", "headline lacks"),                                                   # a content word of the headline again
    ("Delft, 1650", "supported by the cited"),                                               # a year the cited lines do not hold
])
def test_a_kicker_keeps_the_headlines_rules_and_never_repeats_it(kicker, says):
    assert len("Somewhere near the Oudekerk in Delftttttt") == 41
    with pytest.raises(helper.PromptError, match=says):
        helper.check_answer(kick(kicker), LINES, THUMB)


def test_a_kicker_holds_only_numbers_of_the_cited_lines_and_none_of_the_title_or_the_headline():
    assert helper.check_answer(kick("Delft, 1665"), LINES, THUMB)["kicker"] == "Delft, 1665"             # the year stands in b0003
    with pytest.raises(helper.PromptError, match="supported by the cited"):
        helper.check_answer(kick("Delft, 1665", lines=["b0002"]), LINES, THUMB)                        # ... and b0003 is not cited
    dated = {**THUMB, "youtube_title": "Who Was Beside the Mirror in 1665?"}
    with pytest.raises(helper.PromptError, match="chosen YouTube title"):
        helper.check_answer(kick("Delft, 1665"), LINES, dated)                                         # the title's own number
    numbered = with_headline("Only 3 lived there", "3", base=kick("Delft, 3 people"))
    with pytest.raises(helper.PromptError, match="headline lacks"):
        helper.check_answer(numbered, LINES, THUMB)                                                    # the headline's own number


def test_a_kicker_needs_a_headline_and_its_exact_words_in_the_prompt():
    with pytest.raises(helper.PromptError, match="Quote the kicker exactly"):
        helper.check_answer({**ANSWER_K, "prompt": PROMPT_K.replace("“%s”" % KICKER, "a small line")}, LINES, THUMB)
    with pytest.raises(helper.PromptError, match="Quote the kicker exactly"):
        helper.check_answer({**ANSWER_K, "prompt": PROMPT_K.replace("“%s”" % KICKER, "“A room in delft”")}, LINES, THUMB)
    bare = PROMPT_K.replace("Set “Nobody Knows Her” on two lines in warm white serif lettering with Knows larger", "Set no headline")
    with pytest.raises(helper.PromptError, match="Leave kicker empty"):
        helper.check_answer({**ANSWER_K, "headline": "", "key": "", "prompt": bare}, LINES, THUMB)


def example_prompt(work, detail_words, headline, key, kicker):
    words = 'Set "%s" on two lines in warm white serif lettering with %s larger' % (headline, key)
    words += ', and "%s" small on one line below it.' % kicker if kicker else "."
    return ("Attach a photograph of the painting if the image model accepts uploads.\n"
            "Create a YouTube thumbnail at 1280 x 720 pixels with a 16:9 aspect ratio and leave the lower right corner clear for the video's length. "
            "Use %s. Enlarge %s so that it fills about two thirds of the frame on the left. Keep the rest of the frame as the darkest ground of the same "
            "painting, darkened and blurred. %s Keep the painting's own colours, figures and brushwork. Add no new figure, no changed face, no added "
            "object and no modern thing. Use no other text anywhere, no arrows, no red circles, no shocked faces, no logos, no borders and no second picture. "
            "The look is quiet and dark: a museum photograph with the title of a documentary." % (work, detail_words, words))


@pytest.mark.parametrize("title,region,detail_words,headline,key,kicker,line", [
    ("Why Would Anyone Paint a Meal Nobody Finished?", "LEMON", "the half-peeled lemon at the table's edge, its rind hanging over the cloth",
     "Worth a week's wages", "wages", "Amsterdam, 1650s", "In Amsterdam in the 1650s a single lemon cost what a labourer earned in a week."),
    ("What Is the Ship Nobody Is Looking At?", "SHIP", "the one small ship with a black flag, far left, behind the fishing boats",
     "It docked in 1665", "1665", "", "The ship came into the harbour in 1665 and it carried the plague."),
    ("Who Paid for a Portrait of a Servant?", "FACE", "the sitter's face and white collar",
     "Was she painted twice?", "twice", "Leiden, about 1640", "A second picture from Leiden, made about 1640, may show the same woman."),
])
def test_the_prompts_own_examples_pass(title, region, detail_words, headline, key, kicker, line):
    """The three examples of skills/thumbnail/PROMPT.template.md section 4: what the prompt teaches must be what the check accepts."""
    template = job.TEMPLATE.read_text(encoding="utf-8")
    assert '"%s"' % headline in template and (not kicker or 'kicker "%s"' % kicker in template)       # still the template's examples
    thumb = {"regions": [{"name": region, "what": detail_words}], "youtube_title": title}
    answer = {"detail": region, "detail_words": detail_words, "headline": headline, "key": key, "lines": ["b0004"],
              "prompt": example_prompt("an invented work by an invented painter, 1650", detail_words, headline, key, kicker),
              "why": "Chi tiết và dòng chữ đều đến từ lời dẫn."}
    if kicker:
        answer["kicker"] = kicker
    got = helper.check_answer(answer, {"b0004": line}, thumb)
    assert (got["headline"], got["key"], got["kicker"]) == (headline, key, kicker)


def test_the_task_of_the_work_folder_has_every_number_filled_in(tmp_path):
    """The template names the kicker's limits as placeholders: all of them come from the helper's constants, and none reaches the model as `{{...}}`."""
    inp = SimpleNamespace(identity={"title": "The Dutch Portrait", "artist": "Jan Vermeer", "year": "1665"}, language="en", channel="Behind the Image",
                          chapters=[{"id": "c01", "lines": [{"id": "b0001", "text": "A mirror."}]}], outline={"question": "Who?"})
    root = tmp_path / "ws"
    root.mkdir()
    job.build_workspace(root, inp, "Who Is Beside the Mirror?", [{"name": "MIRROR", "what": "A mirror"}], job.TEMPLATE.read_text(encoding="utf-8"))
    task = (root / "TASK.md").read_text(encoding="utf-8")
    assert "{{" not in task and "}}" not in task
    assert "A headline of **3 to 6 words**, at most **44 characters**" in task
    assert "**2 to 6 words**, at most **40 characters**" in task
    assert "**30 steps** and **5 minutes**" in task and "90 to 220 words" in task and "Who Is Beside the Mirror?" in task
    for name in ("KICKER_MIN_WORDS", "KICKER_MAX_WORDS", "KICKER_MAX_CHARS"):
        assert "{{%s}}" % name in job.TEMPLATE.read_text(encoding="utf-8"), name                   # the template still asks for these three
    assert json.loads((root / "inputs" / "thumbnail.json").read_text(encoding="utf-8"))["youtube_title"] == "Who Is Beside the Mirror?"


def test_checker_requires_known_regions_citations_and_the_requested_format():
    thumb = {"regions": [{"name": "MIRROR", "what": "A mirror"}], "youtube_title": "Who Is Beside the Mirror?"}
    lines = {"b0002": "Nobody knows her name."}
    assert helper.check_answer(ANSWER, lines, thumb) == {**ANSWER, "kicker": ""}
    for change in ({"detail": "FAKE"}, {"lines": []}, {"lines": ["b9999"]}, {"key": "Other"},
                   {"headline": "Mirror Was Stolen"}, {"prompt": PROMPT[:30]}, {"prompt": PROMPT.replace("16:9", "4:3")},
                   {"prompt": PROMPT.replace("“Nobody Knows Her”", "a headline")}, {"why": "A mirror."}):
        with pytest.raises(helper.PromptError):
            helper.check_answer({**ANSWER, **change}, lines, thumb)
    no_headline = {**ANSWER, "headline": "", "key": "", "lines": [],
                   "prompt": PROMPT.replace("Set “Nobody Knows Her” on two lines in warm white serif lettering with Knows larger.",
                                            "Leave the thumbnail free of any words or lettering.")}
    assert helper.check_answer(no_headline, lines, thumb)["headline"] == ""


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("BTI_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    monkeypatch.setenv("BTI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BTI_AGENTS_FILE", str(tmp_path / "agents.json"))
    monkeypatch.setenv("BTI_AGENT_CHOICES_FILE", str(tmp_path / "choices.json"))
    monkeypatch.setattr(hooks, "MIN_GAP", 0)
    p = Project(tmp_path).create().outline().approve_outline().narration().approve_narration().picks()
    app = create_app(projects_root=p.root, output_root=p.out, engine_module=None, media_module=None)
    with TestClient(app) as client:
        yield client, p
    hooks.flush()
    hooks.register(p.root, None)


@pytest.mark.parametrize("answer", [ANSWER, ANSWER_K], ids=["headline only", "headline and kicker"])
def test_prompt_job_publishes_text_after_a_title_choice(project, monkeypatch, answer):
    client, p = project
    path = f"/api/projects/{p.pid}"
    endpoint = path + "/export/thumbnail-prompt"
    assert client.post(endpoint).json()["code"] == "youtube_title_needed"
    waiting = next(a for a in client.get(path + "/state").json()["next_actions"] if a["id"] == "thumbnail.prompt")
    assert not waiting["ready"] and "youtube_title_needed" in waiting["needs"]
    assert not waiting["advances"] and not waiting["gate"]

    def fake_agent(root, **kwargs):
        task = (root / "TASK.md").read_text()
        assert "{{" not in task and "90 to 220 words" in task and "**2 to 6 words**, at most **40 characters**" in task
        assert "Who Is Beside the Mirror?" in task
        workspace = json.loads((root / "inputs" / "thumbnail.json").read_text())
        assert workspace["regions"][0] == {"name": "MIRROR", "what": "Tấm gương trên tường"}
        (root / helper.OUT_FILE).write_text(json.dumps(answer), encoding="utf-8")
        assert kwargs["check_fn"]() is None
        return session.Outcome(status="ok")

    monkeypatch.setattr(session, "check_installed", lambda _model: None)
    monkeypatch.setattr(session, "run_session", fake_agent)
    base = client.get(path + "/title").json()["rev"]
    chosen = client.put(path + "/title/choose", json={"base_rev": base, "text": "Who Is Beside the Mirror?"})
    assert chosen.status_code == 200
    posted = client.post(endpoint)
    assert posted.status_code == 200, posted.text
    job_url = "/api/longjobs/" + posted.json()["job_id"]
    for _ in range(200):
        status = client.get(job_url).json()
        if status["state"] not in ("queued", "waiting", "running"):
            break
        time.sleep(0.02)
    assert status["state"] == "done", status
    prompt, kicker = answer["prompt"], answer.get("kicker", "")
    assert client.get(endpoint).json()["thumbnail_prompt"] == prompt
    assert client.get(path + "/state").json()["thumbnail_prompt"] == prompt
    file = p.out / p.key / store.OUTPUT_FILE
    assert file.read_text(encoding="utf-8") == prompt                           # the file is the prompt itself, ready to paste: nothing before or after it
    assert "“Nobody Knows Her”" in prompt and (not kicker or prompt.index("“%s”" % kicker) > prompt.index("“Nobody Knows Her”"))      # the kicker is in it, after the headline
    record = json.loads((p.d / store.FILE).read_text(encoding="utf-8"))
    assert record["kicker"] == kicker and record["headline"] == "Nobody Knows Her" and record["youtube_title"] == "Who Is Beside the Mirror?"
    assert not (file.parent / "thumbnails").exists()

    assert client.put(path + "/title/choose", json={"base_rev": chosen.json()["rev"], "text": "A New Title"}).status_code == 200
    assert hooks.flush()
    assert client.get(endpoint).json()["thumbnail_prompt"] is None
    assert not file.exists()

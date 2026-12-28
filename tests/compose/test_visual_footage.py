import json
import shutil
import subprocess
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from bti.compose import compose
from bti.compose.composer import PICTURE_PUSH
from bti.compose.schedule import _borrowed
from bti.engine.api import Project
from bti.engine.helpers import close_videos
from bti.engine.viewchecks import is_borrowed_shot
from bti.output import parts
from bti.scorecard.metrics import compute_metrics
from bti.scorecard.visual import clips_per_chapter
from bti.visual.helpers import resolve_want
from bti.visual.review import prepare_sheets


def clip_documents():
    sentences = ["Look at this painting.", "The metal is cast.", "Return to the painting."]
    words, beats, moments = [], [], []
    for i, (sentence, start, end) in enumerate(zip(sentences, [0, 5, 15], [5, 15, 20])):
        first = len(words)
        tokens = sentence.split()
        step = (end - start) / len(tokens)
        words.extend({"w": w, "s": start + j * step, "e": start + (j + 1) * step} for j, w in enumerate(tokens))
        line = f"b{i}"
        beats.append({"id": line, "chapter": "c2" if i == 2 else "c1", "w0": first, "w1": len(words)})
        moments.append({"id": f"m{i}", "line": line, "w0": first, "w1": len(words), "about": None,
                        "show": {"whole": True}, "move": "hold", "from": "whole", "say": [], "why": sentence})
    moments[1]["show"] = {"want": "w1", "else": {"whole": True}}
    timing = {"duration": 20, "chapters": [{"id": "c1", "name": "The Foundry"}, {"id": "c2", "name": "Closing"}],
              "beats": beats, "words": words}
    want = {"id": "w1", "subject": "s1", "kind": "clip", "search": "casting", "alt": [],
            "period": None, "status": "found", "picture": "clip", "tried": []}
    visual = {"schema": "bti.visual/1", "made_from": {"narration": "test", "timing": "test"},
              "cast": [{"id": "s1", "kind": "work", "name": "Foundry", "also": [], "strip": False, "sub": "", "shown_by": []}],
              "moments": moments, "wanted": [want]}
    video = {"kind": "video", "file": "media/clip.mp4", "title": "Imported footage", "caption": "Casting Film",
             "caption_by": "Dir: Alice Smith, 1920", "width": 320, "height": 180, "duration": 4,
             "credit": {"title": "Original Foundry Film", "author": "Example Archive",
                        "source": "youtube", "source_url": "https://www.youtube.com/watch?v=aaaaaaaaaaa",
                        "source_start": 12.25, "source_end": 16.25}}
    picks = {"main_asset": "main", "assets": {"main": {"file": "media/painting.png", "width": 320, "height": 180},
                                             "clip": video}}
    return visual, timing, picks


def test_clip_composes_with_style_layout_and_two_line_caption(tmp_path):
    visual, timing, picks = clip_documents()
    visual["moments"][1]["move"] = "push"
    resolved = resolve_want(visual["moments"][1]["show"], {"w1": visual["wanted"][0]})
    assert _borrowed(resolved)
    for style in ({"id": "gae"}, {"id": "gae", "clip": {"fit": "contain"}}):
        board, _ = compose(visual, timing, picks, style)
        shot, = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
        assert is_borrowed_shot(shot, picks["main_asset"])
        assert shot["slots"] == {"footage": {"asset": "clip"}}
        p = shot["params"]
        assert (p["fit"], p["contain_pct"], p["source_in_s"], p["end_behavior"], p["label"], p["label_sub"]) == (
            style.get("clip", {}).get("fit", "cover"), 86, 0, "hold", "", "")
        assert p["push_zoom"] == pytest.approx(1 + PICTURE_PUSH)
        caption, = shot["overlays"]
        assert caption["technique"] == "X-ANN-02"
        assert caption["params"]["look"] == "plain"
        assert (caption["params"]["title"], caption["params"]["artist_year"]) == ("Casting Film", "Dir: Alice Smith, 1920")

    scorecard = compute_metrics(tmp_path, sb=board, picks=picks, timing=timing, visual=visual)
    assert scorecard["clips_per_chapter"] == [{"chapter": "c1", "name": "The Foundry", "count": 1},
                                             {"chapter": "c2", "name": "Closing", "count": 0}]
    assert all(m["key"] != "clips_per_chapter" for m in scorecard["metrics"])
    assert clips_per_chapter([shot, shot], board["assets"], [(5, 10), (10, 15)], timing)[0]["count"] == 2


def test_refusing_a_clip_preserves_its_want_and_uses_the_fallback(tmp_path):
    from fastapi.testclient import TestClient
    from bti.editor.app import create_app
    from bti.visual.job import search_requests

    visual, timing, picks = clip_documents()
    project = tmp_path / "demo"
    project.mkdir()
    for name, doc in (("timing", timing), ("picks", picks)):
        (project / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    client = TestClient(create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False))
    saved = client.put("/api/projects/demo/visual", json={"visual": visual, "base_rev": None, "actor": "agent:test"})
    assert saved.status_code == 200, saved.json()
    path = "/api/projects/demo/visual/wants/w1/refuse-clip"
    assert client.post(path, json={"base_rev": "stale"}).status_code == 409
    response = client.post(path, json={"base_rev": saved.json()["rev"]})
    assert response.status_code == 200, response.json()
    updated = response.json()["visual"]
    want, = updated["wanted"]
    assert (want["status"], want["picture"], want["refused"]) == ("none", None, ["aaaaaaaaaaa"])
    assert search_requests(updated)[0]["refused"] == ["aaaaaaaaaaa"]
    board, _ = compose(updated, timing, picks, {"id": "gae"})
    assert all(shot["technique"] != "FOOT-01" for shot in board["shots"])


def test_synthetic_clip_renders_reviews_and_writes_credits(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for the local clip")
    visual, timing, picks = clip_documents()
    media = tmp_path / "media"
    media.mkdir()
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=size=320x180:rate=30:duration=4", "-vf", "format=yuv420p", "-filter_threads", "1",
                    "-an", "-c:v", "libx264", "-threads", "1", str(media / "clip.mp4")], check=True)
    assert cv2.imwrite(str(media / "painting.png"), np.full((180, 320, 3), 90, dtype=np.uint8))
    board, _ = compose(visual, timing, picks, {"id": "gae"})
    for name, doc in (("storyboard", board), ("timing", timing), ("picks", picks)):
        (tmp_path / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    project = Project(tmp_path)
    errors = [i for i in project.validate() if i["level"] == "error"]
    assert not errors
    shot, = [s for s in project.resolve()["shots"] if s["technique"] == "FOOT-01"]
    t0, t1 = shot["_t0"], shot["_t1"]
    assert t1 - t0 == pytest.approx(10)
    video = tmp_path / "rendered.mp4"
    try:
        project.render_range(t0, t1, video, width=320, fps=5, threads=1, ffmpeg=ffmpeg)
        rows, _ = prepare_sheets(project, visual, board, tmp_path / "sheets", ids=[shot["id"]])
        row, = rows
        assert [f["time"] for f in row["frames"][:3]] == pytest.approx([t0 + .001, t0 + 2, t0 + 3.999])
        assert np.array_equal(project.frame_at(t0 + 4, 320), project.frame_at(t1 - .2, 320))
    finally:
        close_videos()
    cap = cv2.VideoCapture(str(video))
    stills = tmp_path / "stills"
    stills.mkdir()
    try:
        assert cap.get(cv2.CAP_PROP_FRAME_COUNT) / cap.get(cv2.CAP_PROP_FPS) == pytest.approx(10)
        frames = []
        for name, frame_no in (("start", 0), ("middle", 10), ("end", 20)):
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)
            ok, frame = cap.read()
            assert ok
            frames.append(frame)
            assert cv2.imwrite(str(stills / f"{name}.png"), frame)
        assert all(not np.array_equal(a, b) for a, b in zip(frames, frames[1:]))
    finally:
        cap.release()

    files = SimpleNamespace(picks=picks, sb=board, pdir=tmp_path, title="Test painting", pid="test", picks_rev="test")
    folder = tmp_path / "output"
    parts.write_pictures(files, folder, basis_storyboard=True)
    credits = (folder / parts.PARTS["pictures"] / "credits.txt").read_text(encoding="utf-8")
    clip_line, = [line for line in credits.splitlines() if "aaaaaaaaaaa" in line]
    assert "Original Foundry Film" in clip_line
    assert "Example Archive" in clip_line
    assert "https://www.youtube.com/watch?v=aaaaaaaaaaa" in clip_line
    assert "12.250–16.250 s" in clip_line


@pytest.mark.parametrize("marker", ["origin", "credit_animation", "credit_generated", "anim_list"])
def test_animation_foot_shot_disables_push_zoom(marker):
    visual, timing, picks = clip_documents()
    visual["moments"][1]["move"] = "push"
    clip = picks["assets"]["clip"]
    clip["credit"] = {"source": "test"}
    if marker == "origin":
        clip["origin"] = "animation"
    elif marker == "credit_animation":
        clip["credit"] = {"source": "animation"}
    elif marker == "credit_generated":
        clip["credit"] = {"source": "generated_animation"}
    elif marker == "anim_list":
        visual["animations"] = [{"id": "a1", "style": "archival_print", "picture": "clip", "status": "done"}]

    board, _ = compose(visual, timing, picks, {"id": "gae"})
    shot, = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
    assert shot["params"]["push_zoom"] == 1.0


@pytest.mark.parametrize("source", ["pexels", "pixabay", "Pexels"])
@pytest.mark.parametrize("about_kind", [None, "thing", "work", "person"])
def test_generic_stock_broll_clip_omits_caption_overlay(source, about_kind):
    visual, timing, picks = clip_documents()
    picks["assets"]["clip"].update(
        caption="Jeweler Working on a Ring",
        caption_by="Pouring molten gold into a mold",
        credit={"source": source, "author": "Stock Author", "source_url": "https://www.pexels.com/video/12345/"},
    )
    if about_kind is None:
        visual["cast"] = []
        visual["moments"][1]["about"] = None
    else:
        visual["cast"] = [{"id": "s1", "kind": about_kind, "name": "Goldsmith", "also": [],
                           "strip": False, "sub": "metalworking craft", "shown_by": [{"picture": "clip"}]}]
        visual["moments"][1]["about"] = "s1"

    board, notes = compose(visual, timing, picks, {"id": "gae"})
    shot, = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
    assert not any(o["technique"] == "X-ANN-02" for o in shot["overlays"])
    assert any(n["rule"] == "C5" and n["what"] == "generic stock B-roll clip; caption overlay omitted" for n in notes)


@pytest.mark.parametrize("source", ["pexels", "pixabay"])
@pytest.mark.parametrize("link_mode", ["want", "shown_by", "shows"])
def test_stock_place_clip_uses_clean_cast_place_caption(source, link_mode):
    visual, timing, picks = clip_documents()
    place = {"id": "bruges", "kind": "place", "name": "Bruges", "also": [], "strip": False,
             "sub": "Flanders", "shown_by": [{"picture": "clip"}] if link_mode == "shown_by" else []}
    visual["cast"] = [place]
    visual["moments"][1]["about"] = "bruges"
    if link_mode == "want":
        visual["wanted"][0]["subject"] = "bruges"
    else:
        visual["moments"][1]["show"] = {"picture": "clip"}
        visual["wanted"] = []
    clip = picks["assets"]["clip"]
    clip.update(
        caption="Misty Canal with Historic Bridge in Bruges",
        caption_by="Stock video slug",
        credit={"source": source, "author": "Stock Author", "source_url": "https://www.pexels.com/video/67890/"},
    )
    if link_mode == "shows":
        clip["shows"] = ["bruges"]

    board, notes = compose(visual, timing, picks, {"id": "gae"})
    shot, = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
    caption, = [o for o in shot["overlays"] if o["technique"] == "X-ANN-02"]
    assert caption["params"]["title"] == "Bruges"
    assert caption["params"]["artist_year"] == "Flanders"
    assert caption["params"]["look"] == "plain"
    assert any(n["rule"] == "C5" and n["what"] == "stock place clip caption normalized to cast place name" for n in notes)


def test_stock_place_clip_handles_missing_caption_and_invalid_sub():
    visual, timing, picks = clip_documents()
    visual["cast"] = [{"id": "bruges", "kind": "place", "name": "Bruges", "also": [], "strip": False,
                       "sub": "Bruges, Belgium", "shown_by": []}]
    visual["wanted"][0]["subject"] = "bruges"
    visual["moments"][1]["about"] = "bruges"
    picks["assets"]["clip"].pop("caption")
    picks["assets"]["clip"].pop("caption_by")
    picks["assets"]["clip"]["credit"] = {"source": "pexels", "author": "Stock Author"}

    board, notes = compose(visual, timing, picks, {"id": "gae"})
    shot, = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
    caption, = [o for o in shot["overlays"] if o["technique"] == "X-ANN-02"]
    assert caption["params"]["title"] == "Bruges"
    assert caption["params"]["artist_year"] == ""
    assert caption["params"]["look"] == "plain"
    assert any(n["rule"] == "C5" and n["what"] == "stock place clip caption normalized to cast place name" for n in notes)


def test_stock_source_image_xlay_keeps_museum_caption():
    visual, timing, picks = clip_documents()
    visual["moments"][1]["show"] = {"picture": "photo"}
    visual["wanted"] = []
    picks["assets"]["photo"] = {
        "kind": "image", "file": "media/photo.jpg", "width": 800, "height": 600,
        "caption": "Bruges Belfry", "caption_by": "Museum Archive, 1905",
        "credit": {"source": "pexels", "author": "Archive"},
    }

    board, _ = compose(visual, timing, picks, {"id": "gae"})
    shot, = [s for s in board["shots"] if s["technique"] == "X-LAY-01"]
    caption, = [o for o in shot["overlays"] if o["technique"] == "X-ANN-02"]
    assert caption["params"]["title"] == "Bruges Belfry"
    assert caption["params"]["artist_year"] == "Museum Archive, 1905"


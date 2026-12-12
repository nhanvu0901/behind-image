# Short video clips in the visual path (fix 6-A, design note, 2026-12-12)

Design note only: no feature code. Answers the seven points of fix 6-A in `fixes/1.md` (section 8), says which files
6-B, 6-C and 6-D touch, and how they stay clear of fix 8 and fix 5. Read on branch `claude/animation-phase1` (`63bcd70`).
Written by an Opus worker: every prompt wording below is **proposed for Fable**; no file in `prompts/` or `skills/` was edited.

## 0. What already exists (found while reading; it changes the size of the work)

Most of the plumbing is already in the repo, from the old picks path. What is missing is the link to the visual path.

| Piece | Where | State |
|---|---|---|
| Port of `comic-book-pipeline/stages/clip_fetch.py` | `bti/media/clips.py` | Done: `youtube_search`, `parse_search_results`, `moment_queries`, `gather_candidates`, `video_metadata(_with_cues)`, `parse_vtt`, `heatmap_peaks`, `find_moments`, `score_video`, `moment_search`, `ytdlp_section_args`, `normalize` (muted, `-an`), `contact_sheet`, `fetch_section`, `import_clip`, `prune_clips_cache` (500 MB). Guarded by the A7 switch (`refuse_if_real_models_off`). |
| Editor's manual clip search and cut | `bti/picks/service.py:299` `video_search` (paid search needs `confirm_paid`), `:396` `start_clip_job`; `bti/editor/picks_api.py:197-242` | Works; `strict_licence=False` (licence recorded as an advisory flag). |
| A `clip` want in the picks search | `bti/picks/auto/search.py:14, 70, 145, 330` | Searches Pexels, Pixabay and Wikimedia Commons **as video** (free sources). Used only by the old plan format (`bti/picks/auto/shapes.py`: one clip per chapter, 4 to 10 s, owner 2026-11-18). |
| The engine | `bti/engine/techniques/footage.py` FOOT-01 | Plays a `video` asset: `source_in_s`, `speed`, `fit` cover/contain, `contain_pct`, `push_zoom`, `end_behavior` hold/loop/slow. |
| yt-dlp | `requirements.txt:13` `yt-dlp==2026.08.19`; `requirements/media.txt:4` `>=2026.08.19` | Listed; whether the server's venv has it, and node, is not known from here. |

Missing: the visual script cannot ask for a clip (`WANTED.kind` has no `clip`, `bti/visual/schema.py`), `bti/visual/job.py:7`
`search_requests` always sends `type: 'context'`, the paid YouTube search is not counted against `auto_web_search_max`, the
choose step cannot answer a time span, and the composer never emits FOOT-01 (only the old draft path did,
`bti/draft/providers/auto.py:84`).

## 1. Where clips enter: the `wanted` mechanism, kind `clip`

- **Visual script (4a).** A wanted entry gets the new kind `clip`: `{"id","subject","kind":"clip","search","alt","period",...}`,
  the other fields unchanged. A moment asks for it exactly as for a picture: `{"want": "w3", "else": {...}}`. No new `show` kind.
- **Resolved form.** The write step stores the chosen span as an asset of kind `video` (already cut to `start`..`end`, see 5),
  sets `wanted.picture` to that key, and `resolve_want` (`bti/visual/helpers.py:141`) returns `{"picture": key}` as today.
  The composer tells a clip from a picture by the asset's `kind`, not by a new show key. This is the decision that keeps 6-C off
  fix 8's lines (section 8).
- **Search (4b).** `search_requests` maps kind `clip` to the existing request `type: 'clip'`. Round one: the free video sources
  already wired (Pexels, Pixabay, Commons). Round two, only with the owner's switch on: YouTube (point 2).
- **Choose (4c).** For a clip want the sheet is a contact sheet with source time codes; the answer is
  `{"pick": n, "start": s, "end": s, "caption": {"title": "...", "by": "..."}, "shows": [...], "period": ...}`, start and end in
  the source video's seconds, `end - start` from 4 to 10 s (the owner's 2026-11-18 length, carried over from the old path).
- **No clip quota.** The old path's "one clip per chapter" (`shapes.py` `CLIPS_PER_CHAPTER = 1`, 2026-11-18) is not carried
  over: the owner's standing decision (2026-11-26) is narrow triggers and report-only checks, no per-chapter quota as an error.
  The scorecard only reports a chapter that holds more than one clip; nothing is dropped or refused for it.

## 2. The paid search stays behind the owner's switch

- YouTube candidates come only from You.com (`clips.youtube_search`, PAID). It runs only when `auto_web_search` is on
  (`bti/picks/websettings.py`), inside `bti.media.sources.web.ticket()`, and through the run's `Web` object
  (`bti/picks/auto/search.py:183`): each You.com query adds one to `web.spent`; at `web.left() == 0` the want gets `web_budget`.
- At most two queries per clip want (its `search`, then `"<search> documentary"` only when the first gave fewer than three videos),
  not the three of `moment_queries`. yt-dlp metadata and subtitles are free and not counted, but capped to the best four videos.
- Switch off: no You.com call. The free video sources are still asked (they cost nothing); with no usable candidate the want
  goes to its `else`. No agent turns the switch on; 6-B's tests use a fake `Web` and a fake search only.

## 3. What is ported from `comic-book-pipeline`, and what is not

Already ported (section 0): every function the plan lists except the two below. **6-B ports the rest:**
- `fetch_clip_section`'s fallback (`clip_fetch.py:593-680`): when a section download fails (the 403 an old yt-dlp gets), download
  the whole video once into `cache/clips/src/` and cut the same window locally. Plus `_usable_cached_video` (a broken cached
  file is set aside, not reused), and the `margin` of 2 s after `end`, trimmed again by `normalize`.
- `--js-runtimes node` is passed only when node is found (`clips._ytdlp_flags`); keep that, and report `node_missing` in
  `tool_status()` so the run's notes say why YouTube was skipped.

**Not ported:** the clip manifest, `apply_clips_to_shots`, the beat logic and the 9:16 crop of `stages/stage_5/clips.py`, and
the `config` imports. The visual script and the composer do that work here.

## 4. Server change (the owner approves it with the deploy)

yt-dlp 2026.08.19 or newer in the server's venv (`requirements.txt` pins `==2026.08.19`: proposed to change the pin to
`>=2026.08.19`, because YouTube breaks old builds), and node on PATH (yt-dlp's YouTube extraction needs a JavaScript runtime).
ffmpeg/ffprobe are already needed. Nothing is installed by a worker; the deploy brief lists the commands for the owner's yes.
At the start of a run, `clips.tool_status()` decides: tools missing means free video sources only, and a note.

## 5. Storage

- Candidate previews: for the best three YouTube videos, up to two moment windows each (`find_moments`), downloaded as sections
  at most 360p and 12 s into `<project>/cache/clips/preview/`, one contact sheet per window (`contact_sheet`, 1 frame a second,
  time codes in source seconds). Free-source videos get one sheet of the whole file.
- The chosen span is fetched once at 1080 max (`import_clip`), normalized once: H.264, yuv420p, constant 30 fps, short side at
  most 1080, no audio (`normalize`, `-an`), copied to `<project>/media/<key>.mp4` and registered as a `video` asset. Composing and
  rendering read only that file; a re-render never downloads.
- Cap: `<project>/cache/clips/` at 500 MB, oldest first (`prune_clips_cache`, already called by `import_clip`); previews are deleted
  after the choose step. Kept files in `media/` are not capped (they are the project's material).

## 6. What is recorded for credits

The asset's `credit` (built by `fetch_section`, `import_clip`): `source_url` (canonical watch URL), `author` (channel), `licence`
(the YouTube label, CC or "Standard YouTube License") and `flag` (advisory, never blocking, as in the editor today); `title` (the
video's title). 6-B adds `source_start` and `source_end` (seconds in the original). `credits.txt` in the export
(`bti/output/render.py:270`) already lists every asset on screen; 6-D checks a clip line appears there with URL, channel, title and span.

## 7. Risks

- **yt-dlp breaks** (YouTube changes): the run checks `tool_status()`; a failed fetch falls back to the free sources, then to
  `else`, with a note naming the error (`_ytdlp_error` already adds the "outdated yt-dlp" hint). Fix: update yt-dlp.
- **Rate limits**: a 429 on metadata or subtitles drops that candidate (subtitles are best effort); the host is left quiet for the
  time it states, like the other sources; nothing sleeps. The search's time cap (`SEARCH_SECONDS`) covers clips too.
- **Server off**: clips are fetched only during a run on the server; nothing runs without it. Clips already in `media/` keep working.
- **Content ID (accepted by the owner)**: a claimed clip is found by its line in `credits.txt` (URL and span). It is replaced
  without hand edits: the editor's picks page removes the asset from the want and records the video id in a new want field
  `refused` (6-C, schema); a new choose for that one want (the round-two path, `webround.second_wants`) skips refused ids,
  or the moment uses its `else`.

## 8. Files touched by 6-B, 6-C, 6-D, and the collisions

| Stage | Files |
|---|---|
| 6-B find and fetch | new `bti/picks/auto/clips.py` (round two for clip wants: counted search under `ticket()`, metadata, moments, previews, sheets); `bti/media/clips.py` (fallback, cached-file check, margin, `node_missing`, credit span); `bti/visual/job.py` (`search_requests` kind clip; `prepare_write` imports a clip pick with `import_clip`); `bti/visual/workspace.py` (clip sheets in `inputs/wants.json`); `bti/visual/job.py` `choice_errors` (start/end); a CLI entry `python -m bti.picks.auto.clips "<query>"` that refuses unless the switch is on. Tests `tests/picks`, `tests/media`. |
| 6-C show it | `bti/visual/schema.py` (`WANTED.kind` adds `clip`; `refused`); `bti/compose/composer.py` (at the tid choice, line 732: asset kind `video` gives FOOT-01, `slots.footage`, `fit: contain`, `end_behavior: hold`, `source_in_s: 0` since the file is already cut, `push_zoom = 1 + PICTURE_PUSH` when the moment pushes; the caption block at line 2081 also runs for FOOT-01, with fix 5's two lines; FOOT-01's own label strip stays empty); `bti/scorecard/visual.py` (report-only count of clips per chapter); the editor's visual-script and picks pages (kind clip, `refused`). Tests `tests/visual`, `tests/compose`, `tests/engine`, `tests/editor_frontend`. |
| 6-D check it | `bti/visual/review.py` `prepare_sheets` (frames at start, middle, end of the played span); one end-to-end test project with one clip, 10 s render. |

- **Fix 8** (`schedule.py` `_borrowed`, line 7-8, and `viewchecks.py` `is_borrowed_shot`, line 350-368). A resolved clip is
  `{"picture": key}`, so `_borrowed` already counts it, and `is_borrowed_shot` already returns true for a FOOT-01 shot whose
  `footage` asset is not the painting. **6-C changes neither line**; it adds tests that prove both. The schema change is in
  `WANTED`, not in `SHOW`, where fix 8 adds `dates` and `relations`. The composer stays shared: 6-C runs after fix 8 and rebases. `bti/scorecard/visual.py` is shared too (fix 8 edits line 95); 6-C adds a separate count there.
- **Fix 5** (two-line captions). 6-C does not write a caption path of its own: it calls fix 5's `picture_caption` (two lines) and
  its strip-less label on the X-ANN-02 overlay. A clip's caption: title of the film or footage, then "Dir: name, year" or
  "place, year filmed". 6-C starts after fix 5 is merged.
- **PR #5**: the slow push reuses `PICTURE_PUSH` (`composer.py:319`); no second push constant. `_fit_picture_above_strips` is for
  X-LAY-01's camera keys and is not used for FOOT-01; the clip's window size comes from the style (below).
- **Open until the survey (0-A)**: the window size (`contain_pct`) and whether a clip is ever full frame or in a grid. Put as
  style defaults (`style/gae`), not numbers in the composer. Proposed start value: `contain_pct` 86 on the dark ground.

## 9. Prompt wording, proposed for Fable (not applied)

- `PLAN.template.md` rule 2, after "Prefer a picture made in the period ...": "Ask for a short clip (`kind: "clip"`) only when the
  sentence is about something that moves or is done and a still cannot show it: a craft being carried out (grinding a pigment,
  gilding, casting), a place as one walks through it, a film or staging of the event the sentence tells, archive footage of the
  thing itself. For what a person or a thing looked like, a picture from the period comes first. A clip needs a whole sentence
  and its fallback (`else`)." The file-format line adds `clip` to the wanted kinds.
- `CHOOSE.template.md`: "For a clip want the sheet shows frames with the time in the source video. Choose the stretch that shows
  the thing itself, 4 to 10 seconds, and answer `start` and `end` in those seconds. The caption is the film's or footage's title,
  then 'Dir: name, year' or the place and year filmed, from the candidate's record; never what the viewer can see." (In the
  two-line form of fix 5.)

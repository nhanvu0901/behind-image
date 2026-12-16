# Analysis of Brief 1: case videos, the lost channel name, the repeated borrowed picture

Date: 2026-12-15. Base: `main` at `19695e3` (it already holds briefs 8, 9 and 10; `build/pipeline` is behind it).
Scope: analysis only. No code, test or prompt was changed. This branch holds this one file.

Material read: `BRIEF-1.md`, `MEASURES.md`, `errors-2026-12-14.md`, the two Fortune Teller JSON extracts, the Fortune Teller outline and narration, the model channel's case transcripts and the kinds tables. Every claim below about our code or prompts was read on `main` and carries its file and line.

What could not be done in the cloud: no engine run and no pytest (OpenCV is not installed here and was not installed), no model call, no web call, no project data from the owner's server. The channel card was checked with a small geometry simulation that copies the placement logic with approximate text boxes, so its pixel numbers are indications, not test results.

## 1. Short verdict

| Item | Brief's diagnosis | Kind of work | My view |
|---|---|---|---|
| A.1 channel name lost (C.3) | Correct | Code | Agree. Change (a) needs a sharper measure than "much larger than a head"; see 2. |
| Run report said "no leftovers" (C.3c) | Correct | Code | Agree. The warning exists only inside the export step today; it must move before the storyboard gate. |
| Eligius `pointer_off_word` stop (C.5) | Correct | Code | Agree. Pair by moment; the real cause of the missing mark needs owner files. |
| A.2 same picture three times (C.4) | Correct, but the cause is partly elsewhere | Prompt (Fable) + code | The alternates were asked for and not found. The stronger fix is "show the thing the sentence is about", not "find a second portrait". |
| A.3 case told as a reading (C.1, C.2) | Correct | Prompt (Fable) + code the brief does not list | Agree with the direction. Three existing prompt rules and several code checks conflict with a case and are missing from the brief's audit. Decide where the kind lives before any wording. |
| Measures (C.6) | n/a | Code | Agree. Do it early so before and after can be compared. |

Nothing in the brief is wrong about the code. The gaps are things it does not mention.

## 2. A.1 The channel name is lost on the Fortune Teller card (C.3)

### What the code does

- `bti/identity/apply.py:734` `brand_faces`: a region counts as a face when the words of its name or label include `head`, `face`, `heads` or `faces` and its box lies inside the region of a cast person. There is no size limit. The `thing` field is not read.
- `bti/engine/techniques/identity.py:1168` `_text_exclusions`: every such box is kept clear of text, at the start and the end of the camera move.
- `identity.py:1250-1287`: the card first tries to shift the whole block, then the channel name alone (`:1264` sets `name_cut = None` when no shift works), then the title lines at smaller sizes, then drops them. `:1287` records the dropped lines as `unfitted_text`.

So the brief's reading is right: a whole figure with "face" in its label blocks the screen and all three lines are dropped.

### What the simulation adds

With the nine face regions of `fortune-teller-channel-card.json`:

| Regions kept as faces | Result |
|---|---|
| All nine (as shipped) | No place for the block, none for the name, none for the title lines. All three lines dropped. This reproduces the fault. |
| Without `BEAUTY_FIGURE` only | The block still does not fit. The name fits only far down the frame, apart from the title lines. |
| Heads only (`YOUTH_HEAD`, `BEAUTY_HEAD`, `BEAUTY_CHIN`, `OLDWOMAN_HEAD`, `GIRLS_LEFT_HEADS`) | The whole block fits with one shift of about 250 px. |

Removing the one whole figure is therefore not enough. `YOUTH_BUST` ("from head to sash") and `OLDWOMAN_UPPER` ("from head to waist") match the word test too and are each about half the screen high.

### What I would change

1. **(a) Measure: containment, with a tolerance.** A region that holds another face region is a figure or a group, not a face. On this picture that rule leaves exactly the heads-only set. It needs a tolerance (the inner box counts as held when about 85 to 90% of its area is inside), because `BEAUTY_FIGURE` misses `BEAUTY_HEAD` by 2 px at the top. Reason for this measure over a size limit: head size on screen changes with the camera zoom, so a fixed size would move the existing placements; containment does not depend on zoom.
2. **Fallback for a big face-named region with no head region inside it:** keep only its top third clear. The code already uses this stand-in for a head one line below (`identity.py:1175`), so no new idea enters.
3. **(b) Agree.** The channel name is never `None`. When no clear place exists, take the shift with the least face area covered, and shrink the title lines before dropping them.
4. **(c) Agree, and it is the most important of the three.** See 3.

### Risk and tests

- Risk: any change to `brand_faces` can move the card on finished videos. Containment only removes regions, so a card that fits today still fits, but the shift can become smaller.
- Tests: a fixture built from `fortune-teller-channel-card.json` keeps three lines. `tests/identity/test_raking_sweep_default.py:250,261` (faces `["WOMAN_FACE"]`, shift 185) and `tests/engine/test_identity_raking_sweep.py` must pass unchanged. For Arnolfini, Issus and Eligius, compare the card's text position before and after on the owner's machine; the frames in the brief show the target.

## 3. The run report said "no leftovers"

- `bti/engine/api.py:135` `identity_text_warnings` can compute the dropped lines without drawing a frame.
- Its only caller is the export step, `bti/export/run.py:319`, which logs the lines and writes them into the export manifest (`:459`). `bti/identity/markfit.py:5` says the same: "the export only logs it".
- The automatic run judges the storyboard before the export (`bti/auto_run/loop.py:421`), so nothing a gate reads ever holds this warning.

Proposal: compute it when the storyboard is composed, and make it a storyboard-gate stop in `bti/auto_run/checks.py` (the `STOPS["storyboard"]` table begins near `:93`). The field `text` (the channel name) always stops. A dropped title line stops too at first; it can be relaxed later. There is a precedent with the same shape: `chapter_title_dropped` stops the outline gate (`checks.py:52`).

Test: a storyboard whose brand card drops a line makes `judge` stop with a hint; one that fits passes. Add the code to the list in `docs/AGENT_API.md` (the doc is generated from the tables).

## 4. The Eligius `pointer_off_word` stop (C.5)

- `bti/scorecard/pointer.py:129`: a request is paired with any unused mark of the same region anywhere in the video (`m["region"] == req["region"]`), and the nearest in time wins. A request at 256.4 s with no mark of its own therefore takes the mark at 545.7 s and is reported as "off the word" (`:134`). The brief is right.
- All three pointer measures are hard stops (`bti/auto_run/checks.py:288`, messages at `:349-351`).

Proposal:
1. Pair a request only with a mark in a shot of its own moment (or a shot whose time span holds the spoken word). Assign nearest pairs first, not in request order, so two requests on one region in one moment cannot swap marks.
2. A request with no such mark is "not drawn", with the composer's note as its reason (the composer already writes notes with moment, region and rule, for example `bti/compose/composer.py:1922`).
3. An unpaired mark is reported as today.

Honest consequence: after the fix the Eligius run can still stop, now on `pointers_asked_vs_drawn`, if the composer left no reason for m39. That is the true fault and the right stop.

Why the mark at 4:16 was not drawn cannot be told from the cloud. Files needed: see 9.

Tests: one unit test with two moments on one region (the Eligius shape: request in m39, mark in a later shot) expects "not drawn", not "off the word"; the existing pointer tests stay green.

## 5. A.2 The same picture of Christopher Wright three times (C.4)

### What the code and prompt do

- `skills/visual_plan/PLAN.template.md:23` limits how often a **region** returns. No sentence limits a **borrowed picture**. The brief is right.
- The same template tells the planner to show "a person the sentence is about: their face or figure". In a case, three sentences in a row report what one man claimed, so the rule itself asks for his face three times.
- One `wanted` entry gets one pick (`bti/visual/job.py:25`).

### What the brief misses

1. **The alternates were asked for and not found.** `errors-2026-12-14.md` item 2 lists Wright's 1984 book, Joos van Cleve's Virgin and Child and the 1972 exhibition among the pictures not found. A rule that asks for "a different picture of him" would have fallen back to the same portrait again. The rule that would have helped is: when a sentence reports what a named person claimed about a thing, show the thing (the collar, the word, the other painting), and show the person when he enters the story and at most once more.
2. **No schema change is needed.** `bti/visual/validate.py:242` requires unique ids only, so two `wanted` entries can already share a subject. What is missing is a check that two entries of one subject do not pick the same source picture. "Keep the runner-up" is optional.
3. **Rights.** The only Wright photo is a web image of a living person with the licence flag "unknown" (`fortune-teller-wright-shots.json`). A second such photo doubles that exposure. Prefer his book, a document or a detail of the painting.
4. **Name clash.** `picture_repeated` already exists as a viewer-review code (`bti/visual/review.py:27`) and stops the run as `review_picture_repeated` (`bti/auto_run/checks.py:98`) when a picture repeats "for unrelated lines". It did not fire here because the three lines were related. The new check needs another name, for example `borrowed_picture_returns`.
5. **Count showings, not shots.** Two shots in a row on one picture are one showing. Otherwise a long sentence split into two shots trips the check.

Where the check goes: the plan check beside the region rule (`bti/visual/validate.py:661`, level `review`) and the scorecard beside `_metric_borrowed_pictures` (`bti/scorecard/metrics.py:410`). Keep it a tolerated warning until two or three videos have passed through it.

Prompt work (Fable only): one sentence in `PLAN.template.md` beside the region rule, and the word budget in `tests/visual/test_instructions.py:15` (3540) rises with it. Risk to readings: low, readings rarely borrow one picture three times.

## 6. A.3 A case told with the rules of a reading (C.1, C.2, C.6)

### Do I agree with the diagnosis

Yes, from my own reading of the outline and the narration, before comparing with the brief's table:

- The question is a case question (genuine La Tour or a modern forgery), but chapters c03 to c06, about 540 words, never mention it. Their facts do bear on it; no sentence says how.
- c07 starts "From: the young man's face" only because the rule demands a thing on the picture. The real subject is the 1972 exhibition.
- c10 leaves out the consequence of its own fact; a listener cannot tell what was settled.
- The answer chapter is hollow for a case: it ends on a thing because the rule asks for a visible thing.
- The ground already speaks six years before the case begins.
- The brief's quotations from the model channel were spot-checked: all ten are in the transcripts. One ("personal assistant") is in the full transcripts only, not in the case extract.

### Existing rules that conflict with a case and are not in the brief's audit (section D)

| Where | Rule today | Conflict |
|---|---|---|
| `prompts/outline.md:13` | The question "must come from the picture itself, and the viewer must be able to check it by looking" | The brief's own test for a case is that looking alone cannot answer it. |
| `prompts/outline.md:40` | Stays out: "a story about other people, another place or a later time that no thing on this picture stands for", a later book | In a case that story is the line. |
| `prompts/outline.md:49`, `prompts/ending_card.md` (`answer_thing`, and item 4 on "a later owner" as a trap) | The answer rests on one visible thing; the picture's later life is a trap for an ending | A case ends on evidence and on where the dispute stands. |
| `prompts/outline.md:61` | Self-check: "the second answer cannot be guessed" from the ground | C.1.3 puts both answers in the ground. The brief scopes the rule at `:46` but the self-check repeats it. |
| `prompts/rules_voice.md:148` | A step "starts from a thing the viewer can see" | Same loosening as outline `From:`, in a second file. |

Each needs its one scoped sentence, or the model gets two orders at once.

### C.1 is not prompt-only: code that reads the reading layout

| Check | Where | What happens with a case outline |
|---|---|---|
| `steps_turn_position`, `steps_turn_revealed_early` | `bti/script/validate.py:208-236`; neither is in `TOLERATED["outline"]` (`bti/auto_run/checks.py`) | They fire when a step declares a turn. A case with both answers in the ground and its upset at about 36% would stop the automatic run at the outline gate if the model still writes "turn". |
| `off_line_share` | `validate.py:100`, not tolerated | Stops the run if the people and events of the affair are marked `background`. |
| `chapter_no_step` | `validate.py:87`, error | A history chapter needs at least one fact marked `step` or `other`. |
| Answer at most 60 words, closing at most 80, both together 90 to 140, cold open at most 90 | `bti/script/limits.py`, `bti/script/cold_open.py` | The seven-beat table gives beat 6 about 256 words and beat 1 about 112 at 1,600 words. |
| `source_author_named` | `validate.py:737`, a stop at the narration gate (`checks.py:69`) | In a case the people of the story often wrote the source books. If Wright's 1984 book is a source of the dossier, every "Wright" in the narration is a stop. The cloud cannot see the dossier; check this first. |

Good news: the seven beats fit the roles the code already has, with no new role, if the mapping is written down:

- beat 1 = cold open (hold it to 90 words, about 6%, not 7%);
- beat 2 = ground (12% is inside the 8 to 18% the code accepts);
- beats 3 to 6 = chapters; beat 6, the strongest evidence, is the **last chapter**, not the answer;
- beat 7 = answer plus closing (7% of 1,600 is 112 words, inside 90 to 140).

This also removes a contradiction inside the brief: C.1.6 keeps the strongest evidence "for the answer" (60 words) while the table gives it 16%.

### The decision to take first: where the kind lives

The brief lets the outline model name the kind in a line of the outline. I would not make the model the only source:

1. **Store the kind as project data.** `library-kinds/ALL-kinds.json` already classifies all 322 dossiers (124 reading, 63 event, 52 life, 40 idea, 23 making, 20 case; 15 more have case as second kind). Seed the project's kind from it; the owner can overrule it. The outline still repeats it in one line so a reader sees it.
2. **Give the prompt its case rules as a filled block.** Prompts are filled with `{{NAME}}` values (`bti/script/prompting.py:124`). A block that is empty for a reading keeps the reading prompt word for word as it is today. That is the cheapest protection for Arnolfini, and it keeps the already long `outline.md` (27 KB) from growing for every video.
3. **Let the validator read the same kind,** so the checks in the table above are scoped by data, not by guessing from the outline's words.

Without this, C.1 depends on a model reading "for a case ..." clauses correctly inside rules written for readings, and the two-version judge may compare outlines that chose different kinds.

### C.2 The voice

The brief cites the existing rules correctly: the ban on reasoning aloud and "at most twice more" (`prompts/rules_voice.md:108`), "So" at most five times (`:69`), the one-doubt rule with its banned frames (`:36`), naming a person (`:27`).

- C.2.1 time order and C.2.4 words: agree. The swear word rule answers a real line (the narration says and translates the word in the collar).
- C.2.2: agree, with one guard. "In his telling" is safe for the attribution check (`bti/script/sourcenames.py:210-240` looks for "historians", "scholars", "according to" and similar, not for a named person). But see `source_author_named` above.
- C.2.3: agree. `rules_voice.md:27` already allows naming a researcher the fact table names; the new rule only adds "once per chapter".
- C.2.5 the judge: `prompts/narration_judge.md` point 2 already prefers "the narration a listener could retell afterwards". One clause on the order of time is enough; no new point.
- "At most five people" (C.1.5): agree as a plan rule. Jobs in place of names ("the dealer") is the single cheapest gain for the ear; the narration names nine people besides the painter.

### C.6 Measures

`bti/script/stats.py` has no count of years or people today. Agree with the four measures and the non-blocking warning. Do it before the prompt work, and feed the numbers to the two-version judge as well, so the judge can see which version is easier on the ear. Test against `MEASURES.md`: Fortune Teller 18 years said, 16 distinct, 6 steps back; Arnolfini v7 8, 8, 3.

## 7. Risks to reading videos (Arnolfini)

| Change | Risk | Guard |
|---|---|---|
| C.3 face regions | Card text moves on finished videos | Containment only removes regions; compare card positions on the three finished videos |
| C.3c new stop | A finished video that silently dropped a line would now stop | Wanted; run the check once over the finished storyboards to see |
| C.5 pairing | More "not drawn" on old videos | True faults; look at the list before making it stop |
| C.4 plan sentence | Planner under-uses a good portrait | Limit is on three or more showings only |
| C.1, C.2 prompts | Reading rules bent by "for a case" clauses | Kind as data and an empty block for readings; remake Arnolfini and compare numbers and text |
| C.6 | None (report only) | |

C.1.8 (a reading with history mixed in "calls the question again when the telling changes thread") does change readings: 79 of the 124 reading dossiers have a second kind. The brief lists "any change to how a reading is told" as out of scope in G, so C.1.8 contradicts G. I would leave C.1.8 out of this brief and judge it on its own after the case work.

## 8. Recommended order

1. **C.3 with its stop (code).** Smallest, certain, and it protects the channel's name on every later video.
2. **C.5 pointer pairing (code).** Small, and it unblocks Eligius or shows its real fault.
3. **C.6 measures (code).** Gives the yardstick for step 5.
4. **Decide the kind mechanism (owner's decision, then code):** kind as project data, the filled block, validator scoping, and the answer on `source_author_named`.
5. **C.1 and C.2 prompt wording (Fable only),** including the five conflicts in section 6 and the beat-to-role mapping.
6. **C.4 (one prompt sentence on Fable, plus the check).**
7. **Acceptance as in the brief's F:** remake The Fortune Teller, then Arnolfini.

Steps 1 to 3 touch no prompt and can go in one branch. Steps 5 and 6 need Fable.

## 9. Files the owner must send (the cloud cannot reach them)

- **Eligius v2:** `storyboard.json` (with `compose_notes`), `visual.json`, `timing.json`. Needed to say why the mark at 4:16 was not drawn.
- **Fortune Teller:** the project's brief or dossier source list (authors), to check `source_author_named`; `visual.json` (the `wanted` list with what was tried for Wright).
- **Arnolfini, Issus, Eligius:** the brand card shot and the main asset's regions and cast from each storyboard, to prove the card does not move. Or run the before and after comparison on the Mac.

## 10. Open points for the owner

1. Kind as project data with an empty block for readings, or a line the outline model writes alone (the brief's way)?
2. Should a case be allowed to name the author of a source book when he is a person of the story?
3. C.1.8 in or out of this brief?
4. Is a dropped title line on the channel card a stop, or only the channel name?

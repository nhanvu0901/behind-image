---
name: bti-script
description: Step 2 of Behind the Image, the script of one painting (outline, then narration). Use when `bti status <project>` shows the step `script` as current.
---

# Step 2: the script (outline, then narration)

Read `AGENTS.md` first (the rules, the exit codes). This document is for the step `script` of a project made from a book.

## Goal

An approved **outline** and an approved **narration**: the spoken text of a video of 10 minutes or more about one painting, written only from the
project's book sources. A model writes both; you start the job, read the result, fix what is wrong, and ask for the gate when it is good.

## What it needs and what it gives

- Needs: a project made from a book (step `artwork` done). Its sources are numbered paragraphs (`PAY-07`, `HOD-02`, ...) that the outline cites.
- Gives: the outline (the question the video answers, three openings, a table of facts that each cite source paragraphs with a certainty and the
  contradictions between the books, the chapters with their word budgets, and at most three `NOTE` lines: remarks of the model to the owner, kept
  apart from the facts) and the narration (the chapters as lines, each line one stretch of spoken text with a `show` hint for the picture step).
  You never edit the files; the gates `outline` and `narration` record who approved them.
- The voice: the narration is told by a narrator to a viewer who has never heard of the books. It names no author of a source and never says "the
  books" or "the sources"; a disagreement is told as two readings of one object. The fact table keeps who said what. Do not ask for this in a note: it
  is in the prompt, and a note such as "fewer author names" is weaker than the rule (none).
- Unlocks: steps 3 (`voice`) and 4 (`picks`), once the narration is approved. Also once it is approved: the video's title, written by an agent from the narration (`title.generate`) or set by hand (`title.set`); it is not a gate, and it has its own document, `skills/title/SKILL.md`.

## The actions and operations it uses

<!-- BEGIN GENERATED: actions -->
| id | step | page button | gate | cost | long job |
|---|---|---|---|---|---|
| `ending_card.generate` | script | Làm thẻ kết |  | model: a few minutes | yes |
| `ending_card.cancel` | script | Dừng |  |  |  |
| `outline.generate` | script | Lập dàn ý |  | model: a few minutes | yes |
| `outline.import` | script | Dán dàn ý |  |  |  |
| `outline.approve` | script | Duyệt dàn ý | yes |  |  |
| `narration.generate` | script | Viết lời dẫn |  | model: a few minutes | yes |
| `narration.import` | script | Dán lời dẫn |  |  |  |
| `narration.ops` | script | Sửa lời dẫn |  |  |  |
| `narration.approve` | script | Duyệt lời dẫn | yes |  |  |
| `outline.cancel` | script | Dừng |  |  |  |
| `narration.cancel` | script | Dừng |  |  |  |
| `title.generate` | script | Viết tựa video |  | model: about 1 minute | yes |
| `title.set` | script | Đặt tựa video |  |  |  |
| `title.cancel` | script | Dừng |  |  |  |
<!-- END GENERATED: actions -->

The narration has its own small operations (`narration.ops`, body `{"base_rev": <rev of GET /api/projects/{pid}/narration>, "ops": [...]}`): `split` (a line at a word),
`merge` (a line into the one before), `drop`, `insert`, `move`, `drop_chapter`, `add_chapter` and `order_like_outline`. They are not the operations of `bti ops` (that command is for the picks
and the storyboard). To read a document use the GET routes (`GET /api/projects/{pid}/outline`, `GET /api/projects/{pid}/narration`: the answers carry `rev`, `issues` and, for the narration,
`stats`); `bti` itself prints no documents.

## A worked session

Fixture project `arn` (a copy of the sample book project; the model is a test double, so the text it writes is a placeholder). The owner turns automatic running on on the page between two commands.

```text
# fixture: book new
$ bti status arn
project: arn   stage: selected   current step: script (Kịch bản)
automatic running: off (an agent approves no gate; the owner approves on the page or turns it on there)
approvals: outline -; narration -; picks -; storyboard -
...
next: bti do arn outline.generate --yes-cost --wait   (Lập dàn ý)
$ bti do arn outline.generate
a person is needed: cost_not_confirmed
  detail: outline.generate costs model (a few minutes).
  fix: Run it again with --yes-cost when the owner asked for this work.
(exit 3)
$ bti do arn outline.generate --yes-cost --wait
started job <job> (outline.generate)
...
done: {"rev":"<rev>","issues":[]}
$ bti approve arn outline
a person is needed: gate_needs_human (HTTP 403)
  detail: The outline gate can only be approved by the owner: automatic running is off for this project.
  fix: Ask the owner to approve this gate on the page, or to turn automatic running on for this project and allow the gate (the switch on the page, PUT /api/projects/arn/auto), then call again.
(exit 3)
# owner: auto on
$ bti approve arn outline
approved outline as cli:bti
$ bti do arn narration.generate --yes-cost --wait
started job <job> (narration.generate)
...
done: {"written":["c01","c02","c03","c04","c05","c06"],"skipped":[],"rev":"<rev>","repetition_repaired":["c01","c02","c03","c04","c05","c06"]}
$ bti approve arn narration
approved narration as cli:bti
$ bti status arn
project: arn   stage: script   current step: voice (Giọng đọc)
automatic running: on (an agent may approve: outline, narration, picks, storyboard; may confirm: model, machine_time; paid never)
approvals: outline cli:bti; narration cli:bti; picks -; storyboard -
...
next: bti do arn voice.generate --yes-cost --wait   (Tạo giọng đọc)
```

To change something, run the generator again with a note (`bti do arn outline.generate --yes-cost --wait --set notes="fewer facts about the patron"`), redo only some chapters
(`bti do arn narration.generate --yes-cost --wait --set 'chapters=["c02"]' --set notes="shorter, less biography"`; a line the owner locked needs `--set force=true` or an unlock first), or
replace text with `outline.import` / `narration.import` (`--set text=...`; for the narration `--set merge=true` replaces only the chapters that are in the pasted text).

The `notes` of `narration.generate` (and of `outline.generate`) are the owner's instruction for THIS run, put at the top of the prompt where they override the model's taste: what to
shorten, which object to dwell on, which dispute to drop. They do not change the rules of the prompt (no author names, the budget window, one sentence limit), so do not repeat those
rules there, and never put in a note a remark meant for the owner: whatever is in the note may end up in the narration. When a note names a number, name the number ("at most 230 words").

A narration that is too long. Each chapter's budget is a guide with a window: the prompt lets a chapter run up to 20% under or over it. A chapter that still comes out more than 20% over its budget is written again by the job itself, once, with a
note that says how many words to cut and shows the model its own text (at most 4 chapters per job; each one is **one model call more**, so a whole narration is 6 to 8 calls and at most 4 more).
The job says so: the chapter's line in the progress reads `đã cắt từ 310 xuống 252 từ (ngân sách 250)`, and the job's `result` carries `"shortened": [{"chapter": "c02", "words": 310,
"budget": 250, "after": 252, "kept": "rewrite"}]`; `"kept": "first"` with a `why` means the rewrite failed, could not be used or was not nearer to the budget, and the first text stayed. What is
still over then is the ordinary warning (`chapter_off_budget` and `words_off_target`, each at 20% off). Then, in this order: (1) `narration.generate` again for only the chapters
that are over, with a note that names the number; (2) `narration.ops` (`drop` a line, `merge` two) for the last few words; (3) only when the target itself was wrong, change the target of words in the brief options and
make the outline again. Do not approve a narration more than 20% over its target: the voice is about an hour of machine time and reads every word.

## What a good result is

Take the numbers from `docs/APP_GUIDE.md` (sections 5.1 to 5.5); the page shows the same checks.

- **Length.** The target is the project's word count (the brief options); under 70% of it is an error (`words_under`), and the whole narration more than 20% away from it (`words_off_target`) or a chapter more than 20% away from its budget (`chapter_off_budget`) is a warning. Most videos come to 1,300 to 1,900 words; a shorter one that walks straight to its answer is fine. Never pad to reach a length.
- **Only spoken words.** No markup, no source codes (`PAY-07`), no fact codes (`f03`), no brackets, bullets or `;`, `:`, `( )` and dashes (the voice cannot pause on them). A line is at most 90 words: split longer ones.
- **Rhythm.** Median sentence 10 to 20 words; **no sentence over 25 words** (the one limit: the prompts say it, `long_sentence` warns above it, the bench uses it); no more than 10% under 4; short and long sentences alternate (the numbers are `STYLE_TARGETS` in `bti/script/stats.py`).
- **A narrator, not a review of books.** No line names the author of a source book (`source_author_named`) and none speaks about the sources themselves, "the books", "both books", "the sources", "that passage",
  or carries a remark meant for the owner (`source_talk`). Both warnings STOP an automatic run, because the voice that follows is about an hour: fix the lines first (`narration.generate` for the chapter with a
  note, or `narration.ops`). They look for the surnames of the project's source books as whole words with their capital; "the Book of Exodus", "the books on the table" and "Sir Thomas Hodge" (another
  person who shares a surname) are not hits, but a later bare "Hodge" for that person is: read the line, then fix it or ask the owner.
- **Every claim has a source.** A fact cites at least one source paragraph that exists. Where the books disagree the outline says what each one says (`conflict`, by author or paragraph id, and nothing else); the narration tells it
  as two readings; the owner decides, you never pick a side. Machine-translated sources are not facts, and a restored source is told as one reading, never in its author's name.
- **A fact is not a message.** A remark to the owner ("check this before it is used") does not belong in a fact or its conflict: the narration is written from it and may speak it. That is the warning
  `fact_for_owner` and it stops an automatic run before the outline gate. The model's own remarks to the owner are the `NOTE` lines of the outline, shown among the checks as `outline_note` (a warning that
  does not stop a run; read them before you approve the outline, and tell the owner what they say). The narration never sees them.
- **A hook first.** The outline carries the main question and three wordings of the turn, the one fact that makes the question worth asking (chosen by the ending card, or none); the cold open (`ROLE: cold_open`, 35 to 90 words, three to five sentences) names the painting, the painter and the year in its first sentence (at most 25 words), says what a first-time viewer sees and takes the picture for, tells the turn in one or two plain sentences when there is one, and ends on an open question (`?`) with no plan-of-the-video phrases, no second puzzle and no small object.
- **Cold-open warnings.** Narration checks report `cold_open_missing_name`, `cold_open_no_closing_question` and `cold_open_roadmap` (these stop an automatic run so the voice stage does not read an incomplete opening), plus `cold_open_late_name`, `cold_open_first_line_long`, `cold_open_no_early_turn` and `cold_open_word_count`.
- **Repeated points.** A fact in three outline chapters is an error (`fact_in_too_many_chapters`). In narration, `fact_said_too_often`, `return_same_words` and `sentence_repeated` warn about repeated citations or wording and stop the automatic run at the narration gate. The narration job attempts one repair round for later mentions; fix any warnings that remain. Names are exempt from the four-word return check only when supplied by the painting title, artist or the visual cast.
- **Mandatory post-narration naturalness pass.** Right after `narration.generate` completes and **before** approving `narration` (before `voice` starts), always read the full narration (`GET /api/projects/{pid}/narration`) once more specifically for sentences that do not make sense, read awkwardly, or do not sound like natural spoken human English (even with zero automated warnings). Fix isolated unnatural sentences yourself with `bti ops <project> narration` (`replace_text`, keeping exact meaning and cited facts, adding nothing new), verify with `bti status <project>`, continue the run, and report every old → new change to the owner at the end.
- **A warning about one sentence is yours to fix.** When an automatic run stops at the narration gate and the warning names one line (a line that leans on "critics" or "historians", a later line that tells a ground fact again, a sentence that is too long), fix that line yourself:
  `bti ops <project> narration` with `replace_text` (the exact words now in the line, and the words that replace them), and `set_facts` when the new words no longer tell a fact the line cited. Keep the meaning and the facts of the sources and add nothing new. A beat that returns to a ground fact holds
  thirty words at most: when the warning is `ground_told_again`, shorten the return or `split` the beat after it. Then run `bti status <project>`; when the warning is gone, start the run again and tell the owner the old words and the new ones. A warning about more than a sentence or two (a chapter,
  the order, the question, the ending) is not fixed by hand: write the narration again (`narration.generate`), or ask the owner. Once the voice is made, the words change only on the owner's word (`narration_voiced`).
- **Each line says what to show.** The `show` hint of a line ("the mirror; the writing above it") is what the picture step works from; a line with none is a warning (`no_show`).
- **Overlap with the books** is only information (the owner decided copyright is not a blocker), but a line that copies a sentence of a book is a poor line: write it again in your own words.

## The refusals you will meet

| code | what to do |
|---|---|
| `outline_has_errors`, `narration_has_errors` | Read `issues` (and `chapter_diff` for the narration), fix them (regenerate with a note, or import corrected text), then approve again. |
| a warning `source_author_named`, `source_talk`, `fact_for_owner`, `cold_open_missing_name`, `cold_open_no_closing_question`, `cold_open_roadmap` stops `bti run` (`quality_warning`) | Not an error: the run waits for you. Regenerate the chapter (or the outline) with a note that names the lines, or fix with `narration.ops`; then run again. |
| `outline_not_approved`, `outline_stale`, `outline_missing` | The narration follows the approved outline: approve the outline (again) first. |
| `locked_beats` | The owner locked lines the new text would replace: leave them, or `--set force=true` only when the owner said so. |
| `model_job_busy`, `no_running_job` (exit 5) | A model job runs for this project: `bti job <id> --wait`, then go on. |
| `agent_unavailable`, `agy_auth`, `claude_auth` | The agent cannot run on the server (not signed in): tell the owner; do not try another agent yourself. |
| `agy_rate_limit`, `claude_rate_limit` (exit 5) | The quota is used up: call again after `retry_after_seconds`; the owner may switch agent on the page. |
| `outline_unreadable`, `narration_unreadable` | A pasted text could not be read (nothing was overwritten): correct it as `issues` say and import again. |
| `stale_revision` (exit 5) | The document changed under you: read it again and repeat the change on the new revision. |
| `gate_needs_human` (exit 3) | The owner has not allowed you to approve this gate: stop and ask. |

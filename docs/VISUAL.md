# The visual script

`visual.json` describes what the viewer sees alongside the narration. It is the
input intended for a later composer, not a storyboard or a video. Its schema
is `bti.visual/1`. Word indices are zero-based, and all ranges are half-open:
`w0` is included and `w1` is excluded. Words and their speech times come from
`timing.json`.

- `made_from.narration` and `made_from.timing` identify the source versions.
- `cast` lists subjects: a stable `id`, `kind` (person, place, work, thing,
  idea, or text), `name`, alternate names in `also`, whether the subject needs
  a name `strip`, a short explanatory `sub`, and `shown_by`, its main-painting
  regions or borrowed pictures. A subtitle may not repeat the name, exceed six
  words, or be more certain than the narration.
- `wanted` describes a missing or sought picture. Each item has an `id`, one
  cast `subject`, `kind`, search wording and `alt` wordings, `period`, `status`,
  selected `picture` or null, and search wordings already `tried`.
- `moments` are in spoken order. Each has an `id`, narration `line`, `w0` and
  `w1`, `about` (a cast id or null), `show`, camera `move`, starting frame
  `from`, `say`, and a one-sentence Vietnamese explanation `why` for the owner.
  When a concrete subject cannot be shown, `about_not_shown` gives the reason.

`show` is exactly one of a whole painting, a main-painting region, a borrowed
picture, a wanted picture with a whole-or-region fallback, a pair of pictures,
 or a map with named places. `move` is `hold`, `push`, `travel` or `pull`;
`from` names `previous`, `whole`, or a region. A `say` entry is an `intro` at a
spoken word, `point` entries at named regions and words, `read` with region and
text, `labels` with at least three named regions and texts (and optional `word`
index; each label in at most three words), or a `number` with
its text and what it counts. Maps and pairs are show forms, not listed intent
forms in the contract.

For example, if words 10–14 say “The river curves around the village”, a
moment can say:

```json
{
  "id": "m0003", "line": "b0002", "w0": 10, "w1": 15,
  "about": "river", "show": {"region": "RIVER"},
  "move": "travel", "from": "previous", "say": [],
  "why": "Theo dòng sông qua ngôi làng."
}
```

The cast must contain `river` and list `{"region": "RIVER"}` under its
`shown_by`. A borrowed picture belongs in `picks.json` under `assets`; its
`caption`, `shows` (cast ids), and `period` (`then`, `later`, `today`, or null)
are properties of that picture, not of one moment.

## Checks and current limits

`bti.visual.validate.validate(document, timing, picks)` returns issues without
mutating its arguments. Shape errors and determinable violations have rule,
moment, and a corrective message. V1 covers word coverage and line boundaries;
V2 the 1.5-second minimum; V3–V5 subject depictions, wanted pictures and
introductions; V6–V8 strips, subtitles and points; V9–V11 whole views,
opening sentence cuts (`opening_cut_in_sentence`) and views under five seconds
(`opening_view_short`), repeated regions, maps and pairs; and V12 the provenance and word limit (`label_too_long`) of on-screen text.

The current checks are **not a complete semantic validator**. Timing and picks
alone cannot establish a term's familiarity, whether a description overstates
certainty, whether a scene is the end of a cold open, what a comparison means,
or every frame's geometry. Some checks return `level: "review"` when the evidence cannot decide a semantic
question; these are returned on save and do not block it. Do not treat a clean
result as proof of semantic claims that the data cannot encode. When a shape error affects fields needed by a rule, the checker reports what it
can independently establish, but cannot safely run every rule until the shape is fixed. Real-data converter
output reports these limitations and any interpretation it could not recover.

If the final `visual.plan` check reports blocking issues after pictures are imported and regions are tightened, the planner gets one repair turn against those stored boxes. It can add regions and use the pictures already available. The job reports the repair's time and issue counts and retains any remaining findings. Completed planning, search and choice stages are cached so a retry can resume while the inputs still match and the files it needs still exist. The job reports the last reused stage as `resumed_from` and clears its checkpoint on success. Start from scratch by sending `"afresh": true` to `POST /api/projects/{pid}/visual/plan` or using `bti do <project> visual.plan --set afresh=true --yes-cost`.

## Legacy conversion

`python -m bti.visual.from_project PROJECT --out visual.json --pool-out picks-copy.json`
reads legacy storyboard, timing, narration and picks. It writes the visual file
and, when requested, a separate picks copy whose `shows` values are inferred
from subject picture references. It does not edit the source picks. Counts and
examples of validator findings and conversion notes go to standard output.
A shot whose camera has no named region does not contain enough information to
recover its intended region reliably; the converter records a whole-painting
fallback and reports it. Legacy shots can cross line boundaries, so the output
can require editing before it meets V1.

## Reading and saving

`GET /api/projects/{pid}/visual` returns `visual` and its `rev`; both are null
when there is no saved document. `PUT /api/projects/{pid}/visual` accepts
`{"visual": {...}, "base_rev": "...", "actor": "agent:model"}`. On the first
save use a null `base_rev`. The server refuses a stale revision with 409 and
invalid input with 422 and its `issues`. A successful write preserves the
previous document in project history, records the actor, and returns review
issues in `issues`. The validity
limitations above apply to the server checks as well.

## Composer pointers and framing rules

Only the script's `point` entries supply pointer regions and words. At the spoken word, measure the box in that camera frame; S is its longer side divided by frame height. An outside target or a person receives no pointer. At S >= 0.45 the camera is the pointer. At S <= 0.20, AN-01 draws a light grey ring (the style colour, #cdcdcd) around the whole box with a margin, whatever its aspect ratio. All other targets use X-HI-01, keeping the target bright inside a soft ellipse or rounded rectangle while the rest of the frame dims to the style's spotlight floor. A `read` on the same region replaces the pointer. The style compose block owns the thresholds.

The pointer enters at the word and holds through the sentence, at most six seconds. Every pointer is shown fully drawn for at least `pointer_shown_min_s` (2.5 seconds, style compose block), so with the shortest ramp in and out it needs 2.7 seconds. When the shot has less than that left, it may start up to 0.7 seconds early; if necessary the next cut moves later within the shot floor. A list is one group: its entries enter at their words and leave together, every member (including the last ring) is fully drawn for at least `pointer_shown_min_s` (2.5 seconds) by moving the group's end past the sentence and holding the cut later within shot floors as needed, and either all are drawn or none. A list of rings is one device; other pointer devices cannot overlap one another or a strip, label, number or reading box. Each region is pointed to at most twice. Compose notes record each omission and form adjustment. The scorecard checks enclosure, word timing, and requested versus drawn pointers and blocks automatic storyboard approval for failures.

For `labels` (`KEY-01`), labels over `label_max_words` (3 words, allowing 4-word proper names with at most two content words) are refused by `validate` with `label_too_long` and omitted by the composer; V12 accepts label text backed by the narration, the picture record, or `inputs/facts.json` claims. The camera frames the union of the labelled parts closely enough that each part's longer side is at least `label_part_min_size` (0.06 of frame height) within zoom and union limits. Labels sit strictly outside the union of labelled parts and moment-named regions (`avoid_regions`) on the side nearest each part with thin hairline leaders, falling back to a sorted vertical column beside the object when no free side exists. Each label enters at its `word` index when provided (entries without `word` appear together at the start), stays to the end of the sentence, and dims the surrounding frame to the style floor while keeping labelled parts at full brightness (`highlight_parts`).

For `number` (`NUM-01`) over the main painting, the counted region (`show.region`) is framed legibly (at least `label_part_min_size = 0.06` of frame height) and kept at full brightness (`highlight_regions`) while only the rest of the frame dims, and the number block sits strictly outside that region. When the counted region is missing or cannot be framed legibly with room outside it, the number is omitted with a `compose_note`.

Every camera path on the main painting is clamped and split at `1920 / bw` and `1080 / bh` (`ensure_no_one_sided_edge`) so every frame lies strictly inside the painted box along covered axes or symmetrically centered on the styled matte on both sides, never leaving a one-sided dark edge strip.
A held view never freezes: when the end of a shot moves slower than `DRIFT_MIN_PX_S` (3.5 px/s at the frame edges, 1080p), the camera drifts from the pose it holds with a push (else a pull) scaled with the held time, at most `DRIFT_MAX_PCT` (12 %) per shot, and only where it cuts no head, keeps whole what the view keeps and keeps every shown target in frame (`bti/draft/camera.py: keep_alive`). Frames the composer holds for pointers drift under the same checks; frames held for `KEY-01` labels stay still. Where an eased move arrives and a drift goes on, the drift speeds up from rest (`in_quad`) to its constant speed with no jump (`ease_into_drift`). A borrowed picture with a strip or caption under it keeps a gentle push (its planned one, else 6 %), ending at the largest zoom that fits above the strip within the sharpness limit.

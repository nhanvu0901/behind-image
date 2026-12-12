# Fix 5 (two-line caption under a borrowed picture): implementation plan, not yet coded

Status 2026-12-12: work stopped before any code change because the day's usage ran out. This note records the design worked out
from reading the code, so the next session starts from it. Base: `claude/fix8-explainers` (c18dbf6). Plan: `fixes/1.md` section 7.

## 5-A data
- `bti/picks/doc.py`: keep `caption` (line 1, the title) and add optional `caption_by` (line 2, maker/place and date), both at most 60
  characters (`CAPTION_MAX`, `CAPTION_BY_MAX`). Helpers `caption_parts(value) -> (title, by)` (a string is `(string, "")`) and
  `caption_value_valid(value, asset_id)` (string, or object with only `title`/`by`; `by` may be empty, never equal to `title`).
  `_asset` keeps `caption_by` only when present, so old documents hash and save exactly as before; `caption_by` without `caption` is invalid.
- `bti/ops/picks_ops.py` `set_caption`: optional `caption_by`; the op sets both lines (missing = empty), clearing `caption` clears both.
- `bti/visual/schema.py` `captions`: a string or `{"title","by"}`. `bti/visual/repair.py captioned_picks`, `job.py` (`choice_errors`, line 334),
  `edit.py:412`, `validate.py:430` (V3 checks both lines), `bti/picks/auto/shapes.py:1177` and `write.py` (auto picks) read both forms.
  A string caption equal to the record's title keeps the record's `caption_by`.
- `bti/engine/viewchecks.py _panel_metadata`: do not flag a pair's sub line when it is the picture record's own `caption_by`.
- `bti/draft/compile.py _borrowed_caption`: pass `caption_by` as `artist_year`.

## 5-B drawing
- `composer.picture_caption` returns `(title, by)`; X-ANN-02 gets `artist_year=by`; LAY-01 gets `caption_*_sub=by` when no name card takes the side.
- `_strip_box` measures the plain label's real box (top of the italic title minus a style gap) so PR #5's `_fit_picture_above_strips` push stays.

## 5-C look (owner: the opening label's look)
- `style/gae/style.json` new section `caption`: `look` (`plain`), `x_pct` 4, `bottom_pct` 92, `title_cap_pct` 4.2, `second_cap_pct` 3.0,
  pair sizes, `shadow` true, `clear_above_pct` (gap above the label). Values equal ID-LABEL-01's defaults.
- Keep technique X-ANN-02 (every check, guard and the identity step key on it; reusing ID-LABEL-01 would be removed by `apply_identity`).
  Add param `look` (`strip` | `plain`, spec default `strip`, so stored storyboards render as before) and the plain geometry params; plain draws
  with `ink_layer` (eb_italic title, eb_regular second line) as `LabelPlain` does. LAY-01 gets `caption_left_look` / `caption_right_look`
  (`center` default); name-card sides keep `center`.
- Label x: the larger of the style's x and the picture's left edge at its end zoom ("lower left of the picture").

## Test to prove old projects are unchanged
One-string captions, no `caption_by`: same title text, empty second line, no gap; with `caption.look = strip` the storyboard equals the
old one except the new spec keys whose defaults keep the old drawing.

## Prompt wording (for Fable; Opus does not edit prompts)
To be written with the code (the lengths come from `CAPTION_MAX` / `CAPTION_BY_MAX`).

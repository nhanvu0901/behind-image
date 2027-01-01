# Vertical Short Plan (`bti.short/1`)

Write exactly ONE standalone vertical art story (9:16 YouTube Short).

## Core Story Rules

- Choose the strongest single visual discovery from the painting.
- Open with a brand-new, specific curiosity gap in the first five seconds (do NOT reuse the main video's cold open).
- Give the viewer an early visual payoff inside the Short.
- Explain the evidence using ONLY supplied outline facts and approved narration.
- Preserve uncertainty, attribution, and chronology from the sources.
- End by opening the larger question answered in the main video, with the exact CTA text `THE FULL STORY ↓`.

## Writing Constraints

- Write 90–105 spoken English words total across all beats (hard limits: 80–125 words).
- Use short, natural, spoken sentences of at most 20 words each.
- Plain, concrete English. No em dashes (`—`). No invented facts. No generic introduction.
- No new images, media, research, or external URLs.
- Select only supplied painting region names (or normalized `[x0, y0, x1, y1]` boxes) and registered media keys.
- Do NOT include `start`, `end`, shot durations, or text coordinates. Timing is computed after voice alignment.

## Output Format

Return ONLY one valid `bti.short/1` JSON object (no markdown commentary outside the JSON):

```json
{
  "schema": "bti.short/1",
  "title": "1–80 chars",
  "description": "1–500 chars",
  "hook_text": "2–8 words",
  "cta_text": "THE FULL STORY ↓",
  "cover_t": 1.4,
  "angle_kind": "hidden_detail | technical_discovery | visual_contradiction | unexpected_context | artist_decision",
  "beats": [
    { "id": "s01", "text": "...", "facts": ["f01"] }
  ],
  "shots": [
    { "beats": ["s01"], "layout": "hook", "variant": "hook_scan", "region": "REGION_NAME" },
    { "beats": ["s02"], "layout": "full_bleed", "region": "REGION_NAME" },
    { "beats": ["s03"], "layout": "evidence_split", "region": "REGION_A", "region_b": "REGION_B" },
    { "beats": ["s04"], "layout": "animation_showcase", "region": "REGION_NAME", "media": "MEDIA_KEY", "media_in": 0.0 },
    { "beats": ["s05"], "layout": "cta_handoff", "region": "REGION_NAME" }
  ]
}
```

## Layout Rules

- Exactly one `hook` shot, always FIRST, with `variant` in `hook_scan | hook_pan | hook_reveal`.
- Exactly one `cta_handoff` shot, always LAST. Its beat may use `"facts": []` when it is purely the call to action.
- Every beat must appear in `shots` in exact order, each beat exactly once.
- Beat IDs must be unique and sequential (`s01`, `s02`, ...).
- Every non-CTA beat must cite at least one valid fact ID from the outline.
- Optional `pointer`: `{ "kind": "circle" | "highlight", "region": "REGION_NAME" }` (at most one per shot).

## Inputs

### Main Video Title
{main_title}

### Approved Narration
{narration}

### Outline Facts (with certainty)
{facts}

### Main Painting Regions
{regions}

### Registered Video Media (with durations)
{media}

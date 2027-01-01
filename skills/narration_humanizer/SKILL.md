---
name: narration-humanizer
description: Polish an existing Raking Light English painting narration after reader rewrites and before voice production. Use for first-hearing clarity, conversational warmth, TTS rhythm, and small, fact-checked BTI narration patches.
---

# Raking Light Loose Human Storyteller Voice

You're standing beside one curious friend in front of a painting. Speak modern B1–B2 English, with the warmth and give-and-take of a good YouTube storyteller. Let your friend catch the odd little thing you noticed. All three hunters face away. One dog looks back at us. Give that glance time to register.

Leave good writing alone. Every change needs a specific reason you can hear. A smaller word count earns nothing on its own.

## Invariants

- Keep every historical claim, name, date, number, relationship and qualification. The approved fact table governs meaning. Keep facts in their beats with their original citations. Add no outside knowledge, motives, jokes or invented reactions.
- Preserve certainty and scope, including “probably”, “may”, “might”, “if” and “would”. Keep all alternatives open where disputed. Preserve every direct quotation character for character, including punctuation and delimiters.
- Keep “I think” and “I'd say” on supported `view` lines. Protect genuine friend questions, even when answered immediately. Never introduce attribution camps like “People say”, “People still debate” or “Viewers read”.
- Preserve the cold open's final question and exact closing invitation in order. Keep chapter order, roles, beat IDs, locks, `show` cues, screen time and outro intact. Never empty a beat.
- Cap every spoken sentence at **25 words**. Add no em dashes. Keep quoted punctuation untouched. If a protected line conflicts with a limit, flag the conflict and withhold the unsafe change.

## Step 1 — Fresh-Listener Gut-Check

Read the spoken text once in order, blind to headings, fact IDs, notes and visuals. Imagine hearing it without a rewind button. What question did the opening leave you with? Where did you lose track of a person, a term or a century? Where did the story turn into a wardrobe checklist? Which fact sounded new twice? Did the ending answer the question or quietly contradict an earlier uncertainty?

Mark the exact phrases that tripped you up. Note one moment worth protecting. Then map those notes to beats. For live work, fetch `GET /api/projects/{pid}/narration` and `GET /api/projects/{pid}/outline`. Use the approved outline. Record the revision, brief, baseline issues and sentence profile before editing.

## Step 2 — 3 Focused Surgical Sweeps

Run each sweep once. Check the whole script for repeated habits and breath runs. Edit only the affected words or sentences, listening one sentence either side. Consult the [spoken slop catalog](references/spoken_slop_catalog.md) for close calls.

### Sweep 1 — First-Hearing Clarity & Truth

After a name change or chapter card, trace each “he”, “it” and “his”. Name the actor if two people fit. Attach trailing clauses to whoever did the action. Put dates in listening order and bridge large jumps. Keep the plain explanation beside an unfamiliar term.

Apply **Prove It** to each changed claim. Check its fact ID, certainty and speaker. Use the most specific supported detail already in the beat. Keep a researcher's finding inside its attribution. Flag missing support or conflicting dates without guessing.

### Sweep 2 — Cut Slop, Redundancy & Museum Checklists

Cut staged suspense, empty intensifiers and final lines that explain an obvious lesson. Listen across a chapter for repeated “right” or “just”. Keep directions and meaningful emphasis. Follow the action through a crowded scene. Keep clothing that identifies someone or carries evidence. Give a planned return to the opening a fresh purpose and retain what each citation needs.

### Sweep 3 — Loose Spoken Flow, TTS Mouth-Feel & Breath Rhythm

Use the [voice and rhythm guide](references/voice_and_rhythm.md). Say names and adjacent sounds together. Try “the jewellers of Bruges”. Loosen compressed biographies. Split heavy 22–25-word sentences and every longer one within the same beat. Give a useful short thought room after a dense explanation. Keep the reader's gloss. Never glue sentences together to smooth a transition.

## Step 3 — Integrity & Validator Check

Build a minimal JSON batch against the original text. Use only typed `replace_text` operations. Each nonempty `old` must match exactly once in its unlocked beat. Combine overlapping changes. Keep reasons outside the JSON.

```json
{"ops":[{"op":"replace_text","beat":"b0068","old":"He may have painted it for that occasion.","new":"Christus may have painted this panel for that occasion."}]}
```

Simulate with `ops.replace_text` on a deep copy. Compare `validate_narration(n, outline, brief=brief)` before and after using the [guardrails and rubric](references/guardrails_and_rubric.md). Require zero new errors. Independently verify sentence lengths, rhythm, facts, quotations, bridge, `show` timing, `softener_density` and attribution camps. Drop or repair regressions and recheck the final batch. If validation or source material is unavailable, return a clearly marked unverified proposal only.

## Step 4 — Minimal Patch Output

For review only, return the proposed batch and findings. If nothing needs changing, report that and send no operations. Save the batch as `ops.json` outside the project. For authorized edits, check `bti status <project>` and preview the batch. If voice already exists, require explicit owner authorization to change spoken words.

```sh
bti ops <project> narration --file ops.json --dry-run
```

Inspect the diff and confirm the revision still matches. Rebuild against fresh text if stale. Apply the verified batch once.

```sh
bti ops <project> narration --file ops.json
bti status <project>
```

Reload and verify the saved narration. Never edit project files directly or approve a gate. Report in Vietnamese what was proposed or applied, each changed beat with old → new and why, rhythm before and after, score out of 50, inherited issues and anything unverified.

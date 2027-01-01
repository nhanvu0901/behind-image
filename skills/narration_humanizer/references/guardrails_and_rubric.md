# Guardrails and Spoken Storyteller Rubric

## Establish the baseline

Read the current narration, approved outline, brief and review together after the blind listen. Save the revision and baseline findings. Use the same inputs for both validation runs. Reader notes can disappear when text changes. Fewer warnings alone prove little.

Compare planned and cited fact IDs, then check what the words actually say. Canon lacked `f37` before every trial. Report inherited gaps separately. Never add a citation, move a claim or invent a missing passage to clear a counter. A citation left behind after a deletion can hide a lost fact.

## Check every candidate

- **Meaning.** Match each statement to its beat. Keep dates, quantities, scope, named findings and all competing possibilities. State established facts plainly. Keep “probably” on the uncertain event, “may” on a possibility and “would” inside a conditional. Preserve “I think” and “I'd say” for eligible `view` claims. Check `i_too_few`. Never add a personal verdict to the cold open or ground.
- **Protected text.** Compare direct quotations character by character, including quote marks. Preserve the question and the invitation that follows it exactly. “Let's look closer.”, “Let's look a little closer.” and “Let's take a closer look.” belong to different scripts. Check `cold_open_bridge_missing`, bridge length (3–14 words), and cold open length (35–90).
- **Voice.** Manually check `attribution_camp`. Reject “People still debate”, “People have read”, “Viewers read”, “People read” and “some … others” framing. The repo's `attribution_phrase` check can miss these. State the possibilities directly. Keep documented historical beliefs and dated, named findings already in the story. Never introduce source-book commentary.
- **Ease.** Avoid introducing “commissioned”, “haloed” and “pleated” when “paid for”, “with halos” and “with fine folds” carry the meaning. Check the whole phrase. Preserve the difference between ordering a painting and paying for it.
- **Uncertainty.** Check `softener_stack` and `softener_density` across the whole script. The current density warning starts above nine per thousand words. Cutting other words can raise it. Eligius already had 9.1. Remove only gratuitous hedges. Flag unavoidable excess.
- **Playback.** Count each sentence with `stats.sentences` and `stats.count_words`. Reject anything over 25 even though `long_sentence` is a warning. Check `spoken_chars`, new em dashes, repeated openers, repeated sentences and `return_same_words`. Compare short beats and long runs.
- **Picture.** Preserve every `show` in order. Count nonempty semicolon-separated parts. `too_many_things` fires when parts outnumber sentences and the beat has fewer than eight words per part. Also check actual dwell at project speaking speed. Keep chapter budgets in view, especially the answer and close (80 words each at most).

Compare errors and warnings by code, location and substance. Revert offending edits, rerun validation and check the final diff. Never trade an invariant for a higher score.

## Spoken Storyteller Rubric • 50 points

Score each row from 0 to 10. Give 0 for a broken dimension, 5 for audible friction and 10 for an effortless first hearing. Cite a beat for each deduction.

| Dimension | What earns 10 |
| --- | --- |
| Warm Human Voice & Ease | A curious friend sounds present. Personal readings, natural questions and small surprises survive. |
| First-Hearing Clarity | Each actor, time jump, unfamiliar term and consequence makes sense immediately. |
| Truth & Specificity | Concrete details carry the exact claim, attribution and degree of doubt. |
| Breath & Mouth-Feel | Names flow, explanations breathe and visual changes have time to land. |
| Economy & Payoff | Each return earns its place. The ending answers the opening through the picture. |

Sum the five scores. A clipped, impersonal rewrite loses warmth even if shorter. Keep the original wherever the edit made listening worse.

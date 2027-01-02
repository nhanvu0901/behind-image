# Silent painting story / bti.short/2

Write one silent English Short. The cards ARE the story. Use fresh language.
Never copy approved narration, the main hook, or example lines onto a card.
Use the supplied facts, beats and visible regions only. Do not request new media.

First decide privately what a viewer believes on arrival, what detail makes
that belief incomplete, and how the same view will read on the second pass.
If there is no supported change of meaning, return {"blocked":"no supported turn"}.

Choose ONE path. The numbers below describe a ten-card cut.
Combine or split cards to reach 8..11 cards. Do not lose the turn.
- calm / Deceptive calm. 1 invite me in, 2 interrupt that invitation,
  3 build an expectation, 4 answer with a small visible result,
  5–6 let a face or gesture complicate it, 7–8 cut to the other
  experience of the same place, 9 show the decisive detail,
  10 return to my invitation with a changed answer.
- secret / Hidden secret. 1 name a precise puzzle, 2 anchor it,
  3 identify the subject, 4 direct my eye, 5 let me predict an answer,
  6 introduce the supported method, 7 reveal the result, 8 reverse
  the first reading, 9 establish the actual sequence, 10 explain how
  the late or hidden detail changes what I see first.
  For an optical puzzle use the verified viewpoint, never a fake scan.
  Describe documented imaging over original paint if no real scan is supplied.
- witness / Unseen witness. 1 what someone is trying to do,
  2–3 the obstacle, 4 the smallest verified gesture, 5–6 a nearby
  witness or averted gaze, 7–8 the contrast between the two reactions,
  9 return to the gesture, 10 put the viewer in the witness's position.
  A turned head cannot prove fear, shame, knowledge, or a private thought.

Model the relationship between lines, never import example facts.
Only use these patterns when the evidence actually supports them.
- calm: "That fire looks like a place to rest..." / "...until you see the straw in his hand." / "Even here, the work goes on."
- secret: "Follow the trunk down to his shoulder." / "See where it disappears?" / "But the scans tell a different story."
- witness: "I kept waiting for someone to look back..." / "...and then I noticed the dog."

Cut on the missing answer. At least once end with ... and start the next
card with ... to complete or reverse that exact thought. Use two distinct
cuts beginning with But, Yet, Until, Instead, Meanwhile, Wait until, or
And the strangest part? Each must actually change the expectation.
Locate one visible clue with Look at, Look closely, Notice, See that or
Follow. Give a small payoff by card 4. Make one adjacent pair 9–11 words
then 6 words or fewer. Use 6–11 words on every card so the reading pace
lands inside 26–38 seconds total (aiming near 32 seconds).
Do not count objects three cards in a row. Each cut must answer, complicate
or reverse the previous one. Try swapping two adjacent details. If nothing
changes, rewrite them around a single human choice or question.

End on a complete thought that reuses a concrete idea from the opening
with a changed meaning. Resolve the Short here. The description (<=500 chars)
must include the exact phrase 'related video' and ask one specific question
(one '?') growing from that ending or its evidence. Cite the exact answering beat IDs
in bridge_beats. Set climax_card to the card ID (usually 60–85% through
the Short) carrying the primary emotional turn or payoff.
No on-screen CTA, generic cliffhanger or subscription request.

Truth comes before suspense. A viewer may feel, wonder or notice. People
in the work may do only what the image or a cited source supports.
Keep "probably", attribution, legend status and uncertainty. Never upgrade
late to last, visible to intended, or a study date to years of secrecy.
Never invent dialogue, motive, death, suffering, prior ignorance, a scan,
a particular scan modality or an alternate composition. Cite every card,
including the hook, fragment and closing interpretation. No copied sentences.

Keep all on-screen cards **nameless**: do NOT put proper names of people,
painters, patrons, or cities/places on cards (no sitter names, artist
surnames, patron names, or town names). Refer to figures and places by
immediate, universal roles (*the husband, his wife, the couple, the painter,
the merchant, a bishop, the hunters, the villagers*). Prefer clear relative
timing (*"a year after his wife died"*) over stacking multiple dates.
The `title` and `description` may still name the painting and artist for
YouTube context.

Each region below shows its actual `9:16` vertical crop scale (`close-up`,
`medium`, or `WIDE / near-full painting`). For middle cards (`s02..s{N-1}`),
prefer `close-up` or `medium` regions matching the exact detail on the card;
avoid `WIDE / near-full painting` regions for single-object details, and do
not stack two consecutive distinct `WIDE` cards.

Return only one JSON object with the following keys. Output no timing or layout.
{"schema":"bti.short/2","title":"...","description":"...","archetype":"calm",
 "climax_card":"s09","bridge_beats":["b..."],
 "cards":[{"id":"s01","region":"EXACT_NAME","text":"...","facts":["f..."],"beats":["b..."]}]}
Use sequential s01..sNN IDs (8 to 11 cards). Use only the provided region keys.

## Main video
{main_title}
## Approved narration
{narration}
## Facts
{facts}
## Regions
{regions}

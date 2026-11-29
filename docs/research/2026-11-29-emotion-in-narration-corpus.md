# Feeling in the narration: corpus study, 29 November 2026

> **Coordinator's check (2026-11-29).** Read in full. I recomputed the hedge and pronoun rates of our narration and
> of the competitor's video on the same painting with my own script: 19.9 and 4.1 hedges per 1,000 words (this report:
> 19.8 and, with a wider word list, 6.3), scorekeeping words 12.9 against 0.9. I read the competitor's verdict passage
> (T15Kv6dtYO0 13:45 to 15:30) myself and it is as described. The device counts are lower bounds and the nine
> "interpretive units" are a hand-picked sample, as the report says. Not checked by me: the 40 ending classifications.
> The competitor states some readings as fact (the snuffed candle); that confidence is not a model for us.

## Findings first

Our 1,715-word script has 19.8 listed hedge tokens per 1,000 words, versus a median of 4.3 for the 40 episodes. Only 74.6% of its ASR-style sentences lack one of those tokens; the competitor’s episode median is 91.2%. This is a lexical comparison, not a count of genuinely uncertain claims. The competitor is sometimes overconfident: copying that confidence would violate our source standard. Our median sentence is 15 words and its 90th percentile 22; competitor sentences are often longer, though ASR punctuation is unreliable. The owner's complaint is supported more clearly by the *shape of the reasoning* than by a feeling-word count. A physical detail can carry feeling without a named emotion.

In our c08, a vow, missing record, mirror, dog and dress are turned into competing weights; c09 repeats the verdict, qualifies it again, and then pivots to artistic influence. “In our view … weighs a little more” adds the narrator, the metaphorical scale, the small margin and the boundary of evidence in one abstract move. The next chapter says the same uncertainty again. The viewer must track a bookkeeping procedure just as the human situation comes into focus. Its last image of hands is moving, but arrives after that reset. Compare T15Kv6dtYO0 14:07–14:36: after naming uncertainty and clues the narrator lets the imagined vulnerability of a hold carry the preference; 14:39–15:30 then changes to astonishment at craft. That last craft conclusion is different from ours, and the competitor’s specific inference is not proof of the sitter’s identity.

The current structure is valuable: name the people, establish the missing record, give each object a home, separate the rival accounts and return to the whole panel. Keep that architecture. Change how often each object is asked to vote. State a supported observation plainly, mark a genuinely uncertain interpretation once, and allow a human consequence or visual detail to stand without another calculation. Do not add personal emotions, actions or historical claims unsupported by the fact table.

## Measurement and scope

The reproducible local script is `.scratch/emocorpus/measure.py`; input index and manifest come from the earlier local corpus study. We read the prior `NARRATION_ANALYSIS.md` and all three `narration/*.md` reports; this study adds uncertainty, feeling and ending coding rather than treating their structural observations as new. Forty complete documentary episodes with local ASR segments meet the prior index definition, including individually complete parts; Goya and Bosch parts overlap full compilations, so they are not independent (the earlier sensitivity set removes five overlap parts). Pollock parts are distinct. Seurat is included from the supplemental local JSON. Cities, Shorts and talks are excluded. Metadata-based classification and ASR are imperfect; sponsorship and quoted speakers are retained in whole-video metrics. No audio was reviewed. Numbers describe these files, not all videos or audience response.

Script joins each JSON segment once, uses ASCII word tokens with contractions counted once, lowercases, and splits sentences at whitespace after `.`, `!` or `?`. Our text starts after `## c01 COLD OPEN`; headings are removed. Numerals are excluded, so 1,715 differs from the supplied 1,709/1,718 counts. Questions are `?` marks per 1,000 words, not grammatical questions. Percentiles are linear interpolation of sentence-token counts. “No hedge” means no item of the published hedge list in the sentence, not a factual certainty classifier. Pronoun families include contractions and possessives; reported I includes quotations and ads, not only narrator persona. `we` includes us/our; `you` includes your. Hence ours has zero literal “you”, but 5.2/1,000 we-family tokens. The counts cannot detect uncertainty expressed by negation, conditional clauses, attribution or context. ASR punctuation misses many questions and changes sentence lengths.

Hedge list: probably, could, may, might, seems, seem, seemed, perhaps, maybe, possibly, possible, likely, unlikely, suggests, suggest, suggested, appears, appear, apparent, apparently, presumably, uncertain, uncertainty. Feeling/judgement list: love, loved, loves, loving, hate, hated, fear, feared, fearful, afraid, grief, grieving, sorrow, sorrowful, sad, sadness, lonely, loneliness, joy, joyful, happy, happiness, pain, painful, suffering, suffer, suffered, anguish, tender, tenderness, gentle, beautiful, beauty, awe, awesome, wonder, wonderful, astonishing, astonished, breathtaking, moving, poignant, devastating, tragic, tragedy, hopeful, hope, hopefulness, despair, desperate, desperation, loss, mourn, mourning, mourned. This intentionally small, reproducible lexicon misses indirect feeling and misclassifies words such as “moving”; it does not measure emotion. All rates below are per 1,000 words except the no-hedge percentage and sentence lengths.

| Episode ID | Words | Hedge | I | You | We | ? | Feeling | No hedge % | P10 | Median | P90 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| unla1jTwXdY | 3319 | 8.4 | 1.2 | 0.6 | 11.1 | 2.1 | 0.9 | 83.9 | 7.4 | 17.0 | 38.2 |
| ceKSyMJjniU | 3779 | 9.0 | 4.2 | 6.9 | 6.4 | 1.1 | 1.3 | 85.3 | 7.0 | 17.0 | 32.4 |
| crCPVoPsTtk | 2851 | 5.6 | 2.8 | 0.0 | 8.4 | 1.1 | 3.2 | 90.4 | 9.0 | 18.0 | 36.0 |
| hiyCTfSoH9Q | 3782 | 5.8 | 13.0 | 4.0 | 4.5 | 3.4 | 3.4 | 90.4 | 6.0 | 13.0 | 30.3 |
| DKTMkLZ_rr0 | 2231 | 4.5 | 1.8 | 0.9 | 2.7 | 0.4 | 0.9 | 90.5 | 9.0 | 16.0 | 38.8 |
| 2zfjf4uD94s | 3006 | 4.3 | 3.3 | 4.3 | 5.3 | 0.3 | 2.7 | 92.5 | 6.0 | 16.0 | 31.4 |
| m-KLY4rmZlM | 2382 | 5.9 | 1.3 | 1.7 | 11.3 | 0.0 | 2.1 | 87.1 | 7.0 | 18.0 | 39.0 |
| Bgo6H0tzszA | 2997 | 3.0 | 2.7 | 0.3 | 3.3 | 1.0 | 2.7 | 94.9 | 7.0 | 14.0 | 27.0 |
| uLHZZmTXhPM | 3081 | 3.9 | 2.6 | 1.6 | 5.8 | 1.6 | 4.2 | 92.0 | 6.0 | 16.0 | 39.2 |
| 9x0tsuS4dk0 | 3175 | 4.1 | 0.9 | 0.3 | 6.3 | 0.0 | 0.9 | 91.3 | 9.0 | 19.0 | 35.1 |
| w6WGLvs8Mhg | 2369 | 4.2 | 4.2 | 3.0 | 3.8 | 0.4 | 2.1 | 92.6 | 6.1 | 14.0 | 40.8 |
| 0sQ_cfZ8q9k | 3589 | 4.2 | 11.4 | 2.5 | 9.5 | 0.3 | 1.4 | 90.4 | 5.5 | 19.0 | 42.0 |
| cE0BqbS2n6M | 3684 | 3.5 | 7.6 | 4.6 | 5.7 | 0.5 | 3.0 | 93.1 | 7.0 | 16.5 | 37.0 |
| eKyYPSpiC9g | 5424 | 2.9 | 2.4 | 2.0 | 6.6 | 0.9 | 1.1 | 94.1 | 10.0 | 22.0 | 41.4 |
| Bj7FJGrxtXY | 3664 | 3.3 | 3.5 | 3.3 | 3.8 | 1.9 | 4.1 | 92.3 | 7.0 | 18.0 | 42.2 |
| YFI6cQF1ros | 5011 | 4.2 | 1.0 | 1.8 | 8.8 | 1.2 | 1.2 | 91.2 | 9.0 | 22.0 | 46.0 |
| H8fGd3fCJbg | 4174 | 3.6 | 1.2 | 2.6 | 5.5 | 0.7 | 1.2 | 91.7 | 8.0 | 19.0 | 39.0 |
| zTmq2hgzReQ | 2110 | 4.7 | 0.0 | 0.0 | 2.4 | 0.9 | 1.9 | 88.2 | 11.0 | 21.5 | 47.0 |
| NZCE3ot6lf8 | 2637 | 2.7 | 2.7 | 0.8 | 12.1 | 0.8 | 3.4 | 95.2 | 6.4 | 18.0 | 32.0 |
| cuHgxPe3J7I | 4703 | 4.7 | 0.6 | 2.1 | 3.2 | 0.4 | 2.3 | 90.9 | 7.0 | 18.0 | 39.0 |
| GLW9omJfAdk | 7558 | 5.0 | 2.4 | 0.8 | 8.3 | 0.3 | 2.1 | 90.0 | 8.0 | 17.0 | 36.1 |
| XERSI8avqQQ | 2478 | 5.2 | 3.6 | 0.8 | 12.5 | 0.8 | 4.0 | 89.9 | 8.0 | 17.0 | 34.2 |
| 9JqS6HfsYIM | 2253 | 3.6 | 0.4 | 1.3 | 5.8 | 0.0 | 2.2 | 94.1 | 7.0 | 16.0 | 35.2 |
| mQVC0qJGJ_c | 1478 | 5.4 | 11.5 | 4.7 | 8.1 | 3.4 | 6.8 | 90.6 | 5.0 | 15.0 | 32.0 |
| DtaVAml0WcQ | 2563 | 4.7 | 1.6 | 3.9 | 7.4 | 0.0 | 5.1 | 89.8 | 8.0 | 16.0 | 38.4 |
| ElWG0_kjy_Y | 4306 | 3.7 | 0.5 | 6.0 | 14.2 | 1.4 | 1.6 | 94.0 | 6.0 | 14.5 | 31.9 |
| SNhmSdLDmto | 2198 | 5.5 | 1.4 | 0.9 | 8.2 | 1.4 | 3.2 | 92.0 | 9.0 | 18.0 | 32.0 |
| lKIbT-4UFaE | 2082 | 7.7 | 3.8 | 2.9 | 12.5 | 0.5 | 5.8 | 85.1 | 7.0 | 15.0 | 58.8 |
| IBcB_dYtGUg | 2358 | 5.1 | 1.7 | 0.8 | 4.7 | 0.0 | 2.5 | 90.3 | 9.0 | 18.0 | 35.6 |
| vBG621XEegk | 7640 | 3.5 | 2.5 | 0.9 | 11.1 | 0.0 | 1.2 | 93.5 | 8.0 | 16.0 | 32.0 |
| 1pvxmqAKIDU | 2460 | 6.5 | 4.5 | 0.4 | 11.8 | 0.0 | 1.2 | 88.2 | 8.0 | 15.5 | 38.9 |
| IYFtwTo50Gg | 2286 | 3.5 | 3.1 | 0.9 | 9.2 | 0.0 | 0.4 | 91.3 | 8.0 | 16.0 | 41.5 |
| wFrztzzohJ8 | 2528 | 2.0 | 1.6 | 1.2 | 13.4 | 0.0 | 2.0 | 94.0 | 8.0 | 17.5 | 38.7 |
| Z4AEXRtDEEY | 2271 | 6.6 | 1.8 | 0.9 | 4.4 | 0.0 | 0.0 | 89.6 | 9.5 | 19.0 | 30.0 |
| bu9Bm8aw_lI | 1986 | 3.0 | 1.5 | 3.0 | 4.0 | 2.5 | 3.5 | 94.8 | 4.5 | 15.0 | 30.5 |
| T15Kv6dtYO0 | 2207 | 6.3 | 1.4 | 2.3 | 10.4 | 0.5 | 1.4 | 89.1 | 6.9 | 15.5 | 34.0 |
| rxKR2cHmlPY | 2011 | 2.5 | 2.5 | 0.5 | 4.5 | 0.0 | 6.5 | 95.7 | 9.0 | 17.0 | 41.0 |
| -e16DmKH01s | 2007 | 2.0 | 1.5 | 0.5 | 6.5 | 1.0 | 2.0 | 96.4 | 8.0 | 15.5 | 31.2 |
| qJLH7JAsBHA | 1860 | 4.3 | 0.5 | 3.8 | 7.0 | 0.5 | 5.4 | 92.8 | 8.0 | 15.0 | 31.8 |
| AJr2T1ko3Is | 2257 | 6.2 | 1.8 | 1.3 | 6.2 | 0.0 | 0.0 | 88.8 | 6.0 | 16.0 | 33.4 |
| OURS | 1715 | 19.8 | 0.0 | 0.0 | 5.2 | 2.3 | 2.9 | 74.6 | 7.0 | 15.0 | 22.0 |

## Endings: the final 75 seconds of argument

Each window is an approximate 75 seconds ending at the last editorial sentence, before sponsor or CTA; segment starts determine inclusion, so boundaries are approximate. Counts use the same lexical hedge list; pronouns are families and may occur in quoted speech. Classification and last-sentence function are editorial readings. A next-episode transition is identified as such, not a settled verdict. The two overlapping Goya and Bosch versions are deliberately shown separately. Where a video does not pose a disputed question, its ending is a comparison, not evidence about resolving one. “Our” c08–c09 has no audio timing; at the supplied 2.41 words/s it is approximately 114 seconds, not a 75-second window. It uses we/our, zero I and you, and contains four listed hedges (verify by the same script); its last sentence turns from identity to the visible, continuing hold.

| Episode | Window | Ending type | Pronouns | Hedges | Last sentence does |
|---|---|---|---|---:|---|
| unla1jTwXdY | 23:23–24:38 | Legacy / personal conviction | I | 1 | defines the room as a space of artistic freedom |
| ceKSyMJjniU | 24:26–25:41 | Afterlife / moral | I, you, we | 2 | credits cultural exchange |
| crCPVoPsTtk | 18:48–20:03 | Image / viewer | I, we | 3 | places us at the artist’s window |
| hiyCTfSoH9Q | 25:27–26:42 | Open plurality / quotation | I, you, we | 1 | artist’s recorded voice asks what remains to say |
| DKTMkLZ_rr0 | 14:52–16:07 | Afterlife / quotation | I, you, we | 1 | artist asserts her unmistakable style |
| 2zfjf4uD94s | 17:01–18:16 | Conviction / legacy | — | 2 | links art to real lives and honesty |
| m-KLY4rmZlM | 15:22–16:37 | Moral / ordinary lives | we | 0 | places unnamed people within history |
| Bgo6H0tzszA | 22:01–23:16 | Questions / moral | I, we | 0 | asks how context shapes meaning |
| uLHZZmTXhPM | 22:01–23:16 | Moral / feeling | we | 1 | equates questioning with feeling alive |
| 9x0tsuS4dk0 | 22:37–23:52 | Moral / synthesis | we | 2 | invites coexistence of difference |
| w6WGLvs8Mhg | 16:36–17:51 | Human stakes / counterfactual | we | 1 | credits women for the artist’s career |
| 0sQ_cfZ8q9k | 23:12–24:27 | Transition / image | you, we | 2 | promises a change beyond the semi-figurative mural |
| cE0BqbS2n6M | 26:03–27:18 | Open plurality / quotation | I, you | 2 | artist admits continuing uncertainty |
| eKyYPSpiC9g | 34:48–36:03 | Afterlife / forward hook | we | 0 | reveals the later portrait was never delivered |
| Bj7FJGrxtXY | 25:16–26:31 | Question / dialogue | I, you, we | 1 | artist answers why he made art difficult |
| YFI6cQF1ros | 29:41–30:56 | Human detail / quotation | I, we | 1 | ends on the king’s recorded grief |
| H8fGd3fCJbg | 28:35–29:50 | Afterlife / judgement | — | 0 | places Bernini beside Michelangelo |
| zTmq2hgzReQ | 13:43–14:58 | Afterlife / judgement | — | 1 | praises the artist as a surrealist |
| NZCE3ot6lf8 | 17:12–18:27 | Image / judgement | we | 0 | connects visual paradox to language |
| cuHgxPe3J7I | 31:04–32:19 | Afterlife / judgement | we | 0 | credits outsider perspective for innovation |
| GLW9omJfAdk | 49:45–51:00 | Moral / image | we | 0 | turns the search for monsters inward |
| XERSI8avqQQ | 14:51–16:06 | Moral / image | we | 0 | turns the search for monsters inward |
| 9JqS6HfsYIM | 15:25–16:40 | Transition / afterlife | I, we | 0 | moves the artist to the house of black paintings |
| mQVC0qJGJ_c | 10:22–11:37 | Counterfactual / transition | I, you | 2 | imagines Hopper as a film director |
| DtaVAml0WcQ | 17:13–18:28 | Afterlife / image | we | 1 | credits the painter with bringing Venus to life |
| ElWG0_kjy_Y | 31:23–32:38 | Open question / viewer | we | 3 | imagines seeing the portrait as its maker did |
| SNhmSdLDmto | 13:45–15:00 | Uncertainty / quotation | I, you, we | 1 | artist directs attention back to his paintings |
| lKIbT-4UFaE | 14:01–15:16 | Moral / shared feeling | you, we | 1 | offers company to the lonely |
| IBcB_dYtGUg | 15:34–16:49 | Legacy / personal conviction | I, we | 0 | proposes an influence on a later painting |
| vBG621XEegk | 49:19–50:34 | Open plurality / personal method | I | 1 | calls the painting a conversation |
| 1pvxmqAKIDU | 14:59–16:14 | Open plurality / personal method | I, you, we | 1 | calls the painting a conversation |
| IYFtwTo50Gg | 13:31–14:46 | Transition / moral | we | 1 | forecasts punishment in the next episode |
| wFrztzzohJ8 | 16:11–17:26 | Transition / historical interpretation | I, we | 0 | ties the solid dome to religious convention |
| Z4AEXRtDEEY | 14:19–15:34 | Afterlife / human aspiration | — | 1 | imagines pride in a comparison with Michelangelo |
| bu9Bm8aw_lI | 13:40–14:55 | Moral / legacy | we | 1 | credits Warhol with widening access to art |
| T15Kv6dtYO0 | 14:15–15:30 | Personal conviction / image / craft | I, we | 2 | marvels at a medieval picture’s lifelikeness |
| rxKR2cHmlPY | 13:34–14:49 | Afterlife / reversal | we | 0 | reverses the couple’s public identities |
| -e16DmKH01s | 12:51–14:06 | Afterlife / image | — | 1 | places the artist’s burial near his statue |
| qJLH7JAsBHA | 12:13–13:28 | Afterlife / moral | — | 0 | calls the painting a record of history |
| AJr2T1ko3Is | 13:59–15:14 | Personal conviction / image | I | 0 | ends with the maker rebuilding colour dot by dot |

## Devices: feeling without adding a fictional inner life

The following is a *conservative observed-instance inventory*, not an exhaustive count: each cited passage is one independently coded occurrence in that video; “1” means at least that one instance, not that the device happens only once in the full episode. The 12 complete transcripts represented below were examined for narrative use; the window and placement are specified for reproducibility. Multiple devices can overlap. This does not establish emotional impact on an audience, and ASR text cannot establish a deliberate silence or the actual timing of a pause.

| Device and what it does | Three examples, paraphrased, with placement | Observed occurrences per cited video |
|---|---|---|
| **An exposed human detail**: allow a particular gesture or surviving trace to bear the consequence. | T15Kv6dtYO0 14:24–14:36, verdict: the fragile handhold becomes a possible parting; YFI6cQF1ros 30:41–30:56, last line: a king’s short response stands for grief; 2zfjf4uD94s 16:34–17:02, middle: a letter directs attention to workers’ hands and the food they earned. | T15 1; YFI 1; 2z 1. |
| **A personal position grounded in looking**: make the speaker accountable for a response rather than imply consensus. | AJr2T1ko3Is 14:31–14:53, verdict: the narrator rejects a bleak account and sees joy in the painted dots; unla1jTwXdY 22:00–22:34, middle: the narrator delights in visible traces of an earlier version; T15Kv6dtYO0 14:07–14:36, verdict: the narrator explicitly prefers the memorial and points to the hold. | AJr 1; unla 1; T15 1. |
| **Offer the viewer an action**: move the eye or body, giving feeling a concrete route in. | ceKSyMJjniU 20:31–20:42, middle: viewing the distorted shape from the side reveals a skull; IBcB_dYtGUg 00:00–01:22, opening: identify boats and people within a famous wave; ElWG0_kjy_Y 31:06–31:19, closing: look again after setting aside fame. | ceK 1; IBc 1; ElW 1. |
| **Put human stakes next to a fact**: set an event against a life or the risks shown. | qJLH7JAsBHA 12:27–13:15, closing: later political suppression gives the painting’s antiwar life consequence; crCPVoPsTtk 18:03–18:18, closing: stars and a letter place mortality beside the painter’s confined room; lKIbT-4UFaE 14:51–15:15, closing: companionship does not necessarily prevent loneliness. | qJL 1; crC 1; lKI 1. |
| **A short release after accumulated thought**: finish a longer reflection with a short, grounded assertion. | unla1jTwXdY 22:20–22:39, middle: effort behind apparent ease receives a short final reversal; AJr2T1ko3Is 15:05–15:12, last line: a long career is reduced to individual marks; hiyCTfSoH9Q 24:17–24:28, verdict: the many threads about authority resolve into its breakdown. | unla 1; AJr 1; hiy 1. |
| **Make the work of making perceptible**: express admiration through material evidence rather than an adjective alone. | T15Kv6dtYO0 09:52–10:35, middle: the thread and reflected room in each bead make scale tangible; unla1jTwXdY 21:05–21:32, middle: earlier colours and drips remain under the red; IBcB_dYtGUg 14:59–15:20, middle: indentations on paper reveal the printers’ labour. | T15 1; unla 1; IBc 1. |

The cited instances cover 12 different films and more than three placements. Counts are a lower bound per video; no whole-film device frequency is claimed. The same trace can support several codes, and a vivid line can still contain an unsupported psychological inference. For example, the handhold is the narrator’s response, not a documented intention. An isolated phrase is not a model prompt to reproduce.

## The same picture: competitor against our script

Competitor times refer to T15Kv6dtYO0. Our locations are chapter IDs, because the new narration is not timed. All competitor interpretations are reports of what the narrator says, not verified art history.

| Element | Competitor | Ours | Assessment |
|---|---|---|---|
| Hands | 14:24–14:36 makes a delicate hold the personal reason for a memorial preference. | c06 gives vow or slipping away; c09 returns to the joined hands. | Our final image gives a memorable human return, but c06 loads the gesture with a forced choice before the close. |
| Dog | 11:23–12:05 moves from faithfulness to the funeral custom of a dog accompanying the dead. | c06 presents loyalty or the tomb reading in paired clauses. | Both link it to a person; ours is efficiently placed, but equal syntactic weight gives another two-column comparison. |
| Candle | 10:35–11:23 contrasts a burning candle with one the narrator says is extinguished, suggesting two lives. | c01 notices one flame in daylight; c08 does not return to it. | Competitor offers a vivid contrast, but the second candle’s state and intended symbolism require source support. Do not import them as facts. |
| Mirror | 12:09–13:45 pulls the viewer into the doorway, then conveys the tiny scale of the scenes around the glass. | c05 explains the space, possible witness, religious frames, placement and competing beads. | Ours has a coherent dedicated chapter and both uncertainty and historical context; the competitor lingers on seeing and smallness rather than making every detail decide the verdict. |
| Bed | 07:50–09:52 treats the apparent bedroom as a reception space and the bed as display. | c06 offers display or seating, then a birth-and-death possibility. | Our alternative is explicitly cautious; competitor states reception and non-use for sleeping much more confidently than the transcript alone warrants. |
| Verdict | 13:57–14:36 says the memorial remains a theory, then gives a personal preference anchored in touch. | c08 weighs both sides, then assigns the memorial a slight advantage and acknowledges the limit. | Ours respects uncertainty and has an intelligible comparison; the repeated scale metaphors make it procedural. |
| Last minute | 14:39–15:30 shifts from possible parting to astonishment at depth and lifelike paint. | c09 repeats the open verdict, describes spatial innovation and later artists, then returns to the couple. | Our ordered return to the opening and final human image suit the owner’s preferred structure. The influence list interrupts their emotional proximity. |

## How uncertainty is voiced: a bounded manual sample

A complete census of disputed interpretations would require defining every interpretive claim, identifying the source's actual certainty and independently coding the whole corpus. The transcript itself does not establish whether a reading is disputed. To avoid treating lexical absence as proof, the following deliberately selected **nine local interpretive units** are coded for *presentation*, not underlying truth. Each unit gets one code, even if several sentences long. This convenience sample cannot support a channel-wide frequency estimate.

| Presentation | Count in nine selected units | Examples |
|---|---:|---|
| Two alternatives explicitly juxtaposed | 3/9 | T15Kv6dtYO0 11:23–12:05 dog as fidelity or companion after death; YFI6cQF1ros 20:31–20:49 painter’s brush may be making a last touch or awaiting a first; qJLH7JAsBHA 08:20–08:50 lamp as divine eye or destructive technology. |
| One interpretation with an explicit uncertainty marker | 3/9 | T15Kv6dtYO0 09:00–09:13 carved figure could be Martha; vBG621XEegk 30:27–30:42 glass sphere could refer to a courtship image; lKIbT-4UFaE 10:42–10:54 an unexplained glass may belong to the viewer. |
| One interpretation stated plainly in that unit | 3/9 | T15Kv6dtYO0 10:55–11:23 candle contrast is said to signify different life states; vBG621XEegk 28:50–29:10 emptied forms are read as spiritual emptiness; qJLH7JAsBHA 07:54–08:20 broken dove is read as the destruction of peace. These may be uncertain claims even without a hedge. |

The usable lesson is not “one side always” or “remove uncertainty.” Present the serious rival when it changes the central question, then mark a later local possibility once. Describe a visible object or an established record without attaching a hedge to it; never make an uncertain historical claim definite merely to sound warmer. The competitor sometimes states interpretations flatly, including the candle: its certainty is not a standard to copy.

## Existing instructions that amplify the ledger

These exact instructions are useful separately but in combination make every item enter a balance sheet:

- `prompts/outline.md`: “every later chapter then tells each object once, with which way it leans on the question written into its PURPOSE”; the ground and each subsequent object are directed toward the same binary.
- `prompts/script.md`: “When you tell an object, say in the same beat which way it leans on the video's question”; “Where a fact has a conflict note, weigh the two possibilities directly in your own voice”. Both can generate repetitive pairwise arithmetic.
- `prompts/rules_voice.md`: “you are allowed to have a view, as long as you say it is a view”; “leave the question open if the evidence stops”; and “what it could mean: our own cautious reasoning and its weak point”. These preserve accountability but, applied mechanically to each beat and the conclusion, encourage repeated framing of the same limit.
- The closing instruction asks for “the verdict and what it rests on” plus a new fact. Combined with the preceding weighing chapter, it can produce two verdicts and an obligatory change of subject. The instruction to state both sides at least once is compatible with a warmer result; it need not force both sides into every object.

## Proposals for future rules, not prompt edits

Examples below are original, hypothetical teaching sentences about other paintings. They illustrate form only; use a statement in production only if the project’s fact table supports its observation and certainty. The bad examples are not quotations from the competitor.

| Rule and evidence | Bad example | Better example |
|---|---|---|
| 1. Let the picture be a picture before turning it into evidence (T15 14:24). | “The hand increases the likelihood of concern.” | “In The Night Watch, a little girl moves through the crowd.” |
| 2. State the stakes for a person only when supported (2z 16:34). | “The labourer signifies hardship.” | “In The Potato Eaters, the hands at the table have worked the soil.” |
| 3. Show material labour through one observable mark (IBc 14:59). | “The print demonstrates mastery.” | “In The Great Wave, the carved lines gather into the foam.” |
| 4. When the central question is disputed, set out both serious answers once (YFI 20:31). | “The brush settles the matter.” | “In Las Meninas, the brush could be starting the portrait, or adding its final touch.” |
| 5. After the main comparison, give a local possible meaning one marker, without a compulsory counterweight (vBG 30:27). | “The sphere votes for love, but also votes against it.” | “In Bosch’s garden, the fragile sphere could suggest how briefly pleasure lasts.” |
| 6. Separate a visible fact from an interpretation (T15 11:23). | “The boat proves the sailors are doomed.” | “In The Great Wave, the boats bend beneath the water. They look dangerously small.” |
| 7. Let a narrator own a response where a view helps, without turning taste into fact (AJr 14:31). | “Everyone must find the scene cheerful.” | “In La Grande Jatte, I find a quiet pleasure in the scattered colour.” |
| 8. Invite a precise act of looking, not an assumed emotion (ceK 20:31). | “You must feel afraid of the skull.” | “In The Ambassadors, move to the side and the pale shape becomes a skull.” |
| 9. Follow a layered explanation with one short complete sentence (unla 22:20). | “This consequently indicates the complexity of his technique.” | “In The Red Studio, earlier colours still show through. The room changed as he worked.” |
| 10. In a verdict, name the strongest reason once, and state the remaining limit once (T15 13:57). | “The balance tips, although the scales remain balanced.” | “In The Ambassadors, the hidden crucifix offers a hopeful contrast. We cannot know every intention behind it.” |
| 11. End on an image or supported human consequence when it bears the conclusion (crC 19:41). | “The evidence leaves an unresolved series of questions.” | “In The Starry Night, the dark cypress reaches into the bright sky.” |
| 12. Let technique or afterlife serve the emotional argument, rather than requiring a fresh list at the end (AJr 15:05). | “Its influence reached artists across many later generations.” | “In La Grande Jatte, the colour resolves into a crowd only when we step back.” |

Avoid **“tips the scale,” “weighs a little more,” “which way it leans,” “the evidence simply stops,” “the strongest clue,” “falls in behind,”** and repeated **“if this, then that”** as automatic verdict machinery. They make listeners follow a score rather than an image. “Perhaps,” “could” and “may” should not be banned: each can be necessary for truth. Cut duplicated markers around one claim, not the uncertainty itself. Do not ban feeling words; do not require them either. Keep the current ban on stock slogans and the prohibition on invented facts, overblown prose and ungrounded psychological certainty.

## What this cannot establish

The lexicon cannot measure empathy, emotion, certainty, or whether a word belongs to narration rather than a quotation or promotion. The manual device counts are lower bounds, not complete per-video frequencies; the nine interpretive units are selected examples, not a prevalence estimate. End windows are approximate because segment boundaries and speaker identification are imperfect. Earlier reports note transcript overlap and ASR errors; neither this analysis nor their assertions independently verify painting history. The comparison involves one new script and a non-random, often longer competitor corpus, not matched scripts, a listening test, or evidence that any technique improves retention. We cannot infer audible pauses from punctuation or determine the owner's precise internal response. These proposals are hypotheses to try against sourced scripts and human listening, not proven performance rules.

# How the Art Books End Their Entries, and What That Means for Our Ending

## Summary

Across 281 clean, normal-trust essay endings extracted from five books (57 low-trust `grovier_nws` entries skipped; 2 OCR-damaged `hodge_aid` tails dropped), the median last paragraph is **96 words** (23 words in the last sentence), and in `payne_gae`—the closest match to our 1,800-word video essays—only **46.5 words**.
In our 192-entry coded sample, **76.0%** of last sentences (and **80.2%** of last paragraphs) leave the single painting behind for influence on later artists (`49` primary), afterlife/provenance (`26`), artist biography/death (`21`), or the modern reader (`13`), while only **24.0%** of last sentences stay on the painting.
Only **5.2%** (`10/192`) land primarily on a visible detail of the painting, though **15.1%** (`29/192`) touch one in the final paragraph.
In **0 of 269** entries across the four painting-focused books does the author say `"I"` in the last sentence (only `dasal_artcurious`, 3/12 theme chapters, does); **50.0%** (`96/192`) give an evaluative verdict as a plain statement instead.
Across 15 question-driven entries, **8** answer the central question earlier in the essay, **5** leave it open, and only **2** settle it in the last paragraph—never in a separate recap chapter.
Our *Arnolfini Portrait* ending (`c09` + `c10`, **199 words**, 11.9% of the script) is **4× longer** than `payne_gae`’s ending (`51` words) and repeats already-told facts in **8 of 13 sentences**.

---

## 1. Corpus and Extraction

From 297 dossiers (340 source files) in `library/dossiers/`:
- **Low-trust skipped:** 57 entries (`grovier_nws`), all marked `trust: "low"` (machine-translated).
- **Essay filter:** All 283 remaining `trust: "normal"` entries run at least 373 words (no fragments/captions under a 250-word threshold). Twelve (`dasal_artcurious`) are multi-work `kind: "theme"` chapters rather than single-artwork essays.
- **Tail cleaning & drops:** Stripped 5 trailing `#` headings, merged 5 page-break split paragraphs in `brookehitching_mad`, removed 1 trailing citation line (`brookehitching_mad/hausmann-the-art-critic`), and stripped 24 glued comparison-artwork captions at the start of `hodge_aid` last paragraphs. Dropped **2** OCR-damaged tails (`hodge_aid/goes-portinari-altarpiece`, `hodge_aid/grunewald-isenheim-altarpiece`), keeping **281** entries.
- Full extracted table: [endings_table.csv](file:///Users/nhanvu/Documents/code/behind-the-image/.worktrees/endings/.scratch/agy_tasks/endings/endings_table.csv).

---

## 2. Kinds of Endings

**Sampling and counting rule:** To avoid selection bias, I coded all kept entries of the three smaller books (`payne_gae` 30, `brookehitching_mad` 61, `dasal_artcurious` 12) and every second entry (`index % 2 == 0`, sorted by book entry number `n`) of the two large books (`hagen_wgps` 40/80, `hodge_aid` 49/98)—**192 entries** total. Each ending received **1 primary kind** (what the closing thought lands on; sums to `N`) and **1–3 multi-label kinds** (all moves present in the final paragraph, compared against the first paragraph for `return_to_opening`).

| Ending kind | `payne_gae` (30) | `hodge_aid` (49) | `hagen_wgps` (40) | `brookehitching_mad` (61) | `dasal_artcurious` (12) | Primary Total (192) | Multi-label Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| `influence_legacy` | 3 (5) | 41 (42) | 1 (4) | 4 (6) | 0 (1) | **49** | 58 |
| `meaning_verdict` | 9 (18) | 5 (9) | 13 (20) | 15 (16) | 3 (4) | **45** | 67 |
| `painting_afterlife` | 0 (2) | 0 (3) | 7 (11) | 19 (27) | 0 (2) | **26** | 45 |
| `artist_life_death` | 6 (9) | 0 (1) | 9 (14) | 5 (8) | 1 (1) | **21** | 33 |
| `quotation` | 2 (2) | 1 (3) | 3 (5) | 10 (19) | 2 (2) | **18** | 31 |
| `reader_present` | 7 (15) | 0 (0) | 1 (1) | 2 (7) | 3 (6) | **13** | 29 |
| `visible_detail` | 1 (2) | 2 (6) | 5 (8) | 2 (12) | 0 (1) | **10** | 29 |
| `open_question_ambiguity` | 2 (4) | 0 (0) | 0 (1) | 4 (8) | 3 (3) | **9** | 16 |
| `return_to_opening` | 0 (5) | 0 (0) | 1 (7) | 0 (3) | 0 (3) | **1** | 18 |

*Table format: `Primary (Multi-label)` per book.* Note that `hodge_aid` almost always closes with an editorial comparison box on another artist (`41/49` primary `influence_legacy`). Excluding `hodge_aid`, the top primary endings are `meaning_verdict` (40/143), `painting_afterlife` (26/143), `artist_life_death` (21/143), and `quotation` (17/143).

### Verbatim examples (all ≤ 40 words)

| Kind | Book / Artwork / Source file | Verbatim closing sentence |
|---|---|---|
| `meaning_verdict` | `payne_gae` · `botticelli-the-birth-of-venus` (`payne_gae_003.txt`) | "The ancient gods may have given birth to Venus, but Botticelli gave her life." (14w) |
| `meaning_verdict` | `hagen_wgps` · `mantegna-ludovico-gonzaga-and-his-family` (`hagen_wgps_009.txt`) | "For they were to have no part in the immortality which the lords of Mantua hoped to secure for themselves through Mantegna’s art." (23w) |
| `meaning_verdict` | `brookehitching_mad` · `unknown-doom-paintings` (`brookehitching_mad_006.txt`) | "Doom, it seems, is not all doom and gloom." (9w) |
| `meaning_verdict` | `dasal_artcurious` · `theme-dasal_artcurious-04` (`dasal_artcurious_004.txt`) | "But in Murder in Mississippi, Norman Rockwell does both." (9w) |
| `influence_legacy` | `payne_gae` · `eyck-the-arnolfini-portrait` (`payne_gae_002.txt`) | "His work was sought after in England, France and Portugal, and he inspired artists who came after him, from Albrecht Dürer (Self-Portrait, 1500) to Diego Velázquez (Las Meninas, 1656) to the Pre-Raphaelite Brotherhood." (33w) |
| `influence_legacy` | `hodge_aid` · `chardin-soap-bubbles` (`hodge_aid_039.txt`) | "Although the light is coming from the other side and the subject is different, Vermeer’s intently contemplative image has clear similarities with Chardin’s, including the blank background, effects of light and still-life elements, and of course–the hairstyle." (37w) |
| `influence_legacy` | `payne_gae` · `turner-rain-steam-and-speed-the` (`payne_gae_012.txt`) | "J. M. W. Turner may have been Britain’s greatest Romantic painter, but we can safely say he was also the father of Impressionism." (23w) |
| `painting_afterlife` | `hagen_wgps` · `david-the-death-of-marat` (`hagen_wgps_057.txt`) | "It has not been seen since." (6w) |
| `painting_afterlife` | `hagen_wgps` · `gainsborough-mr-and-mrs-andrews` (`hagen_wgps_049.txt`) | "For the gentleman at the foot of the durable oak undoubtedly contributed to the welfare of his descendents who sold the painting for 130.000 pounds at Sotheby’s in 1960." (29w) |
| `painting_afterlife` | `brookehitching_mad` · `repin-reply-of-the-zaporozhian-cossacks` (`brookehitching_mad_046.txt`) | "Since then, it has been exhibited in the State Russian Museum in St Petersburg." (14w) |
| `painting_afterlife` | `brookehitching_mad` · `unknown-the-getty-kouros` (`brookehitching_mad_059.txt`) | "Today, however, the Getty Kouros is available to visit by appointment only, having been quietly removed from public exhibition in 2018." (21w) |
| `artist_life_death` | `payne_gae` · `gogh-the-starry-night` (`payne_gae_014.txt`) | "Vincent’s body was laid out in the room that he used as a studio in Auvers, surrounded by his last canvases and masses of yellow flowers – including, of course, his beloved sunflowers." (33w) |
| `artist_life_death` | `hagen_wgps` · `caravaggio-judith-and-holofernes` (`hagen_wgps_035.txt`) | "He died, a lonely man, in exile in 1610 - “as miserably as he lived”, as one contemporary noted." (19w) |
| `artist_life_death` | `brookehitching_mad` · `dadd-the-fairy-feller-s-master` (`brookehitching_mad_044.txt`) | "He would be confined there until his death almost twenty-three years later." (12w) |
| `artist_life_death` | `payne_gae` · `dali-the-temptation-of-st-anthony` (`payne_gae_025.txt`) | "He passed away at the age of eighty-four, shortly after receiving the last rites…from a Catholic priest." (17w) |
| `visible_detail` | `payne_gae` · `bosch-the-garden-of-earthly-delights` (`payne_gae_004.txt`) | "This is the fight that Bosch’s contemporaries would have seen as a lifelong battle: the fight between good and evil." (20w) |
| `visible_detail` | `hodge_aid` · `uccello-the-battle-of-san-romano` (`hodge_aid_005.txt`) | "This meeting at a single vanishing point in the painting helps viewers to understand the picture." (16w) |
| `visible_detail` | `hagen_wgps` · `bruegel-peasant-wedding-feast` (`hagen_wgps_029.txt`) | "If they owned decorative pictures at all,.they were most likely to be religious prints of the type pinned to the backrest of the bench in Bruegel’s Wedding Feast." (28w) |
| `visible_detail` | `brookehitching_mad` · `unknown-lucifer-s-new-row-barge` (`brookehitching_mad_034.txt`) | "‘My Heart is Zealous for my Countries Ruin’ and ‘Heads I win, tails you lose’ read the inscriptions; ‘The glory of the wicked’." (23w) |
| `open_question_ambiguity` | `payne_gae` · `klint-group-x-altarpiece-no-1` (`payne_gae_019.txt`) | "So, can we now say that Kandinsky being the first abstract painter is also a myth?" (16w) |
| `open_question_ambiguity` | `brookehitching_mad` · `eyck-the-arnolfini-portrait` (`brookehitching_mad_011.txt`) | "Could this be a slyly inserted self-portrait of van Eyck himself, arriving with his assistant through the doorway?" (18w) |
| `open_question_ambiguity` | `brookehitching_mad` · `oliver-man-consumed-by-flames` (`brookehitching_mad_024.txt`) | "Could Strachey be the sitter, surrounded by his fiery devotion to establishing a successful colony at Jamestown and spreading the Protestant word to the natives of a new continent?" (29w) |
| `open_question_ambiguity` | `dasal_artcurious` · `theme-dasal_artcurious-05` (`dasal_artcurious_005.txt`) | "But honestly, if you were entrusted with Mona Lisa, wouldn’t you be tempted to do the same?" (17w) |
| `quotation` | `payne_gae` · `klimt-the-kiss` (`payne_gae_017.txt`) | "As he once said: ‘Anybody who wants to find out about me – as an artist – should look attentively at my pictures and try to learn from them what I am and what I want.’" (36w) |
| `quotation` | `hagen_wgps` · `david-the-coronation-of-napoleon` (`hagen_wgps_059.txt`) | "It was something of which Napoleon was equally well aware: “A throne”, he said, “is only a plank trimmed with velvet”." (21w) |
| `quotation` | `brookehitching_mad` · `unknown-unicorn-tapestries` (`brookehitching_mad_015.txt`) | "‘I have no doubt that people will be spinning stories and interpretation for generations to come.’" (16w) |
| `quotation` | `dasal_artcurious` · `theme-dasal_artcurious-02` (`dasal_artcurious_002.txt`) | "When artists are made the slaves and tools of the state; when artists become the chief propagandists of a cause, progress is arrested and creation and genius are destroyed.”" (29w) |
| `reader_present` | `payne_gae` · `vermeer-girl-with-a-pearl-earring` (`payne_gae_008.txt`) | "Despite being created over 300 years ago, Girl with a Pearl Earring may be exactly what we need in the 21st century, a painting that makes us realize that the quiet moments are often the most profound." (37w) |
| `reader_present` | `payne_gae` · `picasso-les-demoiselles-d-avignon` (`payne_gae_016.txt`) | "You can say what you like about this painting, but even more than a century after it was created, you cannot be indifferent." (23w) |
| `reader_present` | `payne_gae` · `hopper-nighthawks` (`payne_gae_023.txt`) | "In fact, ironically, this painting, which is seen to depict loneliness so well, shows us that when it comes to loneliness, we are not alone." (25w) |
| `reader_present` | `dasal_artcurious` · `theme-dasal_artcurious-08` (`dasal_artcurious_008.txt`) | "Just don’t forget to buy a souvenir postcard on your way out, in case it disappears again." (17w) |
| `return_to_opening` | `hagen_wgps` · `veronese-the-marriage-at-cana` (`hagen_wgps_025.txt`) | "The Benedictine monks of San Giorgio, who had their refectory built by Palladio and painted by Paolo Veronese, and who wished to eat to the accompaniment at least of painted music, are themselves an excellent example." (36w) |
| `return_to_opening` | `hagen_wgps` · `unknown-the-bayeux-tapestry` (`hagen_wgps_001.txt`) | "But the Norman Duke William has remained the sole conqueror of the island kingdom." (14w) |
| `return_to_opening` | `brookehitching_mad` · `unknown-portrait-of-the-devil-codex` (`brookehitching_mad_007.txt`) | "It is rarely out on public display, however, as its vellum pages darken when exposed to ultraviolet light – or perhaps because it’s thought that the Devil is best kept safely trapped between its closed bindings." (36w) |
| `return_to_opening` | `dasal_artcurious` · `theme-dasal_artcurious-01` (`dasal_artcurious_001.txt`) | "But let’s all try to remember that superb badassery was behind this beauty in the first place." (17w) |

---

## 3. Length, Focus, and Author Opinion

### Lengths across all 281 kept entries (words)

| Book | `n` | Entry median (Q1–Q3) | Last para median (Q1–Q3) | Last sentence median (Q1–Q3) |
|---|---:|---:|---:|---:|
| `payne_gae` | 30 | 1893.5 (1839.8–1925.0) | **46.5** (24.2–55.0) | 23.5 (17.8–32.2) |
| `hodge_aid` | 98 | 944.0 (846.8–1032.8) | 106.0 (88.0–122.8) | 20.0 (14.2–26.8) |
| `hagen_wgps` | 80 | 2715.5 (2571.0–2868.2) | 89.5 (69.8–125.5) | 26.0 (18.0–36.0) |
| `brookehitching_mad` | 61 | 620.0 (516.0–802.0) | 103.0 (78.0–148.0) | 30.0 (21.0–37.0) |
| `dasal_artcurious` | 12 | 5867.0 (5441.0–7028.5) | 108.0 (34.2–161.0) | 17.0 (11.2–17.5) |
| **All kept** | **281** | **1073.0 (840.0–2585.0)** | **96.0 (63.0–125.0)** | **23.0 (16.0–31.0)** |

### Focus: stays on the one painting vs leaves it (coded `n=192`)

| Book (`n`) | Last para stays | Last para leaves | Last sentence stays | Last sentence leaves |
|---|---:|---:|---:|---:|
| `payne_gae` (30) | 4 (13.3%) | 26 | 4 (13.3%) | 26 |
| `hodge_aid` (49) | 5 (10.2%) | 44 | 9 (18.4%) | 40 |
| `hagen_wgps` (40) | 12 (30.0%) | 28 | 13 (32.5%) | 27 |
| `brookehitching_mad` (61) | 16 (26.2%) | 45 | 19 (31.1%) | 42 |
| `dasal_artcurious` (12) | 1 (8.3%) | 11 | 1 (8.3%) | 11 |
| **Total (192)** | **38 (19.8%)** | **154 (80.2%)** | **46 (24.0%)** | **146 (76.0%)** |
| **Excl. `hodge_aid` (143)** | **33 (23.1%)** | **110 (76.9%)** | **37 (25.9%)** | **106 (74.1%)** |

Books normally widen out at the close—into legacy, biography, or the reader—whereas `hagen_wgps` and `brookehitching_mad` stay on the painting about 30% of the time in their last sentence.

### Author opinion in the last sentence (`n=192`)

| Book (`n`) | First-person `"I"` | First-person `"we"` | Plain statement | Factual / quote only |
|---|---:|---:|---:|---:|
| `payne_gae` (30) | 0 | 10 | 15 | 5 |
| `hodge_aid` (49) | 0 | 0 | 33 | 16 |
| `hagen_wgps` (40) | 0 | 1 | 22 | 17 |
| `brookehitching_mad` (61) | 0 | 4 | 20 | 37 |
| `dasal_artcurious` (12) | 3 | 1 | 6 | 2 |
| **Total (192)** | **3 (1.6%)** | **16 (8.3%)** | **96 (50.0%)** | **77 (40.1%)** |

Scanning all **281** kept entries confirms **0 of 269** artwork-book entries use authorial `"I"`/`"my"`/`"me"` in the last sentence; only `dasal_artcurious` does (`"I think Andy would have loved that."`). Of the **115/192 (59.9%)** evaluative last sentences, **83.5%** (`96/115`) are plain statements (`"It is this universal emotional pull that makes the sculpture timeless."`), and **13.9%** (`16/115`) use `"we"`.

---

## 4. Where the Answer Sits (15 Question-Driven Entries)

| Book | Artwork | Question raised | Where answered | What the last paragraph does instead |
|---|---|---|---|---|
| `payne_gae` | `eyck-the-arnolfini-portrait` | Wedding vs memorial? (P01, 1%) | **Earlier** (P06 16%, P26 89%) | Van Eyck’s realism & later influence (P28) |
| `payne_gae` | `bosch-the-garden-of-earthly-delights` | Hedonism vs moral warning? (P01, 2%) | **Earlier** (P01–02, 2–5%) | Tiny apex volcano figures: good vs evil (P32) |
| `payne_gae` | `klint-group-x-altarpiece-no-1` | Abstract before Kandinsky? (P24, 79%) | **Earlier** (P24 79%, P28 97%) | 16w rhetorical question to reader (P29) |
| `payne_gae` | `vinci-mona-lisa` | Why so ahead of its time? (P01, 2%) | **Earlier** (P10–24, 39–90%) | Tells modern viewer to stop & look again (P26) |
| `hagen_wgps` | `grien-the-three-stages-of-life` | Who is she / what does it mean? (P01, 3%) | **Never** (open at P31) | Notes all readings share zero salvation (P31) |
| `hagen_wgps` | `goya-the-duchess-of-alba` | Affair with Goya? (P01, 2%) | **Earlier** (P28–38, 68–91%) | Duchess’s 1945 autopsy & severed feet (P42) |
| `hagen_wgps` | `tour-the-fortune-teller` | Authentic or modern fake? (P24, 80%) | **Never** (dispute stands P29) | Links forgery claim to painting’s trickery (P29) |
| `hagen_wgps` | `menzel-the-steel-mill` | Deliberate political bias? (P35, 98%) | **Last paragraph** (P35) | Raises and dismisses bias in 4 sentences (P35) |
| `brookehitching_mad` | `oliver-man-consumed-by-flames` | Who is the burning man? (P01, 6%) | **Never** (open at P07) | Floats Strachey theory, ends with `?` (P07) |
| `brookehitching_mad` | `matsys-the-ugly-duchess` | Who or what is she? (P02, 32%) | **Last paragraph** (P03–05) | Tests Margaret of Tyrol, ends on misogyny (P05) |
| `brookehitching_mad` | `unknown-the-getty-kouros` | Ancient Greek or fake? (P05, 64%) | **Never** (unproven at P07) | Removed from public display in 2018 (P07) |
| `brookehitching_mad` | `unknown-unicorn-tapestries` | Marriage, Passion, who is A&E? (P03, 30%) | **Earlier** (P09, overturned P10) | Met labels shrank; curator quote on mystery (P10) |
| `dasal_artcurious` | `theme-dasal_artcurious-03` | Was Sickert Jack the Ripper? (P06, 4%) | **Earlier** (P60–72, 70–96%) | Wry sign-off keeping "one (skeptical) eye" (P88) |
| `dasal_artcurious` | `theme-dasal_artcurious-05` | Is Louvre Mona Lisa a fake? (P05, 2%) | **Earlier** (P70, 81%) | Asks reader if they’d swap it too (P81) |
| `dasal_artcurious` | `theme-dasal_artcurious-11` | Did Baroness create Fountain? (P15, 9%) | **Never** (admitted P126) | Celebrates revising art history (P126) |

In **8 of 15** entries the author answers earlier; in **5 of 15** it stays open; only **2 of 15** settle a question in the final paragraph. **None** spend a separate recap chapter restating both sides.

---

## 5. Our Ending Against Theirs (*The Arnolfini Portrait*)

| Text | Total words | Ending block words | Last para / Last sent words | Where memorial answer sits |
|---|---:|---:|---:|---|
| **Ours (`c09` + `c10`)** | 1,679 | **199** (11.9%: 148 + 51) | 52w (`c09` P3) & 51w (`c10`) / 16w | `c09` (retells both sides first) |
| `payne_gae_002.txt` | 1,918 | 51 (last para) | 51w / 33w | Earlier: P06 (16%) & P26 (89%) |
| `hodge_aid_003.txt` | 1,062 | 42 (last para) | 42w / 8w | Earlier: P03 (body ground) |
| `brookehitching_mad_011.txt` | 561 | 76 (last para) | 76w / 18w | Earlier: P03 (leaves open) |
| **Corpus median (281)** | 1,073 | 96 (last para) | 96w / 23w | Usually earlier (8/15) |

Sentence audit of `.scratch/agy_tasks/endings/our_narration.txt` (`c09` = 10 sentences, `c10` = 3 sentences):

| Beat | Exact sentence | Repeated from `c01`–`c08`? | Visible thing? |
|---|---|---|---|
| `c09` S1 | "If the woman in green is alive, then Giovanni has buried one wife and chosen a second." | Repeats `c02` | No |
| `c09` S2 | "She stands beside him in her finest gown, and the painter arrives at the door to witness the match." | Repeats `c01`, `c02`, `c06` (4th mention) | Brief reference |
| `c09` S3 | "The way they join hands looks much like a couple taking their wedding vows." | Repeats `c04` (joined hands / vows) | Brief reference |
| `c09` S4 | "If she is Costanza, then she is already in her grave when the panel is finished." | Repeats `c02` | No |
| `c09` S5 | "Giovanni has her painted standing next to him, in the room where the household met its guests." | Repeats `c05` (reception room) | No |
| `c09` S6 | "The painter gives back the place at his side that death had emptied." | New framing of `c02` | No |
| `c09` S7 | "So how tightly does Giovanni hold her?" | Transition | No |
| `c09` S8 | "His palm lies open beneath her hand, and his fingers hardly curl around it." | **New** (unseen in `c01`–`c08`) | **Yes (new detail)** |
| `c09` S9 | "She seems ready to slip from his grasp at any moment." | **New** (`payne_gae` P26) | Yes (reading) |
| `c09` S10 | "I believe this is a memorial to Costanza, painted for a man who can barely keep her hand in his." | Answer verdict | No |
| `c10` S1 | "High in the great brass chandelier, a single candle is burning while daylight floods through the window." | Repeats `c04` & `c08` | Yes (already told) |
| `c10` S2 | "I think this small panel holds a love that kept going after one of the two had died." | Repeats `c01` + closing `view` | No |
| `c10` S3 | "Over their joined hands, that one thin flame is still burning, high above Giovanni and Costanza." | Repeats `c04` AND `c10` S1 | Yes (already told) |

Out of **13 sentences**, **8** restate already-told facts or objects (`c01`–`c08`), **6** reference visible things (`c09` S2, S3, S8, S9; `c10` S1, S3), and **only 1** (`c09` S8) introduces an unseen detail. Meanwhile `payne_gae_002.txt` put the hand-grasp clue in P26 (89%) and closed in **51 words**.

---

## 6. Video Transcripts (Last 60 Seconds, Optional)

Of 18 transcript files (2 `.srt`, 16 `.en.vtt`), I skipped 8 non-art videos (history, food, maps, genealogy) and 1 broad art-movements survey (`hXBvN475dwo.en.vtt`), leaving **9 artwork / art-archive videos**:

| File | Subject | Last 60s words | Primary kind (multi) | Focus | CTA? |
|---|---|---:|---|---|---|
| `9x0tsuS4dk0.srt` | Raphael, *School of Athens* | 146 | `meaning_verdict` (`reader_present`) | Leaves | No |
| `crCPVoPsTtk.srt` | Van Gogh, *Starry Night* | 140 | `visible_detail` (`reader_present`, `return_to_opening`) | Leaves | No |
| `wAg7NQ0akkQ.en.vtt` | Van Eyck, *Arnolfini Portrait* | 109 | `visible_detail` (`open_question_ambiguity`, `meaning_verdict`) | **Stays** | No |
| `GsjKKvbVsOs.en.vtt` | Van Eyck underdrawings (dog) | 113 | `visible_detail` (`open_question_ambiguity`) | **Stays** | No |
| `S-2tIXR0Sb4.en.vtt` | Rembrandt, *Night Watch* restoration | 176 | `visible_detail` (`painting_afterlife`) | **Stays** | No |
| `V1vAcYiXI4Q.en.vtt` | Van Eyck portraits | 173 | `meaning_verdict` (`reader_present`) | Leaves | No |
| `IQF6QFEY4Ps.en.vtt` | Leonardo, *Salvator Mundi* | 117 | `meaning_verdict` (`painting_afterlife`) | Leaves | No |
| `PJb14H3Mz_o.en.vtt` | Leonardo, *Salvator Mundi* | 73 | `painting_afterlife` (`meaning_verdict`) | Leaves | No |
| `J9yP1N0nLUg.en.vtt` | Getty art-dealer archive | 177 | `painting_afterlife` (`reader_present`) | Leaves | No |

**0 of 9** artwork videos end with a YouTube subscribe CTA, and both Arnolfini videos (`wAg7NQ0akkQ`, `GsjKKvbVsOs`) stay on visible objects and paint craft.

---

## What This Suggests for Our Ending

1. **Cut the combined ending (`c09` + `c10`) from 199 words to ~70–100 words.** Book last paragraphs average **96 words** (**46.5** in `payne_gae`). *Cost:* Less room for formal two-sided symmetry.
2. **Stop retelling both hypotheses and ground facts in `c09`.** **8 of 15** question-driven books (and **3/3** Arnolfini books) settle the ground earlier, whereas `c09`–`c10` repeat `c01`–`c08` in **8 of 13 sentences** (including a 4th mention of the painter at the door). *Cost:* Inattentive viewers get no final refresher of both camps.
3. **Anchor the answer on one unspent visible detail instead of a recap.** In `c09`, only S8–S10 (`52` words, built on the unseen open palm) carry new visual proof, much like `payne_gae` *Bosch* (`P32`). *Cost:* One telling detail must be saved from earlier chapters for the answer.
4. **Keep the final paragraph (`c10`) free of already-spent objects and internal repetition.** `c10` repeats `c04`’s candle twice in 51 words; **24.0%** of book last sentences (and `wAg7NQ0akkQ.en.vtt`) land cleanly on one fresh surface or whole-work view in ~23 words. *Cost:* Stricter object rationing across chapters.
5. **Permit plain-statement verdicts alongside `"I"` at the close.** **0 of 269** artwork-book last sentences use authorial `"I"`, while **50.0%** (`96/192`) deliver an authoritative verdict as a plain statement (`"The ancient gods may have given birth to Venus, but Botticelli gave her life."`). *Cost:* Softens explicit first-person host framing at the finish.

---

## Limits of This Method

- **Sampling:** **192/281** entries were hand-coded (`hagen_wgps` 40/80, `hodge_aid` 49/98 by even index); length stats and the `"I"`/`"we"` scan cover all **281**.
- **Excluded and theme sources:** All 57 `grovier_nws` entries were excluded (`trust: "low"` machine translations). All 12 `dasal_artcurious` files are multi-painting `theme` chapters with casual first-person endings.
- **Book layout artifacts:** `hodge_aid` routinely appends a comparison box (`41/49` primary `influence_legacy`), inflating `leaves_painting`, and 24 had glued captions stripped. `hodge_aid_078.txt` under `miro-the-hunter-catalan-landscape` is a PDF page-offset mismatch (Malevich/Grosz text, outside our 49-entry sample, kept in the 281 length table).
- **OCR and page breaks:** Dropped 2 `hodge_aid` OCR-damaged tails (`goes-portinari-altarpiece`, `grunewald-isenheim-altarpiece`); repaired 5 `brookehitching_mad` page-break splits and 5 trailing `#` headings.

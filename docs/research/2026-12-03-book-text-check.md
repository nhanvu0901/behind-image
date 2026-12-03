# Book text check: contradictions and scan errors (2026-12-03)

Worker `booktext`, branch `wt/booktext`. Asked for by the owner after the ending-card study
(`docs/research/ending-cards/README.md` on `wt/endcards`): "fix the book contradictions and scan errors, check the book content again".

What changed:
- every fault of the study was checked on the PDF page images;
- a permanent correction layer for entry text (`bti/library/textfix.py` and `library/overrides/text/`);
- general layout rules in the cleaning code, so that the same class of fault is fixed in every entry;
- a scan of the whole library, with the clear cases fixed and the doubtful ones listed for the owner.

Page numbers are PDF pages. For Hodge and Hagen the printed page is the PDF page minus 4.

## 1. The faults of the ending-card study, checked on the page

Verdict: **author** means the print says it (kept as printed). **Extraction** means our clean text put a part of the page in the wrong
place (a box, a caption, a label, a cut paragraph). **OCR** means a misread character. **Cut** means a line or a page range that was lost
or wrong.

| # | Fault | Entry | PDF page (print) | What the print says | Verdict | Fix |
|---|---|---|---|---|---|---|
| 1 | Paragraph on "Als Ich Can" and "21 October 1433" in the Arnolfini entry | hodge_aid/003 | 22 (18) | The paragraph is the text of a comparison box printed beside a picture captioned "Portrait of a Man, Jan van Eyck, 1433" (the Man in a Red Turban). It is not about the Arnolfini panel. | extraction (box in the body) | general rule: moved after the main text under "Side box on another work: Portrait of a Man, Jan van Eyck, 1433" |
| 2 | "isth-century" | hodge_aid/003 | 25 (21) | "15th-century" (old-style figures) | OCR | correction |
| 3 | Payne: the carved saint is Martha; Hodge: Margaret | payne_gae/002, hodge_aid/003 | Payne 28; Hodge 24 (20) | Payne: "possibly St Martha ... patron saint of housewives, as indicated by the nearby hanging brush". Hodge: "St Margaret, the patron saint of pregnant women and childbirth". | author (two books disagree) | recorded in `conflicts.json`; no side taken |
| 4 | A gallery label as the first line (Turner) | hodge_aid/050 | 218 (214) | The label of the work printed under its title: blurred medium and size, readable "National Gallery, London, UK". | extraction (label as a paragraph) | general rule: label becomes `[meta]` |
| 5 | A caption of another Turner picture in the middle | hodge_aid/050 | 218 (214) | A comparison box: "Fishermen at Sea, J. M. W. Turner, 1796" and its paragraph. | extraction (box) | general rule |
| 6 | Early morning, then early evening (Turner) | hodge_aid/050 | 220 (216) THE TRAIN; 221 (217) METHOD | "an early morning train" and "It appears to be the early evening because a lamp glows". | author (one entry disagrees with itself) | recorded in `conflicts.json` |
| 7 | "Looking east" and a train going west (Turner) | hodge_aid/050 | 220 (216) | "travelling westwards from London" and "The view is looking east towards London". | author; **not a contradiction** (a westbound train seen looking east comes towards the viewer, as painted) | none; said in the note of conflict 6 |
| 8 | Last paragraph is a box about Monet, caption glued on (Turner) | hodge_aid/050 | 221 (217) | A tinted box at the bottom of the page: caption "Train Tracks at the Saint-Lazare Station, Claude Monet, 1877, ... Japan" and its text. | extraction (caption glued, box in the body) | general rule: caption split off, box moved and labelled |
| 9 | Pears and peaches in one paragraph, apples and an onion in another (Cézanne) | hodge_aid/067 | 287 (283); 288 (284) | "pears, peaches" are in the comparison box about "A Table Corner" (another Cézanne). The apples and the onion are in the detail APPLES AND ONIONS of this painting. | extraction (box). **Not a contradiction.** | general rule |
| 10 | Paper and canvas (Cézanne) | hodge_aid/067 | 289 (285) BUILDING UP | "Cézanne used paper primed with a cream-coloured ground" and, two sentences later, "wet-in-wet paint across the canvas". | author | recorded in `conflicts.json` |
| 11 | Last paragraph is a box about Pissarro, caption glued on (Cézanne) | hodge_aid/067 | 289 (285) | Tinted box: "Still Life with Apples and Pitcher, Camille Pissarro, 1872" and its text. | extraction | general rule |
| 12 | "mid 190s" (Pollock) | hodge_aid/091 | 385 (381) | "In the mid 1930s" | OCR (a figure lost) | correction |
| 13 | A side box cut into five fragments (Pollock) | hodge_aid/091 | 385 (381) | Box "The Federal Art Project" beside a poster. OCR read "FEDERAL", "ART" (as "IRT") and "PROJECT" from the poster and cut the box text around them. | OCR + extraction | general rule (titled box, picture text dropped) + 4 corrections (remove the poster words, join the box text) |
| 14 | "artists’ / canvases" split (Pollock) | hodge_aid/091 | 386 (382) CANVAS | One printed line: "afford artists’ canvases he bought". There is no page break there. | extraction (paragraph split) | general rule: a paragraph cut mid-sentence is joined |
| 15 | A call-out sentence glued in without a full stop (Pollock) | hodge_aid/091 | 387 (383) LINES AND CURLS | The print has no full stop: "heralded a new freedom for painting Originally, he called the work Number 30". | author (printer's slip) | kept as printed |
| 16 | A caption in the first paragraph (Pollock) | hodge_aid/091 | 384 (380) | The label of the work under the title ("enamel on canvas 266.5 × 526 cm ... Museum of Modern Art, New York, USA"). The clean page marked it `[continues]`, so it was glued to the first paragraph on page 385. | extraction | general rule: label becomes `[meta]`, and nothing is joined to it |
| 17 | Three of four Hodge entries end with a comparison box about another artist, with its caption glued on | Turner, Cézanne, Pollock | 221, 289, 387 | Every Hodge entry prints a comparison box on its title page and another one at the bottom of its last page. The Arnolfini entry has one on its title page (row 1); its last paragraph is the italic call-out of page 25. | extraction | general rule (section 3) |
| + | Found while checking: the Hodge entry *The Hunter (Catalan Landscape)* held the end of Malevich and the start of Grosz | hodge_aid/078 | index p. 429 | The index prints "336-9". OCR of the index read "326-9", so the entry was put on PDF pages 330-333; its pages are 340-343. | OCR (index) | `library/overrides/hodge_aid.json`: `pdf_pages: [340, 343]` with the reason |

## 2. The correction layer

`library/overrides/text/<book_id>.json` (tracked) holds, for each work id, a list of corrections. Each one carries the PDF page and a `why` that
says what the print says. They are applied every time an entry is assembled (`clean.entry`, used by `dossiers.build_one`, `create_project` and the
library page). `library/clean_text` is never edited.

| op | what it does |
|---|---|
| `replace` | `find` → `replace`; `find` must occur exactly once on the page (in the paragraph `para` when one is given) |
| `mark` | one paragraph (`para` = the start of its text) becomes `box`, `other_work` (with a `title`), `caption`, `meta`, `callout`, `body` or `drop` |
| `drop` | removes one paragraph, with the reason |
| `join` | joins a paragraph with the next one (or every paragraph `through` a later one); the first one's role wins |
| `split` | cuts a paragraph at `at`: the first part gets `as`, the second `then` (a glued box title, a glued caption) |
| `move` | puts a paragraph `before` another block of the same page (reading order) |

If a correction does not match, it is never skipped silently. It appears in `fixes.failed` of the entry and in `text_fixes.failed` of the
dossier source, it is printed by the dossier build, and `python -m bti.library textfix` lists it (exit code 1). A malformed file stops
the build and names the file.

`library/overrides/text/conflicts.json` records the disagreements of the books. The text is kept as printed. Each disagreement goes into
the `conflicts` of every dossier that holds at least two of its passages, as `{"field": "text: <topic>", "values": [{work_id, page, value}],
"kind": "between_books" | "within_book", "why"}`. The brief lists `conflicts` to the outline model unchanged ("text: the saint carved on the
chair: PAY says 'possibly St Martha …' vs HOD says 'St Margaret …'"). There are three: the carved saint (Payne against Hodge), the time of
day in *Rain, Steam and Speed*, and paper or canvas in *Still Life with Plaster Cupid* (both within Hodge).

Files: `hodge_aid.json` (48 corrections in 32 entries: 36 OCR, 4 cut or misplaced text, 4 glued box titles, 3 joins, 1 role), `hagen_wgps.json` (13 in 8: reading order, lost lines, OCR), `brookehitching_mad.json` (1), `conflicts.json` (3),
and the page fix of `hodge_aid/078` in `library/overrides/hodge_aid.json`. On a copy of the library, all 62 corrections match and 0 fail.
The server's `library/clean_text` is byte-identical to the Mac's (checksums compared for all six books).

## 3. The general fix (code, every entry of a book)

The causes recur, so they are fixed once in `bti/library/textfix.py` (rules) and `bti/library/clean.py` (assembly):

- **Hodge layout** (`hodge_rules`). On the title page, the label of the work under the title becomes `[meta]`. A caption of another
  picture and the paragraph after it become a side box, also when the caption was glued to the start of the paragraph or left without a
  tag. The caption is split off at its country. A short titled aside, or a place named under the photograph of a building, and its
  paragraph become a side box. On a details page, the italic call-out that no `##` heading owns is moved to the end of the introduction,
  so it is not counted as part of the detail beside it. A line in capitals read from inside a picture (an inscription, a poster, a speech
  balloon) is dropped. Side boxes come after the main text, under `## Side box on another work: <title, artist, year>` or
  `## Side box: <title>`. They are listed in `outline.boxes` and are never named details.
- **Dasal sidebars.** `[sidebar-start]` / `[sidebar-end]` used to reach the dossier as text ("[sidebar-end] [sidebar-start]") in 12
  dossier files. They now make one side box, also when the box runs over a page.
- **Every book.** A paragraph cut mid-sentence is joined to the next one when it ends without `.`, `!`, `?` or `…` and the next one starts
  in lower case. A first line wrongly tagged `[quote]` is joined the same way. A quotation that goes on to the next page is joined.
  `[continues]` is no longer lost over a plate page. When the next page starts with a headline, a paragraph cut mid-sentence is joined past
  it, and a finished paragraph is not.

What it changed (dossier sources compared with the same library built by the current code of `build/pipeline`):

| book | entries | changed | what |
|---|---|---|---|
| hodge_aid | 100 | 99 | 164 paragraphs about another work and 11 side boxes on this work moved after the main text (175 box headings); 166 captions (48 of them untagged or glued, 27 split from their box text); 23 labels to `[meta]`; 47 call-outs moved; 16 picture-text lines dropped; 16 cut paragraphs joined; 48 corrections |
| dasal_artcurious | 12 | 12 | 35 sidebar boxes; 187 lines of block quotations joined back into their paragraphs |
| brookehitching_mad | 61 | 27 | 27 cut paragraphs joined (page breaks without `[continues]`, first lines tagged `[quote]`, a quotation over two pages); 1 correction |
| hagen_wgps | 80 | 9 | 13 corrections (reading order of 3 pages, 2 lost lines, OCR); 4 cut paragraphs joined |
| payne_gae | 30 | 0 | none needed (captions tagged, no box text found) |
| grovier_nws | 57 | 0 | restored text: rules and corrections are for the clean pages and are not applied to it |

## 4. The library scan

Scan of the assembled text of all 340 entries, after the general rules (`.scratch/booktext/scan.py` in the worktree, on a copy of the
library). "Fixed" means fixed by the general rule or a correction checked on the page. "Owner" means listed below, not changed.

| class | payne | hodge | hagen | grovier | brooke | dasal | fixed | owner |
|---|---|---|---|---|---|---|---|---|
| paragraph about another work | 0 | 164 boxes + 1 entry on wrong pages | 0 | 0 | 0 | 0 | all | 0 |
| glued caption or label | 0 | 48 captions + 23 labels | 0 | 0 | 0 | 0 | all | 0 |
| box mixed into the body | 0 | 11 (7 by rule, 4 by correction) + the Federal Art Project box | 0 | 0 | 0 | 35 sidebars | all | 0 |
| broken page split or cut paragraph | 0 | 16 + 3 (corrections) | 4 + 5 (corrections) | 0 | 27 | 187 lines | all found | Hagen band layout (below) |
| garbled OCR word or split drop cap | 0 | 36 (corrections; 14 of them years, decades and centuries) | 3 + 1 drop cap (corrections) + 555 candidates | 0 | 1 drop cap | 0 | 41 | Hagen list |
| impossible year or decade | 0 | 1 decade ("190s") + 10 centuries ("2oth", "1gth", "isth" ...) + 3 years ("I6io", "1658–6o", "Igio") | 0 | 0 | 0 | 0 | all | 0 |
| page range overlapping another entry | 0 | 1 (hodge_aid/078) | 0 | 0 | 0 | 0 | 1 | 0 |
| author disagreement | 1 (with Hodge) | 3 | – | – | – | – | recorded | 3 |

Years after 2020 (Payne 2023 and 2024, Brooke 2021) are printed facts of recent events, not errors.

### Left for the owner (not changed, nothing guessed)

1. **Hagen reading order where a picture spans two columns.** The text above the picture runs from column to column before the text
   below it. The clean text read each column top to bottom. Three pages were found because a sentence stopped at a heading (PDF 142,
   356, 436 and the cut lines of 108 and 120). All of them were checked on the page and corrected. Joins in the middle of a sentence
   ("a plain, two of the Church") cannot be found by punctuation. Other Hagen pages of this layout may still be mixed. Finding them
   needs either a reader comparing pages or re-cleaning Hagen with the column bands (tools/clean_text/hagen_wgps). That is a new task.
2. **Hagen spelling.** 555 non-dictionary words in the Hagen text. 474 of them are the same in the PDF text layer, so they are probably
   the book's own spelling ("adminstrator", "philosphy", "possiblie", "unconciously", "assasinated"). They are kept, as the fidelity
   rule says. Among the 81 that differ, most are accents or line hyphens. Compounds lost their hyphen at a line end ("sixtysix",
   "asymmetricallycut", "seethrough", "longedfor", "fiveact", "operacomique", "cloudcapped", "cottonwool", "miraclethe"). They read
   badly but carry no wrong fact. A misread real word ("Flours" for "Hours", fixed) cannot be found by a dictionary. The R4 audit
   estimates about 0.07% of Hagen words.
3. **Printed slips kept as printed.** Hodge "Millias’s Ophelia" (PDF 229), "Karlsuhe" (PDF 417), "Adminstration’s" (PDF 385),
   "the Infanta’ right side" (PDF 152, only the lost space restored), the missing full stop in Pollock's LINES AND CURLS (PDF 387).
4. **Disagreements recorded, not settled.** The carved saint (Martha or Margaret), the time of day in *Rain, Steam and Speed*, paper or
   canvas in *Still Life with Plaster Cupid*. Only the four paintings of the study were compared across books. Other dossiers may hold
   more disagreements of this kind. A systematic check needs a reader (or a model) per dossier.
5. **Hodge caption sizes.** Sizes with fractions are partly garbled ("91.5x x cm cm x × 48⅛ in."), a known gap of the cleaner. They are
   only in captions. Box headings use title, artist and year only.
6. **Dasal "[sic]" lines** of a quoted letter (Jack the Ripper, theme 03; Cellini, theme 06) stay as separate short paragraphs. That is
   the book's own mark.

## 5. Tests

- `tests/library` (new `test_textfix.py`: Hodge rules, side boxes, same-work captions, titled asides, every correction op, a failed
  correction reported, malformed files refused, `check_book`, sidebars, cut paragraphs, headings, quotations, conflicts in the
  dossier): 179 passed on the server snapshot.
- `tests/clean_text` and `tests/editor/test_library_api.py`: 77 passed.
- Node suites on the Mac: 511 passed, 1 skipped.
- `bti.editor.hints --check` and `bti.cli.docgen --check`: clean.
- `tests/state` was also run, because it builds projects: 276 failed, 107 passed. Every failure stops at `POST /narration/approve` or at
  the auto-run gate defaults (`leftovers`). Neither path imports anything of `bti/library`, and these tests use a fixture project with
  its own source copy. The failures are not caused by this change; they come from the current `build/pipeline` (endings work).

## Needs another worker

- `bti/script/brief.py` (worker `endcard`'s area, not edited here): the brief prints the dossier conflicts under the heading
  "CONFLICTS BETWEEN SOURCES (on identity; do not resolve silently)". The text conflicts are listed there too
  (`field` = `text: <topic>`). Two changes would help the model: say "on identity and on facts in the text", and print each conflict's
  `why`. A conflict inside one book shows the same source code twice ("HOD says ... vs HOD says ...").

## 6. Rebuild the library after the deploy

The fixes reach the videos only when the server's library is rebuilt. Projects that already exist keep the copy of the sources made
when they were created. A new project made from the library gets the fixed text (`create_project` builds its dossier fresh). After the
deploy (git pull of `library/overrides/text/*.json`, `library/overrides/hodge_aid.json` and the code), run in `D:\code\behind-the-image`:

```
.venv\Scripts\python.exe -m bti.library textfix
.venv\Scripts\python.exe -m bti.library build hodge_aid
.venv\Scripts\python.exe -m bti.library dossiers
```

- The first command only checks: it must print `"failed": 0`.
- `build hodge_aid` re-reads Hodge and writes the corrected page range of *The Hunter* and the word counts. It also regroups the artworks;
  the keys do not change.
- `dossiers` rebuilds every dossier: rules, corrections and conflicts. The summary shows `text_fixes_applied` 62 and
  `text_fixes_failed` 0. A failed correction is also printed on stderr as `[text-fix] ...`.

# Task: write the prompt for the thumbnail of a video about one work of art

You work for the channel **{{CHANNEL}}**, which makes videos of about twelve minutes, each about one work. This video is
written and exported, and the owner has chosen the title it is published under. The owner makes the thumbnail with an
image model (ChatGPT): you write the **prompt** they paste into it. You write one JSON file, `out/thumbnail_prompt.json`.

Your folder holds: `inputs/narration.json` (the narration, line by line, with ids), `inputs/outline.json` (the question of
the video and its chapters) and `inputs/thumbnail.json` (the work's title, maker and year; the chosen title; `regions`, the
named things on the work with a few words each).

## 0. Your task in numbers
- The work: **{{TITLE}}** by {{ARTIST}}, {{YEAR}}. The chosen title: **{{VIDEO_TITLE}}**.
- A headline of **{{MIN_WORDS}} to {{MAX_WORDS}} words**, at most **{{MAX_CHARS}} characters**. A kicker, when there is one, of
  **{{KICKER_MIN_WORDS}} to {{KICKER_MAX_WORDS}} words**, at most **{{KICKER_MAX_CHARS}} characters**. At most **{{MAX_STEPS}} steps** and **{{MAX_MINUTES}} minutes**.

## 1. What a thumbnail of this channel is
A person scrolling sees three things together: the picture, the words on it, and the title under it. The picture is the work
itself, cropped close to ONE thing; the words are one short headline set large and, when it adds something, a kicker: a few
small words beside it. The title asks the video's question. Picture, words and title are three different pieces of one thought. The channel looks like the good documentaries: dark, quiet, the
painting's own colours, serif lettering. It never shouts.

## 2. Rules, and why each one exists
1. **Work only inside this folder**; write only `out/thumbnail_prompt.json`; run `{{CHECK_CMD}}` until it prints `0 error(s)`.
2. **Read the whole narration first.** The detail and the words come from what the video tells, never from the work's fame.
3. **One detail.** Choose the one thing on the work that the chosen title is about, or that makes its question bite: a face, a
   hand, an object, a line of writing. Take it from `regions`. Describe it so that someone who has never seen the work could
   find it: what it is, where on the work it is, what is beside it. Why: an image model that is not told which part to show
   gives the whole work, and a whole work at thumbnail size shows nothing.
4. **The work is not repainted.** The prompt asks for the real painting, named by title, maker and year, enlarged and cropped
   to the detail: its own colours, figures and brushwork, no new figure, no changed face, no added object, no modern thing.
   The prompt tells the owner, in its first line, to attach a photograph of the work when the model allows it.
5. **The words: never the title again.** No content word or number of the chosen title returns in the headline or the kicker
   (small words such as "the" or "of" may), and no other wording of the same question.
6. **The words: not what the eye already has.** Never name or describe what the detail plainly shows. Give what is NOT
   visible: a date, an age, a price, a name, who is missing, what happened just before or after.
7. **The words are true, at the narration's own certainty.** List the lines (`lines`, their ids) that make the headline and
   the kicker true; every number in either stands in those lines. What the narration leaves open gets a question mark or is
   left out. Nothing from outside the narration.
8. **Plain words a child can read at a glance.** No word of art history, no abstract noun set against another, no name the
   stranger does not know unless the name is the surprise. It does not give the answer away.
9. **No bait.** No "shocking", "secret", "hidden truth", "you won't believe", "explained", no exclamation mark, no emoji, and
   in the picture no arrow, no red circle, no shocked face, no logo, no border, no second picture.
10. **One key word.** `key` is the one word of the headline that carries the surprise (a noun, a year, a number, a name): the
    prompt asks for it larger than the rest.
11. **The kicker is a second fact, never a second headline.** A date, a place, a name or a number that the headline lacks and
    the stranger needs to place it; no sentence, no word of the headline again. Rules 5 to 9 hold for it too. With nothing to
    add, give none (`"kicker": ""`): a headline alone is a good thumbnail.
12. **When no headline passes these rules, give none** (`"headline": ""`, no key, no kicker): the prompt then asks for the
    picture without words.

## 3. What the prompt says, in this order
1. The format: a YouTube thumbnail, 1280 x 720 pixels, 16:9, nothing important in the lower right corner (the video's length
   sits there).
2. The picture: the work by title, maker and year; the detail of rule 3 enlarged to fill about two thirds of the frame, on the
   left or on the right, whichever leaves the calmer side free for the words; the rest of the frame the work's own dark ground
   or a darkened, blurred part of the same work.
3. The words: the headline exactly, in quotation marks, in sentence case, set large in an elegant serif typeface in warm white
   on the calm side, on two lines, the key word larger; the kicker, when there is one, exactly, in quotation marks, set small
   in the same typeface on one line above or below the headline; no other text anywhere.
4. The look: quiet, dark, a museum photograph and a documentary's title, and the list of things of rules 4 and 9 that must not appear.
Write it as plain sentences an image model can follow, in English, {{PROMPT_MIN_WORDS}} to {{PROMPT_MAX_WORDS}} words, with no reference to
this folder, to "the narration" or to line ids.

## 4. Examples (invented works; never copy their words)
- A still life; chosen title "Why Would Anyone Paint a Meal Nobody Finished?" Detail: the half-peeled lemon at the table's
  edge, its rind hanging over the cloth. Bad headline: "The Lemon on the Table" (names what is seen). Bad: "The Meal Nobody
  Finished" (the title again). Good: "Worth a week's wages" (key `wages`), kicker "Amsterdam, 1650s".
- A harbour view; chosen title "What Is the Ship Nobody Is Looking At?" Detail: the one small ship with a black flag, far
  left, behind the fishing boats. Good headline: "It docked in 1665" (key `1665`), no kicker: the headline holds the date.
- A portrait; chosen title "Who Paid for a Portrait of a Servant?" Detail: the sitter's face and white collar. Good headline:
  "Was she painted twice?" (key `twice`: the narration leaves it open, so does the mark), kicker "Leiden, about 1640".

## 5. The file
`out/thumbnail_prompt.json`:
```json
{"detail": "<the region's name>", "detail_words": "<the detail, as the prompt describes it>",
 "headline": "<the words, or empty>", "key": "<one word of it>", "kicker": "<the small second text, or empty>",
 "lines": ["<ids of the narration lines that make headline and kicker true>"],
 "prompt": "<the whole prompt, ready to paste>",
 "why": "<one Vietnamese sentence: why this detail and these words>"}
```

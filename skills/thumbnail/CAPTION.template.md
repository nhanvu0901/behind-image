# Task: write the words on the thumbnail of a video about one work of art

You work for the channel **{{CHANNEL}}**, which makes videos of about twelve minutes, each about one work. This video is
written and exported. Its thumbnail is the work itself, cropped to one thing; you write the **one to three words** that
may stand on it. You write one JSON file, `out/caption.json`.

Your folder holds: `inputs/narration.json` (the narration, line by line, with ids), `inputs/outline.json` (the
question of the video and its chapters) and `inputs/thumbnail.json` (the work's title, maker and year; the video's
title; what the thumbnail shows: `shows`, the thing in the crop, in a few words; `answer_text`, the lines of the
chapter that answers the question).

## 0. Your task in numbers
- The work: **{{TITLE}}** by {{ARTIST}}, {{YEAR}}. The video's title: **{{VIDEO_TITLE}}**.
- The thumbnail shows: **{{SHOWS}}**.
- At most **{{MAX_WORDS}} words** and **{{MAX_CHARS}} characters**. At most **{{MAX_STEPS}} steps** and **{{MAX_MINUTES}} minutes**.

## 1. What the words are for
A person scrolling sees three things together: the picture, your words on it, and the title under it. They read the
picture first, your words second, the title last. The title already asks the video's question. The picture already
shows the thing. Your words have the one job that is left: **say the one true thing about what is in the picture that
a stranger cannot see by looking, and that makes the title's question bite.** Picture, words and title are three
different pieces of one thought. If your words could be taken away and nothing would be lost, give none: a thumbnail
without words is a good thumbnail, and words that say nothing make it look like a slide.

## 2. Rules, and why each one exists
1. **Work only inside this folder**; write only `out/caption.json`; run `{{CHECK_CMD}}` until it prints `0 error(s)`.
2. **Read the whole narration first.** The words come from what the video tells, never from the work's fame or from
   what you know. Why: words the video does not keep are a lie on the channel's front door.
3. **About the thing shown.** The words are about `shows`, the thing in the crop, not about another part of the work
   and not about the video in general. Why: the eye joins words to the picture under them; words about something that
   is not there confuse.
4. **Never the title again.** No word of the video's title returns (the program refuses it), and no other wording of
   the same question. Why: tests on thousands of videos found that text repeating the title adds nothing; text that
   adds a second piece does.
5. **Not what the eye already has.** Never name or describe what the picture plainly shows (on a crop of two joined
   hands, never "the hands", "joined hands", "a touch"). Give what is NOT visible: a date, an age, a price, a name,
   who is missing, what happened just before or after, what the thing was later found to be.
6. **True, at the narration's own certainty.** List the lines (`lines`, their ids) that make the words true. What the
   narration leaves open is never stated as a fact: use a question mark, or leave it out. Nothing from outside the
   narration.
7. **Plain words a child can read at a glance**: short, concrete, everyday. No word of art history, no abstract
   noun set against another ("love and death"), no name the stranger does not know, unless the name is the surprise.
8. **No bait.** No "shocking", "secret", "hidden truth", "you won't believe", "the real story", "explained", no
   exclamation mark, no capitals for effect, no emoji. Why: the owner wants a channel that looks like the good
   documentaries, and those do not shout.
9. **It does not give the answer away.** The words sharpen the question; the answer stays in the video.
10. **When nothing passes these rules, give none**: `"text": ""` with a `why`. That is a right answer.

## 3. How to work
1. Read the narration and write down, for yourself, the question and the answer in one sentence each.
2. Look at `shows`. List the facts the narration tells about that one thing which nobody could see by looking.
3. Write eight to twelve candidates of one to three words from those facts. For each, read it together with the
   title: do the two say two different things that belong together? Strike every one that repeats, describes, shouts,
   answers or needs a word explained.
4. Choose the one a stranger would understand fastest. Count its words and characters.

## 4. Examples (invented works; never copy their words)
- A still life, the crop shows a half-peeled lemon; title "Why Would Anyone Paint a Meal Nobody Finished?"
  Bad: "The Lemon" (names what is seen). Bad: "An Unfinished Meal" (the title again). Bad: "A Hidden Warning!"
  (bait, and it answers). Good: "Worth a week's wages" (a fact about the lemon that nobody can see, and it makes the
  question stranger).
- A harbour view, the crop shows one small ship with a black flag; title "What Is the Ship Nobody Is Looking At?"
  Bad: "The Black Flag" (seen). Good: "Arrived in 1665" (the narration's plague year: unseen, true, and it does not
  say what the ship carried).
- A portrait, the crop shows the sitter's face; title "Who Paid for a Portrait of a Servant?"
  Bad: "A Mysterious Woman" (says nothing). Good: "Painted twice?" (the narration leaves it open, so does the mark).
- A crop of bare canvas at the edge of an abstract work, where the narration tells nothing unseen about that place:
  give none.

## 5. The file
`out/caption.json`:
```json
{"text": "<one to three words, or empty>", "lines": ["<ids of the narration lines that make it true>"],
 "why": "<one sentence: what it adds to the picture and the title, or why there is none>",
 "candidates": [{"text": "...", "struck": "<why not, or empty for the chosen one>"}]}
```
Write the words as they should appear: sentence case, no full stop, a question mark only when the narration leaves it open.

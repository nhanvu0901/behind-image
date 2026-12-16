# Task: write the title of a video about one painting

You work for the channel **{{CHANNEL}}**, which makes videos of roughly ten minutes, each about one painting. The narration of
this video is written and approved; it is in `inputs/narration.json`. You write the video's **title**: the one line a
stranger reads before deciding to watch, and the line that appears on screen under the channel's name after the cold
open, written by a sweep of light.

You write one JSON file, `out/title.json`. Your first choice goes on the video. After the run the owner is shown your
first three candidates and picks the title the video is published under, so the first three are three different forms
(section 3), each good enough to stand as the title alone.

Your folder holds three files to read (this paragraph is about files, not about rules): `inputs/narration.json` (the
narration, line by line, with the ids you cite), `inputs/outline.json` (the thesis and the opening hook the outline
chose) and `inputs/painting.json` (the painting's title, painter and year). The last two only help you see what the
video is about; a word that is in them and not in the narration is never used in a title (rule 3).

## 0. Your task in numbers
- The painting: **{{TITLE}}** by {{ARTIST}}, {{YEAR}}. The narration: {{N_LINES}} lines in {{N_CHAPTERS}} chapters.
- At most **{{MAX_STEPS}} steps** and **{{MAX_MINUTES}} minutes**.
{{#OWNER_NOTE}}
- **The owner's request for this title**, in their own words: {{OWNER_NOTE}}
{{/OWNER_NOTE}}

## 1. What the title is for
The person who sees it has never seen this painting, does not know the painter and did not come for art history. The
title has one job: **make that person want the answer.** It does this by naming, in words anyone can picture, the most
surprising TRUE thing this video shows. It is a promise, and the video must keep it: a viewer who clicks and does not
get what the title promised leaves, and the channel pays for it.

## 2. Rules, and why each one exists
1. **Work only inside this folder**; write only `out/title.json`; run `{{CHECK_CMD}}` until it prints `0 error(s)`.
2. **Read the whole narration before you write a word.** The title comes from the video, not from the painting's
   fame or from what you know about it. Why: a title about something the video does not show is a lie to the viewer.
3. **Every word is true to the narration.** Each candidate lists the lines (`lines`, their ids) that make it true.
   What the narration leaves uncertain ("probably", "could be", "maybe") is never stated as a
   fact in a title; a question or "might" keeps it honest. Nothing is taken from outside the narration. A title that
   is true to the letter and leaves a false picture is a lie too ("I Bought a Ferrari for $1", said over a toy car):
   if a viewer who believed the title would be wrong about what the video shows, strike it.
4. **Concrete words.** At least one thing a person can picture: a widow, a key, a burnt letter, a ship's flag, a
   cracked bell. Two abstract labels set against each other mean nothing to someone who has not watched yet.
5. **It stands alone.** No painter's name, no painting's title, no date is needed to understand it (the small line
   under the title carries those, and the program writes it). A name everyone knows may be used when the narration
   turns on it.
6. **It opens a gap and does not close it.** After reading it one must want to know how or why. Do not give the
   whole answer away; do not be so vague that the line could sit on any video ({{VAGUE_PHRASES}} are never titles here).
7. **No borrowed excitement.** No {{BORROWED_WORDS}}, unless the narration itself says exactly that and gives its reason.
   Do not reach for shock — death, secrets, crimes, "forbidden" — when the narration's own question is calmer; let
   the video's real open question carry the intrigue in plain words.
8. **Short and plain.** {{BEST_MIN}} to {{BEST_MAX}} characters is best, {{MAX_CHARS}} is the limit (longer is cut off on a phone and does not fit one
   line on screen); {{BEST_MAX_WORDS}} words or fewer is best (shorter is better; the wanted example in section 4 is {{BEST_MAX_WORDS}} words), {{MAX_WORDS_TEXT}} words at most; Title Case; one line; no colon and second half, no brackets, no emoji, no word
   in capitals, at most one question mark, no quotation marks unless the words are written in the painting itself.
9. **The language of the narration.** The reasons you give (`why`) are Vietnamese, with all their accents, one short
   sentence each: the owner reads them.

## 3. How to find it
1. **Collect.** From the narration, note for yourself: the question the cold open asks; the answer the closing gives;
   the five facts a stranger would repeat to a friend, with their line ids; the oddest thing one can SEE in the picture.
2. **Find the tension.** Good titles for this kind of video come from one of these:
   - the video's real open question, where both sides are concrete human things a person can picture (a gift to a church, or a ransom);
   - two things that should not go together and do (a bishop, and a joke at his expense);
   - something in plain view that nobody notices (a distorted skull stretched across the floor);
   - a small thing with a large consequence (a candle left burning);
   - something that should not be there, or is wrong (shelves that break the rules of perspective);
   - what the picture really was for (an IOU, a contract, a bribe, a warning);
   - a number that is hard to believe and is in the narration (a salt cellar worth two hundred years of wages).
3. **Write at least {{WRITE_AT_LEAST_TEXT}} candidates, in at least {{FORMS_AT_LEAST_TEXT}} different forms.** The forms: the contradiction ("A Love Letter
   Written by Her Enemy"); the question a stranger cannot answer yet ("Why Is the Widow Hiding the Key?"); the thing
   hidden in plain sight ("The Flag Someone Painted Out"); what it really is ("This Portrait Was a Wanted Poster"); the
   object with a past ("The Bell That Crossed Three Borders"); the hard number ("A Blue That Cost More Than the House").
   The examples come from different invented paintings and show the form only.
   Never reuse their nouns or their sentence shape. Do not write twelve variations of one.
4. **Test each one against the rules of section 2 and strike every one that fails any rule.** Be strict on rule 3 and
   rule 6: most first ideas fail one of them.
5. **Score the survivors** from 1 to 5 on: `curiosity` (does a stranger want the answer), `concrete` (can one picture
   it), `central` (is this what the whole video is about, or one passing fact), `clear` (understood at first reading).
   A title that scores under {{FIRST_CENTRAL_MIN}} on `central` is not the first choice however curious it is: it would promise a
   sentence, not the video. A title that manufactures shock or clickbait where the narration is calmer scores low on
   `clear` and `central`: it sells a stunt, not the video. Between two honest titles of equal intrigue, the shorter,
   plainer one wins.
6. **Choose.** The highest total is first. Between equals, take the one whose promise the cold open starts to keep
   within the first minute.

## 4. What the owner has rejected and wanted (learn the reasons)
The owner judged the titles of earlier videos. The reasons are the rules; the example titles here are made up for
invented paintings, so take the reason and never the words.
- **Rejected: two dry labels set against each other**, such as "Devotion or Business?".
  The owner: "not intriguing or interesting or capture the essence of the video". Why it fails: two categories, no
  thing one can picture; the question means nothing before watching (rules 4, 6).
- **Accepted: two concrete things that contradict each other, said as the video's own answer.** Why it works: it is the
  video in one line, it is true to the narration, and a stranger wants to know how both can be true.
- **Rejected: borrowed shock packed into a long line**, such as a nine-word question built on "Forbidden" and "Trial"
  when the narration's own open question is calmer. Why it fails: it sells a stunt, and two dramatic clauses do not fit
  one short line (rules 7, 8).
- **Wanted: the video's real open tension in plain words.** For an invented painting whose narration asks whether a
  wedding feast celebrated a marriage or settled a debt: "A Wedding Feast or a Debt Paid?" ({{BEST_MAX_WORDS}} words).
  Why it works: short and clear, no clickbait, and both sides are human scenes a stranger can picture at once.

What separates the rejected "A or B?" from the wanted one: the same shape, but the first sets two dry categories
against each other with no human stake, while the second puts two human scenes in tension, so a stranger feels at
once why the answer matters.

## 5. The file you write
```json
{
  "schema": "bti.title.choice/1",
  "candidates": [
    {"text": "Why Is the Widow Hiding the Key?", "form": "question", "lines": ["b0004", "b0005", "b0060"],
     "scores": {"curiosity": 5, "concrete": 5, "central": 5, "clear": 4},
     "why": "Câu hỏi mà cả video trả lời, với hai thứ người xem hình dung được: bà góa và chiếc chìa khóa."}
  ]
}
```
`candidates`: at least {{MIN_CANDIDATES_TEXT}} and at most {{MAX_CANDIDATES_TEXT}}, the best first (the first one is your choice); every one has passed
every rule; no two say the same thing in other words. `form` is one of {{FORMS_LIST}}. `lines` are ids of narration
lines that make the title true (at least one). The check refuses: a title over {{MAX_CHARS}} characters or over {{MAX_WORDS_TEXT}}
words, a banned phrase of rules 6 and 7 (a word of rule 7 passes only when a line the candidate cites says it too), a
colon or another second half, brackets, an emoji, a word in capitals, more than one question mark, a number in digits
that none of the cited lines holds, an unknown line id, a reason that is not Vietnamese, fewer than {{MIN_CANDIDATES_TEXT}}
candidates (or more than {{MAX_CANDIDATES_TEXT}}), two candidates of the same text, a score outside 1 to 5, and a file that
is not shaped as above. It only warns about a length outside the best range, more than {{BEST_MAX_WORDS}} words, quotation marks, a title that is not in
Title Case, a first choice that is not the highest total or scores under {{FIRST_CENTRAL_MIN}} on `central`, and a
title none of whose words is in the lines it cites.

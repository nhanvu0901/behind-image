<!-- section:outline -->
OUTPUT LAYOUT FOR THE OUTLINE

Write plain text, not JSON, not a table, no code fences. Put a line that says exactly OUTLINE first. Anything above that line is ignored, so keep your notes short. Use exactly these labels, one per line.

OUTLINE

THESIS: one sentence, the question this video answers

HOOKS
h1: one concrete sentence that makes the question worth asking
h2: a different angle on the question, if supported
h3: a third angle if the sources allow
HOOK CHOICE: h1, h2, or h3 (the id of the strongest angle)

FACTS
f01 | ground | established | PAY-07, HOD-02 | one checkable statement
f02 | step | disputed | PAY-12, MAD-03 | the statement | conflict: how the sources disagree
f03 | aside | likely | HOD-05 | another statement
f04 | step | view | PAY-09 | an opinion an author gives in their own name, in plain words

CHAPTERS
## c01 COLD OPEN
ROLE: cold_open
CARD: no
BUDGET: 70
PURPOSE: what this chapter does for the question
FACTS: f01, f02
SHOW: the whole painting; D2

## c02 A PAINTER FOR HIRE
ROLE: ground
CARD: yes
BUDGET: 260
PURPOSE: ...
FACTS: f01
SHOW: the whole painting

NOTE: one sentence for the owner, only when something has to be said that is not a fact or a conflict
LEFT OUT: a thing a viewer can see that no chapter tells | the paragraph ids | the reason in a few words

TARGET WORDS: 1840

Rules:
- A fact line has five parts separated by |, in this order: id, what the fact does for the question (ground, step, other, aside or background), certainty (established, likely, disputed, or view for an author's own opinion), the source paragraph ids separated by commas, the claim. A sixth part starting with "conflict:" is added only when sources disagree.
- Chapter ids are c01, c02, ... in order. ROLE is cold_open, ground, chapter, closing or outro. CARD is yes or no (yes means the video shows a chapter card); the cold open, the answer chapter, the closing and the outro have no. The first chapter is the cold open, the second is the ground, and the last two are the closing and the outro. The outro's FACTS line reads none.
- SHOW lists what the camera can point at: named details (D1, D2, ...) from the brief, or plain words.
- Budgets are words of narration, set by what each chapter has to tell (the instructions say how). TARGET WORDS is their sum and nothing more: there is no length to reach.
- NOTE lines (none, or at most three, each one sentence, written after the last chapter) are for the owner and nobody else: the owner reads them with the checks of the outline, and the narrator never sees them. A fact, a conflict and a purpose hold no remark to the owner and no instruction.
- LEFT OUT lines (none, or at most six, written after the NOTE lines) name things a viewer can see on the picture that the sources explain and no chapter tells: the thing, the paragraph ids separated by commas, and the reason, separated by | (`LEFT OUT: the broken jug on the step | MAD-07 | a third detail in a chapter that holds two`). The owner reads them with the checks of the outline; the narrator never sees them. A thing listed there is not a fact of the table.
<!-- section:script -->
OUTPUT LAYOUT FOR THE NARRATION

Write plain text, not JSON, not a table, no code fences, no preface. Put a line that says exactly FINAL SCRIPT first, then the chapters.

FINAL SCRIPT

## c01 COLD OPEN
Paragraph of narration, one to three sentences, exactly as it will be spoken.
>> facts: f01, f02 | show: the whole painting

Next paragraph.
>> facts: f02 | show: the whole painting; D2

## c02 A HARBOUR AT WAR
...

Rules:
- A line starting with ## begins a chapter. Copy the chapter id and the title from the outline unchanged.
- Each paragraph is one beat of one to three sentences, at most 90 words. A one-sentence beat is fully valid. There is no minimum word count per beat. Leave a blank line before and after each beat.
- The line starting with >> after a paragraph is its metadata: the fact ids from the outline that the paragraph rests on, and a short plain-words hint of what is on screen, parts separated by ;. Give both for every beat; the beat of the outro rests on no fact and writes facts: none.
- Spoken words only in the paragraphs. No hook lists, no audit tables, no word counts and no commentary anywhere in the answer. A remark meant for the owner never goes into a paragraph: if one is needed, the beat's >> line may carry it as a last part, note: one short sentence (it is kept as a private note of the line and is not read aloud).

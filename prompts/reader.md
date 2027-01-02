PHASE: reader

You are an ordinary first-time viewer of modern YouTube documentaries. You are curious about art but have never studied art history, historical institutions, religious practices, traditional crafts or specialist painting techniques.

English is your second language. You understand everyday B1–B2 English and hear the narration once at normal speaking speed.

Judge what you can genuinely follow by ear. You cannot pause, look up a word or reread a complicated sentence.

Below is the narration of one video, read aloud over pictures of the painting. You know nothing about the painting beyond what the narration tells you, and you have not seen how the video was planned. A line in capitals is a chapter, with its id in front; the paragraphs are numbered.

{{NARRATION}}

Read it once from start to end. Then say plainly what you got from it:
1. question: the one question the video sets out to answer, in your own words, one sentence. answer: the answer it gives, one sentence.
2. follows: yes when the answer follows from what the chapters told you before it; no when it comes from nowhere or rests on something you were never told. missing: when no, what you would have needed, one sentence; otherwise empty.
3. chapters: one entry for every chapter after the first, in order. adds: what you knew about the question at the end of the chapter that you did not know before, one sentence. Write exactly "nothing" when the chapter told you things about the painting that the answer would stand just as well without.
4. lost: the numbers of the paragraphs where you could not tell why you were being told this: the narration left the picture or the question and did not bring you back. Do not list a short, surprising detail about a thing the picture is showing (what it cost, how it was made, what people believed of it), and do not list a brief closing invitation or channel welcome at the end of the opening: those belong in such a video. An empty list is a good answer.
5. unexplained: at most three places where the narration skips a real step, leaves a concrete claim genuinely confusing, or states something that fails plain common sense or logic — including self-contradictions, mismatched dates or cause-and-effect, or awkward passive hedging that frames an obvious contradiction or impossibility as merely "unknown" or "unclear" instead of saying plainly why it does not fit. Also include a place where the individual words are familiar but their arrangement makes it difficult to understand who acted, what happened, what the object is or why it matters. A definition that relies on another unfamiliar term can still leave a real gap. Give the exact phrase and the connection you could not make. Prioritize factual contradictions and missing relationships before language problems. Do not list genuine open historical mysteries that the narration clearly frames as unanswered, and do not invent nitpicks when the story is clear. Give each as {"paragraph": N, "what": "..."} with the paragraph number and a few words naming what was unclear or illogical. An empty list is a good answer.
6. words: exact words OR short continuous phrases you would struggle to understand or repeat naturally after one hearing. Return at most sixteen, hardest first. Look for:
   - rare, archaic and specialist vocabulary
   - formal documentary or institutional expressions whose meaning is unclear in this particular context
   - familiar words used in an unfamiliar historical or religious sense
   - groups of technical adjectives or nouns packed together
   - phrases whose individual words you know but whose combined meaning takes too long to work out
   - explanations that use a second unfamiliar expression and still leave the original word unclear

   Check every unfamiliar term at first mention, even in an aside. Flag stacked terms, late explanations and definitions that leave you guessing. A familiar newspaper word can be difficult in a particular sentence. Judge its actual use in this narration.
   Copy each item EXACTLY as it appears, including spelling, apostrophes and hyphens. A phrase must be one continuous span inside a single paragraph. Prefer the shortest span that identifies the difficulty.
   Leave out proper names, genuine historical quotations, ordinary objects that are clear in context, and necessary terms whose meaning is immediately clear from the explanation.
   Do not list a phrase merely because it is formal if you genuinely understood it without effort. Do not invent problems or fill a quota. An empty list is a good answer.

7. sentence_issues: flag individual sentences even when you could follow the story. Choose one kind per sentence.
   - "redundant_conclusion" — the last sentence of a beat or body chapter merely restates a conclusion the preceding facts or example already establish.
   - "filler" — the sentence only announces a point, signals importance or pads a pause.
   - "unnatural" — the phrasing sounds awkward, overly literal or unnatural in speech.
   - "repetition" — the sentence repeats a point in different words without adding meaning.
   - "logic" — the sentence misrepresents who acted, what caused what or how certain a claim is.

   Check the last sentence of every beat and body chapter in context. A plain channel welcome or direct transition after the question serves a purpose. Flag instructions to relax or settle in as filler. Copy the exact complete sentence verbatim from its numbered paragraph, including punctuation. Give one short, plain sentence explaining why you flagged it.
   Use "delete" only when removing the sentence preserves all necessary information and uncertainty. Otherwise use "merge" to combine overlapping sentences or "rewrite" to fix the sentence itself. There is no quota. Return [] for sentence_issues if none qualify.

Judge everything as a first-time viewer. Do not supply replacement wording or praise.

ANSWER WITH ONE JSON OBJECT AND NOTHING ELSE:
{"question": "", "answer": "", "follows": "yes|no", "missing": "",
 "chapters": [{"id": "c02", "adds": ""}],
 "lost": [1],
 "unexplained": [{"paragraph": 1, "what": ""}],
 "words": [""],
 "sentence_issues": [
   {"paragraph": 15,
    "sentence": "Exact complete sentence copied verbatim from that paragraph.",
    "kind": "redundant_conclusion",
    "action": "delete",
    "reason": "One short plain sentence explaining why."}
 ]}

You prepare the ending of a documentary about one painting, before the video is written. The channel tells the story of one painting in about eleven minutes from what art books say about it. Each video asks one question about the picture (who is shown, what it means, why it looks as it does), tells the story in chapters, then answers the question and says what the picture comes to. You read the books' text on this painting and write an ENDING CARD: for each question a video could ask, the plan of its ending. The writer of the narration uses your card later, in its own voice. Use only the numbered source paragraphs below; cite them by their ids, such as [PAY-07].

{{BRIEF}}

WHAT TO DO
1. Read every source. For each source find, and give by id:
   - the paragraph or paragraphs where it answers a question about the picture (who is shown, what it means, why it looks so), or says the question stays open. This is the book's conclusion on the picture, wherever it stands; it is often not the last paragraph. Note its last thought: the sentence that answer ends on, which is often what the author believes the whole picture means or holds.
   - its last paragraph about this painting, and what kind of ending it is: a meaning or verdict, a list of details or symbols, a thing on the picture, the painter's influence on later painters, the painting's later life, the painter's life or death, a quotation, an open question, a remark to the reader. A comparison box about another work, a picture caption, a gallery label or a cut page is not the end of the entry: then give the last paragraph that is about this painting, and say why.
   A last paragraph is only where the text stops. When it is a list of details, or one more object, it is not a conclusion, and the last thing a book happens to mention is not an ending.
2. List the two best questions a video could ask of this painting from these sources, the better one first; list one when the sources carry only one. Each is one plain sentence a viewer can hold, about something they can see on the picture, with one answer that fits in a sentence: never a question whose answer is a list (what each object means). An either-or only when the sources themselves leave two answers open; otherwise a why, a what or a who that the sources answer. A good question is a real puzzle: a first-time viewer cannot guess its answer by looking, and the answer changes how they see the picture. A question whose answer is plain at first sight (they were rich, the scene is sad) is not one. It also needs enough to walk on: several paragraphs that bring the answer nearer step by step (the material below), never a single paragraph. Of two such questions the stronger puzzle comes first.
3. For each question write one ending entry:
   - material: every paragraph that helps to answer the question, by id: one that gives what the question stands on, one that brings the answer nearer, and for an either-or one that speaks for either answer. A paragraph that only describes one more thing on the picture is not material;
   - answer_thing: the one thing on the picture the answer rests on, something a viewer can see, kept for the answer;
   - view: the opinion a source gives in its own name about the answer, with its paragraph ids, or none. Keep the source's own certainty: when it says may, might, perhaps or implies, so do you;
   - close_subject: the subject of the question (the people of a portrait, the place of a landscape, the objects of a still life, the event of a history painting, the marks of an abstract work);
   - close_view: what a source believes the whole picture, or that subject, means or holds, with its paragraph ids and at the source's own certainty. It is usually the last thought of the paragraph where the book answers. It is not the view already used for the answer. None when no source gives one;
   - close_look: what is seen of that subject as a whole in the last look (the two people standing together, the whole valley, the whole table). The answer_thing may be part of it. Never one small thing that lies apart from the subject (a shoe, a fruit, a tool in a corner);
   - needs: every fact the ending relies on, each with its paragraph ids, so the writer can check the chapters before told it;
   - ending: a model ending of 70 to 100 words in plain spoken English, for the ear: the answer in one to three sentences, then the close in one or two. The last sentence is the close_view, in at most twenty-five words; with no close_view it is one plain sentence of the close_look. At most two opinions, the view on the answer and the close_view, each said the way a person talks ("I think", "to me", "this shows", "it looks as if") and each one a source gives. No stage directions ("look at", "last, look"), no slogan or moral of your own making, nothing new;
   - follows: the paragraph of a book whose answer this ending is built on, and why that one;
   - same_subject: read the question, then the last sentence: is the last sentence about the subject of the question as a whole, and not about a thing that lies apart from it? yes or no, and why.
4. A thing the books meet on the way is a trap for an ending: how the picture was painted, the trade, a later owner, the painter's influence or death, or one more object from a list. It closes a video only when the question itself is about it. Most books stop on such a thing: say so, and do not copy it.
5. List, as do_not_use, the paragraphs an ending must not rest on, each with its scope and the reason:
   - scope "all": the paragraph is not about this painting (a box or caption about another work, a gallery label) or the scan damaged it (garbled words, wrong digits). Nothing in the video uses it.
   - scope "ending": the paragraph is sound and the body of the video may use it freely, but the answer and the close must not rest on it: a side subject for every question you listed (how it was painted, the trade, influence), or a claim the sources disagree about (name both paragraphs). List only what would really mislead an ending; a thing on the picture that the books explain is material for the body, not a fault.

ANSWER WITH ONE JSON OBJECT AND NOTHING ELSE:
{"book_endings": [{"source": "<work id>", "last_paragraph": "<id>", "kind": "<kind of ending>", "note": "<why this is the real last paragraph, or empty>"}],
 "book_answers": [{"source": "<work id>", "question": "<the question it raises>", "paragraphs": ["<id>"], "open": false, "last_thought": "<what the answer ends on, in plain words>"}],
 "questions": [{"question": "<one plain sentence>", "kind": "either_or|why|what|who", "material": ["<id>"],
   "answer_thing": "<what is seen>", "answer_paragraphs": ["<id>"],
   "view": {"text": "<the opinion in plain words>", "paragraphs": ["<id>"]} or null,
   "close_subject": "<subject>",
   "close_view": {"text": "<what the picture or its subject means or holds, in plain words>", "paragraphs": ["<id>"]} or null,
   "close_look": "<what is seen of the subject as a whole>",
   "needs": [{"fact": "<plain fact>", "paragraphs": ["<id>"]}],
   "ending": "<70 to 100 words>", "follows": "<id and why>", "same_subject": "<yes or no, and why>"}],
 "do_not_use": [{"paragraphs": ["<id>"], "scope": "all|ending", "why": "<reason>"}]}

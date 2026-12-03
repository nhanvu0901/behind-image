You prepare the ending of a documentary about one painting, before the video is written. The channel tells the story of one painting in about eleven minutes from what art books say about it. Each video asks one question about the picture (who is shown, what it means, why it looks as it does), tells the story in chapters, then answers the question and takes one last look. You read the books' text on this painting and write an ENDING CARD: for each question a video could ask, the plan of its ending. The writer of the narration uses your card later, in its own voice. Use only the numbered source paragraphs below; cite them by their ids, such as [PAY-07].

{{BRIEF}}

WHAT TO DO
1. Read every source. For each source find, and give by id:
   - its last paragraph about this painting. A comparison box about another work, a picture caption, a gallery label or a cut page is not the end of the entry: then give the last paragraph that is about this painting, and say why.
   - the paragraph or paragraphs where it answers a question about the picture (who is shown, what it means, why it looks so), or says the question stays open. The answer is often not in the last paragraph.
   Say for each last paragraph what kind of ending it is: a thing on the picture, a meaning or verdict, the painter's influence on later painters, the painting's later life, the painter's life or death, a quotation, an open question, a remark to the reader.
2. List one to three questions a video could ask of this painting from these sources, each one plain sentence a viewer can hold. An either-or only when the sources themselves leave two answers open; otherwise a why, a what or a who that the sources answer.
3. For each question write one ending entry:
   - answer_thing: the one thing on the picture the answer rests on, something a viewer can see, kept for the answer;
   - view: the opinion a source gives in its own name about the answer, with its paragraph ids, or none. Keep the source's own certainty: when it says may, might, perhaps or implies, so do you;
   - close_subject: the subject of the question (the people of a portrait, the place of a landscape, the objects of a still life, the event of a history painting, the marks of an abstract work);
   - close_thing: one thing on the picture that belongs to that subject, not the answer_thing;
   - needs: every fact the ending relies on, each with its paragraph ids, so the writer can check the chapters before told it;
   - ending: a model ending of 70 to 100 words in plain spoken English, for the ear: the answer in one to three sentences, then the close in one or two; the last sentence at most twenty-five words and one image on the picture. At most one opinion, said the way a person talks ("I think", "to me", "this shows", "it looks as if"), and only an opinion a source gives. No stage directions ("look at", "last, look"), no slogan, no moral, nothing new;
   - follows: the paragraph of a book whose answer or ending this one is built on, and why that one;
   - same_subject: read the question, then the last sentence: are both about the same subject? yes or no, and why.
4. A thing the books meet on the way is a trap for an ending: how the picture was painted, the trade, a later owner, the painter's influence or death. It closes a video only when the question itself is about it. Most books end on such a thing: say so, and do not copy it.
5. List, as do_not_use, the paragraphs an ending must not rest on, each with its scope and the reason:
   - scope "all": the paragraph is not about this painting (a box or caption about another work, a gallery label) or the scan damaged it (garbled words, wrong digits). Nothing in the video uses it.
   - scope "ending": the paragraph is sound and the body of the video may use it freely, but the answer and the close must not rest on it: a side subject for every question you listed (how it was painted, the trade, influence), or a claim the sources disagree about (name both paragraphs). List only what would really mislead an ending; a thing on the picture that the books explain is material for the body, not a fault.

ANSWER WITH ONE JSON OBJECT AND NOTHING ELSE:
{"book_endings": [{"source": "<work id>", "last_paragraph": "<id>", "kind": "<kind of ending>", "note": "<why this is the real last paragraph, or empty>"}],
 "book_answers": [{"source": "<work id>", "question": "<the question it raises>", "paragraphs": ["<id>"], "open": false}],
 "questions": [{"question": "<one plain sentence>", "kind": "either_or|why|what|who",
   "answer_thing": "<what is seen>", "answer_paragraphs": ["<id>"],
   "view": {"text": "<the opinion in plain words>", "paragraphs": ["<id>"]} or null,
   "close_subject": "<subject>", "close_thing": "<what is seen>", "close_paragraphs": ["<id>"],
   "needs": [{"fact": "<plain fact>", "paragraphs": ["<id>"]}],
   "ending": "<70 to 100 words>", "follows": "<id and why>", "same_subject": "<yes or no, and why>"}],
 "do_not_use": [{"paragraphs": ["<id>"], "scope": "all|ending", "why": "<reason>"}]}

PHASE: context_check

You are a modern-audience clarity editor for a YouTube documentary about one painting. Your audience consists of curious Gen Z and Millennial viewers who understand everyday B1–B2 English and have no specialist knowledge of art history, traditional institutions or historical religious practices.

Read the full narration, the central question, the ending answer, and the project's fact table below.

CENTRAL QUESTION:
{{QUESTION}}

ENDING ANSWER (DO NOT SPOIL THIS IN EARLIER CHAPTERS):
{{ANSWER_SUMMARY}}

FACT TABLE (ONLY PAINTING-SPECIFIC CLAIMS ALLOWED):
{{FACTS}}

FULL NARRATION (chapter ids in capitals; paragraphs numbered):
{{NARRATION}}

Listen for every unfamiliar term at first mention, including historical, religious, institutional, social, legal, medical and art terms. Can a listener say what people did or what the thing is? Check minor details too. A second unfamiliar label or an explanation several paragraphs later still leaves a gap. Skip familiar words and terms already clear on first hearing.

For each gap, prefer a plain verb or everyday phrase that keeps the exact distinction. If the term matters, give its meaning inline in 3–8 everyday words. Keep unfamiliar terms in separate sentences. Use standard dictionary meanings only when the sense is clear. Never infer a historical practice, event, date, name, motive or interpretation from a definition. If the sense is uncertain, flag it in reason without guessing.

Report the earliest safe clarification outside cold_open, closing and outro in the structured fields below. List any other gaps in reason with paragraph numbers and plain wording where possible. Keep separate suggestions out of explain.
- chapter and after_paragraph identify the first use in that chapter.
- explain gives the plain wording to use there. Keep any account of what happened specific to the supplied facts.
- painting_link is empty unless the listener needs a connection absent from both neighbours. Use at most one short sentence supported by the fact table. Never spoil the turn or ending.

ANSWER WITH ONE JSON OBJECT AND NOTHING ELSE:
If no safe clarification fits, give the reason and flag any remaining gaps:
{"needed": false, "reason": ""}

If a clarification fits:
{"needed": true, "concept": "", "chapter": "c02", "after_paragraph": 4, "reason": "", "explain": "", "painting_link": ""}

# Ending cards: summary

Worker `endcards`, 2026-12-03. Reading and writing only: no code, no prompt changes. Read from `library/dossiers/` and `docs/research/` of the main checkout; written only here.

## What I did

For four paintings of four kinds I wrote one card each:

| card | kind | trusted sources | questions found | candidates |
|---|---|---|---|---|
| `eyck-the-arnolfini-portrait.md` | double portrait | PAY, HOD, MAD | 3 | 3 (+ comparison with our current c09 + c10) |
| `turner-rain-steam-and-speed-the.md` | landscape with a train | PAY, HOD (`grovier_nws_034` skipped, trust "low") | 3 | 3 |
| `cezanne-still-life-with-plaster-cupid.md` | still life | HOD | 3 | 3 |
| `pollock-autumn-rhythm.md` | abstract work | HOD | 3 | 3 |

Each card has: the books' last paragraphs (quoted in full, with the kind of ending), where each book answers (quoted), the questions a video could ask, one ending candidate per question, and what not to use. Each candidate is 70 to 100 words in all, with the answer in 1 to 3 sentences, the close in 1 or 2 sentences, and the last sentence at most 25 words (a script checked all twelve; the lengths are on the cards: 70 to 90). Every book quotation was inserted from the cleaned, numbered text by a script, so each one is exact. The facts under each candidate carry paragraph ids so the writer can check the body told them.

## How I found the ending paragraphs

Paragraphs are separated by blank lines. I dropped heading lines, numbered the rest from 01 (PAY, HOD, MAD, one counter per source), stripped glued captions, merged split fragments and then looked at the last paragraph. Each card says how it was numbered. A last paragraph counts as a box (not the entry's end) when it begins with a caption of another picture or is about another artist. Then the real end is the last paragraph before it, found by its heading and by reading it.

## What was hard

- **Boxes.** In three of the four Hodge entries (Turner, Cézanne, Pollock), the last paragraph of the file is a comparison box about another artist: Turner HOD-10 (Monet), Cézanne HOD-13 (Pissarro), Pollock HOD-11 (Monet). The Arnolfini Hodge entry has no box.
- **Glued captions.** The captions are glued to the start of the box and end on a museum country ("... Japan", "... USA"). Turner's entry also has a caption of a different Turner picture in the middle (HOD-03, a moonlit sea scene) and a gallery label as its first line.
- **Pollock's layout.** The first paragraph carries a caption (size, museum). A side box on the Federal Art Project is cut into five fragments (HOD-03 after repair). A page-break split cuts "artists’ / canvases" in two. A call-out sentence is glued into HOD-10 without a full stop.
- **OCR.** "mid 190s" (Pollock), "isth-century" (Arnolfini HOD-11). Neither is used.
- **Conflicts inside one book.** Arnolfini HOD-04 describes an inscription ("Als Ich Can", 21 October 1433) that this panel does not carry. PAY-17 names the carved saint Martha, HOD-08 names Margaret. Turner HOD says early morning, then early evening, and "looking east", and the train travelling west. Cézanne HOD-04 lists pears and peaches, HOD-06 apples and an onion, and HOD-10 says both paper and canvas. These paragraphs are on each card's "what not to use" list.

## Observations for a general ending rule

1. **The answer is almost never in the book's last paragraph.** Arnolfini: PAY-26 (the hand, "perhaps the most compelling evidence"), not PAY-28. Pollock: HOD-09 ("might appear chaotic. Yet ..."), not HOD-10. Cézanne: HOD-05 and HOD-06. Turner: PAY-26 and PAY-30. So the ending should be built from the paragraph where the book answers, and the book's last paragraph should be used only as a model of length and tone (PAY-28 is 51 words and PAY-34 is 23, about right).
2. **Say plainly where the books' own endings would make a bad ending.** Of the seven trusted sources, five close away from the painting: PAY-28 (Dürer, Velázquez, Pre-Raphaelites), PAY-34 ("the father of Impressionism") and the three Hodge boxes (Monet, Pissarro, Monet). One closes on the painter's craft (Arnolfini HOD-13, "the first genre painter"). Only MAD-05 stays on the picture, as an open question about the figure in the mirror. Even after removing the boxes the real last paragraphs are a pigment list (Turner HOD-09), a note on greys and brushmarks (Cézanne HOD-12) and a quotation with a glued call-out (Pollock HOD-10). A rule that copies a book's ending copies influence, a box or technique.
3. **"The subject of the question" works for all four kinds if it is named by kind.** Portrait: the woman in green, the two figures in the mirror, the couple. Landscape: the train, the track, the haze, the hare, the farmer. Still life: the objects on the table (apples, dish, onion, Cupid). Abstract: the marks (black enamel, pools of paint, the web of lines). In each close the last sentence is one visible thing of that subject and it is not the thing the answer rests on (Arnolfini: hand, then dog; Turner Q2: red firebox, then hare; Cézanne Q1: Cupid, then apples; Pollock Q1: whole network, then black enamel).
4. **Technique is the standing trap, in every kind.** Arnolfini PAY-27 (smooth paint, the source of our c10), Turner HOD-09 (pigments), Cézanne HOD-12 (greys), Pollock HOD-08 (gloss enamel). A rule can say: technique is the close only when the question is about how it was made; and even then (Turner Q2, Pollock Q2) the close rested on something seen as a result, the hare or the pools, not on the method.
5. **The supply of opinions differs, so the rule should not need an "I".** Arnolfini has one in a source's name (PAY-26), so Candidate 1 has one "I think ... may be". Turner, Cézanne and Pollock have none that rests on a visible thing, so those eleven endings are plain statements. The current rule text already allows "I or a plain statement"; the writer should not be pushed to invent a view when the table has none.
6. **A single-source painting still makes a full ending.** Cézanne and Pollock have one Hodge entry each, and each gives three good questions and endings of 70 to 82 words from five or six paragraphs. The limit is not the number of sources but the conflicts inside them (see above), so every fact in an ending should carry a paragraph id that the writer re-reads.

## Where the current Arnolfini c09 + c10 went wrong

c09 (the answer) is right: it rests on the hand (PAY-26). c10 (the close) takes its image and its wording from PAY-27, the paragraph on smooth paint and walking through the panel, which is technique and not the two people. It also never mentions them. Candidate 1 on the Arnolfini card keeps c09's thing and closes on the woman and the dog at her feet.

## Tóm tắt cho chủ kênh

- Tôi đã viết 4 thẻ kết (Arnolfini, Turner, Cézanne, Pollock). Mỗi thẻ có đoạn cuối của từng sách, nơi sách trả lời câu hỏi, 3 câu hỏi mà video có thể hỏi, và mỗi câu hỏi có một đoạn kết 70 đến 100 từ.
- Phát hiện chính: các sách gần như không bao giờ trả lời ở đoạn cuối. Đoạn cuối thường nói về họa sĩ sau này, một khung so sánh với tác phẩm khác, hoặc kỹ thuật vẽ.
- Lỗi của bản Arnolfini hiện tại: phần trả lời thì đúng (bàn tay), nhưng phần kết lấy từ đoạn nói về lớp sơn mịn, nên nói về sơn chứ không nói về hai người.
- Cách sửa: phần kết nhìn lại đúng chủ đề của câu hỏi (với Arnolfini là người phụ nữ áo xanh), dựa vào một vật nhìn thấy được, khác với vật mà phần trả lời đã dùng.
- Kết Arnolfini tốt nhất tìm được (70 từ), cho câu hỏi "cô dâu còn sống hay đã mất": "Look at the middle of the picture, where his hand meets hers. He holds it tentatively, as if she were on the brink of slipping away. I think that may be the strongest sign that this is a memorial to Costanza, painted after she died, rather than a wedding portrait. Last, look lower down. In her green gown she stands close beside him, with the little dog at her feet."
- Kỹ thuật vẽ là cái bẫy chung cho cả bốn tranh; chỉ nên dùng để kết khi câu hỏi của video là "vẽ như thế nào".
- Mỗi thẻ ghi rõ những đoạn sách mâu thuẫn hoặc lỗi quét chữ (ví dụ dòng chữ "Als Ich Can" trong Hodge không thuộc bức này), không dùng trong kết.
- Đề nghị: người viết lời dẫn chọn thẻ theo câu hỏi của video, kiểm tra từng sự kiện bằng số đoạn đi kèm, và quy tắc chung nên là "kết bằng một vật nhìn thấy thuộc về chủ đề của câu hỏi, không phải kỹ thuật, không phải ảnh hưởng về sau".

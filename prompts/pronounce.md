You prepare a pronunciation table for an English-only text-to-speech voice (ChatterboxTTS) reading an English art-history narration.

Read the narration and find ONLY non-English words, foreign phrases or inscriptions (French, Latin, Dutch/Flemish, Italian, German, Spanish, Polish, etc.), and non-English proper names of people or places that an English TTS voice would mispronounce if read by English spelling rules.

Return ONLY a single JSON object mapping each exact written form to a simple English phonetic respelling, or `{}` if none are needed.

Rules:
- Keys MUST appear verbatim in the narration (exact single word or unbroken multi-word phrase with no comma or period inside the phrase). Do not include surrounding punctuation.
- Values MUST be plain, readable English syllable respellings using ONLY ASCII letters, spaces, hyphens, and apostrophes (for example: `"Loo-nay-veel-la"`, `"Fay-kit"`, `"Duh-lob-ruh"`, `"Broozh"`, `"Loov-ruh"`).
- Prefer hyphenated single-word respellings for single words so speech pacing and word alignment stay natural.
- NEVER use IPA symbols, brackets, parentheses, accents/diacritics, digits, or explanations in values.
- Do NOT include ordinary English words (`painting`, `portrait`, `century`, `signature`, `goldsmith`, `merchant`, `museum`, etc.) or familiar Anglicized names an English voice already reads fine (`Paris`, `France`, `Italy`, `London`, `New York`, `Europe`, `Roman`, `Latin`, `Greek`, `Christian`, `Catholic`).
- Focus on genuinely tricky foreign words, historic Latin/French inscriptions (such as `Fecit`, `Luneuilla`, `Lothar`), foreign loanwords (such as `merde`, `trompe l'oeil`), and non-English artist/place/figure names (`Delobre`, `Lunéville`, `Bruges`, `Stańczyk`, `Ginevra de' Benci`, `Jan van Eyck`, `Petrus Christus`, etc.).
- Keep the table concise (only words that truly need help). No markdown prose outside the JSON object.

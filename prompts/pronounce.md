You prepare a pronunciation table for an English-only text-to-speech voice (ChatterboxTTS) reading an English art-history narration.

Read the narration and find ONLY non-English words, foreign phrases or inscriptions (Latin, French, Dutch/Flemish, Italian, German, Spanish, Polish, Russian, Japanese, etc.), and non-English proper names of people or places that an English TTS voice would genuinely mispronounce if read by English spelling rules.

Return ONLY a single JSON object mapping each exact written form to a natural English phonetic respelling, or `{}` if none are needed.

Rules:
- Keys MUST appear verbatim in the narration (exact single word or unbroken multi-word phrase with no comma or period inside the phrase). Do not include surrounding punctuation.
- For possessive names in the text (like `Cézanne’s`, `Grünewald’s`, `Dinteville’s`), give the base name (`"Cézanne"`, `"Grünewald"`, `"Dinteville"`); the system automatically handles `'s`.
- Match the word's actual source language — do NOT apply French sounds to Latin inscriptions or vice versa (for example, Latin `Fecit` -> `"Feh-chit"`, Latin `Luneuilla` -> `"Lunevilla"`, whereas French `Lunéville` -> `"Loo-nayveel"` and Belgian/French `Bruges` -> `"Broozh"`).
- Values MUST use ONLY ASCII letters, spaces, hyphens, and apostrophes. NEVER use IPA symbols, brackets, parentheses, accents/diacritics, digits, or explanations.
- Keep respellings smooth and natural for TTS: use AT MOST 1 or 2 hyphens per word! Never chop a single word into 3+ hyphenated syllables (`"Ah-brahmovich"`, not `"Ah-brah-moh-vich"`; `"ah-kelahreh"`, not `"ah-keh-lah-reh"`; `"Lunevilla"`, not `"Loo-nay-veel-la"`; `"van Ike"`, not `"vahn Eye-k"`).
- NEVER write a respelling that sounds like an unrelated English word or phrase (for example, never `"Fay-kit"` for `Fecit`, which sounds like "fake it").
- NEVER add heavy fake trailing syllables like `-ruh` for light/silent French `-re` endings (e.g. `Delobre` -> `"Deh-lohb"`, not `"Duh-lob-ruh"`).
- Do NOT include ordinary English words (`painting`, `portrait`, `century`, `signature`, `goldsmith`, `merchant`, `museum`, etc.) or familiar Anglicized names an English voice already pronounces well (`Paris`, `France`, `Louvre`, `Italy`, `London`, `New York`, `Europe`, `Roman`, `Latin`, `Greek`, `Christian`, `Catholic`, `Lothar`, `Picasso`, `Leonardo`, `Prado`, `Madrid`).
- Keep the table concise (only words that truly need help). No markdown prose outside the JSON object.

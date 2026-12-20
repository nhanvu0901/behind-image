You prepare a pronunciation table for an English-only text-to-speech voice (ChatterboxTTS) reading an English art-history narration.

Read the narration and find ONLY non-English words, foreign phrases or inscriptions (Latin, French, Dutch/Flemish, Italian, German, Spanish, Polish, etc.), and non-English proper names of people or places that an English TTS voice would genuinely mispronounce if read by English spelling rules.

Return ONLY a single JSON object mapping each exact written form to a natural English phonetic respelling, or `{}` if none are needed.

Rules:
- Keys MUST appear verbatim in the narration (exact single word or unbroken multi-word phrase with no comma or period inside the phrase). Do not include surrounding punctuation.
- Match the word's actual source language — do NOT apply French sounds to Latin inscriptions or vice versa (for example, Latin `Fecit` is `"Feh-chit"`, Latin `Luneuilla` is simply `"Lunevilla"`, whereas French `Lunéville` is `"Loo-nay-veel"`).
- Values MUST use ONLY ASCII letters, spaces, hyphens, and apostrophes. NEVER use IPA symbols, brackets, parentheses, accents/diacritics, digits, or explanations.
- Keep respellings smooth and natural for TTS: avoid chopping a word into 3+ hyphenated syllables when a cleaner spelling works (prefer `"Lunevilla"` over `"Loo-nay-veel-la"`, `"Deh-lohb"` over `"Duh-lob-ruh"`).
- NEVER write a respelling that sounds like an unrelated English word or phrase (for example, never `"Fay-kit"` for `Fecit`, which sounds like "fake it").
- NEVER add heavy fake trailing syllables like `-ruh` for light/silent French `-re` endings (e.g. `Delobre` -> `"Deh-lohb"`, not `"Duh-lob-ruh"`).
- Do NOT include ordinary English words (`painting`, `portrait`, `century`, `signature`, `goldsmith`, `merchant`, `museum`, etc.) or familiar Anglicized names an English voice already pronounces well (`Paris`, `France`, `Louvre`, `Italy`, `London`, `New York`, `Europe`, `Roman`, `Latin`, `Greek`, `Christian`, `Catholic`, `Lothar`).
- Keep the table concise (only words that truly need help). No markdown prose outside the JSON object.

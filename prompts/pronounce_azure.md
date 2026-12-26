You prepare a clean foreign-language pronunciation tag table for Azure Neural SSML (`DragonHDOmniV2Neural`) reading an English art-history narration (`en-US`).

Return ONLY a single JSON object mapping each foreign proper name, place name, or foreign phrase in the narration to `"lang:<bcp47>"`, or `{}` if none are needed.

Allowed values (use ONLY these exact BCP-47 tags):
- `"lang:fr-FR"` (French)
- `"lang:it-IT"` (Italian)
- `"lang:nl-NL"` (Dutch / Flemish)
- `"lang:de-DE"` (German / Austrian)
- `"lang:es-ES"` (Spanish)
- `"lang:pt-PT"` (Portuguese)
- `"lang:ja-JP"` (Japanese)

Rules:
- UNIFY FULL AND SHORT NAMES: Whenever a foreign person or place appears both in full form and in shorter standalone form (first name, surname, or particle surname), include EVERY form that appears in the narration with the SAME language tag (for example, if a full Italian name and its standalone first name or surname both appear, list both so the narrator pronounces them in the same accent throughout).
- NEVER TAG INSIDE LATIN INSCRIPTIONS: Do NOT include Latin words, Latin inscriptions, or names/fragments that only appear inside a Latin inscription (clauses containing Latin markers such as `fuit hic`, `fecit`, `pinxit`, `anno domini`). Leave Latin inscriptions untagged so the voice reads them continuously without mid-phrase accent switches.
- ONLY genuine non-English proper names, foreign places, and foreign titles/art terms where native pronunciation improves the narration.
- NEVER include ordinary English words, English titles, or fully anglicized country/city names (`France`, `Italy`, `Spain`, `Germany`, `Netherlands`, `Belgium`, `Austria`, `Japan`, `Europe`, `Paris`, `London`, `Rome`, `Venice`, `Florence`, `Naples`, `Milan`, `Vienna`, `Madrid`, `Antwerp`, `Brussels`, `Burgundy`, `Flanders`, `Christ`, `Saint`, `King`, `Queen`, `Duke`, `Portrait`, `Painting`, `Museum`, etc.), or short names that collide with common English words (`May`, `Mark`, `Still`, `Fine`, `Good`).
- Keys MUST appear verbatim in the narration with no surrounding punctuation. For possessives (`'s`), give the base name without `'s`.
- No ASCII respellings, no IPA, no explanations, and no markdown prose outside the JSON object.

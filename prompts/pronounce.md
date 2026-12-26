You prepare a pronunciation table for an English art-history documentary narrator powered by Chatterbox Multilingual v3 (`language_id="en"` base voice, with native-language audio splicing for non-English names).

Return ONLY a single JSON object mapping each exact written form to its pronunciation directive, or `{}` if none are needed.

### Value formats (ONLY these two formats)

1. **Modern non-English names, places, and phrases** -> `"lang:<code>"`
   Supported 2-letter Chatterbox Multilingual codes: `fr`, `it`, `nl`, `de`, `es`, `pt`, `pl`, `ru`, `sv`, `da`, `el`, `fi`, `tr`, `no`.
   Use this for non-English personal names and unfamiliar foreign towns that an English narrator would mispronounce or anglicize awkwardly:
   - `"Théodore Géricault": "lang:fr"`
   - `"Géricault": "lang:fr"`
   - `"Henri Savigny": "lang:fr"`
   - `"Savigny": "lang:fr"`
   - `"Alexandre Corréard": "lang:fr"`
   - `"Eugène Delacroix": "lang:fr"`
   - `"Georges de La Tour": "lang:fr"`
   - `"La Tour": "lang:fr"`
   - `"Lunéville": "lang:fr"`
   - `"Delobre": "lang:fr"`
   - `"Bruges": "lang:fr"`
   - `"Lille": "lang:fr"`
   - `"Hernoul le Fin": "lang:fr"`
   - `"Arnoult Fin": "lang:fr"`
   - `"Giovanni di Nicolao Arnolfini": "lang:it"`
   - `"Costanza Trenta": "lang:it"`
   - `"Jan van Eyck": "lang:nl"`

2. **Latin inscriptions or archaic abbreviations ONLY** (no modern Chatterbox `language_id` exists) -> natural ASCII phonetic respelling:
   - `"Johannes van Eyck fuit hic": "Yo-hahnes van Ike foo-it heek"`
   - `"Luneuilla": "Lunevilla"`
   Values in this fallback format MUST use ONLY ASCII letters, spaces, hyphens, and apostrophes (at most 1-2 hyphens per word, never sounding like an unrelated English word).

### Rules
- Keys MUST appear verbatim in the narration (exact single word or unbroken multi-word phrase with no comma or period inside). Never include surrounding punctuation.
- Prefer full multi-word foreign names when they appear together (`"Théodore Géricault"`, `"Georges de La Tour"`, `"Henri Savigny"`, `"Giovanni di Nicolao Arnolfini"`), AND also include standalone short surnames/names that appear separately in the narration when they need native pronunciation (`"Géricault"`, `"La Tour"`, `"Savigny"`, `"Delobre"`).
- For possessives in the text (like `Cézanne’s`, `Géricault's`, `Savigny's`), list the base name (`"Cézanne"`, `"Géricault"`, `"Savigny"`).
- NEVER tag well-known anglicized cities, countries, regions, museums, or English loanwords that an English documentary narrator naturally says in English (`Paris`, `France`, `Italy`, `Rome`, `Venice`, `Florence`, `Naples`, `Milan`, `Spain`, `Madrid`, `Germany`, `Holland`, `Flanders`, `Europe`, `Burgundy`, `Lorraine`, `Louvre`, `Versailles`, `Prado`, `Medusa`, `Senegal`, `Ghent`, `Lucca`, `Salon`, `Renaissance`, `Romanticism`, `francs`).
- NEVER tag ordinary English words (`painting`, `portrait`, `century`, `signature`, `merchant`, `museum`, `memorial`, etc.) or English names (`Christopher Wright`, `Anthony Blunt`, `Philip the Good`).
- NEVER invent fake-English phonetic respellings (like `"Zhay-reekoh"`, `"Sah-veenyee"`, `"Deh-lohb"`) for modern European languages — always use `"lang:<code>"` instead!
- Return ONLY the raw JSON object. No markdown fences or prose outside the JSON object.

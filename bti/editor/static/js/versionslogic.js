// brief 7: two narrations per run. The pure decisions of the strip on the script page (versionspanel.js); no DOM, tested by
// tests/editor_frontend/versions.test.mjs. The option itself lives in the project's agent document (GET/PUT /api/projects/{pid}/agent,
// field `narration_versions`, 1 or 2); what the last two-version job decided comes with GET /api/projects/{pid}/narration (`versions`).
import { VERSIONS_LABELS as L } from './labels.js';

export const VALUES = [1, 2];

/** The number of versions a document asks for: 2 only when it says 2, else 1 (an older server sends no field). */
export const versionsOf = (doc) => (doc?.narration_versions === 2 ? 2 : 1);

/** The body of PUT /api/projects/{pid}/agent that sets the option. */
export const versionsBody = (n, rev) => ({ narration_versions: n === 2 ? 2 : 1, base_rev: rev });
export const secondWriterBody = (checked, rev) => ({ narration_second_writer: checked === true, base_rev: rev });

/** How the last two-version job chose, as one sentence, or '' when the narration on the page did not come from one. */
export function pickSentence(v) {
  if (!v || !v.judged || !v.current) return '';
  const which = v.picked === 'second' ? L.second : L.first;
  const by = L.by[v.picked_by] || L.by.judge;
  return L.picked(which, by);
}

/** What the strip shows. `doc`: the agent document (null while loading); `v`: the `versions` field of the narration; `busy`: a PUT is running. */
export function stripView(doc, v = null, { busy = false } = {}) {
  const n = versionsOf(doc);
  const sentence = pickSentence(v);
  const reasons = sentence ? [...(v.pick_reasons || [])].filter((s) => typeof s === 'string' && s.trim()) : [];
  const weak = sentence ? [...(v.weak_points_of_pick || [])].filter((s) => typeof s === 'string' && s.trim()) : [];
  const checked = doc?.narration_second_writer === true;
  return {
    value: String(n),
    options: VALUES.map((x) => ({ value: String(x), text: L.option[x] })),
    disabled: !doc || busy,
    hint: n === 2 ? (checked ? L.hintTwoWriters : L.hintTwo) : '',
    judge: n === 2,                                       // the judge's agent select is shown only while the option is on
    secondWriter: { checked, disabled: n !== 2 || !doc || busy, showAgent: n === 2 && checked },
    sentence,
    canOpen: !!sentence && (reasons.length > 0 || weak.length > 0),
    reasons, weak,
  };
}

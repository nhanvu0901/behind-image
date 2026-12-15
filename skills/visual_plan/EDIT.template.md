# Edit the visual script

Read `inputs/visual.json`, `inputs/scope.json`, the narration, timing, painting and catalogue. Apply the owner's request to the selected moments. Keep every unselected moment and existing wanted entry unchanged. You may split or join moments only inside the selected word spans; add cast entries or adjust them where needed, while keeping cast used by unselected moments unchanged. Use existing regions or pool pictures, or add an open wanted picture with a sensible fallback. Do not create regions here. A moment that shows a found clip keeps it, unless the request is about that clip or the footage shows something other than what the sentence says.

Apply the picture, name, mark and source principles in `inputs/PLAN.md` to the changed moments; do not start the script afresh. Write the complete updated script to `out/visual.json`, preserving `made_from`. Run {{CHECK_CMD}} and fix every ERROR.

## What you can fix, and what you report instead

You change WHAT is shown: the region or picture of a moment, what it is about, a missing or wrong name, pointer, label or reading. You cannot change HOW the program draws it: how close the camera goes, how long a shot lasts, how dark a dimmed frame is, where a label or a strip is placed, how large a ring is.

When a finding is about how something is drawn (too small, not close enough, too dark, a label lying over the wrong place, a caption cut off, a black edge), do NOT swap the device for another one and do NOT move to a worse view to make the finding go away. Keep the moment as the script meant it, change it only if a different choice of region or picture truly shows the thing better, and write the finding to `out/cannot_fix.json`:

`{"items":[{"moment":"m061","finding":"the finding in its own words","drawn":"what the program drew that is wrong, in one sentence","rule":"which drawing rule would have to change, in one sentence","tried":"what you changed, or nothing"}]}`

Write that file every time, with an empty list when every finding was yours to fix. Never replace labels by pointers, a number by nothing, or a dim by a ring because of a finding about placement or size. A mark the review calls unneeded (`mark_unneeded`) is yours to fix: take that pointer or label out of the moment and put nothing in its place. A label of a set leaves only together with the whole set, and a set whose parts the words still name stays whole; when the finding's reason is one of placement (the label lies over another thing, it is cut off), it is a drawing fault and goes to `out/cannot_fix.json`, as above. A mark the review calls missing (`mark_missing`) is yours to fix too: add the reading for writing that is read or translated, or the label or pointer for the small thing named, by the rules of `inputs/PLAN.md`, on the view the moment already holds. Change the view only when the thing cannot be made out on it at all, and never in the closing chapter, which stays one view: there a thing too small to mark on that view gets no mark, and you say so in the file.


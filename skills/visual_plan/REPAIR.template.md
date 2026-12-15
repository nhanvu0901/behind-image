# Repair the visual script after the pictures were found

You wrote this visual script. Since then the program looked for the pictures you asked for, chose among them, and drew the regions more exactly. The final check of the finished script then found the problems listed in `inputs/issues.json`. Nothing else is wrong: repair those problems and leave the rest as it is.

## What changed under you

- `out/visual.json` is the script as it stands now: your moments, with the chosen pictures filled in and the requests that found nothing turned into their fallback.
- `out/regions.json` holds the regions as they are now stored. A region may be tighter than the box you drew, so a view can cover less than you planned: two neighbouring moments that were one view before can now be two views, and a thing that lay inside a region can now lie outside it.
- A clip the search found is one of the chosen pictures, and the rules you asked for it by still hold (`inputs/PLAN.md`): footage of a craft or a place needs no named maker, and its caption names what is done or where it is. Keep it on its line; when you split or rewrite that line, one of its moments goes on showing it. Take a found clip out only when the footage shows something other than what the sentence says, and say that in the moment's `why`.
- `inputs/unfound_wants.json` lists the requests that found no picture and the view each fell back to. Several of them in a row leave the viewer on one view of the painting while the narration talks of people and places. Where `inputs/issues.json` names such a repeat (it lists the moments of every return), give those moments a detail of the painting that their own sentence names or leans on (the thing the person points at, the object the quarrel is about), or a pool picture of the place or the document, each at most once more. Keep the whole painting for the sentences that are about the whole.
- No new picture can be asked for now: `wanted` takes no new entry. Use the regions, the pool pictures in `inputs/catalogue.json`, or the whole painting.

## What to do

1. Read `inputs/issues.json`. Each entry names a rule, a moment and what is wrong. Read that moment and its neighbours in `out/visual.json`, and look at the regions it uses with {{CROP_CMD}} before you change anything.
2. Repair each problem by the principles in `inputs/PLAN.md`, the same ones you wrote the script by. Change WHAT is shown, as little as the problem needs: join a moment with its neighbour, give neighbouring moments one view that holds the things of both, choose another existing region or pool picture, move or drop a mark. When no existing region frames what the moment needs, you may add one to `out/regions.json`; never change or remove a region that is there.
3. Keep every moment that no problem names exactly as it is, unless a repair next to it forces a change. Keep `made_from`, the cast and the chosen pictures. The one change allowed in the cast is a name's second line (`sub`) or its `strip` flag, when an issue names it. Keep every word of the narration covered, in order, without gaps.
4. Never repair by making the picture worse for the viewer: do not move to the whole painting, drop a name or take out a mark only to quiet the check when a better view exists.
5. Write the complete script to `out/visual.json`. Run {{CHECK_CMD}}: it now checks against the regions as stored. Fix every ERROR and check again. REPORT entries do not prevent completion.

If a problem cannot be repaired by changing what is shown, leave that moment as it is and write `out/cannot_fix.json`: `{"items":[{"moment":"m004","rule":"the rule named in the issue","why":"one sentence"}]}`. Write that file every time, with an empty list when everything was repaired.

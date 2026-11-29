# Screen audit measurement, 2026-11-29

This is a measurement, not a proposed gate. The inspected stills are `.scratch/agy_tasks/screenaudit/stills.jpg` (30 numbered frames) and `.scratch/agy_tasks/screenaudit/beads.jpg` (398.5 s). They were extracted from a copy of the Arnolfini export in the snapshot. Its recorded storyboard revision matches the current storyboard revision. A still cannot prove a viewer's reaction, and the individual judgments below are provisional. The screen-audit snapshot data was copied from each project's JSON documents; the audit never writes the real projects.

| Project with storyboard | Named requests | Skipped | off screen | borrowed | darkened | pointer elsewhere | late |
|---|---:|---:|---:|---:|---:|---:|---:|
| arnolfini-v3 | 129 | 28 | 4 | 4 | 2 | 2 | 6 |
| arnolfini | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| arnolfini-live | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| arnolfini-opus | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| arnolfini_edit | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| demo_stub | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| eligius | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| lab_annot | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| lab_diagrams | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| lab_layouts | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| lab_text | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| technique_lab | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

No Arnolfini-v3 request was left unmeasured by missing geometry or camera data. Zero requests in the legacy projects, including Eligius, mean the subject/word input required by this method was unavailable, not that the images were verified correct. Thus this is evidence from only one painting. The 109 measured object sizes in Arnolfini, as longer side divided by frame height, have minimum 0, quartiles 0.4138 / 0.7228 / 1.0982, maximum 1.7778. Values use the region clipped to the frame and are not perceived-size ratings. No `too_small` cutoff has been imposed. Duplicate requests at neighbouring words are counted separately; the two candle rows describe one event.

| Time | Flag | Judgment from still | Reason |
|---|---|---|---|
| 27.20, 27.30 | darkened; pointer elsewhere | TRUE, both | The candle is dark while the mirror is isolated. The two rows refer to the same candle. |
| 194.21 | borrowed; late 7.54 s | FALSE ALARM, both | A squirrel illustrates the material being discussed; the painting need not appear immediately. |
| 207.06 | off screen; late | TRUE | The headdress is not in the frame at the phrase; the camera moves toward it. |
| 218.84 | borrowed; late 2.23 s | FALSE ALARM, both | A marten illustrates the material, and “Its” is an early fallback word. |
| 464.57 | borrowed | FALSE ALARM | A Saint Margaret image accompanies discussion of childbirth. |
| 467.82 | off screen | FALSE ALARM | The fallback word is “At”, before the dog is named; the following frame shows the dog. |
| 480.59, 481.24 | off screen; late 2.09 / 1.44 s | TRUE, all four | The words mention the joined hands while the frame shows the dog. |
| 503.64 | borrowed; late 6.36 s | FALSE ALARM, both | The flax/linseed image illustrates the oil. |

On these rows, provisional false alarms are off-screen 1/4, late 3/6, darkened 0/2, pointer elsewhere 0/2, and borrowed 4/4 when treated as a fault (borrowed is intentionally a separate observation). Too-small has no flag or false-alarm rate because no threshold was selected. Those denominators contain repeated observations and are too small for a reliable rate. None of the kinds is fit for a hard line or a defensible size threshold based on this sample. Darkened and off-screen are candidates for future testing when the subject and spoken word are independently reliable; no numeric cutoff can yet be defended. Late and borrowed have clear contextual false alarms, and size has no validated threshold, so they are not ready. More paintings with timed subject annotations and independent viewer reviews are needed.

At 494.8 s (sheet frame 23), the dim isolates a narrow strip of the mirror frame during a general statement about tiny details. The audit does not flag it: the point request names that same region, and a general idea has no painting region. This is a semantic error beyond the present geometry, not evidence that the scene is correct.

| Existing scorecard line | Observation | Assessment |
|---|---|---|
| pointers_asked_vs_drawn = 17 | The candle and the two shoes were requested but omitted; the sheet shows them without their intended pointers. Other omissions include shots in which a named object is already visually prominent. | The count measures omitted requests, not 17 viewer-confusing faults. Some omissions are real problems; interpreting every omission as a fault overstates the evidence. |
| biggest_mark = 0.823 | The maximum is the lit height of the X-HI-01 around the beads. At 398.5 s it is a tall lit strip, not a drawn ring. | The calculation measures the dim's lit region; it does not measure a visible drawn mark. Whether that lit shape belongs under the existing target needs a separate policy decision because the existing metric participates in a hard line. No metric changed in this measurement. |
| borrowed_pictures = 206.8 s gap | At 250, 350 and 420 s the sheet shows the main painting. The calculation reports 221.1–427.8 s. | The interval is a real numerical gap. A gap by itself does not establish a fault; the stills do not establish whether every part of that long discussion needed an outside picture. |

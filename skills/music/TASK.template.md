# Place music for this video

Read `inputs/context.json`. It contains the painting's identity, narration by
chapter and aligned word times, pauses, the storyboard's ident and chapter
landmarks, the video end, and the local recording catalogue. Use only recordings
in that catalogue. Never invent painting facts or recording metadata.

Choose classical music by what the video needs: the mood of the story, its
pace and where it turns. Do not tie the choice to the painting's date or
country; any recording of the catalogue may serve any painting. Use a main
recording and one or two contrasts, not a new piece for every chapter; no
recording carries more than half of the video's running time. The context's
`earlier_videos` lists the recordings the channel's latest videos used and in
which role. People watch several of these videos in a row, so this one must not
sound like the last: its ident recording and its main recording are ones those
videos did not use for the ident or as their main recording, and where the
catalogue allows it, prefer recordings none of them used at all. The music
is one quiet, even bed from the first second to the last: slow piano or slow
strings only (the catalogue holds nothing else), and it never rises. The
program plays every cue at the bed's level whatever its role or `level`, so
nothing gets louder at the ident, at a turn of the story or at the end; a
change of mood is a change of recording, made in a pause with long fades, never
a swell. Keep the cold open sparse, let the music run on under the ident, change
colour only when the story turns, and let the ending close on the last shot.
Silence is allowed.

Write `out/music.json` as `{ "cues": [...] }`. Each cue has:
`recording` (catalogue id), `start` and `end` anchors, `offset` (seconds into
the recording), `role` (`bed`, `swell`, `ident`, `ending`), `level` (`soft`, `normal`, or
`strong`), `fade_in` and `fade_out` (seconds), and `why` (one sentence).
Anchors: `{ "t": 12.5 }`, `{ "w": 12, "text": "word", "off": 0 }`,
`{ "chapter": 0 }`, `{ "ident": true }`, or `{ "end": true }`. Chapter
indices are zero-based. A recording excerpt must be long enough; cues may
only overlap within both fades and three cues may never overlap. A recording shorter than 45 seconds may be used only as a swell. The catalogue lists each recording’s duration and character. Fades must fit
within a cue. Keep every cue within the video. Run the provided check command
(`./check` on Unix, `check.cmd` on Windows) and fix every error before finishing. Do not modify the input files.

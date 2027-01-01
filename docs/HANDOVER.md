# Handover: how to run this project the way the previous agent did

For a new main agent (Claude Code, Codex or Antigravity) that takes over the whole work: making videos, judging them, getting faults
fixed and deploying. `AGENTS.md` is the reference of the `bti` command; this file is the working method around it. Read in this order:

1. `AGENTS.md` (the steps, gates, commands, exit codes).
2. This file, all of it.
3. `docs/owner/VIDEO_RECORD.md`, section 1 (what the owner wants a video to be) and its last three entries.
4. The skill of the step you are on (`bti doc <step>`), only when you need it.

Section 12 is the state on the day of writing. It ages: check it against `git log`, `bti status` and the video record before you rely on it.

## 1. What this is

The app turns the text of art books into a video of about 8 to 11 minutes about ONE painting, for the YouTube channel "Raking Light".
Models write and plan; code checks, draws and renders. The main agent operates the pipeline, looks at the result, reports to the owner
and gets general faults fixed in code.

| place | what is there |
|---|---|
| Mac, this repository, branch `main` | the code. Work is done in worktrees under `.worktrees/`, merged into `main` |
| Windows server, `D:\code\behind-the-image`, ssh alias `winbox-cmd` | the app on port 8560, the projects, the library data, the renders. Follows `main` |
| `http://localhost:8561` on the Mac | a tunnel to the server's app (the Mac's own 8560 is the owner's local app) |
| `output\<artwork key>\` on the server | one readable folder per painting, with `final.mp4` |
| `~/Desktop/Claude Render/<artwork key>/` on the Mac | finished videos for the owner: `deploy/` (single latest main `.mp4`, `title.md`, `description.txt`, `chapters.txt`, `thumbnail/`, `short/`) and `versions/` (older renders, `narration-*.md`, old short drafts) |
| `~/Desktop/prompt/` on the Mac | numbered feature briefs (`1.md`, `2.md`, ...) |
| `docs/owner/VIDEO_RECORD.md` | every render, what went in, faults, the owner's words |

## 2. Rules of the owner

These come from the owner's own words. They win over your judgment.

**Language and manner**
- Answer the owner in Vietnamese, short and plain. Code, commits, documents and briefs are in English.
- Report outcomes honestly: what you saw, what you did not check, what is still wrong. Never call a video good before looking at its frames.
- Never open a video or picture on the Mac by yourself. Give the path; open it only when asked.

**Before changing anything**
- Report first: cause, proposed fix, decision needed. No code change without the owner's yes.
- Exception: a plain code bug (a crash, a check that misfires) may be fixed at once. Its deploy still needs a yes.
- No hand fixes of content shots in a video. Fix general faults in code, then make the video again through the pipeline.
- **Act automatically when permitted (`AGENTS.md`, "Operating autonomy & narration self-fix"):** Once the owner asks for a video or export, execute all allowed pipeline operations without stopping to ask — including allowed gates, `scorecard.make`, mechanical/program-card `bti ops` fixes, and isolated narration sentence fixes (both on single-sentence warnings and during the mandatory post-narration human-naturalness read-through before `voice`) — and report every change at the end. Still stop and ask for code changes (outside plain bugs), deploys, `paid` actions, unallowed gates, `picture_mismatch`, and real content-shot `head_cut_views`.
- Every deploy needs a yes that names the deploy. "Do everything" does not count.

**Who does what**
- The main agent analyses, writes briefs, reviews and merges. It does not write product code.
- Code goes to Codex workers (section 8). Web research goes to `agy` workers.
- Only an agent running as **Fable** writes `prompts/`, `skills/*/*.template.md` and skill text. Workers never touch them. If you are another model,
  say so and wait. After a prompt change, read all prompts again for two rules on one thing, stale numbers, and examples taken from the painting being fixed.

**Never**
- Read or print `.env`, keys or environment values.
- Start an action of kind `paid`, or send the actor `human`.
- `rm -rf`, `git clean`, a bare `git stash`, `git reset --hard`. Delete only files you made, one exact path at a time.
- `git clean` on the server, or anything on its port 8550 (another app).
- Put personal details of the owner into requests to outside services. The repository is public: the same holds for commits and documents.

**Content**
- Choose paintings fit for YouTube: no nudity, no gore. Copyright of pictures does not stop a video.
- The model for narration is the YouTube channel `@inspiraggio`: plain, straight, logical, with evidence before the verdict.

## 3. Start of a session

```
pgrep -f "8561:127.0.0.1:8560" || ssh -f -N -L 8561:127.0.0.1:8560 winbox-cmd
curl -s http://localhost:8561/api/health
git status --short; git log --oneline -5; git worktree list | tail -5
export BTI_URL=http://localhost:8561
tools/bti status
```

Two ways to call the command; both reach the same app:

```
BTI_URL=http://localhost:8561 tools/bti --actor agent:<model id> status <project>
ssh winbox-cmd 'cd /d D:\code\behind-the-image && .venv\Scripts\python -m bti.cli --actor agent:<model id> status <project>'
```

`<model id>` is your own model, for example `claude-opus-5-5`. It goes into the change log and the approvals.
When nothing answers, see section 10.

## 4. Make one video, from nothing to the report

**4.1 Choose the painting.** The owner names it or a queue does (`docs/PAINTINGS.md`). Find its key:
`curl -s "http://localhost:8561/api/library/artworks?q=<word>"`. Look at `words` (how much book text) and `n_conflicts`. A thin text gives a thin video: say so.
When the books are not enough, propose web research (`bti research`); it costs credits and needs the owner's yes.

**4.2 Create the project.**

```
curl -s -X POST http://localhost:8561/api/library/projects -H 'Content-Type: application/json' \
     -d '{"artwork_key": "<key>", "slug": "<project-name>"}'
```

Use a new name for a new version (`eligius-v3`). Two projects of one painting share `output\<key>\`: the last one to write owns that folder.

**4.3 Check that it may run by itself.** `GET /api/projects/<p>/auto` should show `enabled: true`, the five gates `true`, `spend.model` and `spend.machine_time` `true`, `paid` `false`.
New projects get this from the owner's default. If it is off, ask the owner; do not turn it on yourself.

**4.4 Choose the models.** `GET /api/projects/<p>/agent` shows the model of each step under `effective`, `GET /api/agents` the choices.
To change one, send the current `rev`:

```
curl -s -X PUT http://localhost:8561/api/projects/<p>/agent -H 'Content-Type: application/json' \
     -d '{"base_rev": "<rev>", "agent": null, "steps": {"script": "opusmed", "narration_judge": "sollow"}}'
```

| step | used for the last video | why |
|---|---|---|
| `script` | `opusmed` (Opus 5.5 Medium) | GPT-6.2-Sol Medium wrote 847 words (5.9 minutes), Opus 1,346 (about 9) |
| `narration_judge` | `sollow` | the repo default is still `opuslow` |
| `picks`, `storyboard`, `music` | `solmed` (machine default) | the owner asked for Codex in place of Opus |
| `review` | `neonhigh` (Gemini 4 Neon High) | step default |
| `ending_card` | `sonnet` | step default |

`steps` is the whole map of overrides: send the ones you want to keep too. Read the answer to confirm.

**4.5 Start the run.**

```
ssh winbox-cmd 'cd /d D:\code\behind-the-image && .venv\Scripts\python -m bti.cli --actor agent:<model id> --json run <p> --yes-cost'
```

It prints a `job_id`. Add `--yes-cost` only because the owner asked for this video. The job lives on the server; your ssh may close.

**4.6 Watch it.** `curl -s http://localhost:8561/api/longjobs/<job_id>` gives `state` and, at the end, `result.reason`, `result.sentence` and `result.leftovers`.
The steps are in `GET /api/projects/<p>/auto/runs`. The voice takes about an hour, the export about 25 minutes, so poll every 5 to 10 minutes in the background and only speak when something changed.

**4.7 Check at three moments.** Do not wait for the end: a fault found early saves two hours.

| when | look at | stop and act when |
|---|---|---|
| the narration is written | the text (`GET /api/projects/<p>/narration`), the word count, the warnings, and the mandatory naturalness read-through (`AGENTS.md`) | fewer than about 1,200 words; the question is not answered; a claim no source holds; or isolated awkward/nonsensical sentences (auto-fix via `bti ops` before `voice` and report old -> new at the end) |
| the main painting is chosen | OPEN the picture: `assets[main_asset].file` in `GET /api/projects/<p>/picks` | it is a crop, a detail, a copy or has a frame. `whole_unverified` means nobody has compared it: compare it with the museum's picture yourself |
| the video is exported | section 6 | section 6 |

To stop a run: `bti job <job_id> --cancel`. To set the right main picture: `bti do <p> picks.main_set --set "file=File:<name on Wikimedia Commons>.jpg"`, look at it, then start the run again.
It continues where it stopped.

## 5. When a run stops

Read `result.reason` and `result.sentence`, then `bti status <p>`.

| reason | what to do |
|---|---|
| `quality_warning` at the narration, ONE sentence | fix that sentence, see below, start the run again, tell the owner the old and the new words |
| `quality_warning`, more than two sentences, or too short | have the model write it again (perhaps another model for `script`); ask the owner |
| main painting is partial | 4.7, `picks.main_set` |
| `picture_mismatch` or `head_cut_views` after the repair round | do not accept it yourself. Show the owner the shot and its cause |
| `gate_not_allowed`, `spend_not_allowed`, `auto_not_enabled` | the owner decides |
| `action_failed`, `job_failed` | read the job's `error_code` and the run record; a quota or sign-in error goes to the owner, a crash to a Codex worker |
| `busy_elsewhere`, exit 5 | another job runs: wait for it |

One sentence: write `ops.json` with a `replace_text` operation (`bti schema ops narration` shows the form), try it with `--dry-run`, then
`bti ops <p> narration --file ops.json --note "<why>"`. Keep the meaning and the facts; add nothing. Add `set_facts` when the new words no longer tell a cited fact.

## 6. Judge the finished video

The checks of the app miss things. The last video passed `head_cut_views` with 0 while five views cut heads. So always look.

**6.1 Bring it to the Mac** (this is the owner's mandatory folder rule; `fetch_video.sh` puts the file one level too high):

```
K=<artwork key>
BASE="$HOME/Desktop/Claude Render/$K"
mkdir -p "$BASE/deploy/thumbnail" "$BASE/deploy/short" "$BASE/versions"
# Move any previous deployable main MP4 out of deploy/ into versions/ first
mv "$BASE/deploy/"*.mp4 "$BASE/versions/" 2>/dev/null || true
scp "winbox-cmd:D:/code/behind-the-image/output/$K/final.mp4" "$BASE/deploy/$K-v<n>.mp4"
scp "winbox-cmd:D:/code/behind-the-image/output/$K/2_script/title.md" "$BASE/deploy/title.md" 2>/dev/null || true
scp "winbox-cmd:D:/code/behind-the-image/output/$K/6_export/description.txt" "$BASE/deploy/description.txt" 2>/dev/null || true
scp "winbox-cmd:D:/code/behind-the-image/output/$K/6_export/chapters.txt" "$BASE/deploy/chapters.txt" 2>/dev/null || true
```

Save the narration log in `$BASE/versions/narration-v<n>.md`, place thumbnail prompts/images in `$BASE/deploy/thumbnail/`, and copy the finished Short (`short.mp4` + `short.txt`) into `$BASE/deploy/short/` (archiving any older Short into `$BASE/versions/` first). Never touch `~/Desktop/Claude Render/next20/`.

**6.2 Make contact sheets**, a frame every 3 seconds with its time, in your scratch folder, and look at every sheet:

```
ffmpeg -i video.mp4 -vf "fps=1/3,scale=480:-1,tile=6x8:padding=4" -q:v 4 sheet%d.jpg
```

Read left to right, top to bottom. One sheet holds 48 frames, 144 seconds: cell n of sheet s (both from 1) is at about 144 x (s - 1) + 3 x (n - 1) seconds.
The ffmpeg of this Mac has no `drawtext`, so the time is not printed on the frames. To check a moment closely: `ffmpeg -ss <seconds> -i video.mp4 -frames:v 1 f.jpg`.

**6.3 What to look for**
- The whole painting from the first second, and it is the right, uncropped picture.
- The channel card with "Raking Light", the title and the painter.
- Each picture shows what its line talks about. People are shown by face or figure, with the whole head.
- Nothing blown up until it is a blur; no large area of plain cloth or wall.
- The same view, or the same borrowed picture, not again and again. No still view much longer than 18 seconds.
- No picture of the painting itself presented as another work. No modern photo for an old event when the line is about the past.
- No watermark, no pointless counter, no card over a face, no pointer away from its thing.
- The close is ONE view of the subject filling the screen, lit, not the whole painting and not a minor object.

**6.4 The project's own leftovers:** `GET /api/projects/<p>/export`, `review_leftovers.items`. Not from the shared output folder: it may belong to another project.

**6.5 Record it** in `docs/owner/VIDEO_RECORD.md`, a new section at the end in the form of the entries before: what went in (commit, models), words, length, path, leftovers,
good, faults with times, titles, `Owner comments: none yet`. Later add every comment of the owner in their own words. Commit it.

**6.6 Report to the owner**, in Vietnamese: the verdict in the first sentence, path and length, what is good, serious faults with time and cause, smaller faults, proposed general
fixes, three titles with your recommendation, and one clear question. Say what you did not check (the sound, for example).

**6.7 Title and thumbnail.** The owner chooses one of the titles. Then `bti do <p> title.choose` and `thumbnail.prompt`; give the owner the prompt to paste into ChatGPT. The pipeline does not draw the thumbnail.

## 7. From a fault to a general fix

1. Find the cause in data and code, not by guessing: the shot in the storyboard, its moment in `visual.json`, the region in `picks.json`, then the rule that let it pass.
2. Ask "which rule, true for every painting, would have prevented this?" A fix for one painting is refused by the owner.
3. Report cause and fix, get the yes.
4. A feature: a numbered brief in `~/Desktop/prompt/`, with an audit of overlap with existing rules. A fix: a task file for a worker.
5. Review, merge, test, ask for the deploy, then make the video again. When only pictures were wrong, keep the narration and the voice.

Old rules pile up and collide: per-complaint rules made earlier remakes messy. Prefer changing a rule to adding one.

## 8. Code workers

One worker, one worktree, one branch:

```
git worktree add -b fix/<name> .worktrees/<name> main
mkdir -p .worktrees/<name>/.scratch/task        # write TASK.md there
cd .worktrees/<name> && codex exec --dangerously-bypass-approvals-and-sandbox -m gpt-6.2-sol -c model_reasoning_effort=medium \
  --cd "$PWD" --output-last-message .scratch/task/last.md \
  "Read .scratch/task/TASK.md in this folder and do it exactly. It is your whole task." < /dev/null > .scratch/task/codex.log 2>&1
```

Run it in the background. `< /dev/null` matters: without it the worker may wait for input.
The owner sees workers in the Herdr window when they start with `hc run --bg --name <name> --cwd <dir> codex ...`; that fails when macOS denies Herdr the Documents folder (section 10).

**A task file holds:** the goal in the owner's terms; what was seen, with times, shot ids and numbers; the files to read first; the wanted behaviour; what must not get worse; the proof to
deliver (sheets before and after, looked at, shot by shot); the tests; and these rules, every time:
- Delete nothing outside your worktree, and inside it only files you created. No `rm -rf`, `git clean`, `git stash`, `git reset --hard`. Do not touch the server.
- Do not touch `prompts/` or `skills/`; put the wording you need into the report.
- No name of a painting, person or region in the code.
- No model call, no paid call, no reading of `.env`.
- Small commits on the branch, no push, no merge. Write `.scratch/task/REPORT.md`.

Copy real project data for the worker (`storyboard.json`, `visual.json`, `picks.json`, `timing.json`, `project.json`, the main picture) with `scp` into its `.scratch/task/data/`.
Give at least two OTHER finished projects beside the faulty one: that is how a fix that harms other videos is found.

**Sheets can mislead.** `tools/settled_view_sheet.py` draws only the camera frame. A shot with a layout (`X-LAY-02`: the small painting beside a magnified piece) looks there like a
cut head although the video is right. Render the real frame before you call it a fault.

**Review.** A worker's "all passed" is a claim. Read the diff, and look at the sheets of every project yourself. Ask what the proof was made with: data the worker marked by hand
proves the code, not the pipeline. When something got worse, write `TASK2.md` with measured examples and send it back; do not merge "mostly good".

**Merge and test.** In the main checkout: `git merge --no-ff fix/<name>`, then the touched folders only, one at a time:
`.venv/bin/python -m pytest -q -p no:cacheprovider tests/<folder>`. Compare failing ids with the run before the change. Known old failures on `main` (2026-12-15): picks 3, media 2, script 1, draft 2, cli 7, state 7, engine 13.
In a worktree many more fail because data ignored by git is missing. After a command or action changed, run `python -m bti.cli.docgen`. Then remove the worktree (`git worktree remove`) and the branch.

## 9. Deploy

Only with a yes that names the deploy, and with no job running on the server.

```
git push origin main
BTI_SSH_HOST=winbox-cmd tools/deploy/git_deploy.sh --check
BTI_SSH_HOST=winbox-cmd tools/deploy/git_deploy.sh --restart
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8561/
```

Expect `UPDATE DONE` and `200`. Run it from the main checkout on `main` with no uncommitted tracked file. Never use `deploy_windows.sh`. Never force while a job runs. Details: `docs/WINDOWS.md`.

## 10. When something is broken

| sign | cause and action |
|---|---|
| `bti` exit 6, port 8561 dead | the tunnel dropped: start it again (section 3) |
| ssh times out | the server is off (it loses power often) or Tailscale is down on the Mac (`tailscale status`). Wait a few minutes, then tell the owner; only they can switch it on |
| ssh works, no app on 8560 | it booted without the app: `ssh winbox-cmd "schtasks /run /tn bti-editor"`, then check `/api/health`. An interrupted job is started again with the same `run` |
| `Operation not permitted` in `~/Documents` | macOS privacy permission of the program that hosts the session. Only the owner can give it back: System Settings, Privacy & Security, Full Disk Access and Files and Folders; then restart that program. Do not move the work elsewhere to get round it |
| a background worker "finished" at once, or its output is unreadable | check `last.md`, the git log and the report before you believe it |
| `Individual quota reached` from `agy` | the Gemini or the Claude pool is used up. The reset time it prints is not reliable: tell the owner and propose another model for the step |
| `claude_auth`, `codex_auth`, `agy_auth` | a sign-in on the server: the owner does it |
| `stale_revision`, exit 5 | the document changed: read it again, send again |
| `undo_conflict` | something later depends on the batch: set the right value with a new operation |
| a picture replaced but still used | the old asset stays in the project's pool: check the pool after replacing a main picture |

## 11. Habits that paid off

- Open the main painting as soon as it is chosen. Twice a whole video was made on a cropped picture.
- Test a fix on the failing case itself, on live data, before the deploy. A fix that was only unit-tested failed on the next run.
- Read a project's own findings before calling it clean, and look at frames before calling a check right.
- Two or three rounds with a worker are normal. The first round often fixes the fault by making something else worse.
- When the owner is brief ("yes", "1", "do it"), say in one line how you understood it before a step that is hard to undo.
- When you stop, say what runs, what waits for the owner, and the next step.

## 12. State on 2026-12-16

- `main` is the only branch, on the Mac, on GitHub and on the server. The server runs `3481dff`; later commits on `main` change documents only.
- **Last video:** `eligius-v3` (St. Eligius, Petrus Christus), exported, 8:37, NOT good enough: heads cut, a ring blown up to a blur, the old crop used as a borrowed picture,
  a close of 40 s on the whole painting. See the last entry of the video record.
- **Fixed and deployed, not yet tried with a real model run:** whole heads, no blurred blow-ups, the painting never its own borrowed picture, the close on the subject, and the
  plan declares every head (`heads`, brief 3). Tasks, reports and sheets: `.scratch/eligius-views/`, `.scratch/heads-list/` on the Mac.
- **Next, in order:**
  1. Wait for the owner's go: on 2026-12-16 they said "no render video".
  2. Then plan the pictures of `eligius-v3` again and check that `heads` in its `visual.json` lists all three people, hat and veil inside each box. If one is missing, report it; do not add it by hand.
  3. Section H of `~/Desktop/prompt/3.md` has the details.
  4. Make the pictures of `eligius-v3` again (keep narration and voice), then of `fortune-teller-v2` (needs the owner's go), then Tintoretto's St Mark from nothing.
- **Open questions to the owner:** should a run stop when the main painting is `whole_unverified` (recommended: yes)? Titles for St. Eligius, Arnolfini v7 and The Fortune Teller v2?
  Should the narration judge be `sollow` for all projects? Two paintings at once on the server?
- **Smaller faults known and not assigned:** modern photos for old events, objects of the wrong date, watermarks on borrowed pictures, pointless counters ("Men 2").
- **Never tried for real:** `bti research` (built and deployed, no real run yet).
- Finished projects on the server: `arnolfini-v7`, `fortune-teller-v2`, `eligius-v3`, and older Arnolfini versions. Do not delete anything without a yes.

Keep this section current: whoever ends a work session rewrites it.

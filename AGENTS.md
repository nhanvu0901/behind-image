# AGENTS.md: operating a project of Behind the Image

**This file is for an agent that OPERATES a project** of this app (Claude Code, Codex or Antigravity in a terminal), step by step, without clicking
a web page. If you are changing this repository's code instead, read the developer documents: `docs/AGENT_API.md` (the HTTP API), `docs/OPS.md`
(the typed operations), `docs/APP_GUIDE.md` (the six steps for the owner, in Vietnamese), `docs/WINDOWS.md` (the server) and `docs/design/`.

**Taking over as the main agent?** Read `docs/HANDOVER.md` next: the owner's rules, a whole video from start to report, what to do when a run stops,
how to judge a video, code workers, the deploy, and the current state.

The app turns an art book into a long video about one painting. It runs on a server; you talk to it with one command, `bti`, which speaks the app's
HTTP API and answers in plain text (or JSON with `--json`). The owner reads Vietnamese; the page and the labels the app returns are Vietnamese,
the command's own words are English.

## The pipeline in six steps

| # | step (`bti status`) | what it makes | gate before the next | skill |
|---|---|---|---|---|
| 1 | `artwork` | the painting and the book sources of the project (chosen in the library by the owner) | | |
| 2 | `script` | the outline, then the narration (a model writes, you check), then the video's title (an agent writes it from the narration) | `outline`, then `narration` | `skills/script/SKILL.md`, `skills/title/SKILL.md` |
| 3 | `voice` | the narration read aloud and timed word by word (about an hour of machine time) | | `skills/voice/SKILL.md` |
| 4 | `picks` | the main painting, its regions, and the pictures for each line of the narration | `picks` | `skills/picks/SKILL.md` |
| 5 | `edit` | the storyboard: a draft by a model, then typed operations | `storyboard` | `skills/storyboard/SKILL.md` |
| 6 | `export` | the finished video, its description and chapters (about 25 minutes of machine time) | | `skills/export/SKILL.md` |

Steps 3 and 4 open together once the narration is approved. `bti doc <step>` prints a step's skill document (`bti doc` alone prints this file). The title is not a gate: nobody approves it (`title.generate` writes it, `title.set` sets your own, at any time). The export page offers the first three candidates as YouTube titles. Record the owner's choice with `title.choose`, then use `thumbnail.prompt` for the text the owner can paste into an image model.

## Start here

- `bti status` lists the projects; `bti status <project>` says where the project stands, what blocks it, what can be done now (with the action ids), the jobs running, and the one command to run next.

Read the last line, `next: ...`, and run it. It is the first action that is ready and moves the project forward; when a job is running it is
`bti job <id> --wait`; when only the owner can go on it says so and names the gate or the spend. After every command run `bti status <project>` again.
`bti` talks to `BTI_URL` (default `http://127.0.0.1:8560`); `--actor NAME` (or `BTI_ACTOR`) names you in the change log and in every approval you make.

## The rules

1. **Change data only through actions and operations.** Never edit a file of a project (`projects/<project>/...`), never write to the app's folders: the app checks every
   change, keeps a change log and can undo it. An action is what `bti status` lists under `can do now`; an operation is a small typed change sent with `bti ops` (see `bti schema ops <document>`).
   To READ a document (the outline, the narration, the picks, the storyboard) use its GET route (`GET /api/projects/{pid}/narration`, `docs/AGENT_API.md`): `bti` prints no documents.
2. **Gates belong to the owner unless the owner allowed you.** By default every gate (`outline`, `narration`, `picks`, `storyboard`) is approved by the owner on the page. When the owner turned
   automatic running on for a project and allowed a gate, `bti approve <project> <gate>` works for that gate; otherwise it exits 3. Never send the actor `human` and never look for another way to approve: stop and tell the owner which gate waits. `bti status` shows `automatic running` and who approved each gate.
3. **Costs are marked, and you confirm only what the owner allowed.** An action with a cost runs only with `--yes-cost`, and only if the owner allowed
   that kind of spending. The owner starts actions of kind `paid` on the page. The web-search switch authorizes the web credits shown in the relevant model actions' cost lines. Add `--yes-cost` only when the owner asked for this work.
4. **Never start a second long job on a project.** A voice, a draft, an export, a picture search or the agent's choice of pictures is one job; wait for it (`bti job <id> --wait`, or `--wait` on the action) before anything of the same kind. The agent's choice of pictures (`picks.auto`), a request-box turn (`picks.edit`, `draft.edit`), a draft (`draft.start`) and the video's title (`title.generate`) hold the one agent run of the project and also run one at a time.
   An action that waits only for a running job is not an error: exit 5.
5. **Read the refusal.** Every error says `code`, `detail`, `fix` and `retry`; do what `fix` says. A refused batch of operations wrote nothing. A stale revision means someone changed the
   document: run the command again (the command reads the current revision itself).
6. **Do not guess content.** Names, dates, places, figures and relations come only from the narration and the project's sources; leave an item out when you are unsure. Never put the narration on screen as text.

## The commands

<!-- BEGIN GENERATED: commands -->
| command | what it does |
|---|---|
| `bti status [project]` | Where a project stands, its visual or legacy pipeline, what blocks it, what can be done now and the next command (no project: the list of projects). |
| `bti do <project> <action id> [--body FILE \| --set key=value ...] [--wait] [--yes-cost]` | Call one action of the state answer. An action that is not ready is refused with its needs; one that costs runs only with --yes-cost. |
| `bti approve <project> <gate>` | Approve outline, narration, picks, storyboard or leftovers; refused (exit 3) when the owner did not allow an agent to approve it. |
| `bti ops <project> picks\|storyboard\|narration --file ops.json [--dry-run] [--note TEXT]` | Send a batch of typed operations (the command reads the current revision itself) and print the changes. |
| `bti run <project> [--until STEP] [--max-steps N] [--wait] [--yes-cost]` | Run the project by itself (automatic running, a long job): take the first allowed action that moves it forward, over and over, until it is exported or a reason stops it (a gate or a cost the owner did not allow, a warning, a failure, nothing left to do); it follows the project's visual or legacy pipeline and writes every step in the run log. |
| `bti output <project> [--clean]` | Fill (or refill) the project's folder output/<artwork key>/ (the video, the readable documents, the log) from the project as it stands; --clean also removes the working folder's caches when the export stands. |
| `bti job <id> [--wait] [--cancel]` | Look at a long job, follow it to its end, or stop it. |
| `bti undo <project> <batch>` | Undo one batch of operations. |
| `bti changes <project> [picks\|storyboard\|narration]` | The change log of the project, newest batch first. |
| `bti schema ops picks\|storyboard\|narration` | The operations of a document with their schemas and examples. |
| `bti research start --title T --painter P [--year Y] [--museum M] [--picture URL] [--artwork KEY] [--note TEXT] --yes-cost [--wait] \| list [--status S] \| show ID \| text ID [--draft] \| accept ID \| reject ID [--why TEXT] \| rerun ID --from PASS [--note TEXT] --yes-cost [--wait] \| cancel ID` | Research a painting on the web into the library (a paid long job of the library: You.com and two model sessions), follow it, then accept or reject its text. A run this command (an agent or a terminal) started may be accepted by it; a run started on the page only by the owner. |
| `bti doc [step]` | Print the skill document of a step (script, title, voice, picks, storyboard, music, export); without a step, AGENTS.md. |

A new project uses `visual`; existing projects without a setting use `legacy`. `bti status <project>` shows the path. Set it with `bti do <project> pipeline.set --set pipeline=visual` or `--set pipeline=legacy`; the action supplies the current revision. The visual path plans `visual.json`, approves picks, composes and reviews the storyboard, makes a scorecard, chooses music and exports. The legacy path uses `picks.auto`, `draft.start` and `storyboard.review` before music and export.

`bti status <project>` also shows the video kind. Set an override with `bti do <project> kind.set --set kind=case`. Without an override the library's artwork classification supplies the kind, with `reading` as the fallback.

Options of every command (before or after the sub-command):

| option | meaning |
|---|---|
| `--json` | Print the server's JSON (or one JSON object of the command's own on an error) instead of text; the progress lines of `--wait` then go to stderr. |
| `--actor NAME` | Who is calling, sent wherever the API takes an actor: `cli:NAME` (default `cli:bti`, or `BTI_ACTOR`); `agent:<model id>` is kept as it is; `human` is refused. |
| `--url URL` | The app's address (default `BTI_URL`, else http://127.0.0.1:8560). |
| `--timeout SECONDS` | How long one request may take (default 60). |
<!-- END GENERATED: commands -->

## Exit codes

<!-- BEGIN GENERATED: exit_codes -->
| exit code | name | meaning | what to do |
|---|---|---|---|
| 0 | `done` | The command did what it was asked. | Go on with the next command. |
| 2 | `usage` | The command was typed wrong (an unknown sub-command, a missing argument, an action id that does not exist). Nothing was sent. | Read the message and the usage line, then type the command again. |
| 3 | `person_needed` | A person is needed: a gate the agent may not approve, a cost that is not confirmed (`--yes-cost`) or not allowed, a spend of money, a sign-in on the server. | Stop and tell the owner what the line says; do not try another way round. |
| 4 | `refused` | The data was refused (HTTP 4xx, or a job that failed): the server's `code`, `fix` and `fields` are printed. | Do what `fix` says, then send the command again. |
| 5 | `busy` | Busy: a job of the same kind is running, a revision is stale, or the service is not answering right now. | Wait (`bti job <id> --wait`), read the document again, then send the command again. |
| 6 | `unreachable` | The app cannot be reached (nothing listens at `BTI_URL`, the connection broke, or the answer was not the app's). | Check that the app runs and that `BTI_URL` is right; do not retry in a loop. |
<!-- END GENERATED: exit_codes -->

How the server's answer becomes an exit code (one table, in `bti/cli/exitcodes.py`):

<!-- BEGIN GENERATED: exit_mapping -->
| rule (the first that matches wins) | exit code |
|---|---|
| any 2xx answer | 0 (`done`) |
| status 401 or 403, or a `code` of `gate_needs_human`, `auto_needs_human`, `spend_needs_human`, `auto_not_enabled`, `confirm_required`, `agy_auth`, `claude_auth`, `codex_auth`, `claude_outdated`, `real_models_off`, `review_leftovers_need_owner`, `automatic_export_blocked`, `web_off`, `web_no_key`, `spend_cap`, `research_nudity` | 3 (`person_needed`) |
| a stale revision (`code` `stale` or `stale_revision`) | 5 (`busy`) |
| `retry` is `later` (a job is busy, a service is not answering, a quota opens later), whatever the status | 5 (`busy`) |
| any other answer with a status of 400 or more (`retry` is `after_fix` or `no`) | 4 (`refused`) |
| no answer, a broken connection, a time-out, or an answer that is not JSON | 6 (`unreachable`) |

A job that ends (`bti do ... --wait`, `bti job ... --wait`) maps like this: `done` is 0; `cancelled` and `interrupted` are 5; `error` goes by the job's `error_code` through the same rules (a code in the person list is 3, a code whose `retry` is `later` is 5, any other is 4); a script job has an `error_kind` instead: `auth` 3, `blocked` 4, `config` 4, `conflict` 4, `parse` 4, `validation` 4, `empty` 5, `http` 5, `rate_limit` 5, `timeout` 5.
<!-- END GENERATED: exit_mapping -->

## The gates

<!-- BEGIN GENERATED: gates -->
| gate | action id | route | what follows it | who approves it |
|---|---|---|---|---|
| `outline` | `outline.approve` | `POST /api/projects/{pid}/outline/approve` | writing the narration (a few minutes of a model) | the owner on the page; an agent only when the owner turned automatic running on for the project and allowed this gate (`auto` of `bti status`) |
| `narration` | `narration.approve` | `POST /api/projects/{pid}/narration/approve` | the voice (about an hour of machine time) | the owner on the page; an agent only when the owner turned automatic running on for the project and allowed this gate (`auto` of `bti status`) |
| `picks` | `picks.approve` | `POST /api/projects/{pid}/picks/approve` | the visual composer, or the legacy storyboard draft (about 20 minutes of a model) | the owner on the page; an agent only when the owner turned automatic running on for the project and allowed this gate (`auto` of `bti status`) |
| `storyboard` | `storyboard.approve` | `POST /api/projects/{pid}/approve` | the export (about 25 minutes of machine time) | the owner on the page; an agent only when the owner turned automatic running on for the project and allowed this gate (`auto` of `bti status`) |
| `leftovers` | `export.accept_leftovers` | `POST /api/projects/{pid}/export/accept-leftovers` | export with the remaining review findings | The owner on the page. Automatic runs accept eligible findings by default when enabled. A separate agent approval needs explicit permission. |
<!-- END GENERATED: gates -->

## Running by itself

At the picks gate, a confirmed crop of the main painting stops the run. `picks.main_auto` compares the painted area with references from the work's Wikidata item, article, or museum. When those references are unavailable, it checks the existing metadata and marks the image `whole_unverified`. This warning lets the run continue. `picks.main_set` also reports the comparison and saves the owner's choice.

The automatic run accepts eligible review leftovers as `agent:auto` by default. The owner can turn off **Xuất dù còn điểm chưa sửa** on the page. A separate `bti approve <project> leftovers` needs explicit permission. A partial main image, a picture that contradicts the narration (`picture_mismatch`), or a head cut by the frame (`head_cut_views`) requires the owner before export. The review gets one additional repair round restricted to mismatched pictures. If a borrowed picture contradicts the narration, the repair may use the view of the painting in its `else` clause. Any remaining blockers appear in the run's `issues` with their times and reasons. The owner can accept the findings and export manually on the page. After export, tell the owner the count and findings printed by `bti run --wait`, using the run log for the full list. If the result names another project as owner of the painting's output folder, report the list from the run log.

When the owner asks for the whole run and has turned automatic running on, `bti run <project> --yes-cost --wait` takes the first allowed action that moves the project forward, over and over, until the video is exported, and stops with a reason. It approves a gate only where the owner allowed it (as `agent:auto`), checks the warnings before each gate, and writes every step to the run log. It uses the web-search credits the owner enabled and logs the number of searches reported by each job. At the pictures gate a flagged picture (`asset_flag`) never stops it (copyright is not a blocker; the count goes into the log) and lines with no picture (`beat_no_pick`) stop it only when they are more than a quarter of the narration: up to a quarter it goes on, and the end of the run says how many lines have none. It takes `picks.auto` itself as one of its steps, and `picks.retry_missing` once after it (when a source refused the download of a picture the agent chose, `missing` says `import_limited`); while it runs, a hand-started `picks.auto`, `picks.edit` and `draft.edit` are refused (`agent_job_running`), and a job that is not its own stops it (`busy_elsewhere`). Exit 0: done. Exit 3: the owner is needed (`gate_not_allowed`, `spend_not_allowed`, `quality_warning`, `nothing_to_do`, `auto_not_enabled`). Exit 4: a step failed (`action_failed`, `job_failed`). Exit 5: cancelled or a limit; run it again to continue. Stop it with `bti job <id> --cancel`. The reasons and the quality bar are in `docs/AGENT_API.md`, section 9.

**Operating autonomy & narration self-fix:** Once the owner has asked for a pipeline goal (making, updating, or exporting a video), execute every allowed step and safe operational self-fix automatically without pausing to ask — including syncing indices, running `storyboard.compose`/`retime`/`scorecard.make`, approving allowed gates, fixing mechanical/program-card framing faults via `bti ops`, and continuing `bti run`. Stop and ask the owner only when human permission is required (repo code changes outside plain bugs, deploys, `paid` spend, unallowed gates, `picture_mismatch`, genuine content-shot `head_cut_views`, or broken chapters/structure). Specifically for narration: both right after `narration.generate` (before approving `narration` / starting `voice`, even with zero warnings) and when `bti run` stops at the narration gate on a 1–2 sentence warning, read the narration for any sentence that does not make sense, reads awkwardly, compresses into unnatural shorthand, or trips a single-line warning; fix isolated sentences automatically via `bti ops <project> narration` (`replace_text`, plus `set_facts` if a cited fact is dropped, keeping 100% of the exact meaning and source facts and adding nothing new), re-check `bti status <project>`, continue the run, and **report every change made (including every old → new sentence) to the owner at the end**. (If a whole chapter, the structure, the question, or the ending is broken, regenerate with the model or ask the owner.)

## Desktop export layout (Mac)

Whenever bringing an exported video or Short from the server (`output/<artwork key>/`) to the owner's Mac under `~/Desktop/Claude Render/<artwork key>/`, ALWAYS follow this exact two-folder layout (never dump files loosely into `<artwork key>/`, and never touch `~/Desktop/Claude Render/next20/`):

```text
~/Desktop/Claude Render/<artwork key>/
├── deploy/                 # Ready-to-upload YouTube package (ONLY the single latest deployable main video)
│   ├── <latest-main>.mp4   # Current deployable main video (move any older deploy/*.mp4 to versions/ first!)
│   ├── title.md            # From output/<artwork key>/2_script/title.md
│   ├── description.txt     # From output/<artwork key>/6_export/description.txt
│   ├── chapters.txt        # From output/<artwork key>/6_export/chapters.txt
│   ├── thumbnail/          # Thumbnail image(s) and thumbnail_prompt.md
│   └── short/              # Ready-to-upload Short (short.mp4 + short.txt; move older shorts to versions/)
└── versions/               # All previous main-video renders, narration-v<n>.md logs, and old short drafts
```

Rules when exporting a new version of any painting:
1. Create `deploy/`, `deploy/thumbnail/`, `deploy/short/`, and `versions/` if missing.
2. Before placing a newly exported main `.mp4` into `deploy/`, move any existing `.mp4` in `deploy/` into `versions/` so `deploy/` always holds exactly ONE deployable main video.
3. Refresh `deploy/title.md`, `deploy/description.txt`, and `deploy/chapters.txt` from the server's `output/<artwork key>/` whenever present; save `narration-v<n>.md` in `versions/`.
4. When a new Short finishes, move any previous `deploy/short/short.mp4` + `short.txt` into `versions/` (with a versioned subfolder/name) and copy the new `output/<artwork key>/short.mp4` and `short.txt` into `deploy/short/`.

## Where to go on

One document per step, with its goal, what it needs and gives, every action and operation it uses (the action ids are listed there, generated from the code), a worked session with real output, what a good result is and the refusals you will meet:
`skills/script/SKILL.md`, `skills/title/SKILL.md`, `skills/voice/SKILL.md`, `skills/picks/SKILL.md`, `skills/storyboard/SKILL.md`, `skills/export/SKILL.md` (or `bti doc <step>`). The lists in this file and in those
documents are generated from the code and tested: when the app changes they change with it (`python -m bti.cli.docgen`).

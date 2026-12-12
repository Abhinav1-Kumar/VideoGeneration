# vidgen

Agent-based video generation. You describe a video; an LLM agent writes the **screenplay**: its shots, and the
characters, props and locations they use. Image models draw each character, prop and location, then the
storyboard keyframes; a video model turns each shot into a clip between its start and end frames; the clips are
joined into the final video. You review and steer it at four points: screenplay, designs, keyframes and the final
cut. A change to a finished video makes a new screenplay version and regenerates only what the change touches.

Docs: [FINAL_STATE](docs/FINAL_STATE.md) (the design: entities, pipeline, interfaces, evals) ·
[PROVIDERS](docs/PROVIDERS.md) · [PLAN](docs/PLAN.md) (historical)

Everything runs **on mocks by default** (mock LLM, mock image/video provider), so it works offline at no cost.

## Setup

Python 3.12+. With [uv](https://docs.astral.sh/uv/) (recommended):

```bash
uv sync                      # creates .venv from uv.lock
cp config.example.txt config.txt   # or rename it; then edit it
```

Or with plain pip:

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt      # the dependencies (ffmpeg included) and this project
cp config.example.txt config.txt
```

(With pip, drop the `uv run` prefix from the commands below.)

## Configuration: mock or real

All settings live in **`config.txt`** (KEY=VALUE lines, read from the folder you run commands in; environment
variables override it). `config.example.txt` lists and explains every common one. Keep API keys only in
`config.txt` and never commit it (it is in `.gitignore`).

Out of the box everything is **mocked**: offline, free, placeholder output. Going real is configuration only:

```text
# LLM agents (Screenwriter, Screenplay Editor, Keyframe Director, Motion Director, chat router)
VIDGEN_LLM_BACKEND=anthropic
ANTHROPIC_API_KEY=sk-ant-...        # or leave it out after `ant auth login`
# image and video models, through fal.ai
VIDGEN_PROVIDER_BACKEND=fal
FAL_KEY=...
# eval judges
VIDGEN_EVAL_JUDGE_BACKEND=anthropic
```

With fal, every catalog model except Runway Gen-4.5 and Wan 2.1 is available (`uv run vg models`); each project
picks its image and video model. Input frames are sent inline (base64), outputs are downloaded into `var/media/`,
and real clips are joined into an MP4 with ffmpeg (bundled through the `imageio-ffmpeg` package; one on your PATH
is used first). Costs shown are estimates from fal's list prices. The adapter is tested against a fake fal queue,
not yet against the live service: the first real run is its real test.

Another LLM vendor needs a small client class in `src/vidgen/llm/` (one `complete()` method); another image or
video vendor, a `Provider` in `src/vidgen/providers/adapters/` (`submit()` and `get_status()`).

If Claude Code warns that its own `/login` is expiring or has ended, run `/login` there before going on;
otherwise Claude Code can switch to the `ant auth login` sign-in without asking, which sends the conversation to
that Console organization and bills it.

## Command line

```bash
uv run vg login you@example.com
uv run vg new "A paper boat sails down a rainy street into a storm drain" --duration 24 --auto-approve
uv run vg show <video-id>
```

Without `--auto-approve` the run stops at each review:

```bash
uv run vg new "A cat watches the first snow of winter" --duration 12
uv run vg show <video-id>                            # the screenplay: shots, characters, props, locations
uv run vg edit-shot <shot-id> --description "…"        # optional, at the screenplay review
uv run vg edit-design character <id> --description "…"  # optional, at the screenplay or designs review
uv run vg changes <video-id> "Make the cat orange"     # redo the stage with your comment, or:
uv run vg approve <video-id>                         # repeat at each review
uv run vg regen-design prop <id> --note "…"           # designs review: redraw one image
uv run vg regen-keyframe <keyframe-id> --note "…"     # keyframes review: redraw one frame
uv run vg regen-clip <shot-id> --note "slower"        # final review: re-animate one shot
uv run vg report <run-id>                            # every agent call and generation, with cost
```

Changing a finished video makes a new screenplay version. The Screenplay Editor decides which shots, designs,
frames or clips the change touches, and only those are regenerated:

```bash
uv run vg change <video-id> "Make the lighthouse keeper's coat red"   # a design change
uv run vg change <video-id> "shot 2: the boat drifts slower"            # a shot
uv run vg change <video-id> "at 0:12 make it rain"                      # a moment of the video
uv run vg show <video-id>          # the plan and what it regenerates; the estimated cost is shown at the review
uv run vg approve <video-id>       # or: uv run vg cancel <run-id>
uv run vg versions <video-id>
uv run vg diff <video-id> --from 1 --to 2
```

`uv run vg --help` lists everything.

## Web app (chat)

```bash
uv run vidgen-web            # http://127.0.0.1:8000
```

Sign in with any email, create a project, click **+ New** and describe the video. Progress
appears in the chat, and each review shows a card where you can edit shots and designs, redo an image, frame or
clip, approve, or ask for changes. You can also just type: "looks good", "shot 2: …", "frame 1: make it night", "status".

The REST API is at `/api` (OpenAPI docs at `/docs`).

Sign-in here is a development placeholder: anyone can sign in as any email. Authentication and authorization
are not part of the core. The core takes the id of the acting user with every call and keeps each user's
projects separate; an application built on it decides who that user is and what they may do.

With the mock provider there is no real video: the final "video" is a JSON stand-in, and the final card plays
the storyboard frames on the shot timeline.

## Other settings

| Variable | Default | |
|---|---|---|
| `VIDGEN_DATABASE_URL` | `sqlite:///var/vidgen.db` | Postgres works too, see [Database](#database) |
| `VIDGEN_MEDIA_ROOT` | `var/media` | Where generated files are stored |
| `VIDGEN_LLM_MODEL` | `claude-opus-5-5` | Model of the agents |
| `VIDGEN_DEFAULT_IMAGE_MODEL` / `VIDGEN_DEFAULT_VIDEO_MODEL` | `nano-banana-pro` / `veo-3.1` | Projects can override these |
| `VIDGEN_MOCK_PROVIDER_LATENCY_S`, `VIDGEN_MOCK_PROVIDER_FAILURE_RATE` | `0`, `0` | Make the mock slow or flaky |
| `VIDGEN_MAX_GENERATION_ATTEMPTS` | `2` | Tries per image or clip when the provider fails |
| `VIDGEN_LOG_LEVEL` / `VIDGEN_LOG_FILE` | `DEBUG` / `var/logs/vidgen.log` | See [Logs](#logs) |
| `VIDGEN_WEB_PLUGINS` | `["vidgen_chat.web:plugin"]` | Web plugins to load |
| `VIDGEN_AUTO_CREATE_SCHEMA` | `true` | Create tables on startup; set `false` when using migrations |
| `VIDGEN_SESSION_SECRET` | dev value | **Change it** for anything beyond your own machine |

## Logs

`var/logs/vidgen.log` (timestamped) gets every step; the console shows the one-line version (web server) or only
warnings (`vg`, `vg-eval`). At `VIDGEN_LOG_LEVEL=DEBUG` (the default for now, for testing) the file also holds:

- every LLM call (agents, judges, chat router): the full fixed system prompt, the full user message with the
  input JSON, attached image labels, and the full output JSON, plus tokens, cost and latency;
- every image/video generation: subject, model, prompt, parameters, reference images, result file, cost;
- every pipeline event (stage started/completed, artifact ready, review requested/decided, …);
- every HTTP request: method, path, status, time, user, and its JSON body; a rejected (422) request logs why.

The same data is also in the database (`agent_runs`, `generations`, `domain_events`), so `vg report <run-id>`
works without the log. Set `VIDGEN_LOG_LEVEL=INFO` to drop the large JSON dumps.

## Evals

The eval framework (`src/vidgen_evals`, command `vg-eval`) is separate from the app: it makes its own videos from a
**test suite** of briefs, in its own workspace (`var/evals/<run>/`, own database and media), never touching your
videos, and scores what each agent produced with LLM judges. Its main use: know how good the current prompts and
models are, and whether a change made them better or worse.

### Test run

```bash
uv run vg-eval test                       # the `smoke` suite, current prompts and models, every judge
uv run vg-eval test --case lighthouse     # one case
uv run vg-eval test --suite consistency   # another suite
```

It prints the overall metrics, a **scorecard per agent** and a row per case, and writes the test log
**`var/evals/<run>/report.md`** (open it in any Markdown viewer; it links the produced images and videos):

1. Overall: quality score (the cumulative score), success rate, cost, time, length error, failures.
2. Scores by agent, each 0–10 with its parameters:

   | agent | parameters (judge scores) |
   |---|---|
   | Screenwriter | faithful to the request, shot sections complete, detailed enough to generate, coherence |
   | Design images (template prompt + image model) | each character/prop/location matches its description and looks the same in every frame; cast in shots matches the designs |
   | Keyframe Director (+ image model) | frames match their description and the designs, technical quality, storyboard continuity, frames show the shot as written |
   | Motion Director | the motion prompt fits the shot (judged as text) |
   | Video model, Screenplay Editor | not evaluated yet: no judge watches video; the suites have no change requests |

3. Per case, the whole flow from the user prompt to the final video, stage by stage: each agent's input and
   output JSON, each image/video prompt with its parameters and output file, the judges' scores and findings,
   and the event timeline. The agents' fixed system prompts are in the appendix.

`vg-eval report <run>` rewrites a run's report; `vg-eval show <run>` prints its scores again.

**With mocks the scores are placeholders** (mock judges score deterministically from hashes and checklists);
the report says so at the top. Set `VIDGEN_LLM_BACKEND=anthropic` and `VIDGEN_EVAL_JUDGE_BACKEND=anthropic` for
real scores, and budget for the judge calls (about one per shot, frame and design, plus a few per video).

### Growing the test suite

Suites are JSON files in `src/vidgen_evals/suites/` (or any path): add a case to `smoke.json`:

```json
{"id": "my-case", "brief": "What the user would type", "target_duration_s": 24,
 "render_settings": {"aspect_ratio": "9:16"}, "style_guide": {"visual_style": "…"}}
```

### Comparing prompts, models and settings

```bash
uv run vg-eval run smoke --config baseline --label base
uv run vg-eval run smoke --config fast-video --label fast       # or --set default_image_model=flux-2-pro
uv run vg-eval compare base fast                                # per metric: A, B, change, better/worse
uv run vg-eval gate base fast --max-cost-increase 25            # exit code 1 on regression (CI)
uv run vg-eval inspect base lighthouse                          # every judge finding for one video
```

Configurations (`src/vidgen_evals/configs/`) set `settings` (models, attempts, …), `render` (e.g. `video_model`)
and `prompts` (agent → prompt text or a `.md` file), to test a new prompt before adopting it. `--judge shot`
(repeatable) runs only some judges, `--judge none` only the static metrics.

## Database

By default everything is stored in SQLite at `var/vidgen.db` (core, chat and eval tables in one file) and generated
files under `var/media/`. For Postgres in Docker, see the steps at the top of `docker-compose.yml`
(`docker compose up -d`, then point `VIDGEN_DATABASE_URL` at it and run the migrations below).
Media files stay on the local disk either way.

## Database migrations

The core and the chat and eval plugins keep separate Alembic histories in the same database:

```bash
VIDGEN_AUTO_CREATE_SCHEMA=false
uv run alembic -n core upgrade head
uv run alembic -n chat upgrade head
uv run alembic -n evals upgrade head
# after changing models:
uv run alembic -n core revision --autogenerate -m "…"
```

`tests/test_migrations.py` fails if the models and migrations drift apart.

## Development

```bash
uv run pytest          # core, CLI, web + chat, evals, migrations
uv run lint-imports    # module boundaries: core ↛ plugins, plugins only use vidgen.app/config/llm/logs
uv run ruff check src tests migrations
```

Layout: `src/vidgen` is the core; `src/vidgen_cli`, `src/vidgen_web`, `src/vidgen_chat` and `src/vidgen_evals`
are interfaces and plugins on top of its public surface (`vidgen.app`). Details in [FINAL_STATE.md](docs/FINAL_STATE.md).

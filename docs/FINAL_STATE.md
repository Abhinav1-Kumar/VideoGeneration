# vidgen: Final State

The single design record for the system. The code must match this file; if one changes, the other changes
with it. Agreed on 11 December 2026.

## 1. The flow

```
User request (Brief)
  → Screenplay: the shots, plus the characters, props and locations they use
  → [review: screenplay]
  → an image for every character, prop and location
  → [review: designs]
  → keyframes: N+1 frames for N shots, each drawn with the designs it shows
  → [review: keyframes]
  → one clip per shot, made by the video model from its start and end frames
  → the clips joined into the final video
  → [review: final]
  → ready
```

**The screenplay is the source of truth.** Image prompts, keyframes, motion prompts, clips and evals are
all derived from it.

**A change to a finished video runs the same flow.** The user's words are stored as a new Brief. A new
screenplay version is made as a copy of the current one. The Screenplay Editor agent then decides which shots,
characters, props, locations, frames or clips must change, and changes only those. Everything left untouched
keeps its images and clips, so the later stages only generate what is missing. The first request and a
change differ in one place only: whether the screenplay stage calls the Screenwriter or the Screenplay Editor.

## 2. Entities

```
User ─< Project ─< Video ─< Brief
                       └─< Screenplay (version, parent) ─< Shot ─── location → Location
                                │                          ├─< ShotCharacter >── Character
                                │                          └─< ShotProp >─────── Prop
                                ├─< Character
                                ├─< Prop
                                ├─< Location
                                └─< Keyframe (position 0..N)
Logged per run: PipelineRun ─< AgentRun, Generation → MediaFile; DomainEvent (outbox)
```

Every table has `id` (uuid), `created_at` and `updated_at` unless noted.

| Table | Fields | Notes |
|---|---|---|
| **users** | auth_provider, auth_subject, email, display_name, status, last_login_at | |
| **projects** | owner_user_id, name, render_settings, style_guide, auto_approve, status | `auto_approve` passes every review automatically (used by evals). |
| **videos** | project_id, title, target_duration_s, current_screenplay_id | `current_screenplay_id` points to the finished version being shown. |
| **briefs** | video_id, text, created_by_user_id | Exactly what the user entered: the first request, and each change request. Nothing else. |
| **screenplays** | video_id, version, parent_id, brief_id, title, logline, synopsis, status, render_settings, change_plan, final_media_id, timeline | **One row per version of the video.** `parent_id` is the version a change started from. `brief_id` is the request that produced it. `change_plan` holds the Screenplay Editor's plan and the work it leaves to generate (changes only). `timeline` maps seconds to shots after assembly. |
| **shots** | screenplay_id, position, parent_id, label, description, camera, lighting, duration_s, transition_out, location_id, motion_prompt, clip_media_id | **Sections** of a shot: what happens (`description`), `camera`, `lighting`, its location, its characters and its props. A shot at `position` i starts at keyframe i and ends at keyframe i+1. |
| **shot_characters** | shot_id, character_id, note | Who is in the shot; `note` says what they do in it. |
| **shot_props** | shot_id, prop_id, note | Props in the shot; `note` says how each is used. |
| **characters** | screenplay_id, parent_id, key, name, description, attributes, image_prompt, image_media_id | |
| **props** | screenplay_id, parent_id, key, name, description, attributes, image_prompt, image_media_id | |
| **locations** | screenplay_id, parent_id, key, name, description, attributes, image_prompt, image_media_id | Keys are unique across the characters, props and locations of one screenplay. |
| **keyframes** | screenplay_id, position, parent_id, description, prompt, element_keys, image_media_id | Frame i ends shot i-1 and starts shot i; neighbouring shots share it. `element_keys` lists the characters, props and location visible in it. |
| **pipeline_runs** | project_id, video_id, screenplay_id, client_ref, status, current_stage, feedback, est_cost, actual_cost, error, started_by_user_id, finished_at | One run produces one screenplay version. `est_cost` is the estimated cost of what is still to be generated. `client_ref` is an opaque caller tag; chat uses `chat:<message id>`. |
| **agent_runs** | pipeline_run_id, agent, prompt_checksum, model, input, output, input_tokens, output_tokens, cost, latency_ms, error | Every LLM call. |
| **generations** | pipeline_run_id, subject_type, subject_id, kind, provider, model_id, prompt, params, input_media_ids, provider_job_id, status, output_media_id, cost, latency_ms, attempts, error | Every image or video model call. Its subject is a character, prop, location, keyframe or shot. |
| **media_files** | project_id, storage_uri, mime_type, size_bytes, checksum_sha256, width, height, duration_s, fps, has_audio | The files live in storage; this table only points to them. |
| **domain_events** | id (integer cursor), project_id, video_id, pipeline_run_id, client_ref, type, payload, created_at | Outbox that the CLI, chat and server-sent events read from. |

That makes 17 core tables. The chat plugin has its own tables (`chat_*`), and so does the eval plugin
(`eval_*`). Neither has foreign keys into the core tables.

**Versioning.** Video → Screenplay versions form the version pair.
- Inside a version, every shot, character, prop, location and keyframe row belongs to that version.
- `parent_id` points to the row it was copied or changed from, so each shot or character has its own history.
- A change copies the rows of the current version. Unchanged rows keep their image and clip ids, so nothing
  is generated twice.
- A finished version is never modified.

**Reviews** need no table. A screenplay version's `status` says which review is open:
`writing → screenplay_review → designing → design_review → keyframing → keyframe_review → animating →
assembling → final_review → ready`, plus `failed` and `cancelled`. The run waits as `waiting_for_human`.
- **Approve** moves the run to the next stage.
- **Request changes** stores the comment as that stage's feedback and runs the stage again. At the final
  review that stage is clips: every shot is re-animated with the comment, then re-assembled.
- The design and keyframe reviews only open when their stage made something new. In a change that touches
  only one clip, there is nothing new to review there. The screenplay and final reviews always open.

## 3. Pipeline

Five stages, run by a database-driven worker (`queued → running → waiting_for_human ↔ queued → succeeded |
failed | cancelled`):

| Stage | First request | Change | Review after |
|---|---|---|---|
| screenplay | **Screenwriter** writes the screenplay from the brief | **Screenplay Editor** edits the copied screenplay: shot edits, character / prop / location edits, frame redraws, clip redos | screenplay (shows the estimated cost of what will be generated) |
| designs | image for every character, prop and location without one | same | designs |
| keyframes | **Keyframe Director** describes frames that have no description, then frames without an image are drawn with the reference images of what they show | same | keyframes |
| clips | **Motion Director** writes missing motion prompts, then each shot without a clip is animated between its frames | same | — |
| assembly | clips joined (ffmpeg, or a JSON manifest under the mock provider) | same | final |

**What an edit clears** in a change, so that later stages regenerate it:
- **A shot's text:** its two keyframes, so both neighbouring shots lose their clips too, plus its motion prompt and clip.
- **A character, prop or location's design:** its image, then every shot that uses it (as above).
- **Redraw a frame:** that frame's image, and the clips of both shots that share it.
- **Redo a clip:** that shot's clip and motion prompt.

**One generation per item.** There are no candidates, no critic, no model fallback and no automatic quality
checks; quality is measured by the eval framework. A failed provider call is retried
`max_generation_attempts` times.

**Agents:** Screenwriter, Screenplay Editor, Keyframe Director, Motion Director.
- Their prompts are files in `vidgen/agents/prompts/`; every AgentRun records the prompt's checksum.
- Each agent has a deterministic mock, so everything runs offline.
- The LLM is Claude (`claude-opus-5-5`) or the mock.

## 4. Interfaces

- **CoreService** (`vidgen.app`) is the only way in. Every command takes the acting user and returns DTOs:
  - projects and videos;
  - `submit_brief` (the first request), `request_change` (a change to a finished video), `approve`, `request_changes`;
  - edits during reviews: `edit_shot` (screenplay review), `edit_character` / `edit_prop` / `edit_location`
    (screenplay or designs review);
  - redos during reviews: `regenerate_design` (designs), `regenerate_keyframe` (keyframes), `regenerate_clip`
    (final), each with an optional note;
  - `cancel_run`, `retry_run`;
  - queries: `get_screenplay`, `list_screenplays`, `diff_screenplays`, `run_report`, events and media.
- **CLI** `vg`: the same commands, driving the pipeline inline.
- **Web host** `vidgen-web`: dev sign-in, REST API (`/api`), media, event stream, background worker, plugin loading.
- **Chat plugin**: conversations, an intent router agent that maps a message to one core command, and review cards for the four reviews.

**Configuration**: `config.txt` (KEY=VALUE, template `config.example.txt`; environment variables override it).
Mock by default; `VIDGEN_LLM_BACKEND=anthropic` + `ANTHROPIC_API_KEY` makes the agents and the judges real, and
`VIDGEN_PROVIDER_BACKEND=fal` + `FAL_KEY` the image and video models (the fal adapter maps each catalog model to
its fal endpoint; Runway Gen-4.5 and Wan 2.1 are not served). Real clips are joined with ffmpeg, bundled by the
`imageio-ffmpeg` dependency; mock clips get a JSON stand-in. `requirements.txt` (exported from `uv.lock`) installs
with pip; `config.txt` is not committed, `config.example.txt` is.

**Authentication and authorization** are not part of the core: every command takes the acting user's id, and the
core keeps each user's projects separate. The interface built on the core decides who the user is and what they
may do; the web host's email sign-in is a development placeholder.

**Logging** (`vidgen.logs`, set up by the entry points): a timestamped file `var/logs/vidgen.log`. INFO: HTTP
requests, pipeline events, one line per LLM call and per generation. DEBUG (default for now, for testing): the
full system prompt, input JSON and output JSON of every LLM call (agents, judges, router), every generation's
prompt and parameters, HTTP request bodies, and the reason for each 422.

## 5. Evals (`vidgen_evals` plugin)

`vg-eval run <suite> --config <config>` produces every case of a suite (JSON briefs; bundled: `smoke`,
`consistency`) under a configuration (core settings, render settings and agent prompt overrides; bundled:
`baseline`, `fast-video`) in an **isolated workspace** (its own core database and media) with auto-approve. Each video is then scored by **LLM judges**,
one prompt per entity type, with the relevant images attached:

| Judge | Calls per video | Scores |
|---|---|---|
| screenplay | 1 | faithful to the request; complete sections in every shot; detail adequate for generation; coherence |
| shot | 1 per shot | the start and end frames show the shot as written; its characters, props and location appear and match their designs; the motion prompt fits |
| keyframe | 1 per frame + 1 for the storyboard | each frame matches its description and the designs; the storyboard is consistent (style, lighting, characters, setting) |
| character | 1 per character | the image matches the description; the same person in every frame they appear in |
| prop | 1 per prop | the image matches the description; the same object across frames |
| location | 1 per location | the image matches the description; the same place across frames |

Static metrics are recorded alongside: success, cost (total, per minute, LLM, generation), wall-clock time,
length error, generation failures. Each run is stored with a snapshot of its configuration, prompt
checksums, judge model and judge prompt checksums.
- `vg-eval test` is the test run: the `smoke` suite with the current prompts and models and every judge.
- Every run writes `report.md` into its workspace (`vg-eval report <run>` rewrites it): overall metrics with the
  quality score (the cumulative score), a scorecard per agent (Screenwriter; design images; Keyframe Director;
  Motion Director; Video model and Screenplay Editor marked not evaluated), a row per case, and per case the flow
  from the user prompt to the final video: each agent's input and output JSON, each generation's prompt,
  parameters and output, the judges' findings and the event timeline; the agents' system prompts in an appendix.
  Each result stores that trace in `artifacts.trace`.
- `vg-eval inspect` shows the findings for one video.
- `vg-eval compare` shows the metric deltas between two runs.
- `vg-eval gate` exits non-zero on a regression.

Tables: `eval_runs`, `eval_results`.

## 6. Removed, and why

| Removed | Why |
|---|---|
| Brief agent, and the brief's logline/synopsis/tone fields | The Screenwriter interprets the request itself; Brief keeps only the user's words. |
| VideoVersion, VideoVersionShot, Shot/ShotVersion heads, Element/ElementVersion, ReferenceImage, KeyframeElement, Clip | Replaced by the screenplay version and its own rows: three tables for characters, props and locations, and the image or clip stored on the row it belongs to. |
| Approval table | Review state is the screenplay's status. |
| ChangeRequest table, Revision Planner, separate revision stages and gate | A change is a Brief plus a new screenplay version; the Screenplay Editor runs in the normal screenplay stage. |
| Candidates, critic agent, QualityCheck, model fallback | The eval framework measures quality; one generation per item. |
| Task, PromptTemplate/PromptTemplateVersion, ModelProfile | Unused or duplicated: prompts are files (checksum on AgentRun), and the model catalog is code. |
| Screenplay import (`--screenplay`) | Not part of the flow. |
| Human pairwise ratings and the `/evals` web page | Not part of the eval design; the evals are LLM-judged. |

## 7. Layout

```
src/vidgen/            core
  config.py            settings (config.txt, VIDGEN_*)
  logs.py              logging setup for the entry points
  app/                 CoreService, DTOs, build_core: the public surface
  pipeline/            worker, runner, reviews, changes (copy + apply edits), generation, stages/
  agents/              screenwriter, screenplay_editor, keyframe_director, motion_director (+ prompts/)
  domain/              the 17 tables
  providers/  llm/  media/  events/  infra/
src/vidgen_cli/        `vg`
src/vidgen_web/        FastAPI host
src/vidgen_chat/       chat plugin (own tables)
src/vidgen_evals/      eval plugin (own tables): suites/, configs/, judges/ (+ prompts/), runner, metrics, report, compare, cli
migrations/{core,chat,evals}   one Alembic history each
```

Boundaries, enforced by `lint-imports`:
- The core never imports a plugin.
- Plugins only use `vidgen.app`, `vidgen.config`, `vidgen.llm` and `vidgen.logs`.
- Plugins don't import each other.

# Agent-Based Video Generation: Project Plan

> **Historical.** This is the original plan. The system as built is described in
> [FINAL_STATE.md](FINAL_STATE.md), which supersedes this document wherever they differ.

---

## 1. Review of the current workflow

### What's right
- Splitting the screenplay into model-sized shots is the right decomposition.
- Defining characters, props and locations up front for consistency is the single most important quality decision. Keep it.
- Start and end keyframes driving image-to-video generation is the current best practice for control.
- A human approval gate before the expensive steps.
- Treating chat as a replaceable plugin.

### Issues and corrections

| # | Issue in the current plan | Correction |
|---|---|---|
| 1 | **Approval comes before any visuals exist.** The user approves a text screenplay and text character descriptions, then the system spends most of the budget on video. Users can't judge a character's "look" from text. | Add cheap image gates: **element images** and **keyframes** are approved before any video is generated. Images cost a small fraction of video. See §2. |
| 2 | **"Feed the screenplay to the video model."** Video models take a short, shot-level prompt. A full screenplay will be truncated or ignored, and it confuses the model. | A **Motion Director** agent writes one concise prompt per shot (action, camera move, pacing), plus the start and end frames. |
| 3 | **End frame is assumed always.** Many video models support only the first frame, or treat the last frame loosely. Some shots shouldn't have a fixed end state. | **Decided:** assume an end frame for now (`REQUIRE_END_FRAME`). The capability registry already records which models support one, so making it optional later is a flag flip. |
| 4 | **Shot durations aren't tied to model limits.** Models generate fixed lengths (e.g. 4/6/8s). | The screenwriter must read the selected model's `allowed_durations`. Assembly trims to the planned duration. |
| 5 | **No continuity between consecutive shots.** Separately generated start frames cause visual "jumps". | **Decided:** keyframes are shared at shot boundaries. Shot N's end keyframe is the same row as shot N+1's start keyframe, so N shots have N+1 keyframes. |
| 6 | **"Connect the shorts" is more than concat.** | Assembly = normalize fps/resolution, trim, transitions, color match, audio mix, subtitles, upscale, final encode (FFmpeg). Driven by a `timeline` (edit decision list). |
| 7 | **No audio anywhere.** A silent video with dialogue in the screenplay is a broken product. | **Decided:** native model audio behind a `generate_audio` flag. No audio entities; assembly carries the audio streams through. |
| 8 | **Revisions aren't designed into the data.** "Request changes in the video" requires mapping a timestamp to a shot, and knowing what to regenerate. | Immutable versions, version-pinned inputs, `input_hash`, and a **Revision Planner** agent that produces an impact plan and cost estimate before anything runs. |
| 9 | **Chat entities own core objects** (`Response → Video/ScreenPlay/Short/Image`). | Core has no chat references. Chat `MessageRef` points at core by ID. Approvals and ChangeRequests are core entities. |
| 10 | **"Prompt" mixes three things**: user input, logline, and agent prompts. | `Brief` (user intent, structured and versioned), `PromptTemplateVersion` (internal agent prompts), and logline as a field. |
| 11 | **Long-running, failure-prone work isn't modeled.** Video gen takes minutes per clip, providers fail and time out, and the user waits days on an approval. | A durable workflow engine plus `PipelineRun`/`Task` entities, idempotent retries, progress events, and resumability. |
| 12 | **No candidate selection.** Image and video models are stochastic, so a single generation is often unusable. | Generate N candidates. A VLM **Critic** scores consistency and adherence and picks the best. Below a threshold, retry with an adjusted prompt or escalate to the user. |
| 13 | **Cost is invisible.** | Estimate cost at every gate ("Generating this video will use ~X credits"). Per-project budget caps. |
| 14 | **No safety layer.** | Moderation on the brief, on generated prompts and on outputs (likeness of real people, minors, NSFW, trademarks). Needed before any public launch. |
| 15 | **Evals are pushed to "next phase", but eval data must be captured from day one.** | Log every AgentRun and Generation with model, template version, inputs and outputs from Phase 1. The eval framework then uses this data later. |

### Answer to your question: character images first?
**Yes. Generate reference images for every element before any keyframe.** Specifically:

1. **Characters.** A multi-view character sheet (front, ¾, profile, close-up face) on a neutral background, in the project style. Pick one primary reference.
2. **Locations.** An establishing view plus one or two alternate angles. These keep the set consistent across shots.
3. **Key props.** One clean reference each (only for props that recur or matter to the plot).
4. **Keyframes** are generated with a **reference-capable image model** (multi-image conditioning / image editing). The inputs are the keyframe prompt plus the primary references of every element in the shot (from `KeyframeElement`).
5. **Boundary keyframes.** Generate the N+1 boundary keyframes. Each shared frame is generated once and used as one shot's end and the next shot's start.
6. **Validate.** A VLM critic compares each keyframe against the reference images ("is this the same person?"), and only passing candidates move forward.

This is consistent with your instinct. It also lets the user approve *faces and places* at the element-images gate, which is where most "this isn't what I imagined" feedback comes from.

---

## 2. Corrected end-to-end workflow

### Customer view
1. Log in, then create a project (aspect ratio, resolution, fps, style, native audio on/off).
2. Create a video in the project and describe it in chat (or the CLI), including the target length.
3. *(Optional)* Answer 1–3 clarifying questions if the brief is missing essentials.
4. **Gate 1: Story.** Review the shot list (each shot's paragraph and duration) and the character, prop and location list. Approve, edit inline, or ask for changes.
5. **Gate 2: Element images.** Review the character sheets, prop and location references. Approve, or regenerate individual items.
6. **Gate 3: Keyframes.** Review the storyboard (the N+1 boundary keyframes), with a cost estimate for the video. Approve, or regenerate individual frames.
7. Watch progress (clips appear as they finish).
8. **Gate 4: Final.** Watch the video. Approve and download, or request changes ("at 0:42 make the dog brown", "make shot 3 slower").
9. The change is planned, shown with a cost estimate and confirmed. Then only the affected shots are regenerated, giving a new video version. Older versions stay viewable.

### System view (pipeline)

```
           ┌──── Gate 1 ─────┐   ┌─ Gate 2 ─┐      ┌─ Gate 3 ─┐                      ┌─ Gate 4 ─┐
Brief  ─▶  Shots  ─▶  Elements  ─▶  Element images  ─▶  Keyframes  ─▶  Clips  ─▶  Assembly  ─▶  VideoVersion
 agent    Screenwriter  Element     image gen        Keyframe agent   Motion agent  FFmpeg
          agent         designer    (+ critic)       + image gen      + video gen
                                                     (+ critic)       (+ critic)
```

| Stage | Who | Input | Output entity |
|---|---|---|---|
| 1. Brief | Brief agent (LLM) | raw user text, target length | `Brief` |
| 2. Shots | Screenwriter agent | Brief, StyleGuide, the selected model's allowed durations | `VideoVersion`, `Shot`/`ShotVersion` (paragraph + duration + transition) |
| 3. Elements | Element designer agent (can share a call with the screenwriter via structured output) | Shots | `Element`/`ElementVersion` |
| — | **Gate 1** | | `Approval(gate=story)` |
| 4. Element images | Image model with reference prompts | ElementVersion | `ReferenceImage` |
| — | **Gate 2** | | `Approval(gate=element_images)` |
| 5. Keyframes | Keyframe agent + reference-capable image model | Shot paragraphs, element references | N+1 `Keyframe`s (shared at shot boundaries), `KeyframeElement` |
| — | **Gate 3** (+ cost estimate) | | `Approval(gate=keyframes)` |
| 6. Clips | Motion agent + video model (parallel per shot) | ShotVersion, start/end keyframes | `Clip` |
| 7. Assembly | Deterministic code (FFmpeg), not an agent | Clips in manifest order, transitions, audio streams if present | `VideoVersion.media_id`, `timeline` |
| — | **Gate 4** | | `Approval(gate=final)` |

Gates can be turned off with `project.auto_approve`, for CLI power users and eval runs.

**Audio:** native model audio only, controlled by `RenderSettings.generate_audio`. No audio entities. Model selection filters on capability (see `find_models(needs_audio=True)`), and assembly must carry the audio streams through. Voice consistency across clips is a known weakness of native audio. If it becomes a problem, add a separate audio stage and an `AudioTrack` entity later.

### Revision workflow (Phase 3)

```
ChangeRequest ─▶ Revision Planner agent ─▶ impact_plan (shots/keyframes/elements + cost) ─▶ user confirms
             ─▶ new ShotVersions (+ Keyframes/ElementVersions) ─▶ regenerate only those clips ─▶ new VideoVersion
```
- **Shot change** ("slower", "different action"): a new ShotVersion. Keyframes are regenerated only if what the frame shows changed.
- **Boundary keyframe change:** affects **both** adjacent shots, so both get new versions and new clips.
- **Element change** ("make her hair red"): a new ElementVersion and references. Every keyframe pinning the old version is regenerated, along with the clips of their shots.
- **Timestamp change:** `VideoVersion.timeline` maps the timestamp to a shot, then it is handled as a shot change.
- Unchanged shots keep pointing to the same ShotVersion rows, so they are reused at no cost. See ENTITIES.md §11.

---

## 3. Architecture

```
┌─────────────────────── Interface plugins ───────────────────────┐
│  Web app (chat + storyboard/timeline UI)   CLI   Public API      │
│  chat.* tables, intent router agent                              │
└──────────────┬──────────────────────────────▲────────────────────┘
               │ Commands (HTTP/RPC)          │ Events (SSE/WebSocket/webhook)
┌──────────────▼──────────────────────────────┴────────────────────┐
│ Core API (application layer)                                      │
│  CreateProject, SubmitBrief, Approve, Reject, RequestChange,      │
│  ConfirmChangePlan, RegenerateItem, GetProject, ListVersions …    │
├───────────────────────────────────────────────────────────────────┤
│ Domain (entities, versioning, staleness, cost estimation)         │
├───────────────────────────────────────────────────────────────────┤
│ Orchestrator (durable workflows: stages, fan-out, gates as        │
│ "wait for signal", retries, idempotency)                          │
├───────────────┬────────────────┬──────────────┬──────────────────┤
│ Agents (LLM)  │ Image adapters │ Video adapters│ Audio adapters   │
│ structured    │ (ModelProfile) │ (ModelProfile)│ (ModelProfile)   │
│ outputs       │                │               │                  │
├───────────────┴────────────────┴──────────────┴──────────────────┤
│ Postgres (entities)  ·  Object storage (MediaFile)  ·  Outbox     │
└───────────────────────────────────────────────────────────────────┘
```

**The plugin contract.** An interface plugin may only (a) call Core API commands and queries and (b) subscribe to `DomainEvent`s. The chat plugin's *intent router agent* turns free text ("looks good, but make the dog brown") into a command (`Approve` + `RequestChange`). The CLI turns flags into the same commands. Enforce this with a module boundary: the `core` package must not import `plugins/*`. Lint for it in CI.

### Suggested stack (swap freely)
| Concern | Recommendation | Why |
|---|---|---|
| Backend | Python + FastAPI | Best AI/media library ecosystem. Pydantic models double as structured-output schemas. |
| DB | Postgres (JSONB for flexible fields) | Relational versions and joins, plus flexible attributes. |
| Media | S3-compatible storage (S3 / R2 / GCS) + CDN | |
| Orchestration | **Temporal** (or Inngest / Hatchet) | Long-running steps, external polling, retries, and human gates as signals that can wait for days. Writing this on a plain queue becomes a reliability tax. |
| LLM agents | Claude via the Anthropic SDK, structured outputs (`output_config.format`) | Every agent returns validated JSON that maps directly onto entities. Default model `claude-opus-5-5`. Try cheaper models for high-volume roles (critic, intent router) only after evals show they hold quality. |
| Image / video / audio models | Adapter per provider behind one interface, picked via `ModelProfile` | Models change monthly, so never hard-code one. |
| Assembly | FFmpeg (wrapped in a worker) | |
| Frontend | Next.js/React. Chat is one panel; storyboard and timeline views are core-aware components. | |
| Auth | Managed (Clerk / Auth0 / Supabase Auth) | |
| Observability | OpenTelemetry traces keyed by `pipeline_run_id`, plus per-run cost dashboards | |

**On "agents".** Most stages here are *pipeline steps with one structured LLM call*, not open-ended tool-using agents. Build them that way. It is cheaper, more predictable and easier to evaluate. Reserve agent loops (tools, multiple turns) for the **chat intent router** and the **Revision Planner**, where the model must inspect project state and decide what to do.

---

## 4. Phases

### Status (11 December 2026): Phases 0–5 built, mock-first

What exists (see [ARCHITECTURE.md](ARCHITECTURE.md) for the layout):

| Phase | Done | Not done yet |
|---|---|---|
| 0 | Package layout with enforced boundaries (`vidgen` core; `vidgen_cli`, `vidgen_web`, `vidgen_chat` plugins; import-linter contracts). All core entities; Alembic histories for core and chat. Local media store. Model catalog + `ProviderRegistry`; `MockProvider`. Prompt templates versioned in the DB. AgentRun/Generation logging with cost and latency. | Real provider adapters: `providers/adapters/fal.py` and `vendors.py` are stubs. S3 storage. |
| 1 | Full pipeline brief → story → element images → keyframes (N+1 shared) → clips → assembly, with the 4 gates, `auto_approve`, request-changes feedback, shot/element edits, keyframe/element-image regeneration, retry. CLI `vg` covers all of it. Technical checks came with Phase 4. | Measured cost per minute against real providers. FFmpeg assembly is written but untested here (no ffmpeg on the dev machine); the mock writes a JSON manifest instead. |
| 2 | Web host (FastAPI): dev sign-in, REST API, media serving, event SSE, background worker. Chat plugin: conversations, intent router, event projector, review cards for all 4 gates (inline shot/element editing, redo image/frame, estimated cost, approve / request changes, retry on failure), message SSE. | Managed auth (Clerk/Auth0): only a dev email sign-in exists. Project settings editing in the UI. |
| 3 | Changes to finished videos: `request_change` (whole video, or targeted at a shot, frame, element or timestamp) → Revision Planner agent → plan + impact + estimated cost at a new `revision` gate → copy-on-write new versions → only affected images, frames and clips regenerated → new VideoVersion. Shared boundary frames redo both neighbours; element changes redraw every frame that pins the old design. Cancel restores the previous state. Version list and diff (`diff_versions`). Per-item redo of a clip at the final gate (`regenerate_clip`). CLI `change`, `versions`, `diff`, `cancel`, `regen-clip`; chat "change_video" with a plan card and a diff of the new version. Screenplay import (`--screenplay`). | Reordering, adding or deleting shots in a revision. Side-by-side render comparison in the UI (the diff is a shot table). A "request changes" at the final gate of a first run still only re-runs assembly; use a change or a clip redo instead. |
| 4 | N candidates per item (reference images, keyframes, clips), technical checks on every output, VLM Critic agent (images in, 0–10 scores, prompt fix) with a retry round, best-candidate selection, provider fallback to the cheapest capable model, fade/dissolve transitions in the timeline and ffmpeg assembly. All off by default (`*_candidates=1`, `critic_enabled=false`), switched on through settings (VIDGEN_*). | Critic for video clips (images only today). Face-embedding consistency. Downscaling large images before the critic call. Separate audio stage, subtitles, color matching, upscaling. ffmpeg transitions are untested (no ffmpeg here). |
| 5 | `vidgen_evals` plugin: JSON suites (`smoke`, `consistency` with fixed screenplays) and configurations (`baseline`, `quality`, `fast-video`; settings, render and prompt overrides); runner with an isolated workspace per run; LLM judges as the main quality signal, at three levels with images (screenplay: faithful, complete per shot, detailed enough; keyframes: each frame against its intention and element references, plus storyboard continuity; elements: each character / prop / location against its description and across every frame), with per-item findings (`vg-eval inspect`); static metrics (success, cost total / per minute / LLM / generation, wall-clock, length error, failure and fallback rates, critic scores); compare with per-metric verdicts and a warning when judge prompts or models differ; `gate` for CI; blind pairwise human ratings in the terminal and at `/evals`. `vg-eval` CLI. Own tables and Alembic history. | A judge for the clips themselves (motion, whether the shot matches its frames and motion prompt): Claude takes images, not video, so it needs frames sampled with ffmpeg. Face-embedding consistency as a cheap cross-check of the LLM consistency scores. Calibrating the judges against human ratings. Running evals from the web page (CLI only). Parallel cases (they run one by one so timings are comparable). Statistical significance across repeats (means only). |

Deviations from the original plan, on purpose:
- **No Temporal yet.** A DB-driven state machine (`pipeline/worker.py`) holds everything a workflow engine would. It can be swapped later without changing stages.
- **No Next.js yet.** The chat UI is vanilla JS served by the chat plugin. The REST API it uses is the same one a Next.js app would use.
- **Default backends are mock** (`VIDGEN_LLM_BACKEND=mock`, `VIDGEN_PROVIDER_BACKEND=mock`). `VIDGEN_LLM_BACKEND=anthropic` uses Claude (`claude-opus-5-5`) for the agents and the chat router.
- **No `input_hash` staleness propagation.** Revisions decide what to redo from the plan, from shared rows (copy-on-write) and from element version pins on keyframes. That covers the edits the planner can make; hashes can be added if edits get more varied.
- **Evals don't use `PipelineRun.kind = eval`.** Each eval run has its own workspace database, so its runs are ordinary `initial` runs there and never mix with user data.
- **Suites and cases are files, not tables.** They are reviewed like code; each EvalRun stores the suite checksum and a snapshot of the case and the configuration (including every prompt's checksum).
- **The eval web page is opt-in** (`VIDGEN_WEB_PLUGINS`), because eval data is not scoped per user.
- **Mock numbers are not quality numbers.** Under the mock LLM and provider, judge and critic scores come from hashes and checklists (the mock screenplay judge does apply the per-shot checklist). They exercise the plumbing; run evals with real backends to compare models or prompts.


### Phase 0: Foundations (1–2 weeks)
- Repo layout: core package `vidgen/` plus plugin packages `vidgen_cli/`, `vidgen_web/`, `vidgen_chat/` (see ARCHITECTURE.md).
- Postgres schema for the Phase 1 entities, plus migrations. Object storage plus the `MediaFile` service.
- `ModelProfile` registry, plus one image adapter and one video adapter (start-frame support at minimum).
- `PromptTemplate` storage, and AgentRun/Generation logging (cost, tokens, I/O).
- Workflow engine set up locally.
- **Exit:** call the image and video adapters from a script, with results stored and logged.

### Phase 1: Core pipeline MVP, CLI first (3–5 weeks)
Build the **CLI plugin first**. It is the cheapest interface and proves that core is interface-agnostic.
- Brief → Shots → Elements → Element images → Keyframes → Clips → Assembly (concat, trim, normalize).
- **Everything runs against `MockProvider` first** (`src/vidgen/providers/mock.py`). Switch individual models to a real provider (fal first) only when the pipeline works end to end.
- The four gates as CLI prompts (`vg approve <id>`), plus `--auto-approve`.
- Shared boundary keyframes (N shots → N+1 keyframes).
- Single candidate per generation. Basic technical checks (duration, resolution, not blank).
- Audio: native model audio on/off.
- **Exit:** `vg new "…" --auto-approve` produces a 30–60s video with recognizably consistent characters. Every step is logged, and you know the cost per minute of video.

### Phase 2: Web app with the chat plugin (3–4 weeks)
- Auth (managed), projects list, project settings form.
- Chat panel with the intent router agent. Message cards via `MessageRef` (screenplay viewer, character sheet grid, storyboard, video player, approve/reject buttons).
- Live progress through `DomainEvent` → SSE/WebSocket.
- Inline editing of the screenplay and elements (creates new versions).
- Cost estimate shown at the keyframe and final gates.
- **Exit:** a non-technical user goes from login to a finished video without the CLI.

### Phase 3: Revisions and versioning (3–4 weeks)
- `ChangeRequest` plus the Revision Planner agent, with impact plan and cost confirmation.
- `input_hash` staleness propagation and selective regeneration.
- Timestamp → shot mapping from `VideoVersion.timeline`.
- Per-item regenerate ("redo this keyframe" or "this clip").
- Version history and diff views (screenplay diff, side-by-side renders).
- **Exit:** "change X at 0:42" regenerates only the affected shots and produces video version 2 in minutes.

### Phase 4: Quality and audio (4–6 weeks)
- N-candidate generation with a VLM Critic (character consistency against references, prompt adherence, artifacts). Auto-retry with a prompt adjustment.
- *(If native audio proves insufficient)* a separate audio stage: per-character voices (TTS), music bed, SFX, and the `AudioTrack` entity.
- Subtitles, transitions, color matching, upscaling to the target resolution.
- Multiple video and image providers with routing (by cost, capability and quality tier) and fallback on failure.

### Phase 5: Eval framework (ongoing, from 3–4 weeks)
- `EvalSuite`/`EvalCase` of fixed briefs, some with fixed bibles to isolate the image and video stages.
- `EvalRun` runs the pipeline in `auto_approve` mode with a configuration under test (model profiles, prompt template versions).
- Automatic metrics: critic scores, consistency (face-embedding similarity to references), duration accuracy, failure rate, cost and latency per output minute.
- Human ratings (pairwise A/B) on Renders and Generations.
- Dashboard: compare configurations, plus regression checks before promoting a new PromptTemplateVersion or model.

### Phase 6: Production hardening (in parallel from Phase 2)
- Credits, billing, quotas (`UsageLedger`), per-project budget caps.
- Moderation and safety on inputs and outputs, a likeness policy, audit logs.
- Organizations/teams, sharing links, exports.
- Rate-limit handling per provider, queue prioritization, cost alerts.
- Data retention and media lifecycle (delete candidates you didn't use after N days).

---

## 5. Further improvements
1. **Template the agents' outputs as schemas, not prose.** Shot, element and keyframe outputs are JSON that maps directly to entities. The human-readable screenplay is *rendered* from that JSON.
2. **Pre-production "animatic".** At Gate 2, show the storyboard as a timed slideshow (keyframes plus durations, plus a temporary voiceover if composed audio is on). Users understand pacing far better than from text.
3. **Element library across projects.** Let users save a character or location and reuse it in another project (brand mascots, recurring hosts). The `Element` model already supports it: add `owner_user_id` and copy-on-use.
4. **User-uploaded references.** Let users upload a photo of a product or location as a `ReferenceImage`. This is high value for marketing use cases. It needs a consent and likeness policy for photos of people.
5. **Parallelism.** References run in parallel per element, keyframes per shot (except continuity chains), and clips fully in parallel. Wall-clock time is dominated by the slowest clip, not the sum.
6. **Draft mode.** Generate low-resolution, cheaper clips first for review, then re-render the approved cut at high quality from the same seeds and keyframes. This cuts the cost of iteration.
7. **Treat the provider as unreliable.** Use idempotency keys, webhooks plus polling fallback, and timeouts per ModelProfile. Never let a single failed clip fail the whole run: mark it, retry, or let the user skip or regenerate it.
8. **Keep the human words.** Store the raw user text on Brief and ChangeRequest unmodified. Agents rewrite, but evals and debugging need the original.

---

## 6. Open decisions
Decided (December 2026):
- A project holds **many videos**, each with versions. A video version is an ordered list of shot versions.
- **Target length** comes from the user, per video.
- **Every model is assumed to support an end frame** for now (`REQUIRE_END_FRAME = True` in `providers/base.py`).
- **Audio:** native model audio only, behind a flag. No audio entities.
- **No Scene entity.** A shot is a paragraph plus a duration, a transition and its keyframes.
- **Development and testing use the mock provider.** See [PROVIDERS.md](PROVIDERS.md) for real candidates. The first real integration should be an aggregator (fal).

Still open:
- Which real models to start with once off the mock (see PROVIDERS.md for the trade-offs).
- Whether item-level approvals (approve some keyframes, regenerate others) are needed in Phase 1, or whole-gate approval is enough.

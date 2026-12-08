## 1. Surviving Folder Tree

```text
audio2video/
├── .env.example — 18 lines
├── .gitignore — 25 lines
├── backend/
│   ├── __init__.py — 2 lines
│   ├── app.py — 1529 lines
│   ├── artifact_layout.py — 20 lines
│   ├── artifact_store.py — 429 lines
│   ├── audio_ingest.py — 143 lines
│   ├── audio_store.py — 1328 lines
│   ├── cinematic_lock_batches.py — 127 lines
│   ├── cinematic_storyboard.py — 877 lines
│   ├── compiler.py — 298 lines
│   ├── config.py — 132 lines
│   ├── env_utils.py — 119 lines
│   ├── events.py — 94 lines
│   ├── genre_modules.py — 630 lines
│   ├── groq_transcription.py — 336 lines
│   ├── image_generation_service.py — 329 lines
│   ├── jobs.py — 1346 lines
│   ├── onboarding.py — 82 lines
│   ├── openai_integration.py — 2190 lines
│   ├── planning_service.py — 3315 lines
│   ├── render_contract.py — 946 lines
│   ├── requirements.txt — 9 lines
│   ├── schemas.py — 6221 lines
│   ├── session_contract.py — 580 lines
│   ├── session_intake.py — 24 lines
│   ├── slide_transitions.py — 67 lines
│   ├── source_identity.py — 105 lines
│   ├── stage2_acceptance.py — 361 lines
│   ├── transcription_service.py — 791 lines
│   ├── visual_review_contract.py — 119 lines
│   └── youtube_queue.py — 327 lines
├── dashboard/
│   └── src/
│       ├── App.jsx — 1556 lines
│       ├── components/
│       │   └── youtube-page.jsx — 101 lines
│       └── lib/
│           ├── api.js — 63 lines
│           └── routes.js — 14 lines
├── LICENSE — 21 lines
├── modules/
│   ├── cinematic-storyboard/
│   │   ├── MODULE.md — 90 lines
│   │   └── reference.md — 69 lines
│   ├── education/
│   │   ├── MODULE.md — 89 lines
│   │   └── reference.md — 74 lines
│   └── stick-figure/
│       ├── MODULE.md — 84 lines
│       └── reference.md — 72 lines
└── README.md — 247 lines
```

## 2. Pipeline Architecture (1-Line Chain)

`POST /api/youtube/run → run_youtube_channels() → YoutubeQueue.scan() → process() → _youtube_intake() → _create_session() → PipelineSupervisor.enqueue() → _run_session() → _ensure_probe(probe_audio) → _ensure_transcript(transcribe_session) → _ensure_plan(PlanningService.run → CinematicStoryboardLockService.build) → _ensure_images(ImageGenerationService.generate → prepare_artifact) → _compile(compile_session) → YoutubeQueue.deliver()`
Direct upload starts at `POST /api/sessions → create_session()`. The YouTube queue admits that session through the same pipeline; `deliver()` verifies and copies the MP4 into the local channel `videos/` folder.

## 3. Section-by-Section Code Map (Line Ranges)

### A. Auth & Provider Integrations

- `.env.example` L1-L18 **[SALVAGE]** Environment names and safe placeholders for provider, auth, audio, and runtime configuration.
- `backend/openai_integration.py` L1-L113 **[SALVAGE]** Model IDs, capabilities, reasoning effort catalog, imports, and constants; defaults include `gpt-6-luna` and `gpt-image-2.5-sunburst`.
- `backend/openai_integration.py` L114-L361 **[SALVAGE]** Provider error taxonomy, auth snapshot parsing, token redaction, expiry, and safe status.
- `backend/openai_integration.py` L362-L440 **[SALVAGE]** In-process and cross-process credential file locking.
- `backend/openai_integration.py` L441-L738 **[SALVAGE]** Codex app-server JSONL session: ChatGPT subscription login/grant, account refresh, model listing, and rate-limit protocol.
- `backend/openai_integration.py` L739-L1011 **[SALVAGE]** Authenticated Codex image-tool adapter and provider error mapping.
- `backend/openai_integration.py` L1012-L1236 **[SALVAGE]** Login controller lifecycle and credential refresh delegation.
- `backend/openai_integration.py` L1237-L1701 **[SALVAGE]** Responses payload, usage/text decoding, stream ownership, SSE parsing, retries, cancellation, and the `gpt-6-luna` client.
- `backend/openai_integration.py` L1702-L2058 **[SALVAGE]** `gpt-image-2.5-sunburst` Responses image stream: SSE event parsing, partial image callbacks, final image extraction, and cancellation.
- `backend/openai_integration.py` L2059-L2190 **[SALVAGE]** Account/model catalog, safe metadata, rate-limit status, connection probe, and configured-auth check.
- `backend/groq_transcription.py` L1-L85 **[SALVAGE]** Groq provider/error types and shared per-provider request pacing.
- `backend/groq_transcription.py` L86-L135 **[SALVAGE]** Multi-key discovery/order, model selection, and language request shaping.
- `backend/groq_transcription.py` L136-L202 **[SALVAGE]** Rate-limit header decoding and HTTP failure classification.
- `backend/groq_transcription.py` L203-L336 **[SALVAGE]** Provider preflight and multipart transcription request.

### B. Audio Ingest & Transcription

- `backend/audio_ingest.py` L1-L49 **[SALVAGE]** Upload errors and safe filename/extension handling.
- `backend/audio_ingest.py` L50-L86 **[SALVAGE]** Bounded streaming upload to staging with digest and cleanup.
- `backend/audio_ingest.py` L87-L143 **[SALVAGE]** Numeric metadata and ffprobe audio validation/duration limits.
- `backend/session_intake.py` L1-L24 **[SALVAGE]** Create or reuse a session artifact directory and bind its reserved source digest.
- `backend/transcription_service.py` L1-L108 **[SALVAGE]** Provider disable rules, language normalization, transcript segment/result types.
- `backend/transcription_service.py` L109-L274 **[SALVAGE]** Segment timing validation and resumable live transcript checkpoint read/normalization.
- `backend/transcription_service.py` L275-L388 **[SALVAGE]** FFmpeg chunk extraction, speech-context boundaries, and temporary-directory cleanup.
- `backend/transcription_service.py` L389-L474 **[REWRITE]** Provider order and transcription admission; disabled Local Whisper identifiers remain as dead branches.
- `backend/transcription_service.py` L475-L587 **[SALVAGE]** Attempt records, live progress commits, segment append/deduplication.
- `backend/transcription_service.py` L588-L791 **[SALVAGE]** Chunk loop, per-chunk provider fallback/rollback, durable resume, final canonical transcript. Groq implementation: `backend/groq_transcription.py` above.

### C. Genre Modules & Planning / Continuity Pipeline

- `backend/genre_modules.py` L1-L150 **[REWRITE]** Duration-based pacing policies and genre dispatch.
- `backend/genre_modules.py` L151-L260 **[REWRITE]** Runtime policy constants and hardcoded education-specific behavior.
- `backend/genre_modules.py` L261-L373 **[SALVAGE]** Genre module/file value objects and prompt/public projections.
- `backend/genre_modules.py` L374-L630 **[SALVAGE]** Frontmatter parser, module/reference loading, validation, and bundle digest.
- `modules/cinematic-storyboard/MODULE.md` L1-L90 **[SALVAGE]** Cinematic-storyboard genre contract.
- `modules/cinematic-storyboard/reference.md` L1-L69 **[SALVAGE]** Cinematic-storyboard visual reference.
- `modules/education/MODULE.md` L1-L89 **[SALVAGE]** Education genre contract.
- `modules/education/reference.md` L1-L74 **[SALVAGE]** Education visual reference.
- `modules/stick-figure/MODULE.md` L1-L84 **[SALVAGE]** Stick-figure genre contract.
- `modules/stick-figure/reference.md` L1-L72 **[SALVAGE]** Stick-figure visual reference.
- `backend/planning_service.py` L1-L258 **[REWRITE]** Prompt/schema constants and planner contract scaffolding.
- `backend/planning_service.py` L259-L445 **[REWRITE]** Dynamic outline schema construction and item-count schema cloning.
- `backend/planning_service.py` L446-L700 **[REWRITE]** Validator error scraping, issue projection, digests, and blocked-stage artifacts.
- `backend/planning_service.py` L701-L1057 **[REWRITE]** Scoped merge repair, quarantine records, and retry/block policy.
- `backend/planning_service.py` L1058-L1441 **[REWRITE]** Preflight/outline prompt generation and repair prompts.
- `backend/planning_service.py` L1442-L1697 **[REWRITE]** Outline canonicalization, pacing normalization, and checkpoint matching.
- `backend/planning_service.py` L1698-L1944 **[REWRITE]** Claim extraction and structured slide-plan prompts/repair.
- `backend/planning_service.py` L1945-L2061 **[SALVAGE]** Outline rendering and durable analysis-context projection.
- `backend/planning_service.py` L2062-L2172 **[SALVAGE]** Planning service setup and batched provider request helper.
- `backend/planning_service.py` L2173-L3315 **[REWRITE]** Full staged planner, repeated validation/repair, continuity lock attachment, and image-map commit.
- `backend/cinematic_lock_batches.py` L1-L78 **[SALVAGE]** Build a transcript-grounded lock request from slide groups and registry state.
- `backend/cinematic_lock_batches.py` L79-L127 **[REWRITE]** Fixed eight-slide batches, cross-batch state stitching, validation, and batch artifacts.
- `backend/cinematic_storyboard.py` L1-L224 **[SALVAGE]** Stable digests, transcript lookup/quotes, entity panels, and cinematic lock prompt.
- `backend/cinematic_storyboard.py` L225-L429 **[REWRITE]** Large lock-analysis validator and transcript/plan consistency checks.
- `backend/cinematic_storyboard.py` L430-L560 **[SALVAGE]** Reference-sheet prompts, manifest lines, and per-slide lock projection.
- `backend/cinematic_storyboard.py` L561-L802 **[SALVAGE]** Lock service provider calls, durable manifests, reference conditioning, and resume.
- `backend/cinematic_storyboard.py` L803-L877 **[REWRITE]** Annotation revision and slide projection validators.
- `backend/schemas.py` L1-L282 **[SALVAGE]** Shared contract constants, validation issues, and typed errors.
- `backend/schemas.py` L283-L493 **[SALVAGE]** Primitive field checks, transcript provenance/canonicalization, and genre metadata normalization.
- `backend/schemas.py` L494-L765 **[REWRITE]** Language, heading, and visible-copy heuristics.
- `backend/schemas.py` L766-L1264 **[REWRITE]** Claim extraction and source-support validators.
- `backend/schemas.py` L1265-L1999 **[REWRITE]** Outline preflight/validation and education-specific outline template normalization.
- `backend/schemas.py` L2000-L2398 **[REWRITE]** Plan description rules and quantity/measurement parsing.
- `backend/schemas.py` L2399-L2740 **[REWRITE]** Required quantitative annotations and repair inputs.
- `backend/schemas.py` L2741-L3441 **[REWRITE]** Visual semantics, metaphor, annotation, and embedded-artifact validators.
- `backend/schemas.py` L3442-L4481 **[SALVAGE]** Transcript-window mapping, exclusions, retiming, cadence, and silence-gap logic.
- `backend/schemas.py` L4482-L5270 **[REWRITE]** Main plan validator and pacing/window issue collection.
- `backend/schemas.py` L5271-L5653 **[REWRITE]** Compiler-owned image prompt composition.
- `backend/schemas.py` L5654-L6221 **[REWRITE]** Image-map assembly and full image-map validator.
- `backend/render_contract.py` L1-L257 **[REWRITE]** Template/visual constants and camera-treatment catalog.
- `backend/render_contract.py` L258-L441 **[REWRITE]** Camera cue extraction and education-specific camera selection.
- `backend/render_contract.py` L442-L609 **[REWRITE]** Construction classification and visual direction splitting.
- `backend/render_contract.py` L610-L759 **[REWRITE]** Concept text/palette heuristics.
- `backend/render_contract.py` L760-L801 **[REWRITE]** Negative prompts and genre visual-language switches.
- `backend/render_contract.py` L802-L924 **[REWRITE]** Session render-context assembly from module, policy, and cached references.
- `backend/render_contract.py` L925-L946 **[REWRITE]** Template/visual type and image quality mapping.
- `backend/stage2_acceptance.py` L1-L91 **[REWRITE]** Prompt/coverage metrics and duration flags.
- `backend/stage2_acceptance.py` L92-L349 **[REWRITE]** Stage-two acceptance report and threshold decisions.
- `backend/stage2_acceptance.py` L350-L361 **[REWRITE]** Acceptance assertion/error projection.

### D. Image Generation & Normalization

- `backend/image_generation_service.py` L1-L123 **[SALVAGE]** Image provider errors, capability response, model/route selection.
- `backend/image_generation_service.py` L124-L253 **[SALVAGE]** Service preflight, idempotency key, generation and reference-image request.
- `backend/image_generation_service.py` L254-L329 **[SALVAGE]** Provider response extraction, image validation/re-encoding, and preview normalization.
- `backend/openai_integration.py` L1702-L2058 **[SALVAGE]** ChatGPT subscription image transport over Responses SSE; see Section A for stream/error boundaries.

### E. FFmpeg Compilation & Transitions

- `backend/env_utils.py` L1-L77 **[SALVAGE]** Discover/validate bundled or system FFmpeg runtime.
- `backend/env_utils.py` L78-L119 **[SALVAGE]** Bounded environment integer/float parsing and safe console output.
- `backend/slide_transitions.py` L1-L21 **[SALVAGE]** FPS, transition names, and static transition definitions.
- `backend/slide_transitions.py` L22-L35 **[SALVAGE]** Resolve requested transition under genre constraints.
- `backend/slide_transitions.py` L36-L67 **[SALVAGE]** Build FFmpeg xfade/filter graph and slide durations.
- `backend/compiler.py` L1-L158 **[SALVAGE]** Compiler errors, process cancellation, ffprobe verification, input facts, and command fingerprint.
- `backend/compiler.py` L159-L298 **[SALVAGE]** Build deterministic FFmpeg command, run/terminate subprocess, and verify committed video. The filter pads to 16:9 with fixed black.
 
### F. State Store, Job Supervision, Crash Recovery & YouTube Queue

- `backend/artifact_layout.py` L1-L20 **[SALVAGE]** Canonical artifact filenames and per-session paths.
- `backend/artifact_store.py` L1-L48 **[SALVAGE]** Artifact errors and streaming SHA-256 helpers.
- `backend/artifact_store.py` L49-L102 **[SALVAGE]** Cross-process lock implementation.
- `backend/artifact_store.py` L103-L229 **[SALVAGE]** Session paths, traversal checks, staging cleanup, and reorganize.
- `backend/artifact_store.py` L230-L373 **[SALVAGE]** Atomic writes, validators, Windows replace retry, JSON/JSONL commits.
- `backend/artifact_store.py` L374-L429 **[SALVAGE]** Reads, verification, deletion, and staging move.
- `backend/audio_store.py` L1-L98 **[SALVAGE]** SQLite errors, state names, JSON/limit helpers.
- `backend/audio_store.py` L99-L467 **[SALVAGE]** WAL connection, schema creation/migration, durable tables and indexes.
- `backend/audio_store.py` L468-L776 **[SALVAGE]** Session IDs, state transitions, lease claim/renew/recovery, cancellation, and retry reset.
- `backend/audio_store.py` L777-L911 **[SALVAGE]** Transcription and plan rows, request keys, and invalidation.
- `backend/audio_store.py` L912-L1048 **[SALVAGE]** Image rows/status and preview projection.
- `backend/audio_store.py` L1049-L1237 **[SALVAGE]** Compilation, visual review, and post-review queue gates.
- `backend/audio_store.py` L1238-L1328 **[SALVAGE]** Usage totals, durable event log, stage projection, and session detail.
- `backend/events.py` L1-L39 **[SALVAGE]** Safe event payload filtering.
- `backend/events.py` L40-L70 **[SALVAGE]** Durable event recording and artifact projection repair.
- `backend/events.py` L71-L94 **[SALVAGE]** Replayable SSE event generator.
- `backend/jobs.py` L1-L125 **[SALVAGE]** Job errors, worker-safe failure messages, and transcript timing guard.
- `backend/jobs.py` L126-L401 **[SALVAGE]** Supervisor lifecycle, worker queue, lease/event/manifest helpers, cancellation and retry.
- `backend/jobs.py` L402-L484 **[SALVAGE]** Probe reuse and durable transcription checkpoint.
- `backend/jobs.py` L485-L654 **[REWRITE]** Planning call, retries, and contract checks.
- `backend/jobs.py` L655-L1008 **[REWRITE]** Image reuse and per-slide provider generation.
- `backend/jobs.py` L1009-L1117 **[SALVAGE]** Image-map finalization, image commit checks, and stale artifact reuse.
- `backend/jobs.py` L1118-L1264 **[SALVAGE]** Transition rendering, compilation reuse, visual-review gate.
- `backend/jobs.py` L1265-L1346 **[SALVAGE]** End-to-end worker sequence, crash containment, manifest write, and lease release.
- `backend/onboarding.py` L1-L82 **[SALVAGE]** First-run detection and atomic onboarding state.
- `backend/session_contract.py` L1-L238 **[SALVAGE]** Current/legacy/failed status and manifest/source/image projection validation.
- `backend/session_contract.py` L239-L571 **[SALVAGE]** Session contract inspection and release-readiness gate.
- `backend/session_contract.py` L572-L580 **[SALVAGE]** Artifact names that require current-contract validation.
- `backend/source_identity.py` L1-L105 **[SALVAGE]** Git/source-tree fingerprint and release eligibility identity.
- `backend/visual_review_contract.py` L1-L119 **[SALVAGE]** Review attestation, image digest, and frame-evidence validation.
- `backend/youtube_queue.py` L1-L58 **[SALVAGE]** Queue date rules and atomic JSON state helper.
- `backend/youtube_queue.py` L59-L158 **[SALVAGE]** Queue state connection, channel settings, jobs projection.
- `backend/youtube_queue.py` L159-L234 **[SALVAGE]** Scan incoming dated audio, job logging/update, queue worker.
- `backend/youtube_queue.py` L235-L280 **[SALVAGE]** Session admission, source digest check, event cursor, blocked-job handling.
- `backend/youtube_queue.py` L281-L326 **[SALVAGE]** Verify compiled output/source hashes, copy MP4 to channel folder, retry.

### G. HTTP/SSE API & Frontend Contract

- `backend/app.py` L1-L114 **[SALVAGE]** FastAPI construction, runtime wiring, startup/shutdown and shared state.
- `backend/app.py` L115-L289 **[SALVAGE]** Auth/model catalog caching and provider capability projections.
- `backend/app.py` L290-L509 **[SALVAGE]** Session contract/transcript caches, provider ordering, response and artifact-path helpers.
- `backend/app.py` L510-L750 **[SALVAGE]** Health/live, settings/model catalog, onboarding API.
- `backend/app.py` L751-L801 **[SALVAGE]** Session list, genres, transcription provider status/preflight.
- `backend/app.py` L802-L987 **[SALVAGE]** Upload/create session, Groq preflight, audio probe, artifact admission, queue callback.
- `backend/app.py` L988-L1033 **[SALVAGE]** YouTube channel/run/retry/log/video endpoints.
- `backend/app.py` L1034-L1165 **[SALVAGE]** Session/transcript/plan/image/artifact reads and cancel/retry.
- `backend/app.py` L1166-L1293 **[SALVAGE]** Human visual review submission and current-contract enforcement.
- `backend/app.py` L1294-L1440 **[SALVAGE]** Session event SSE/replay and artifact file serving.
- `backend/app.py` L1441-L1529 **[SALVAGE]** ChatGPT login/logout/status/rate-limit endpoints and store error handler.
- `backend/config.py` L1-L29 **[SALVAGE]** Project path and environment-path defaults.
- `backend/config.py` L30-L122 **[SALVAGE]** Settings environment loader and validated runtime values.
- `backend/config.py` L123-L132 **[SALVAGE]** Settings singleton/reset.
- `backend/__init__.py` L1-L2 **[SALVAGE]** Python package marker.
- `backend/requirements.txt` L1-L9 **[SALVAGE]** Backend dependency/version reference.
- `dashboard/src/App.jsx` L1-L142 **[REWRITE]** App imports, route/UI dependencies, and API helpers; many presentation imports were intentionally deleted.
- `dashboard/src/App.jsx` L143-L331 **[REWRITE]** Status formatting, reusable screen primitives, first-run onboarding view.
- `dashboard/src/App.jsx` L332-L617 **[REWRITE]** Dashboard summaries and new-session form fields/payload.
- `dashboard/src/App.jsx` L618-L727 **[REWRITE]** Artifact links, retry/recovery cards, live transcript loading.
- `dashboard/src/App.jsx` L728-L936 **[REWRITE]** Transcript/image streaming, analysis card, visual review evidence and checklist.
- `dashboard/src/App.jsx` L937-L1003 **[REWRITE]** Render stage and session detail state selection.
- `dashboard/src/App.jsx` L1004-L1332 **[REWRITE]** Quota, runtime and settings views.
- `dashboard/src/App.jsx` L1333-L1556 **[SALVAGE]** Route state, API loads, session EventSource refresh, POST create flow.
- `dashboard/src/lib/api.js` L1-L13 **[SALVAGE]** API error type and timeout defaults.
- `dashboard/src/lib/api.js` L14-L32 **[SALVAGE]** Fetch/abort/error handling.
- `dashboard/src/lib/api.js` L33-L63 **[SALVAGE]** JSON and text response decoding.
- `dashboard/src/lib/routes.js` L1-L14 **[SALVAGE]** URL parse/encode and legacy individual-session alias.
- `dashboard/src/components/youtube-page.jsx` L1-L13 **[REWRITE]** Page dependencies and channel state setup.
- `dashboard/src/components/youtube-page.jsx` L14-L61 **[SALVAGE]** Queue read, refresh, save/run/retry API payloads.
- `dashboard/src/components/youtube-page.jsx` L62-L101 **[SALVAGE]** Channel form, job rows, session/log/video links.
- `.gitignore` L1-L25 **[SALVAGE]** Ignore rules for local credentials, caches, outputs and frontend installs.
- `LICENSE` L1-L21 **[SALVAGE]** License text.

## 4. Landmines Not to Repeat

- 5-second transcript chunks (`transcription_service.py` L46-L49) run under a default 20-request/min Groq limiter (`groq_transcription.py` L38-L46); request count, not audio duration, controls throughput.
- Local Whisper is disabled but provider selection and append/rollback branches remain (`transcription_service.py` L389-L428, L547-L566).
- Cinematic continuity is serialized in fixed eight-slide batches (`cinematic_lock_batches.py` L79-L127).
- Non-16:9 inputs receive fixed black FFmpeg padding (`compiler.py` L241-L242).
- Education pacing/camera/template behavior is hardcoded across Python policy and validator modules (`genre_modules.py` L59-L135, `render_contract.py` L258-L294, `schemas.py` L1509-L1564).
- `YoutubeQueue.deliver()` copies a verified MP4 into a local channel `videos/` folder; it does not call YouTube upload APIs (`youtube_queue.py` L281-L310).
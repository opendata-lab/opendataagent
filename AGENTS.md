# DataAgent

Independent FastAPI backend, Vue frontend and Pi runtime.
Use Node from `.nvmrc` (`. "$HOME/.nvm/nvm.sh" && nvm use`) before frontend/runtime commands. Use Python 3.13 at `dataagent-backend/.venv-py313`; install requirements in the new environment.

## Working Rules

- Prefer one verified primary path by default.
- Only add compatibility branches when real version or environment differences are confirmed.
- Keep fallback minimal, explicit, and single-layer.
- Avoid repeated or cascading fallback chains and duplicate guard branches.
- Prefer small, targeted changes that preserve existing module boundaries.
- When changing a public API, schema, runtime contract, or deployment behavior, update the related docs in the same change when the impact is medium or large.
- Do not move skill-specific behavior into shared runtime modules unless the behavior is genuinely generic.
- Design for the simplest solution that works, delivered in one step. Do not add transition periods, phased rollouts, or optional branches unless the user asks for them.

## Change Workflow (OpenSpec)

This repo uses [OpenSpec](https://github.com/Fission-AI/OpenSpec) (CLI `openspec`, 2.x; no agent skills installed). `openspec/specs/` describes current behavior; `openspec/changes/<id>/` holds work in progress. Artifact rules live in `openspec/config.yaml`.

- Change sizing:
  - Small changes: single-file or local fixes without schema, API, architecture, deployment, or cross-module impact may proceed directly, without an OpenSpec change.
  - Medium and large changes: anything involving architecture, data model, public interfaces, cross-frontend/backend coordination, deployment behavior, timeout strategy, or operational risk must start with an OpenSpec change.
- Steps for a change (each command prints what to do next; follow it):
  1. `openspec list --specs` and `openspec show <spec> --type spec` to read the current behavior of the area you will touch, then read the code.
  2. `openspec new change <kebab-id>`.
  3. For each artifact in order (`proposal`, `specs`, `design`, `tasks`): run `openspec instructions <artifact> --change <id>`, write the file it names using its template. `openspec status --change <id>` shows what is left.
  4. Get the proposal and specs reviewed before writing code. If scope drifts during implementation, update the artifacts first.
  5. `openspec instructions apply --change <id>`, implement the tasks, tick them in `tasks.md`.
  6. `openspec validate <id> --strict` must pass before archiving. Before marking the pull request ready for review, archive the change inside the same PR: run `openspec archive <id> --yes` (merges the delta specs into `openspec/specs/` and moves the change to `openspec/changes/archive/YYYY-MM-DD-<id>/`), then `openspec validate --all --strict`. The PR lists every scenario as passed or not run; reviewers review the archived change and updated specs together with the code.
- Existing `docs/design/` and `docs/plans/` documents are history: read them for background, do not add new ones.
- Applicability:
  - repository-wide rules apply to the whole repo
  - modules may define stricter local rules in addenda, but may not weaken the repository-wide rules

## Backlog

- Deferred work lives in [GitHub Issues](https://github.com/opendata-lab/opendataagent/issues) (labels: `bug`/`enhancement` plus one `area:*`). `docs/TODO.md` only points there. Issues are public: no local paths, hostnames, credentials or internal handoff paths.
- Open an issue for every confirmed follow-up: items a review or verification found but the current change does not fix, known gaps of a shipped feature, pre-existing failures noticed in passing, and environment blockers that left verification undone. Do not leave deferred work only in code comments, commit messages or chat summaries.
- Each issue states the current state, what needs to be done, and its source with the date it was found.
- Before starting an issue, check whether it is medium or large; if so, start an OpenSpec change and reference the issue in its proposal. Close the issue from the pull request (`Closes #<n>`).

### Intelligent Query module rules

- Scope: these rules apply to the NL2SQL / intelligent-query flow under `dataagent-backend` and the bundled skills under `.claude/skills/`.
- Keep generic agent and runtime modules skill-agnostic. Do not hardcode skill-specific script names, CLI subcommands, prompt recipes, or deployment paths in shared modules such as `core/agent_runtime.py`.
- Generic question routing, clarification, and failure-handling method belongs in `prompts/data_agent_system_prompt.md`, not in a skill. Each skill owns only its own domain, and its `SKILL.md`, `reference/*`, and skill-local scripts are the single source of truth for that skill's invocation patterns, exact required arguments, and recovery rules.
- Never assume deployment-only absolute paths such as `/app/scripts/...`. Resolve from `SKILLS_ROOT_DIR`, the enabled skill roots, or another runtime-derived root.
- For intelligent-query, do not add an extra wrapper layer unless a verified runtime limitation requires it. Prefer direct execution of skill-local scripts.
- The current canonical invocation contract is:
  - runtime exposes `DATAAGENT_PYTHON_BIN`, `SKILLS_ROOT_DIR`, and `DATAAGENT_ENABLED_SKILL_ROOTS`
  - the executable form is `"$DATAAGENT_PYTHON_BIN" "${SKILLS_ROOT_DIR}/<skill-folder>/scripts/<name>.py" ...`, with no per-skill exception
  - `DATAAGENT_SKILL_ROOT` points at the primary skill only and shifts with agent configuration, so it must not be used to locate sibling skills or their scripts
  - a skill locating a sibling skill's directory resolves it from its own path, not from an injected variable
  - executable references in docs must use the full form above, not bare `run_sql.py` or guessed relative paths
- Avoid duplicating invocation contracts across layers. When changing script entrypoints or required parameters, update the skill docs, skill template or sync generator, and regression tests in the same change.
- Prefer one stable invocation contract. Do not keep multiple equivalent command forms unless a real environment difference has been verified.

### Intelligent Query timeout rules

- Treat intelligent-query timeouts as a chain, not a single knob. When changing one timeout, review backend agent timeout, SQL timeout, reverse-proxy stream timeout, and frontend streaming behavior together.
- For the current SSE chat flow, backend timeout is the primary model-run cutoff. Do not assume frontend axios timeout controls streaming requests without checking the actual streaming implementation.
- Reverse-proxy read and send timeout must be greater than the backend agent timeout, otherwise proxy timeout will hide the real backend failure mode.
- Before increasing timeout, first reduce unnecessary turns, duplicate reads, path guessing, and repeated tool retries. Raise timeout only after the execution path is already simplified.
- Distinguish conversation lifetime from single-run lifetime:
  - a chat session may stay alive for a long time
  - one NL2SQL run still needs bounded execution time
  - long-lived chat does not justify an unbounded single request
- Prefer a two-level timeout model for intelligent-query:
  - total run timeout for one request
  - idle or progress timeout for detecting stalled runs with no new stream or tool output
- Keep one bounded run budget for every task (`agent_timeout_seconds`); card waits do not count against it. Do not reintroduce a separate short interactive tier.
- For queries that may exceed the run budget, prefer asynchronous or background execution instead of endlessly extending the synchronous request timeout.

### Intelligent Query verification rules

- For medium and large intelligent-query changes that span `frontend/`, `dataagent-backend/`, task coordination/runtime execution, schema, or deployment wiring, targeted unit or contract tests are not enough on their own.
- Before claiming the change is fully validated, run at least one local end-to-end smoke flow when the environment is available.
- The minimum local intelligent-query smoke flow is:
  - start the required local services for the touched path, typically MySQL, `dataagent-backend`, and the frontend when UI behavior changed
  - submit one real NL2SQL request through the actual entrypoint affected by the change
  - verify task creation, event streaming or polling, terminal status persistence, and result rendering or topic recovery for the changed path
- For pre-release real-model smoke validation (only with the user's explicit approval for that run), use `dataagent-backend/tests/real_model_smoke.py` against a non-`dataagent` schema and throwaway Redis.
- If the change specifically affects async or background execution, the smoke flow must cover:
  - request accepted with `task_id`
  - coordinator pickup and execution
  - `/api/v1/nl2sql/tasks/{task_id}` status transition
  - `/api/v1/nl2sql/tasks/{task_id}/events` or stream consumption
  - final assistant message persistence
- If a local full-flow test was not run, do not describe the change as fully verified. State exactly which layer was verified and which end-to-end path remains untested.

### Intelligent Query local smoke method

- Use the local Docker MySQL as the default smoke database when it is available: a standalone container `dataagent-mysql` published on `127.0.0.1:3326` (`deploy/docker-compose.yml` no longer includes MySQL). If it is missing, start one with `docker run -d --name dataagent-mysql -p 3326:3306 -e MYSQL_ROOT_PASSWORD=root123 -v "$PWD/deploy/database/mysql:/docker-entrypoint-initdb.d:ro" mysql:8.0`, which creates the `dataagent` schema and user. The compose Redis is published on `127.0.0.1:6389`, so the stack can run next to an OpenDataWorks deployment on the same host.
- Use local Docker Redis as the default task-coordination backend when it is available. Prefer publishing it on `127.0.0.1:6379`.
- Treat local Docker MySQL as the default first assumption for intelligent-query validation. Do not ask the user to restate this setup unless connection checks against the expected local ports have already failed.
- Treat local Docker Redis as the default first assumption for intelligent-query validation. Do not ask the user to restate this setup unless connection checks against `127.0.0.1:6379` or Docker availability have already failed.
- If Docker CLI is unavailable but Podman is installed, treat Podman as the default container runtime fallback for local Redis bootstrap and other local containerized smoke dependencies.
- When connecting to local Docker MySQL through a published port, prefer `MYSQL_HOST=127.0.0.1` over `localhost` to avoid misleading failures caused by host resolution differences.
- When connecting to local Docker Redis through a published port, prefer `REDIS_HOST=127.0.0.1` over `localhost`.
- Prefer the dedicated session schema `dataagent` for local intelligent-query smoke tests. Do not mix smoke-session data into unrelated business schemas when a dedicated schema can be created.
- If `dataagent` schema or user is missing on a reused local MySQL volume, initialize it first with the repository-standard credentials:
  - database: `dataagent`
  - user: `dataagent`
  - password: `dataagent123`
- For DataAgent full-flow smoke, prefer a dedicated Python `3.10+` virtualenv instead of the host Python when local package versions are uncertain.
- Standard local intelligent-query smoke sequence:
  - ensure local container CLI is available for Redis bootstrap:
    - prefer `docker`
    - if `docker` is unavailable, use `podman`
  - if Redis is not already listening on `127.0.0.1:6379`, prefer:
    - `docker start odw-local-redis`
    - or `docker run -d --name odw-local-redis -p 6379:6379 redis:7.2-alpine`
    - if using Podman instead:
      - `podman start odw-local-redis`
      - or `podman run -d --name odw-local-redis -p 6379:6379 docker.io/library/redis:7.2-alpine`
  - create or reuse a local Python `3.10+` virtualenv
  - in this repository, prefer reusing `dataagent-backend/.venv-py313` when it exists
  - if no `3.10+` virtualenv is available, fall back to `/Applications/Xcode.app/Contents/Developer/usr/bin/python3` only for non-agent tasks after confirming imports succeed there
  - install `dataagent-backend/requirements.txt` and `dataagent-backend/requirements-sandbox.txt` (skill-script tests run the bundled skills with this interpreter)
  - set runtime env to local MySQL:
    - `MYSQL_HOST=127.0.0.1`
    - `MYSQL_PORT=3326` when using the `dataagent-mysql` container (or the actual published port in your local setup)
    - `MYSQL_USER=dataagent`
    - `MYSQL_PASSWORD=dataagent123`
    - `SESSION_MYSQL_DATABASE=dataagent`
    - `REDIS_HOST=127.0.0.1`
    - `REDIS_PORT=6379`
    - `SKILLS_ROOT_DIR=<repo>/.claude/skills` — required; skill discovery raises without it
    - `DATAAGENT_HOST_ROOT=<repo>` — topic workspaces are created under this path as `topic_<id>/workspace`; they are gitignored, and can be deleted once the smoke is done
    - `DATAAGENT_SECRET_KEY=<32+ char secret>` (or `DATAAGENT_CONFIG=<config.py>`) — required because authentication is always on; optionally set `DATAAGENT_DEFAULT_USER_PASSWORD`
  - run `alembic upgrade head` in `dataagent-backend`
  - bootstrap a local admin account if none exists: `python -m core.accounts create-user --username admin --password '<pass>' --admin`
  - ensure `da_agent_settings` in `dataagent` contains a valid provider selection and runtime DB config before starting services
  - start `uvicorn main:app`
  - before calling topic/task/event APIs, authenticate via `POST /api/v1/nl2sql/auth/login` and reuse the `da_session` cookie (or `Authorization: Bearer <jwt>`)
  - do not start a separate `worker_main.py`; the task coordinator is started inside `main.py`
  - drive the smoke through real HTTP requests, not mocked store calls
  - do not stop at `/api/v1/nl2sql/health`; also verify `POST /api/v1/nl2sql/topics` succeeds, because `health` can be green while topic/task-store MySQL access is still broken

### Intelligent Query runtime engine selection

- Pi (`pi_agent_core`) is the runtime engine in production and local environments.
- Point `DATAAGENT_RUNTIME_PI_DIR` at `<repo>/dataagent-runtime-pi` when running outside a container.
- Build Pi first (`nvm use`, then `npm run build` in `dataagent-runtime-pi`); the backend starts its compiled output as a child process. Rebuild after TypeScript edits.
- Build the tools-only sandbox before a local smoke that executes tools: `docker build -f dataagent-backend/Dockerfile.sandbox -t oda-sandbox:latest .` from the repo root. Docker must be available for sandbox tool execution. Pi and model/MCP connections stay in the backend; sandbox containers start lazily and have no network or provider credentials.
- Confirm `da_agent_sdk_record.engine_kind` is `pi_agent_core`. Every execution segment has its own Pi process and at most one on-demand sandbox; parked cards release both and resume from MySQL session entries.
- The SSE route is `GET /api/v1/nl2sql/tasks/{task_id}/sdk-events/stream`. `/events/stream` returns 404.
- The task submission route is `POST /api/v1/nl2sql/tasks/deliver-message`, with `topic_id` and `content` (the legacy `POST /api/v1/nl2sql/tasks` route was removed).
- Every task runs under one budget tier (`agent_timeout_seconds`, 1800s by default). The old `execution_mode` field was removed; older clients may still send it and it is ignored.

### Intelligent Query environment defaults

- For local UI validation of intelligent-query, default to starting:
  - frontend dev server with `nvm use`
  - `dataagent-backend`
- When switching the DataAgent Python environment or restarting services after fixing dependencies, stop any stale `main.py` processes first. Old backend processes can retain stale interpreter packages or compiled runtime settings after dependencies have been fixed.
- Do not ask the user to repeat frontend `nvm`, Python interpreter choice, or Docker MySQL as long as these repository defaults are applicable.
- Do not ask the user to repeat Docker Redis as long as the repository default `127.0.0.1:6379` assumption is still applicable.
- If startup fails, report the concrete failed assumption directly, for example:
  - MySQL port unreachable
  - no usable container CLI for Redis bootstrap (`docker` and `podman` both unavailable)
  - Redis port unreachable
  - selected Python interpreter missing required packages
  - provider credentials or `da_agent_settings` not configured
- Minimum smoke scenarios for async intelligent-query changes:
  - background run accepted: verify `POST /api/v1/nl2sql/tasks/deliver-message` returns `accepted=true` and a `task_id`
  - task pickup: verify task status transitions `waiting -> running -> success|failed|suspended`
  - event persistence: verify `GET /api/v1/nl2sql/tasks/{task_id}/events` or `GET /api/v1/nl2sql/tasks/{task_id}/events/stream` returns the terminal event stream
  - message persistence: verify the final assistant message is present in `GET /api/v1/nl2sql/topics/{topic_id}/messages`
  - cancel path: verify cancellation through `POST /api/v1/nl2sql/tasks/{task_id}/cancel`
- Recommended smoke prompts:
  - minimal run liveness check: `你好，请直接回复 smoke-ok。`
  - real NL2SQL path: `最近 30 天工作流发布次数趋势`
- Cleanup after smoke:
  - delete smoke sessions created during the test
  - stop local backend and worker processes
  - keep any schema or user bootstrap needed for repeatability unless the test explicitly requires cleanup
- Report the exact environment used in the verification note:
  - MySQL host and schema
  - Redis host and bootstrap method
  - Python interpreter or virtualenv
  - whether real provider credentials and real model execution were used
  - which smoke scenarios passed or were skipped

## Verification Expectations

- Run the narrowest relevant verification before claiming completion.
- Frontend changes:
  - run `nvm use` first
  - then run the smallest relevant frontend build, test, or lint command
- Backend or platform changes:
  - run the smallest relevant backend test or compile check for the touched area
- DataAgent changes:
  - prefer focused `pytest` coverage for the touched module or contract
  - if code paths are sensitive to prompt or runtime configuration, add or update a targeted regression test
- Cross-layer changes:
  - if a change crosses frontend, backend, worker, persistence, or deployment boundaries, add a local end-to-end smoke verification on top of targeted tests when the required environment can be started locally
  - if that smoke verification cannot be run, report the missing local full-flow coverage explicitly
- Docs-only changes:
  - verify directory placement, file naming, cross-links, and consistency with repository rules
- If verification was not run, say so explicitly.

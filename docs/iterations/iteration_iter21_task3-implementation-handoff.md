# Task 3 Implementation Handoff: Context Engineering

**Date:** 2026-07-28  
**Working branch:** `codex/task3-context-engineering`  
**Base commit:** `3be2944` (`codex/task2-deliverable`)  
**Design authority:** [`docs/product/task3_design.md`](../product/task3_design.md)  
**L2 format reference:** `task3/SoarAlto.index.md` in the original task-material location

## 1. Non-negotiable product constraints

The next implementer must treat these as architecture constraints, not as optional
scope reductions.

1. **Chunk/RAG is retired permanently.** Do not retain, rename, revive, or add
   compatibility paths for `paper_chunks`, FTS, embeddings, vectors, chunk IDs,
   full-document cursor reads, or `read_complete_paper`.
2. **L3 is intentionally minimal.** `paper_sections` must contain exactly:

   ```text
   key   = paper_id + section_id
   value = content
   ```

   The SQL shape is:

   ```sql
   CREATE TABLE paper_sections (
       paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
       section_id TEXT NOT NULL,
       content TEXT NOT NULL,
       PRIMARY KEY (paper_id, section_id)
   );
   ```

   Do not add an internal section tree, parent relationship, aliases, page maps,
   character ranges, section hashes, or version columns.
3. **L2 is Workspace-scoped.** A paper can have different L2 indexes under
   different Workspace Specs. There must be no global L2 endpoint or storage
   path.
4. **L1/L2/L3 must be built and visible.** The user must be able to inspect the
   actual L1 Markdown, L2 Markdown, L3 section catalog/content, build status,
   task failures, source hash/fingerprint, evidence locators, snapshots, and
   verification results.
5. **`agent_runtime.py` stays generic.** Workspace, paper, section, index,
   snapshot, and evidence rules belong in tools, prompts, repositories, and
   application services -- not in the generic runtime loop.
6. **Research projects are only paper collections.** The retired Run/Step/
   Report/Citation-DAG workflow is not a product path.

## 2. Branch and workspace state

- The branch was created from `codex/task2-deliverable`; `HEAD` remains at
  `3be2944` because Task 3 work has not been committed yet.
- There are many intentionally modified and untracked files. Do **not** run
  `git reset --hard`, `git checkout -- .`, `git clean`, or delete temporary
  directories without confirming their purpose.
- `.codegraph/` exists. The CodeGraph MCP request currently fails with
  `Transport closed`; use the shell fallback if it remains unavailable.
- Some files created through a previous PowerShell write path have mojibake
  (`????` or garbled Chinese). Preserve UTF-8 when editing. Prefer
  `apply_patch` and do not use an unspecified PowerShell text encoding.

## 3. Work already implemented

### 3.1 Phase 0: retiring the old research workflow

The schema is being moved to version 15.

- [`backend/app/db/migrations/v15.py`](../../backend/app/db/migrations/v15.py)
  migrates legacy project paper members into a minimal collection table and
  drops the old run/report/citation workflow tables.
- [`backend/app/db/schema.py`](../../backend/app/db/schema.py) declares schema
  version 15 and asserts that retired research tables are absent.
- [`backend/app/repositories/projects.py`](../../backend/app/repositories/projects.py)
  was rewritten as paper-collection CRUD.
- [`backend/app/api/routers/projects.py`](../../backend/app/api/routers/projects.py)
  exposes only collection CRUD, although its URL prefix still says
  `/api/research/projects` and should be renamed to a collection-oriented API.
- [`backend/app/main.py`](../../backend/app/main.py) no longer registers the
  old research and knowledge routers and no longer starts `ResearchExecutor`.

### 3.2 Phase 1: L3 sections

- [`backend/app/repositories/paper_sections.py`](../../backend/app/repositories/paper_sections.py)
  stores and reads the minimal `(paper_id, section_id) -> content` KV.
- [`backend/app/services/paper_sections.py`](../../backend/app/services/paper_sections.py)
  extracts Markdown-heading sections, normalizes section references, and
  validates exact or uniquely whitespace-normalized quotes.
- [`backend/app/services/documents.py`](../../backend/app/services/documents.py)
  replaces all current sections after successful document parsing and marks
  dependent L1/L2 data stale.

### 3.3 Phase 2: Workspace Specs, L2 admission, and L1 rendering

- [`backend/app/services/context_specs.py`](../../backend/app/services/context_specs.py)
  contains strict Workspace Spec validation and bounded hints.
- [`backend/app/services/context_indexes.py`](../../backend/app/services/context_indexes.py)
  parses L2 Markdown, validates sidecar evidence, persists Workspace-scoped
  L2, and deterministically renders L1 from verified L2 headers.
- [`backend/app/repositories/context_indexes.py`](../../backend/app/repositories/context_indexes.py)
  stores specs, L2 indexes, L1 indexes, and `section_evidence`.
- L2 storage is correctly Workspace-scoped through
  `workspace_paper_indexes(workspace_id, paper_id, ...)`.
- [`backend/app/services/context_builder.py`](../../backend/app/services/context_builder.py)
  adds a dedicated Builder Agent that only has:

  ```text
  list_paper_sections
  read_paper_section
  submit_paper_index
  ```

  It uses the generic `run_agent()` loop and requires a successful
  `submit_paper_index` action.

### 3.4 Phase 3: tiered chat tools

- [`backend/app/services/agent_tools.py`](../../backend/app/services/agent_tools.py)
  provides L1 `read_workspace_index`, L2 `read_paper_index`, and L3
  `list_paper_sections` / `read_paper_section`.
- Tool gating already enforces Workspace L1 before L2 and L2 before L3.
- [`src/components/chat/chat-thread.tsx`](../../src/components/chat/chat-thread.tsx)
  can display actual tool-call traces, allowing users to see L1/L2/L3 loads.
- Paper chat creation has been changed at the service layer to require a
  Workspace containing the paper.

### 3.5 Phase 5 foundation: durable build jobs

- Schema v14 adds:
  - `workspace_build_jobs`
  - `workspace_paper_index_tasks`
  - `chat_context_snapshots`
  - `chat_claim_verifications`
- [`backend/app/repositories/workspace_builds.py`](../../backend/app/repositories/workspace_builds.py)
  has job enqueue, deduplication, lease, heartbeat, recovery, and per-paper
  task persistence.
- [`backend/app/services/workspace_builds.py`](../../backend/app/services/workspace_builds.py)
  starts a durable background supervisor from `main.py`.
- [`backend/app/api/routers/workspaces.py`](../../backend/app/api/routers/workspaces.py)
  changes `POST /api/workspaces/{workspace_id}/context-index/build` to enqueue
  a job and return `202 Accepted`, and exposes latest/job-status endpoints.

## 4. Immediate blockers to fix before broader work

### 4.1 Application import failure

`backend/app/repositories/workspace_builds.py` imports
`ensure_workspace_context_spec` from `context_specs`, but it actually lives in
`context_indexes`.

Correct the imports to the equivalent of:

```python
from ..services.context_indexes import (
    ensure_workspace_context_spec,
    workspace_fingerprint,
    workspace_scope_snapshot,
)
from ..services.context_specs import content_hash
```

Until this is fixed, importing `WorkspaceBuildExecutor` can prevent the backend
from starting.

### 4.2 Mojibake / malformed literals

At least these files contain text damaged by a previous write method:

- `backend/app/repositories/workspace_builds.py`
- `backend/app/services/workspace_builds.py`
- `backend/app/api/routers/chat.py`
- `backend/app/main.py`

Some output shown during inspection also indicates unterminated-looking Chinese
string literals in router/UI files. Run `python -m py_compile` on changed
backend modules and `npm run build` after repairing them. Prefer concise ASCII
error codes at service boundaries; localize only user-facing messages.

### 4.3 Paper chat API still rejects the required Workspace

`create_thread()` correctly requires `workspace_id` for paper chats, but
`POST /api/papers/{paper_id}/chat/threads` still contains the obsolete check:

```python
if payload.workspace_id is not None:
    raise ValueError("paper chat cannot bind a workspace")
```

Replace it with a call that passes `payload.workspace_id` into `create_thread`.
Map `paper not found` to 404 and missing/invalid Workspace scope to 422.

### 4.4 Builder tool ordering is prompt-only

The Builder prompt says to call `list_paper_sections` first, but the tool
registry does not enforce it. Add state to `BuilderContext`:

```python
listed_sections: bool
read_sections: set[str]
```

Then:

- set `listed_sections = True` in `list_paper_sections`;
- reject `read_paper_section` before catalog loading with
  `list_paper_sections_first`;
- reject `submit_paper_index` before at least one relevant section was read;
- keep the server-side evidence admission check as the final authority.

## 5. Remaining implementation plan

### Phase 0 completion: fully remove old product paths

1. Delete or fully disconnect old production modules and imports:
   - `backend/app/api/routers/research.py`
   - `backend/app/api/routers/knowledge.py`
   - legacy research repositories/services
   - `qa_agent.py`, free-form QA routes, and old full-paper access adapters
2. Remove old frontend routes and entry points:
   - `/runs/*`
   - research reports
   - project-analysis pages
   - "new research" workflow language
3. Keep a project only as a named paper collection. Rename the API/UI wording
   from "research project" where feasible to "paper collection".
4. Remove old tests rather than preserving retired architecture merely to make
   tests pass.

### Phase 2/5 completion: correct the build state machine

The current build executor is sequential and can render/complete while tasks
have been requeued. Fix it as follows:

1. Use bounded concurrency of 2--4 (start with `ThreadPoolExecutor(max_workers=2)`).
2. Use a separate SQLite connection in each worker.
3. Re-check workspace scope, ACL, document readiness, and `source_hash` when
   each paper task starts.
4. Retry one paper task up to its `max_attempts`; do not render while any task
   remains queued or running.
5. A terminal paper failure is isolated: save failed L2 status, preserve the
   error, and continue other papers.
6. Render L1 only from completed, current-source-hash, current-spec L2 indexes.
7. Complete the job only after every task is terminal. Summarize isolated
   failures in the job, but do not mark the whole job failed because one paper
   failed.
8. Refresh job heartbeat periodically during long builders, not just after each
   paper.
9. Remove the unused deterministic L2 helper from
   `context_indexes.py`:
   - `_deterministic_paper_index`
   - `_best_field_candidate`
   - `_topic_for_keys`
   - `_quote_from_section` if it has no remaining caller

There must be no hidden deterministic fallback that fabricates L2 evidence.

### Phase 3 completion: paper scope and frontend contracts

1. Add an API that lets a paper page discover Workspaces that contain that
   paper, for example `GET /api/papers/{paper_id}/workspaces`.
2. Require the user to select one such Workspace before creating a paper chat.
3. Ensure `get_thread()` and `list_threads()` reject/omit paper chats whose
   paper is no longer in their Workspace context scope.
4. Make paper chats use the same mandatory L1 -> L2 -> L3 policy as Workspace
   chats. Do not use the old L2 -> L3-only paper prompt.
5. Remove global L2 frontend calls:
   - `fetchPaperContextIndex`
   - `buildPaperContextIndex`
   - their query hooks
   - Paper Detail's standalone "build L2" button

### Phase 4: snapshots and claim verification

This phase has schema tables but no implementation yet.

1. Add a `context_compaction` service plus repository functions for:
   - validating snapshot `source_message_ids` against the thread;
   - validating all paper facts against current `section_evidence`;
   - saving only valid snapshots;
   - resolving `valid`, `stale`, `inaccessible`, and `invalid`;
   - reading the latest valid snapshot.
2. Change `_build_tiered_model_messages()` to load:

   ```text
   system prompt
   + latest valid snapshot
   + raw message tail after the snapshot
   + current user message
   ```

   Never delete or overwrite raw `chat_messages`.
3. Add `thread_id` to `AgentToolContext`, populated by `stream_run()`.
4. Implement `verify_evidence` as deterministic locator verification.
5. Implement `verify_research_claims` with strict structured semantic labels:

   ```text
   supported | partially_supported | unsupported
   ```

6. Persist claim-verification records in `chat_claim_verifications`.
7. Present locator status, semantic status, snapshot coverage, and snapshot
   status in the chat UI.

### Frontend: make tiered context observable

Rebuild the Workspace page into a context console:

- source collection/folder and paper scope;
- current Spec with version/hash, editable JSON, and hints;
- build-job phase, retries, task statuses, and isolated task failures;
- L1 Markdown plus fingerprint;
- per-paper L2 status, source hash, index Markdown, and evidence locators;
- links to read L3 sections;
- snapshot and verification summaries once Phase 4 is implemented.

The Paper Detail page should show L3 content and a Workspace selector, but L2
must remain tied to the selected Workspace rather than becoming a paper-global
artifact.

## 6. Known bad approaches to avoid

Do not make any of the following "temporary" fixes:

1. Do not re-add chunk, FTS, embedding, vector, full-text cursor, or RAG code
   to unblock an old test or UI.
2. Do not create a global `paper_context_indexes` replacement.
3. Do not put Workspace/Paper/Section branching into `agent_runtime.py`.
4. Do not mark a build job completed while a paper task is queued/running.
5. Do not silently use a stale L2 index after a spec/source/workspace change.
6. Do not allow paper chat outside a Workspace that contains the paper.
7. Do not accept model-generated L2 Markdown without server-side parsing and
   exact Section Evidence validation.
8. Do not use fuzzy quote matching as evidence. Only exact matching or a
   uniquely resolvable whitespace-normalized match is allowed.
9. Do not remove raw chat history after creating a snapshot.
10. Do not restore old research tests/APIs just to obtain green tests.
11. Do not rely on a successful HTTP enqueue response as proof L1/L2 was
    actually built; inspect the persisted job, paper tasks, L2 records, and L1
    index.

## 7. Required validation sequence

Perform these checks after fixing the blockers and again before handing off.

### 7.1 Schema validation

Fresh database:

```powershell
@'
from pathlib import Path
from backend.app.db.connection import connect
from backend.app.db.schema import init_schema

path = Path(".tmp-task3-verify/schema15.sqlite3")
path.parent.mkdir(exist_ok=True)
path.unlink(missing_ok=True)
with connect(path) as conn:
    init_schema(conn)
    print(conn.execute("PRAGMA user_version").fetchone()[0])
    print([r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'research_%'"
    )])
'@ | .\.venv\Scripts\python.exe -
```

Also create a v14 fixture/database and verify v14 -> v15 migration preserves
only paper collection membership and drops retired tables.

### 7.2 Build and type validation

```powershell
.\.venv\Scripts\python.exe -m py_compile backend\app\main.py `
  backend\app\repositories\workspace_builds.py `
  backend\app\services\workspace_builds.py `
  backend\app\api\routers\chat.py

.\.venv\Scripts\python.exe -m pytest backend\tests -q --basetemp=D:\tmp\paperwiki-task3
.\.venv\Scripts\python.exe -m mypy
npm run build
git diff --check
```

The existing test suite contains many retired Workflow/RAG tests. Replace those
tests with Task 3 tests; do not resurrect removed architecture to satisfy them.

### 7.3 Static architecture gate

Run this after production and frontend cleanup:

```powershell
rg -n -i --glob '!backend/app/db/migrations/**' --glob '!docs/**' `
  "paper_chunks|paper_chunks_fts|chunk_id|read_complete_paper|CompletePaperReadInput|embedding|vector|fts5|\brag\b" `
  backend/app src backend/tests
```

The intended end state is no matches in production code, frontend code, or Task
3 tests. Historical migrations and design documentation can describe retirement
but must not be active dependencies.

## 8. Minimum replacement test coverage

Add or rewrite tests for:

1. section extraction and section-reference normalization;
2. exact/unique whitespace evidence matching and ambiguous-match rejection;
3. strict Spec validation and bounded hints;
4. one paper producing distinct L2 indexes under two Workspace Specs;
5. Builder submit-only failure and enforced tool order;
6. build-job dedupe, recovery, retries, two-worker concurrency, and isolated
   paper failure;
7. deterministic L1 render from completed L2 indexes;
8. required L1 -> L2 -> L3 chat sequence for Workspace-bound paper chat;
9. snapshot validation plus post-snapshot raw message tail;
10. evidence locator states and supported/partially-supported/unsupported
    verification persistence;
11. no legacy chunk/RAG API or tool registration.

## 9. Suggested next working order

1. Repair imports, encoding, paper-chat API, and Builder ordering.
2. Validate fresh schema and v14 -> v15 migration.
3. Correct the durable build state machine and add concurrency.
4. Remove unused deterministic helpers and old live research/QA paths.
5. Add paper-to-Workspace scope API and complete Workspace-scoped frontend
   API/types/hooks.
6. Implement snapshots and evidence/claim verification.
7. Replace obsolete UI routes with the Workspace context console and
   Workspace-bound Paper Chat.
8. Rewrite tests, run the architecture gate, mypy, frontend build, and diff
   check.

The implementation is not yet ready for a user-facing "done" claim. The
critical metric for the next handoff is that the UI and persisted records prove
that real Builder-generated L2 entries, evidence validation, L1 rendering,
task-state transitions, snapshot use, and claim verification occurred.

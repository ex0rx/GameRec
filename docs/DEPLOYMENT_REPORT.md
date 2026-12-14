# GameRec deployment report and runbook

## Release status

The repository contains the production build, hosting configuration, catalogue transfer tooling and hosted inference adapters. The public deployment is pending. No cloud resources were created and no catalogue or personal data was transferred to a provider. The workspace had existing changes across the application and evaluation tooling. A release commit, hosted collection and public URL have yet to be recorded.

The public release is blocked on access to the free-tier projects. The workspace has no linked Vercel or Render project, no cloud database or vector endpoint configured for deployment, and no Groq credentials available for a live inference check. The owner needs to provide project access and configure secrets through the providers before cloud migration and HTTPS verification can proceed.

The launch requirements are semantic Discover, original hybrid recommendations, Steam login and sync, preferences, details, saved games and both explanation flows. New hosted accounts start fresh. Local development continues to use Docker Compose, local Qdrant, the HTTP embeddings container and Ollama by default.

## Changes

- Added a Python 3.13 production Docker image using locked runtime dependencies, a non-root user and one Uvicorn worker. Render sets the port, checks `/health` and uses manual deploys. The build context excludes local configuration, test data and artifacts.
- Added production settings for a small SQLAlchemy pool, Qdrant HTTPS with a server-side API key, and a `/ready` check for PostgreSQL and collection compatibility. `/health` checks only whether the API process can respond.
- Kept browser API traffic on the Vercel hostname through an ordered `/api/*` rewrite. Client-side routes fall back to the SPA. Preview builds have no route to the production backend. Hosted Steam sign-in and sync wait for the API to wake using bounded health reads before submitting the operation. The hosted sync budget defaults to 60 seconds for core work and 15 seconds for metadata enrichment. Library writes are never retried automatically.
- Added a Qdrant Cloud MiniLM option for query inference. It sends the existing prepared query to Qdrant and feeds results into the existing Discover filters and scorer. The numerical comparison tool checks the cloud model against the pinned local encoder on the same collection.
- Added Groq as a hosted explanation provider with structured output, existing response and reference validation, shared concurrency limits and a provider cooldown. Hosted explanation requests disclose external processing and redact 17-digit identifiers from model prompts. The configured Steam account identity, cookies and API credentials are kept out of prompts. Hosted Redis is disabled.
- Added a catalogue export, verification, import and index CLI. It validates model identity, timestamps, input hashes and normalized vectors. It copies only public metadata and current vectors. The importer lets PostgreSQL assign game row IDs and preserves Steam app IDs. Imports can resume after interruption by verifying identical records and rejecting conflicts. Qdrant collections are versioned by manifest checksum.

## Local verification

| Check | Result |
| --- | --- |
| Full Alembic replay on empty PostgreSQL 17 | Reached `d2a83c649fe1`. `alembic check` found no schema drift. |
| Backend non-integration suite | 1,220 passed and 4 skipped. The catalogue cases marked as integration were covered by the separate rehearsal. |
| PostgreSQL integration suite | 147 passed on a disposable PostgreSQL server. |
| Synthetic catalogue transfer | 5 passed. The rehearsal exported and verified a bundle, repeated the import in PostgreSQL, indexed into in-memory Qdrant and rejected a conflicting import. |
| Hosted explanation regression tests | 137 passed across both hosted routes and the existing Ollama flows. Hosted provider calls used test doubles. |
| Auth and search regression tests | 95 passed, including the cloud query path. |
| Frontend | TypeScript, ESLint and production builds passed. Mocked Chromium checks passed for the hosted build (3), the production build with Discover enabled (6) and the production build with Discover paused (1). The general browser suite passed 255 of 257 cases on the first run. Two fixtures assumed the Docker hostname. After updating them to use Playwright's configured origin, both passed on a focused rerun. |
| Production Docker build and smoke | Build passed. `/health` returned 200 and `/ready` returned 503 with unavailable storage. Startup memory was 114.1 MiB with 512 MiB available. This does not measure peak memory with live traffic. |
| Full local catalogue export | Exported 151,030 game and vector pairs with zero skipped records after checking the current model, descriptions, hashes and normalized vectors. The temporary bundle measured 1,484,942,072 bytes. This is the JSONL transfer size. |
| Full PostgreSQL import and repeat | Both runs verified 151,030 games and 151,030 vectors against the same bundle. The tables had zero users. The final database measured 615,749,299 bytes, below the 700 MB rehearsal target for a 1 GB allowance. First import took 2m 28s and repeat took 2m 1s on the local machine. Check the actual Neon storage dashboard after migration. |
| Full local Qdrant rebuild | Qdrant 1.19.1 verified all 151,030 points, payloads and vectors in `gamerec-hosted-c4d7e746ef21` in 5m 15s with 0.5 CPU and a 1 GiB memory cap. Background optimization later reported a green collection with all 151,030 vectors indexed. Local storage measured 1,013,702,129 bytes at CLI completion and 506,609,925 bytes after optimization. The container reached its memory cap during the build with zero out-of-memory events. Confirm capacity and inference on the managed cluster before launch. |
| Production API with the full reduced catalogue | A disposable production container with 0.1 CPU and 512 MiB RAM returned 200 for readiness, title suggestions, semantic search using the pinned local encoder and game details. A missing game returned 404. Peak cgroup memory was 159,666,176 bytes. The single search request took 0.52s locally. This run did not exercise Qdrant Cloud inference, provider networking or live Render traffic. |

The rehearsal bundle checksum was `c4d7e746ef210856df05368cd86f01d3ac3755f3893fa25200453ed255fe2e02`. A later export may have a different checksum if the source catalogue changes.

The reduced catalogue can omit familiar titles. Portal 2 exists in local PostgreSQL with no vector for the current model revision, so it was absent from the export and its details URL returned 404 in the rehearsal. The cloud parity probe uses Baldur's Gate 3 and Cyberpunk 2077 for exact-title cases because both were present in the exported catalogue.

No public Steam callback, provider quota or hosted explain/search quality result has been verified.

## Launch procedure

1. Review the existing worktree and identify a commit that contains the release code and migrations. Confirm the host projects are on Vercel Hobby, Render Free, Neon Free, Qdrant Cloud Free and Groq Free. Set provider usage notifications where available. For Render use a workspace with no payment method to avoid billed overages and accept suspension if bandwidth runs out. Use the included service domains and keep automatic production deploys disabled until the first release is verified. Prefer the nearest common region, starting with Singapore where available. [Render free service limits](https://render.com/docs/free) · [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [Neon pricing](https://neon.com/pricing) · [Qdrant Cloud limits](https://qdrant.tech/documentation/cloud/getting-started/)
2. From an environment that can reach the local database, set the existing model name and exact revision, then export and verify a bundle using the development database connection. Use a protected directory outside the repository. The export needs temporary disk space and requires the local database to already be on the reviewed Alembic head.

   ```bash
   uv run --locked python -m gamerec.scripts.hosted_catalogue export /protected/gamerec/catalogue.jsonl
   uv run --locked python -m gamerec.scripts.hosted_catalogue verify /protected/gamerec/catalogue.jsonl
   ```

3. In a separate shell with the direct secured Neon connection injected as `DATABASE_URL`, check the destination is empty and named for this release. Use `postgresql+asyncpg` and verified TLS (`ssl=verify-full` with asyncpg). Retain the same model name and revision. Set the HTTPS Qdrant origin and an index writer credential in this shell. The required `QDRANT_GAME_COLLECTION` setting can be a non-secret placeholder while indexing. The CLI prints the actual collection name. Pass the exact PostgreSQL hostname as `NEON_HOSTNAME` without a port. Historical Alembic upgrades drop tables, so replay the chain only before importing into the empty destination.

   ```bash
   uv run --locked alembic upgrade d2a83c649fe1
   uv run --locked alembic check
   uv run --locked python -m gamerec.scripts.hosted_catalogue import /protected/gamerec/catalogue.jsonl --target-host "$NEON_HOSTNAME"
   uv run --locked python -m gamerec.scripts.hosted_catalogue import /protected/gamerec/catalogue.jsonl --target-host "$NEON_HOSTNAME"
   uv run --locked python -m gamerec.scripts.hosted_catalogue index /protected/gamerec/catalogue.jsonl --target-host "$NEON_HOSTNAME"
   ```

   Save the final count, checksum, migration revision and printed collection name. Check PostgreSQL storage and Qdrant usage in the dashboards. Keep at least 30% of the free storage allowance available for growth before promoting the app. Stop on an unexpected row, point, model or checksum conflict. Keep the migration writer key separate from the API's collection-scoped read credential where provider controls allow it.

4. In the same operator environment, use the new collection name, `QUERY_EMBEDDING_PROVIDER=qdrant` and `EMBEDDING_SERVICE_URL` pointing to a reachable local copy of the pinned embedding service. Run `uv run --locked python -m gamerec.scripts.verify_hosted_embeddings`. Every probe should keep the top result, share at least 19 out of 20 results and have a maximum shared cosine score delta of 0.003. Confirm the results in the existing hybrid Discover flow as well. If the cloud model is incompatible, a compatible pinned HTTP encoder on a verified free service is the only fallback in the current implementation. Keep the release unpromoted if neither passes. [Qdrant Cloud inference](https://qdrant.tech/documentation/embeddings/qdrant-cloud-inference/)
5. Confirm `openai/gpt-oss-20b` works in the Groq Free account and that paid usage is disabled. Enable Zero Data Retention before using real account history. Test both explanation flows with synthetic context first. Verify valid JSON, factual grounding, valid history references and useful errors for quotas and timeouts. [Groq models and limits](https://console.groq.com/docs/rate-limits) · [Structured outputs](https://console.groq.com/docs/structured-outputs) · [Data controls](https://console.groq.com/docs/your-data)
6. Supply the Render Blueprint values using provider secret settings. Set `AUTH_FRONTEND_ORIGIN` to the stable Vercel HTTPS origin and `AUTH_PUBLIC_BASE_URL` to that origin plus `/api`. Set `DATABASE_URL`, `STEAM_API_KEY`, `QDRANT_URL`, `QDRANT_API_KEY`, `QDRANT_GAME_COLLECTION`, `EMBEDDINGS_MODEL_NAME`, `EMBEDDINGS_MODEL_REVISION` and `GROQ_API_KEY`. Use an application role with only the table and sequence privileges it needs. Keep administrative credentials outside the API service. Check Render logs using synthetic requests before conducting real Steam login. [Render Blueprint reference](https://render.com/docs/blueprint-spec)
7. Configure Vercel's project root as `frontend`, Node.js 24.x and the system environment variable `VERCEL_ENV`. Set `RENDER_API_ORIGIN` to the Render HTTPS origin in Production only. Set `VITE_API_BASE_URL=/api`, `VITE_HOSTED_DEPLOYMENT=true` and `VITE_DISCOVER_SEARCH_ENABLED=true` for Production. The frontend uses only public settings. Vercel's external rewrite has a 120-second limit. Render's free backend typically takes about a minute to wake after 15 minutes idle. [Vercel programmatic config](https://vercel.com/docs/project-configuration/vercel-ts) · [Vercel proxy limits](https://vercel.com/docs/limits) · [Render cold starts](https://render.com/docs/free)
8. Smoke-test the stable HTTPS origin before sharing it publicly. Check that API and SPA requests route correctly. Complete real Steam sign-in, session checks and logout. Verify ownership, CSRF, no-store responses, private libraries, repeat sync, saved games, preference changes, personalised recommendations, title suggestions, semantic Discover, details and both explanations. Verify callback parameters, private account IDs and credentials stay out of accessible ingress and app logs. Inspect cold and warm latency, 429 responses, unavailable dependency states and peak Render memory. Record any platform constraints that block a safe release.

## Operations and recovery

- Record the release commit, Vercel and Render deployment identifiers, public URL, Alembic revision and catalogue checksum with the release. Monitor free storage, compute and egress in provider dashboards. Render may suspend service when bandwidth runs out. Qdrant free clusters suspend after a week without use and can be deleted after four weeks. Check both dashboards before sharing the demo after a long idle period. [Qdrant free-cluster lifecycle](https://qdrant.tech/documentation/cloud/getting-started/)
- Retain the checksummed catalogue export and a protected PostgreSQL backup before schema changes. Test database restore into separate empty storage. Keep hosted backups containing personal data out of source control and restrict access. A lost Qdrant collection can be rebuilt from its catalogue bundle and intact matching PostgreSQL data. The index command checks the manifest's rows and leaves any later library additions in PostgreSQL.
- For application regressions, restore the previous verified frontend and API versions together and keep the live database schema. Retain the previous compatible collection when publishing an index update. If there is no safe release to restore, suspend public access while diagnosing the issue. Use a forward fix for schema problems and rehearse restoration before switching database connections.

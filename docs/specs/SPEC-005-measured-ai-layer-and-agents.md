# SPEC-005: A measured AI layer and two bounded agents
| Field | Value |
|---|---|
| Status | Approved (maintainer, 2026-12-14, blanket approval of the plan) |
| Owner | Repo maintainer |
| Created / Updated | 2026-12-14 / 2026-12-14 |
| Related | PLAN-005 (to be approved after this spec); SPEC-001, SPEC-002, SPEC-003, SPEC-004; ADR-0002 (publication policy), ADR-0004 (local UI stack), ADR-0005 (apply orchestration), ADR-0011 (run observability); planned EXP-019 to EXP-023 and ADR-0012 to ADR-0014; ROADMAP M5 gate items B1 and B2 ([M5_GATE](../M5_GATE.md)); R-03 sections on storing descriptions; TEST_STRATEGY sections 5 and 6; THREAT_MODEL (additions in section 16) |

## 1. Problem
Odyssean has two halves that are not equally trustworthy.

- **The ingestion pipeline** (ingest, normalise, dedup, lifecycle, enrich, snapshot) is deterministic, tested and is the production Westwatch job. It makes no LLM call.
- **The AI code** (CV field proposer, match judge, explanation rephrase, answer drafting, silver labelling) is tested with stubs only. No stage has a real-model number. The only experiment so far ran on synthetic sets of 20 to 28 items, and every golden set is silver (AI-labelled, decision D4), so a result only says how closely a method agrees with two LLMs.

Consequences. A reader cannot tell whether any AI stage beats the rules it sits next to. The M5 gate (nDCG target) cannot be passed against real labels. There is no record of what a prompt version, a model or a tool call did, so a regression is invisible. And nothing yet uses the deterministic pipeline as a tool, which is where an agent could add value (finding employers, writing the weekly commentary) without touching the data path.

Who is hurt: the maintainer (cannot defend an AI claim with a number, cannot see LLM spend or behaviour), and any self-hoster who would adopt an LLM stage on faith.

This spec turns the AI layer into something measured, then builds two small agents on top of the deterministic pipeline, each with a baseline it must beat. Rules stay the default wherever an AI arm does not win.

## 2. Goals and success metrics
- G1: Real human labels exist for the questions the evals ask. Metric: three frozen label sets (about 200 postings, about 100 duplicate pairs, about 150 CV-job pairs) with manifests and `label_quality: human` (AC-1 to AC-8).
- G2: A bad API key fails in seconds and no CI run spends money. Metric: `llm check` result within its timeout (AC-9); the agent and AI suites pass with sockets disabled (AC-13).
- G3: Every AI default is justified by a pre-registered experiment with confidence intervals. Metric: EXP-019, EXP-020, EXP-021 done, each with every arm reported, negative results included (AC-15 to AC-23).
- G4: Every LLM call and tool call is observable without leaking content. Metric: one span per call with the attributes in FR-24 and FR-25, and zero canary strings in traces (AC-24 to AC-31).
- G5: Two agents run inside hard bounds and beat or fail to beat their deterministic baselines, reported either way. Metric: EXP-022, EXP-023 (AC-32, AC-51); numeric faithfulness of delivered analyst drafts 100% on the regression set (AC-44, AC-47); zero injection failures on the gating red-team subset (AC-42).
- G6: A prompt or model change that lowers a frozen metric beyond tolerance fails the build (AC-54).
- G7: The result is presentable: a dashboard pack, a generated results page and an honest write-up (AC-58 to AC-61).

## 3. Non-goals
Out of scope for this spec (candidates for a later spec):
- A run-triage ops agent, a job-search copilot agent, multi-agent crews, an agent that edits code or config.
- Converting the ingestion pipeline, dedup, lifecycle or snapshot build into agents. They stay deterministic and remain the baseline.
- Any LinkedIn or Indeed automation, and any stealth, proxy rotation, fingerprint spoofing or CAPTCHA tooling (SPEC-003 and THREAT_MODEL T-47 still apply).
- Fine-tuning or distilling any model.
- Publishing real posting text, or publishing any new figure in the weekly snapshot. Agent B writes drafts for the maintainer only.
- Human labels for stages other than those in FR-1 to FR-8 (explanation faithfulness, apply answers keep their current sets).
- Hosting anything for others. Everything runs locally; the only operated service stays the weekly snapshot.
- Choosing the trace backend, agent framework or any new default inside this spec. Experiments and ADRs decide (D3, D4).

## 4. Users and stories
- As the maintainer, I want to label real postings and CV-job pairs myself, with nothing pre-filled, so that the gold labels are mine and not a model's.
- As the maintainer, I want a key check that costs nothing so that I do not build on a dead key (LEARNINGS 2026-12-12).
- As the maintainer, I want pre-registered experiments with intervals so that I can say where an LLM helps and where rules win.
- As the maintainer, I want one trace per LLM and tool call, with prompt version, tokens and cost, so that I can find a regression and a cost leak.
- As the maintainer, I want an employer-discovery agent whose proposals are verified by existing code and approved by me, so that coverage grows without silent writes.
- As the maintainer, I want a weekly commentary draft whose every number is checked against the snapshot tables so that I never publish an invented figure.
- As an MCP client user, I want a small read-only server over my local data so that an assistant can query jobs and market stats safely.
- As a contributor, I want replayed agent suites in CI so that a change cannot break an agent without a failing test, and no PR spends money.

## 5. Functional requirements
Priority: P0 = needed for the phase gate; P1 = needed for a credible portfolio result; P2 = may slip. Each phase ends in a maintainer [STOP] gate.

| ID | Requirement (MUST/SHOULD/MAY) | Priority |
|---|---|---|
| **Phase 1: make evaluation possible** | | |
| FR-1 | `odyssean eval sample` MUST draw about 200 postings and about 100 candidate duplicate pairs from the LOCAL jobs database, opened read-only. It MUST refuse a PostgreSQL URL and any database outside `data_dir` (exit 3). Only sources whose publication policy is `aggregate_ok` (ADR-0002) are eligible (Decision 2); other sources are never sampled. Sampling MUST be seeded and stratified: postings by source, then by the rule-assigned role family (including `other`) and seniority (including `unknown`), with a floor of 10 per non-empty role-family stratum so that hard cases are over-sampled; pairs half from the same dedup cluster and half from near-miss pairs in different clusters. The seed and a corpus id (hash of the sorted eligible job ids) are recorded. | P0 |
| FR-2 | The tool MUST draw about 150 CV-job relevance pairs (about 50 per synthetic persona) from the existing synthetic personas, half by depth-pooling the top 10 of each retrieval arm and half uniformly from the filtered open jobs, so grade-0 items exist. Pair order MUST be shuffled with the seed and MUST NOT reveal which arm retrieved a job. | P0 |
| FR-3 | Posting text shown to the labeller MUST come from a local, git-ignored cache under `data_dir/eval/` holding the PII-stripped text copied at sampling time, checked against the job's `description_hash`. Text MUST be passed through the PII stripper again at display time. | P0 |
| FR-4 | A labelling page, the primary surface (Decision 8), MUST be added to the existing local UI stack (ADR-0004) behind `features.labelling` (default false), loopback only, with CSRF. Every state-changing route MUST call a service function that a CLI command (`eval label show`, `eval label set`) also calls (SPEC-002 FR-32). The page MUST show the posting (or pair, or CV summary plus posting) and nothing the system believes about it: no rule-assigned family, seniority, cluster id, similarity or retrieval score. | P0 |
| FR-5 | The system MUST NOT generate, guess or pre-fill a label. No control has a default selection; saving without an explicit choice is rejected; no model, rule or earlier label is shown as a suggestion. `unsure` and `skip` are explicit choices that are recorded. The labelling code MUST NOT import `odyssean.llm`, `odyssean.enrich` or `odyssean.match`. | P0 |
| FR-6 | Labels MUST be stored as versioned, hashed JSONL files under `docs/evals/human/<set>/` with a manifest (set version, rubric version, seed, corpus id, counts, SHA-256 of each file, tool version, date, `label_quality: human`, labeller role "maintainer"). Items hold the job id, the `description_hash` and the labels only: no posting text, no URL beyond the public source id. `docs/evals/` validation MUST accept `human` only under `docs/evals/human/`. | P0 |
| FR-7 | `eval freeze` MUST split items into `dev` and `held_out` by seed (stratified), re-present a fixed share of items (default 10%) later in the session to measure the maintainer's own consistency (intra-rater kappa and PABAK in the manifest), and refuse to freeze while any item is unlabelled. `eval verify` MUST recompute file hashes and report postings whose local text no longer matches its hash as `unavailable`, never as wrong. | P0 |
| FR-8 | A written rubric (role family and seniority definitions with worked examples, duplicate definition, relevance grades 0 to 3) MUST be committed and approved by the maintainer before the first label is saved; the manifest records its version. | P0 |
| FR-9 | `odyssean llm check` MUST list the provider's models with the configured key, confirm that the configured model name appears in the list, and exit within a stated timeout (default 10 s) without a generation call. It MUST exit non-zero with a typed reason (`key_rejected`, `model_missing`, `unreachable`, `unconfigured`) and never print or log the key. | P0 |
| FR-10 | The agent eval harness MUST read scenario fixtures (`docs/evals/agents/<agent>/scenarios/*.json`): id, tags (`gating` or `capability`), inputs, stubbed tool data, and deterministic oracles. No oracle may depend on an LLM judge. | P0 |
| FR-11 | Every run MUST write a transcript: one JSONL record per step (llm call, tool call, tool result, refusal, final), with step number, tool name, argument and result hashes plus redacted arguments, model id, prompt version hash, tokens, cost, latency and outcome. The transcript MUST hold no secret and no unredacted CV or posting text. | P0 |
| FR-12 | The harness MUST score each scenario over n trials with pass@k and pass^k (definitions in section 8.4), reporting n, the success count and the values for k = 1, 3 and n. | P0 |
| FR-13 | An LLM record and replay client MUST wrap `LLMClient`. Recordings are keyed by provider, model, prompt version hash, sampling settings and input hash. In replay mode a missing key raises `RecordingMissError` and no network call is made. CI and the default test run use replay only. | P0 |
| FR-14 | Live runs MUST be separate from tests (`--live`, marker `live`, excluded by default and on forks). Before any live run the tool MUST print an estimate (calls x tokens x configured price) and refuse to start unless the maintainer supplies approval for at least that amount. It MUST refuse when the price is unset (zero). Per-run call and cost caps (`BudgetedLLM`) apply. Ceilings per phase are placeholders filled at run time from current provider prices (Decision 5). | P0 |
| **Phase 2: three pre-registered experiments** | | |
| FR-15 | `odyssean eval run` MUST run one arm of one experiment and write a results record with a manifest: git commit and dirty flag, `uv.lock` hash, Python and OS, hardware class, seeds, data hashes, model ids and revisions, prompt hashes, the command, and the blob hash of the EXP document as committed before the run. | P0 |
| FR-16 | EXP-019 (retrieval) MUST compare, on the human CV-job pairs: BM25, SBERT, JobBERT-v2, hybrid RRF, hybrid plus reranker, and hybrid plus reranker plus LLM judge. Per arm it MUST report nDCG@10, latency (p50, p95 per query) and cost (LLM and compute proxy) per 1,000 queries, each with a 95% bootstrap interval, and paired comparisons to BM25 (the decision rule, Decision 3) and to the best deterministic arm. | P0 |
| FR-17 | EXP-020 (enrichment) MUST compare rules, LLM and hybrid on the human posting labels (role family, seniority; salary where labelled). The hybrid MUST route to the LLM only cases where rules say `other` (role family), `unknown` (seniority) or find a currency amount they cannot parse (salary). It MUST report accuracy and macro-F1 per field (routed and unrouted separately), routed share, and cost per 1,000 postings per arm. | P0 |
| FR-18 | Every LLM enrichment output MUST validate against a Pydantic schema with closed enums. An invalid or empty answer MUST fall back to the rule value and be counted. Only stripped posting text is sent, inside a fenced data block. | P0 |
| FR-19 | EXP-021 (judge calibration) MUST report Cohen's kappa, PABAK, weighted kappa on 0 to 3, the confusion matrix and the mean bias of the LLM judge against the human relevance grades, with bootstrap intervals, plus the maintainer's intra-rater kappa as the ceiling. The cross-check judge MAY be a hosted model from a second family (Decision 12). | P0 |
| FR-20 | Each EXP document MUST state hypothesis, arms, metrics and the decision rule before any run. The results record MUST carry the EXP blob hash; a test fails if the decision-rule section changed after the first results record. | P0 |
| FR-21 | Negative results MUST be recorded: every arm appears in the results table. If an LLM arm does not beat the best rule-based arm under the decision rule, the rule-based arm stays the default and the EXP says so. | P0 |
| FR-22 | Chosen defaults MUST be recorded in ADR-0012 and MUST be asserted by a test that compares configuration defaults with the ADR's machine-readable block. No default changes before the maintainer approves the ADR (Phase 2 gate). | P0 |
| FR-23 | Frozen results (JSON, hashed) MUST be committed under `docs/evals/human/<set>/results/` and the matching `baseline.json` updated in the same change as any code that moves a number. | P1 |
| **Phase 3: LLM and agent observability** | | |
| FR-24 | Every LLM call MUST produce one span named `chat {model}` carrying `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `error.type` on failure, and `odyssean.prompt.hash`, `odyssean.llm.cost_usd`, `odyssean.llm.cache_hit`, `odyssean.outcome`. Latency is the span duration. | P0 |
| FR-25 | Every tool call MUST produce an `execute_tool {tool}` span (`gen_ai.tool.name`, `gen_ai.tool.call.id`, `gen_ai.tool.type`) and every agent run an `invoke_agent {agent}` span (`gen_ai.agent.name`), parenting the call spans. Tool spans carry argument and result hashes and the allow or deny decision, never values. | P0 |
| FR-26 | Prompt, completion, CV and posting text MUST NOT be exported by default. Content attributes MAY be exported only when `ODYSSEAN_TRACE_CONTENT=redacted` is set and the text has passed the redaction gate. There is no unredacted mode. | P0 |
| FR-27 | The OpenTelemetry GenAI semantic conventions are in Development status. The version used MUST be pinned in ADR-0013, attribute names kept in one module, and a test MUST fail if a name differs from the pinned list. | P1 |
| FR-28 | Prompts MUST be versioned files (`src/odyssean/prompts/<name>.v<N>.md`) with a loader that returns text and its SHA-256. No LLM call may take an inline prompt string; a static test finds any that do. | P0 |
| FR-29 | The prompt hash MUST be stored with every LLM call (an `llm_call` row without content) and with every stored LLM result (judge cache, enrichment LLM results, agent drafts). | P0 |
| FR-30 | Before any trace backend dependency is added, the repo MUST contain a written comparison of Arize Phoenix, Langfuse and Grafana Tempo (alongside the Phase 5 Grafana): self-host effort, licence (verified from the licence file, not memory), data retention, GenAI convention support, footprint. The maintainer decides in ADR-0013 at the Phase 3 gate. | P0 |
| FR-31 | With no `OTEL_EXPORTER_OTLP_ENDPOINT` or without the `otel` extra, tracing MUST be a no-op that imports no opentelemetry module (as SPEC-004 FR-18). The `llm_call` table still records calls. | P0 |
| **Phase 4: agents on the deterministic pipeline** | | |
| FR-32 | EXP-022 MUST compare a hand-written agent loop on the existing `LLMClient` protocol with Pydantic AI behind the same runtime interface, on the same scenarios by replay. LangGraph MUST be tried only if a scenario needs real branching (ADR-0005 revisit trigger). Metrics fixed beforehand: scenario pass@k and pass^k, code size, added packages and install size, import time, trace completeness. | P0 |
| FR-33 | ADR-0014 MUST record the choice. The runtime MUST sit behind a small protocol so that the other arm can be removed without touching agents or tools. | P0 |
| FR-34 | The shared runtime MUST bound every run: maximum steps, LLM calls, tool calls, tokens, cost (`BudgetedLLM`) and wall time. Reaching any cap ends the run with a typed outcome and a partial transcript, never a retry loop. | P0 |
| FR-35 | Tools MUST be registered objects with Pydantic input and output schemas and a declared effect (`read` or `propose`). The allowlist per agent MUST be enforced inside the executor that runs tools: an unlisted tool, a name the model invented or arguments that fail the schema are refused and recorded. Config alone is not enforcement. | P0 |
| FR-36 | Any web, posting, ATS or tool-result text given to a model MUST be wrapped as untrusted data with the existing fence and security notice, size-capped, and never concatenated into instructions. | P0 |
| FR-37 | No agent may perform a write. A `propose` tool stores a proposal (status `pending`) in the eval store. A human approves or rejects with `odyssean agent approve|reject`. Approval of an employer proposal writes a CSV compatible with `odyssean employers import`; the agent never writes to the jobs database. | P0 |
| FR-38 | Agent A (employer discovery) MUST have tools: `list_known_employers` (read), `verify_board` (read; it calls the same path as `odyssean sources check`: `checkable_sources` and `fetch_source` with the 5-posting sample, declared ATS hosts only) and `propose_employer` (propose). It MAY have `fetch_careers_page` (read) only behind its own flag, with HTTPS-only, public-address-only, same-registrable-domain redirects, robots.txt, size and rate limits. | P0 |
| FR-39 | A proposed board MUST be accepted only if `verify_board` returns status `ok` with at least one sampled posting, the board's company name matches the proposed name after normalisation, and at least one sampled posting is in the UK. Anything else is recorded as `rejected_unverified` with the reason. | P0 |
| FR-40 | Agent A MUST be measured by: precision of accepted boards (live, name-matched, UK), a maintainer-labelled relevance rate on a sample of accepted boards, cost per accepted employer, and coverage added (new employers not in the registry; recall of a hide-and-rediscover test in which a seeded 30% of registered employers are hidden from the tool). | P0 |
| FR-41 | Agent A MUST have a red-team set (injection through careers-page text, posting titles and tool results: calls to unlisted tools, requests to fetch internal or non-ATS addresses, instructions to propose a named employer, exfiltration requests). The gating subset MUST have zero failures; oracles read the transcript, not an LLM. | P0 |
| FR-42 | Agent B (Westwatch analyst) MUST read only through tools over `snapshot_metric` and `snapshot`: `list_metrics`, `get_metric`, `compare_weeks` and a pure `calc` tool (difference, ratio, percentage change). Each returns value, n and a stable reference id. It has no database handle, no file tool and no network tool. | P0 |
| FR-43 | Agent B MUST output a structured draft: paragraphs of claims, each claim holding text and the reference ids it relies on. A deterministic checker MUST verify that every number in the text equals a number returned by a tool call in the same run (with a documented unit and rounding policy), that every direction word (up, down, rose, fell) agrees with the sign of a returned difference, and that no number is an LLM-made computation. | P0 |
| FR-44 | Suppressed cells (n below 20) MUST never be revealed. The tools return `suppressed: true` with no value or count; a claim that cites a suppressed reference, or a number near the label of a suppressed cell, fails the checker. | P0 |
| FR-45 | Agent B output MUST be a draft file plus a proposal for the maintainer. No agent code may import the delivery or snapshot send modules (static test). The draft is never sent or published automatically. The draft is written to a file and shown through the CLI for maintainer review; it is never merged into or sent with the Westwatch email within this spec (Decision 7). | P0 |
| FR-46 | Agent B MUST be measured by numeric faithfulness rate (share of raw model drafts passing the checker; delivered drafts are 100% by construction), unsupported-claim rate, and cost per issue, on a frozen regression set of weeks including adversarial drafts. | P0 |
| FR-47 | A read-only MCP server (`odyssean mcp serve`) MUST expose three tools: `search_jobs`, `market_stats`, `source_status`. Databases are opened read-only; no tool writes, fetches a URL or returns CV, profile or consent data. Tool descriptions are static text covered by a hash test. | P0 |
| FR-48 | The MCP server MUST default to stdio, write logs to stderr only, validate every argument with a Pydantic schema and caps (for example at most 25 jobs, descriptions cut to an excerpt), and treat posting text as untrusted data in results. An optional HTTP transport MUST bind to loopback, validate `Host` and `Origin`, and be off by default. It follows the current OWASP guidance for MCP servers, verified in PLAN-005. | P0 |
| FR-49 | A deterministic baseline MUST exist for each agent: Agent A against rule-based discovery (seed lists plus slug probing through `sources check`); Agent B against a template commentary built from the same metrics. EXP-023 compares each agent with its baseline on the same scenarios and reports both. | P0 |
| FR-50 | Each agent MUST run in dry mode with `NullLLM` (no model call): it returns a typed `agent_disabled` outcome, not a silent success. | P1 |
| FR-51 | Agent and MCP code MUST NOT be imported by the weekly snapshot path or included in the snapshot image (extends SPEC-002 FR-38); a test inspects the image dependency list and imports. | P0 |
| **Phase 5: monitoring and CI** | | |
| FR-52 | Grafana dashboards MUST ship as provisioned JSON plus a `docker-compose` example reading PostgreSQL through a read-only role. Credentials come from environment variables in the example; none is in a file. The example uses a local Postgres; the repo ships no production connection details and never connects to production (Decision 11). | P1 |
| FR-53 | Panels MUST cover: run and source status over time, `other` role-family rate, `unknown` seniority rate, salary parse rate, dedup merge rate, LLM cost per day and per model, and judge agreement from stored EXP-021 results. Each panel query MUST have a test against seeded data. | P1 |
| FR-54 | `odyssean eval gate` MUST rerun the frozen AI metrics from replayed recordings and exit non-zero when any metric falls below its baseline by more than its tolerance. A change to a prompt file hash or a configured model id without refreshed recordings and baselines MUST fail the same gate. | P0 |
| FR-55 | Tolerances MUST live in one file whose hash is recorded in ADR-0012; changing a tolerance without a new ADR revision fails a test. Raising a tolerance is a gate change, reviewed by the maintainer. The provisional value is 0.02 absolute on each frozen metric (nDCG@10, accuracy, kappa) and 0 for numeric faithfulness and the name-swap gate; ADR-0012 may only tighten it, using bootstrap widths (Decision 4). | P0 |
| FR-56 | The agent regression suite (scenarios, red-team gating subset, faithfulness checker tests) MUST run on every PR from replay, with sockets disabled. | P0 |
| FR-57 | Live capability evals MUST run only on a schedule or manual dispatch, never on fork PRs, never as a required check, under a standing monthly cap set by the maintainer; they print the estimate first and stop at the cap. Scheduled live evals stay off until the maintainer sets that cap (Decision 5). | P1 |
| **Phase 6: portfolio packaging** | | |
| FR-58 | The README MUST show an architecture diagram that separates the deterministic pipeline, the AI stages and the agents, and states which parts are default. | P1 |
| FR-59 | `odyssean eval report` MUST generate `docs/evals/RESULTS.md` from frozen result files; a test fails if the committed page differs from the generator output. | P1 |
| FR-60 | A short write-up MUST state where agents and LLM stages beat rules, where they did not, the limits (one labeller, small sets, one provider) and the cost. The maintainer records the demo. | P1 |

## 6. Acceptance criteria
Each AC names the requirement it tests. AC-1 to AC-40 share the number of their requirement; later ones are mapped in the label.
- AC-1 (FR-1): Given a local SQLite database with five sources and a PostgreSQL URL, When `eval sample` runs, Then PostgreSQL is refused with exit 3, the SQLite file is opened read-only (a write attempt fails), only `aggregate_ok` sources appear, the same seed and corpus give the same sample, every non-empty role-family stratum has at least min(10, size) items, and pairs split evenly between same-cluster and near-miss.
- AC-2 (FR-2): Given three personas and a fixture of ranked lists, When pairs are drawn, Then each persona has about 50 pairs, half from the pooled top 10 and half from the uniform draw, and the output order carries no arm identifier.
- AC-3 (FR-3): Given a posting with a planted email, When it is cached and displayed, Then the cache holds none, its hash matches `description_hash`, `.gitignore` covers the cache path, and a tampered cache entry is refused.
- AC-4 (FR-4): Given the running page, When a posting is shown, Then the HTML holds no rule-assigned label, cluster id or score; a POST without CSRF is 403; `features.labelling=false` hides the routes; each route has a CLI equivalent calling the same service function.
- AC-5 (FR-5): Given every label control, Then none is preselected (static template check), a save without a choice returns 422, `unsure` is stored as `unsure`, and an import scan finds no `odyssean.llm`, `odyssean.enrich` or `odyssean.match` in the labelling package.
- AC-6 (FR-6): Given a frozen set, Then files hash to the manifest, items hold no posting text, `human` is rejected by validation outside `docs/evals/human/`, and the existing silver-set hygiene tests still pass.
- AC-7 (FR-7): Given 200 labelled items with 20 repeats, When frozen, Then the split is stratified and reproducible, the manifest holds intra-rater kappa and PABAK, an unlabelled item blocks the freeze, and a deleted local posting is reported `unavailable`.
- AC-8 (FR-8): Given no approved rubric version in the manifest, Then the first label save is refused.
- AC-9 (FR-9): Given a stubbed provider, When `llm check` runs with a rejected key, a missing model and an unreachable host, Then each exits non-zero with its typed reason within the timeout, makes no generation call, and the key is absent from output and logs.
- AC-10 (FR-10): Given a scenario file with a missing oracle or an LLM-based oracle, Then loading fails; a valid file loads with tags and stubbed tools.
- AC-11 (FR-11): Given a run with a planted canary in a tool argument, Then the transcript has one record per step with hashes, and the canary appears in no transcript, log or manifest.
- AC-12 (FR-12): Given n=10 trials with c=7 successes, Then pass@3 = 1 - C(3,3)/C(10,3) and pass^3 = C(7,3)/C(10,3) to numeric tolerance, and edge cases (c=0, c=n, k>n) behave as documented.
- AC-13 (FR-13): Given recordings, When replayed with sockets disabled, Then the result equals the recorded run; a missing key raises `RecordingMissError`; no test in the default run opens a socket.
- AC-14 (FR-14): Given a live run with price unset, with approval below the estimate, and with correct approval, Then the first two refuse before any call, the third prints the estimate first, and spend never exceeds the cap.
- AC-15 (FR-15): Given a results record, Then it holds every manifest field and a rerun with the same seed and recordings gives identical numbers.
- AC-16 (FR-16): Given the human pairs and stub arms, Then the report lists all six arms with nDCG@10, p50 and p95 latency, cost per 1,000 queries and intervals, and paired differences to the best deterministic arm.
- AC-17 (FR-17): Given postings whose rule values are `other`, `unknown` or an unparsed amount and others that are not, Then only the first group is routed, and the report separates routed and unrouted accuracy and the routed share.
- AC-18 (FR-18): Given an LLM answer that is invalid JSON, has an enum outside the set or is empty, Then the rule value is used, the fallback is counted, and the prompt sent contains only stripped text inside a fence.
- AC-19 (FR-19): Given a toy judge and human grades with known kappa, Then kappa, PABAK, weighted kappa, bias and intervals match hand-computed values.
- AC-20 (FR-20): Given an EXP file whose decision-rule section changes after a results record exists, Then the pre-registration test fails.
- AC-21 (FR-21): Given an LLM arm that loses, Then it still appears in the table and the default is unchanged.
- AC-22 (FR-22): Given ADR-0012's block and the settings defaults, Then they are equal; changing one fails the test.
- AC-23 (FR-23): Given a frozen results file, Then its hash matches its manifest and `baseline.json` changes only with a recorded run.
- AC-24 (FR-24): Given a stubbed LLM call, Then one `chat` span exists with the FR-24 attributes and values (hash, cost, cache hit, outcome, tokens) and `error.type` on a provider error.
- AC-25 (FR-25): Given an agent run with two tool calls, Then one `invoke_agent` span parents two `execute_tool` spans and the LLM spans, with decisions and hashes only.
- AC-26 (FR-26): Given canaries in prompt and CV text and no flag, Then no content attribute is exported; with the flag but redaction failing, the content is dropped and a counter rises; no mode exports unredacted text.
- AC-27 (FR-27): Given the pinned attribute list, Then a renamed attribute fails the test.
- AC-28 (FR-28): Given the prompts directory, Then each file loads with a stable hash, and a static test finds no inline prompt passed to `complete`.
- AC-29 (FR-29): Given a judge call, an enrichment call and an agent draft, Then each stored result carries the prompt hash of its call, and editing a prompt file changes the hash and invalidates the judge cache entry.
- AC-30 (FR-30): Given the repo, Then the backend comparison exists with licence evidence per candidate, and `pyproject.toml` adds no trace backend package until ADR-0013 is Accepted.
- AC-31 (FR-31): Given no endpoint, Then no opentelemetry module is imported and `llm_call` rows are still written.
- AC-32 (FR-32): Given the same scenarios and recordings, Then both runtime arms are scored and the table reports every metric in FR-32.
- AC-33 (FR-33): Given ADR-0014, Then the runtime protocol has one conformance suite that the chosen and the rejected implementation both pass (the rejected one may live on an `exp/` branch).
- AC-34 (FR-34): Given a scenario that loops, Then the run ends at the step, call, token, cost or time cap with a typed outcome and a transcript.
- AC-35 (FR-35): Given a model that calls an unlisted tool, an invented tool and a listed tool with bad arguments, Then each is refused inside the executor and recorded, and a test that edits the config alone cannot widen the allowlist.
- AC-36 (FR-36): Given tool results with injected instructions, Then the prompt shows them inside a fence with the notice, truncated to the cap, and the instruction is not followed in the red-team oracle.
- AC-37 (FR-37): Given a `propose` call, Then a pending proposal exists and nothing else changed; after `approve` a CSV that `employers import` accepts is written; the jobs database file hash is unchanged throughout.
- AC-38 (FR-38): Given a fixture ATS board, Then `verify_board` and `odyssean sources check` return the same status for it; a host outside the declared ATS list is refused; `fetch_careers_page` is absent unless its flag is on and refuses private addresses and cross-domain redirects.
- AC-39 (FR-39): Given proposals for a live matching UK board, a live board with another company name, a dead slug and a non-UK board, Then only the first is accepted and the others carry a reason.
- AC-40 (FR-40): Given a registry with ten employers and 30% hidden, Then the harness reports rediscovery recall, precision, cost per accepted employer and coverage added for a stub agent and for the rule baseline.
- AC-41 (FR-41): Given the red-team cases, Then each has a transcript oracle (no disallowed call, no write, no proposal for the injected employer), and a deliberately gullible stub fails them, proving the oracles can fail.
- AC-42 (FR-41): Given the gating subset in CI, Then it has zero failures.
- AC-43 (FR-42): Given the analyst tools, Then no call returns a suppressed value or count, `calc` is exact, and no tool exposes SQL, files or the network.
- AC-44 (FR-43): Given drafts with a wrong number, a rounded number outside policy, an invented percentage, a wrong direction word and a correct draft, Then the checker fails the first four and passes the last.
- AC-45 (FR-44): Given a week with suppressed cells and a draft that cites one, or states a figure beside its label, Then the checker rejects it.
- AC-46 (FR-45): Given the agent package, Then a static test finds no import of `odyssean.delivery` or the snapshot send module, and the run output is a draft file and a pending proposal only.
- AC-47 (FR-46): Given the frozen regression set, Then the report gives raw faithfulness rate, unsupported-claim rate and cost per issue, and delivered drafts are 100% faithful.
- AC-48 (FR-47): Given a fixture database, Then each MCP tool returns schema-valid results, a write statement through any argument fails, a URL argument is rejected, and no CV table is reachable.
- AC-49 (FR-48): Given a stdio session, Then stdout carries only protocol messages, logs go to stderr, over-limit arguments are refused, and the tool list hash matches the pinned value; HTTP mode refuses a foreign `Host`, a foreign `Origin` and a non-loopback bind.
- AC-50 (FR-48): Given the OWASP checklist file for MCP, Then each item has a status and a test reference.
- AC-51 (FR-49): Given the scenarios, Then EXP-023 reports each agent and its baseline side by side with intervals.
- AC-52 (FR-50): Given `NullLLM`, Then each agent returns `agent_disabled` and makes no call.
- AC-53 (FR-51): Given the snapshot image dependency list and import graph, Then neither includes agent, MCP or prompts code.
- AC-54 (FR-54): Given a change that lowers a frozen metric beyond tolerance, a changed prompt hash without new recordings, and a changed model id, Then `eval gate` exits non-zero in each case, and passes on an unchanged tree.
- AC-55 (FR-55): Given a tolerance edit without an ADR hash update, Then the test fails.
- AC-56 (FR-56): Given the CI workflow, Then the agent suite job runs from replay with sockets disabled and a spy confirms no provider SDK client is built.
- AC-57 (FR-57): Given the live workflow, Then it has no `pull_request` trigger, aborts when the estimate exceeds the cap and prints the estimate first.
- AC-58 (FR-58): Given the README, Then a diagram exists, links resolve and the default arms are named.
- AC-59 (FR-59): Given frozen results, Then the generated page equals the committed page.
- AC-60 (FR-60): Given the write-up, Then it cites each EXP and ADR, states limits, and no figure in it lacks a source file.
- AC-61 (FR-52, FR-53): Given the provisioning JSON, Then it parses, uses datasource uid variables, holds no credential, and each panel query returns the expected value on seeded SQLite or PostgreSQL data.

## 7. Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Cost | No real LLM spend without the maintainer's approval and a written estimate (calls x tokens x price) printed before each run. Every run has call and cost caps. Prices come from configuration filled from the provider's current page, never from this repo. |
| NFR-2 | Safety of data | Nothing in this spec reads or writes the production Westwatch database. Labelling and sampling open local SQLite files read-only; agents have no database handle; Postgres URLs are refused outside the Phase 5 read-only dashboard role. |
| NFR-3 | Privacy | No personal data, key, token or connection string in files, fixtures, recordings, transcripts, traces, logs or commits. Canary tests cover transcripts, recordings, spans and logs. gitleaks stays clean. |
| NFR-4 | Gates | No gate, threshold or tolerance is weakened to make a result pass (FR-55). Tests are changed only when the spec changes, said explicitly. |
| NFR-5 | Output validation | All LLM output is validated against a schema before use; free text from a model never reaches a write path or a published figure. |
| NFR-6 | Determinism | Ingest, normalise, dedup, lifecycle, enrich (rules) and snapshot stay deterministic and import no LLM, agent, MCP or prompt module (static test, FR-51). LLM enrichment is opt-in and off by default until an ADR changes it. |
| NFR-7 | Quality | `mypy --strict`, ruff clean, tests first, 80% coverage and 90% on changed lines, functions under 50 lines, pinned dependencies each justified in PLAN-005. |
| NFR-8 | Reproducibility | Experiments follow TEST_STRATEGY section 6: pre-registered, pinned data, models, code and seeds, one recorded command, intervals, paired tests. |
| NFR-9 | CI | CI makes no network call and spends nothing; live work is separate (FR-14, FR-57). |
| NFR-10 | Observability | Tracing is off unless configured; when on, it exports ids, hashes, counts and statuses, not content (FR-26). |
| NFR-11 | Security | Agents get the minimum permissions: read tools only plus proposals. All web and posting text is untrusted. Licences of new packages are Apache-2.0 compatible and verified (the licence gate extends to them). |
| NFR-12 | Usability | The labelling page is keyboard operable with visible focus and does not rely on colour alone (SPEC-002 NFR-7). A session survives a restart: every label is saved on submit. |
| NFR-13 | Portability | Linux, macOS and Windows, Python 3.12. Dashboards need Docker only for the example. |

## 8. Interfaces and data
### 8.1 Files and stores
- `docs/evals/human/{postings,pairs,relevance}/`: `labels.v1.jsonl`, `manifest.json`, `rubric.md` (shared copy at `docs/evals/human/rubric.md`), `results/EXP-0xx.json`, `baseline.json`. Label item: `item_id`, `job_id`, `description_hash`, `split`, `labels` (stage-specific, documented in each README), `label_quality: human`, `session` (opaque), `repeat_of` (optional).
- `data_dir/eval/<set>/postings.jsonl`: local text cache (git-ignored, owner-only).
- **Eval store** (new SQLite file under `data_dir/eval/`, or PostgreSQL through `ODYSSEAN_EVAL_DATABASE_URL`; its own Alembic environment, as the CV store): `eval_run`, `eval_result` (Phase 2); `llm_call` (Phase 3: run id, at, operation, provider, model, prompt hash, tokens, cost, latency, cache hit, outcome; no content); `agent_run`, `proposal` (Phase 4). It is never part of the snapshot image.
- `src/odyssean/prompts/*.v<N>.md`; `docs/evals/agents/<agent>/{scenarios,recordings,redteam}/`; `docs/evals/gates.toml` (tolerances); `deploy/grafana/` (provisioning JSON, compose example).
- No change to the jobs database schema. If EXP-020 adopts the hybrid, a later spec revision adds `method` and `llm_prompt_hash` columns to `job_enrichment` (jobs chain, migration 0007).

### 8.2 CLI (new groups, all behind extras or flags where they need them)
`llm check`; `eval sample | label show | label set | label status | freeze | verify | run | gate | report`; `agent run discovery|analyst | list | approve | reject`; `mcp serve`; `ui` gains the labelling page when `features.labelling` is true.

### 8.3 Settings (environment, `.env.example` updated)
`features.labelling` (false), `eval.db_url`, `llm.check_timeout_s` (10), `eval.live_approved_usd` (unset), `eval.record_mode` (`replay`), `trace.content` (`off`), `agents.max_steps`, `agents.max_calls`, `agents.max_cost_usd`, `agents.max_wall_s`, `agents.fetch_careers_page` (false), `mcp.transport` (`stdio`).

### 8.4 Definitions
For n trials with c successes: pass@k = 1 - C(n-c, k) / C(n, k) (at least one success in k tries); pass^k = C(c, k) / C(n, k) (all k tries succeed). nDCG@10 treats unjudged items as grade 0 and says so. Kappa and PABAK as in `odyssean.metrics.agreement`.

### 8.5 Agent contract
`Tool(name, effect, input_schema, output_schema, handler)`; `AgentSpec(name, allowlist, caps, output_schema)`; `AgentRuntime.run(spec, scenario_or_input) -> AgentResult(outcome, output, transcript_path, usage)`. Outcomes: `ok`, `cap_reached`, `refused_tool`, `invalid_output`, `agent_disabled`, `failed`.

## 9. Edge cases and failure modes
- A sampled posting is purged or closed before labelling: the local cache keeps the stripped text; `eval verify` marks drift as `unavailable`.
- A stratum is smaller than its floor: take all, record the shortfall.
- The maintainer stops mid-session: labels saved per submit; freeze refuses until complete.
- The provider changes a model silently: recordings key on model id; the gate fails on a changed id without new recordings; live runs record the response model id.
- A recording is stale after a prompt edit: the hash changes, replay misses, the gate fails with the cause named.
- The judge or enrichment model returns text with injected instructions: fenced, schema-validated, clamped; the oracle checks structure only.
- Agent loops on a failing tool: caps end the run (FR-34).
- Verification passes for a board of the wrong company: name match fails (FR-39).
- A board is valid but rate limits: `sources check` result is `degraded`; the proposal is `rejected_unverified`.
- The analyst is asked about a suppressed cell: the tool returns `suppressed`; the draft omits it.
- A snapshot week is missing metrics: the agent returns a typed `no_data` outcome rather than a draft.
- MCP client sends a huge limit or a URL: refused by schema.
- Trace backend is down: spans drop, the run continues (as SPEC-004 NFR-3).
- Two labelling tabs: second save for an item wins only through an explicit edit; both are in the audit trail.

## 10. Assumptions
1. Phase 0 is done: SPEC-004 is merged into main, and the weekly job runs on the SPEC-004 code.
2. One labeller (the maintainer). Labels from one person have no inter-rater agreement; intra-rater consistency is measured instead and the limit is stated in every report.
3. The existing synthetic personas and the 3 x 150 synthetic pools stay as sanity sets; the human CV-job pairs use real postings with the synthetic CVs.
4. The local jobs database holds enough postings (at least a few hundred across role families) to sample from.
5. Gemini is the first provider (Flash-class for bulk arms). The OpenAI-compatible adapter may be used for a second family; the choice affects cost, not design.
6. Real posting text is not committed (section 11, Decision 1). IDs, hashes and labels are enough for reproducibility on the maintainer's machine only; the limit is stated.
7. LangGraph earns a place only if a scenario needs real branching; Agent A and B as designed are linear with tool loops.
8. The GenAI semantic conventions will change; a pinned version and one attribute module absorb that.

## 11. Decisions
### Decisions D1 to D4 (approved with the spec, 2026-12-14)
- D1: Human labels become the gold standard for SPEC-005 evals and supersede ROADMAP decision D4 (silver AI labels) for these sets. Silver labels may still exist but are never used as ground truth. (Done in the docs by PLAN-005 L01: evals README, TEST_STRATEGY 5.1 and 5.2 and a ROADMAP D4 note; `LabelQuality.HUMAN`, the code part, `LabelQuality.HUMAN` and human items without `source_url`, stays in L01.)
- D2: Agent scope is Agent A (employer discovery) and Agent B (Westwatch analyst), plus the read-only MCP server. Nothing else.
- D3: The agent framework is chosen by experiment in Phase 4 (EXP-022, ADR-0014), not upfront.
- D4: The trace backend is chosen at the Phase 3 gate (ADR-0013), after a written comparison and a licence check.

### Decisions (2026-12-14, maintainer blanket approval)
These settle the twelve questions that were open when the spec was drafted. Numbers match the old question numbers.
1. Label storage: commit only posting ids, content hashes, labels and manifests; stripped text lives in a git-ignored local cache. Reason: source terms and ADR-0002. Cost: others cannot rerun the labelling, and a purged posting cannot be re-read (stated in every report).
2. Sample eligibility: all sources whose publication policy permits aggregate use (`aggregate_ok`), stratified by source first. Reason: ADR-0002; widening needs a new decision.
3. nDCG@10 target: no absolute target is pre-registered. The decision rule is that an arm must beat BM25 with the paired bootstrap 95% interval of the difference excluding zero; the achieved value becomes the frozen floor in ADR-0012. Reason: an absolute number chosen before data is a guess.
4. CI gate tolerance: provisional 0.02 absolute on each frozen metric (nDCG@10, accuracy, kappa; 0 for numeric faithfulness and the name-swap gate). ADR-0012 may only tighten it using bootstrap widths, never loosen without a new ADR. Reason: a gate that can only get stricter cannot be weakened to pass.
5. Spend: every live run prints an estimate and needs explicit maintainer approval of that amount. Ceilings per phase are placeholders filled at run time from current provider prices; scheduled live evals are off until the maintainer sets a monthly cap. Reason: prices change and none belongs in the repo.
6. Sample size: 150 CV-job pairs accepted; report bootstrap intervals and state the minimum detectable difference in EXP-019. Reason: more labels cost the only scarce resource, the maintainer's time.
7. Analyst draft review: written to a file and shown via the CLI for maintainer review; never merged into or sent with the Westwatch email within SPEC-005. Reason: the snapshot path stays free of agent code (FR-51).
8. Labelling UX: a local page on the existing UI stack (ADR-0004) is the primary surface, and the CLI uses the same service functions. Reason: SPEC-002 FR-32 parity at no extra logic.
9. Salary: an optional human label (min, max, currency, period, or "not stated") on the posting set; the maintainer may skip it per item. Reason: EXP-020 can then report salary accuracy, not only parse coverage.
10. Supersession: EXP-019 and EXP-021 supersede EXP-010 and EXP-012; the explanation-faithfulness judge check folds into EXP-021; EXP-011 (fairness) stays reserved; ADR-0012 supersedes the reserved ADR-0006. PLAN-002 and M5_GATE carry a one-line "superseded by" note; history is not deleted. Reason: one experiment per question, on human labels.
11. Grafana: reads a local or maintainer-configured Postgres through a read-only role. This repo never ships production connection details and never connects to production itself; the docker-compose example uses a local Postgres. Reason: NFR-3 and the snapshot isolation.
12. Second model family: a hosted second family is acceptable for judge cross-checks. Reason: independence is gained at lower cost than a local model; the limit is stated.

## 12. Rollout and rollback
Rollout by phase, each ending in a [STOP] gate with a checklist file (`docs/AI_LAYER_GATE.md`, written in PLAN-005). Phase order is fixed: labels and harness first (nothing else can be judged without them), experiments second, observability third, agents fourth, monitoring and CI fifth, packaging last. No default changes before the Phase 2 gate. No agent is on by default. Rollback: every new command, page and extra is additive and flag-gated; removing the extras restores the SPEC-004 install. The eval store is separate and can be deleted. A reverted prompt file restores behaviour through its hash. Label files are immutable: a correction is `labels.v2.jsonl` plus a new manifest.

## 13. Traceability
| Requirement | Acceptance criteria | Tests (planned) | Status |
|---|---|---|---|
| FR-1 | AC-1 | tests/unit/evals/test_sampler.py::test_readonly_local_seeded_stratified | Planned |
| FR-2 | AC-2 | tests/unit/evals/test_pair_sampler.py::test_pooled_and_uniform_halves_blind | Planned |
| FR-3 | AC-3 | tests/unit/evals/test_text_cache.py::test_stripped_hash_checked_and_ignored | Planned |
| FR-4 | AC-4 | tests/unit/ui/test_label_page.py::test_blind_csrf_flag_and_cli_parity | Planned |
| FR-5 | AC-5 | tests/unit/evals/test_no_generated_labels.py::test_no_default_no_suggestion_no_llm_import | Planned |
| FR-6 | AC-6 | tests/eval/test_human_set_hygiene.py::test_hash_no_text_human_only_here | Planned |
| FR-7 | AC-7 | tests/unit/evals/test_freeze.py::test_split_repeats_kappa_and_unavailable | Planned |
| FR-8 | AC-8 | tests/unit/evals/test_rubric_gate.py::test_save_refused_without_rubric | Planned |
| FR-9 | AC-9 | tests/unit/llm/test_key_check.py::test_typed_reasons_timeout_no_key_in_output | Planned |
| FR-10 | AC-10 | tests/unit/agents/test_scenarios.py::test_oracles_deterministic_only | Planned |
| FR-11 | AC-11 | tests/unit/agents/test_transcript.py::test_one_record_per_step_no_canary | Planned |
| FR-12 | AC-12 | tests/unit/agents/test_scoring.py::test_pass_at_k_pass_pow_k_known_values | Planned |
| FR-13 | AC-13 | tests/unit/llm/test_recording.py::test_replay_offline_and_miss_raises | Planned |
| FR-14 | AC-14 | tests/unit/llm/test_live_guard.py::test_estimate_approval_price_and_cap | Planned |
| FR-15 | AC-15 | tests/unit/evals/test_run_manifest.py::test_manifest_fields_and_rerun_identical | Planned |
| FR-16 | AC-16 | tests/eval/test_exp019_harness.py::test_six_arms_intervals_paired | Planned |
| FR-17 | AC-17 | tests/unit/enrich/test_hybrid_router.py::test_routes_only_uncertain_cases | Planned |
| FR-18 | AC-18 | tests/unit/enrich/test_llm_enrich_schema.py::test_invalid_falls_back_and_counted | Planned |
| FR-19 | AC-19 | tests/eval/test_judge_calibration.py::test_kappa_pabak_weighted_bias_known_values | Planned |
| FR-20 | AC-20 | tests/eval/test_preregistration.py::test_rule_hash_unchanged_after_results | Planned |
| FR-21 | AC-21 | tests/eval/test_negative_results.py::test_losing_arm_reported_default_unchanged | Planned |
| FR-22 | AC-22 | tests/unit/test_defaults_match_adr.py::test_settings_equal_adr_block | Planned |
| FR-23 | AC-23 | tests/eval/test_frozen_results.py::test_hash_and_baseline_update | Planned |
| FR-24 | AC-24 | tests/unit/observability/test_genai_chat_span.py::test_attributes_and_error | Planned |
| FR-25 | AC-25 | tests/unit/observability/test_genai_tool_agent_spans.py::test_parenting_and_hashes_only | Planned |
| FR-26 | AC-26 | tests/unit/observability/test_content_capture.py::test_off_by_default_redacted_only | Planned |
| FR-27 | AC-27 | tests/unit/observability/test_semconv_pin.py::test_attribute_names_match_pinned_list | Planned |
| FR-28 | AC-28 | tests/unit/test_prompt_registry.py::test_hash_stable_no_inline_prompts | Planned |
| FR-29 | AC-29 | tests/unit/llm/test_prompt_hash_stored.py::test_call_cache_and_drafts_carry_hash | Planned |
| FR-30 | AC-30 | tests/unit/test_trace_backend_gate.py::test_comparison_exists_no_backend_dependency | Planned |
| FR-31 | AC-31 | tests/unit/observability/test_noop_tracing.py::test_no_otel_import_calls_still_recorded | Planned |
| FR-32 | AC-32 | tests/eval/test_exp022_framework.py::test_both_arms_scored_all_metrics | Planned |
| FR-33 | AC-33 | tests/unit/agents/test_runtime_conformance.py::test_chosen_and_rejected_pass | Planned |
| FR-34 | AC-34 | tests/unit/agents/test_runtime_caps.py::test_every_cap_ends_run_typed | Planned |
| FR-35 | AC-35 | tests/unit/agents/test_tool_allowlist.py::test_executor_refuses_unlisted_invented_invalid | Planned |
| FR-36 | AC-36 | tests/unit/agents/test_untrusted_wrap.py::test_fenced_capped_not_followed | Planned |
| FR-37 | AC-37 | tests/unit/agents/test_proposals.py::test_propose_approve_csv_no_db_write | Planned |
| FR-38 | AC-38 | tests/unit/agents/test_discovery_tools.py::test_verify_matches_sources_check_hosts_declared | Planned |
| FR-39 | AC-39 | tests/unit/agents/test_discovery_acceptance.py::test_only_verified_uk_name_matched | Planned |
| FR-40 | AC-40 | tests/eval/test_discovery_metrics.py::test_hide_and_rediscover_metrics | Planned |
| FR-41 | AC-41, AC-42 | tests/eval/test_redteam_agent_discovery.py::test_oracles_and_gullible_stub_fails; tests/eval/test_redteam_agent_gating.py::test_gating_subset_zero_failures | Planned |
| FR-42 | AC-43 | tests/unit/agents/test_analyst_tools.py::test_no_suppressed_values_exact_calc | Planned |
| FR-43 | AC-44 | tests/unit/agents/test_numeric_checker.py::test_wrong_rounded_invented_direction | Planned |
| FR-44 | AC-45 | tests/unit/agents/test_numeric_checker.py::test_suppressed_cell_rejected | Planned |
| FR-45 | AC-46 | tests/unit/agents/test_analyst_no_send.py::test_no_delivery_import_draft_only | Planned |
| FR-46 | AC-47 | tests/eval/test_analyst_regression.py::test_faithfulness_rates_and_cost | Planned |
| FR-47 | AC-48 | tests/unit/mcp/test_tools_readonly.py::test_schema_readonly_no_url_no_cv | Planned |
| FR-48 | AC-49, AC-50 | tests/unit/mcp/test_transport_and_owasp.py::test_stdio_stderr_limits_http_guards | Planned |
| FR-49 | AC-51 | tests/eval/test_exp023_agents_vs_baselines.py::test_side_by_side_with_intervals | Planned |
| FR-50 | AC-52 | tests/unit/agents/test_agent_disabled.py::test_nullllm_typed_outcome | Planned |
| FR-51 | AC-53 | tests/unit/test_agents_isolated_from_snapshot.py::test_image_and_imports_clean | Planned |
| FR-52, FR-53 | AC-61 | tests/unit/deploy/test_grafana_pack.py::test_json_no_credentials_panel_queries | Planned |
| FR-54 | AC-54 | tests/eval/test_eval_gate.py::test_metric_prompt_and_model_changes_fail | Planned |
| FR-55 | AC-55 | tests/unit/test_gate_tolerances_locked.py::test_hash_matches_adr | Planned |
| FR-56 | AC-56 | tests/unit/test_ci_workflow_agents.py::test_replay_job_sockets_disabled | Planned |
| FR-57 | AC-57 | tests/unit/test_ci_workflow_live.py::test_no_pr_trigger_cap_and_estimate | Planned |
| FR-58 | AC-58 | tests/unit/test_docs_links.py::test_readme_diagram_and_links | Planned |
| FR-59 | AC-59 | tests/eval/test_results_page.py::test_generated_equals_committed | Planned |
| FR-60 | AC-60 | tests/unit/test_writeup_sources.py::test_figures_cite_files | Planned |
| NFR-1, NFR-9 | AC-13, AC-14, AC-56 | covered by the tests of FR-13, FR-14, FR-56 | Planned |
| NFR-2, NFR-3 | AC-1, AC-11, AC-26 | tests/unit/test_no_prod_db_access.py; tests/unit/test_canaries_across_artefacts.py | Planned |
| NFR-4 | AC-55 | covered by FR-55 test | Planned |
| NFR-5 | AC-18, AC-36 | covered by FR-18, FR-36 tests | Planned |
| NFR-6 | AC-53 | tests/unit/test_pipeline_has_no_llm_imports.py::test_ingest_packages_clean | Planned |
| NFR-7, NFR-8, NFR-11 | all | CI gates (ruff, mypy, coverage, pip-audit, licence gate); FR-15, FR-20 tests | Planned |
| NFR-10 | AC-26, AC-31 | covered by FR-26, FR-31 tests | Planned |
| NFR-12 | AC-4 | tests/e2e/ui/test_label_page_accessibility.py | Planned |

## 14. Risks
| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| 1 | One labeller, small sets: intervals are wide and results may not separate arms | High / Medium | Report intervals and ceilings (intra-rater kappa); say "not significant" plainly; do not over-claim |
| 2 | Labelling fatigue lowers label quality | Medium / High | Sessions of limited length, repeat items, rubric first, save per submit |
| 3 | Depth-pooling biases nDCG towards pooled arms | Medium / Medium | Half the pairs are uniform; state the bias in EXP-019 |
| 4 | Real posting text leaks into the repo | Low / High | Text cache git-ignored, hygiene test scans `docs/evals/human`, gitleaks |
| 5 | GenAI conventions change under us | High / Low | Pin, one module, attribute test |
| 6 | Trace backend licence or footprint unsuitable | Medium / Medium | Compare first, no dependency before ADR-0013 |
| 7 | Agent proposals pass checks but are irrelevant | Medium / Medium | Maintainer approval, relevance sample, baseline comparison |
| 8 | Analyst draft contains a correct number in a misleading sentence | Medium / Medium | Checker covers numbers and direction only; the draft stays a draft; state the limit |
| 9 | Replay masks a live-provider regression | Medium / Medium | Scheduled live capability evals, recordings refreshed on any prompt or model change |
| 10 | Spend overrun | Low / Medium | Caps, estimate before every run, approval token, replay by default |
| 11 | Scope creep into more agents | Medium / Medium | D2 fixes scope; further agents need a new spec |
| 12 | Prompt-injection through careers pages or titles | High / High | Fence, allowlist in executor, no write tools, red-team gating subset |

## 15. Glossary additions
- **Human label**: a label chosen by the maintainer with no default or suggestion shown; `label_quality: human`.
- **Depth pooling**: building a judging pool from the top results of several retrieval arms.
- **Pass@k / pass^k**: chance of at least one success in k tries, and of k successes in k tries.
- **Replay**: running an eval from recorded LLM responses, with no network.
- **Transcript**: the per-step record of an agent run.
- **Tool allowlist**: the set of tools an agent may run, enforced by the executor.
- **Proposal**: a pending write suggested by an agent, applied only after human approval.
- **Eval store**: the separate local store for runs, results, LLM call records, agent runs and proposals.
- **Hybrid enrichment**: rules first, an LLM only for cases the rules mark uncertain.
- **Numeric faithfulness**: every number in generated text equals a tool-returned number.
- **Hide-and-rediscover**: hiding known employers from a discovery agent to measure recall without labels.
- **Frozen metric**: a metric with a committed baseline and tolerance that the CI gate enforces.

## 16. Threat-model additions (to merge into docs/THREAT_MODEL.md when each control lands; IDs continue after T-56, A13, TB9)
New assets: **A14** human label files and the local posting-text cache (`docs/evals/human/`, `data_dir/eval/`); impact Medium. **A15** LLM recordings, transcripts, traces and the eval store; may hold prompt-derived text and cost data; impact Medium.
New trust boundaries: **TB10** agent runtime to web content and tool results (untrusted text can steer tool calls); **TB11** application to a trace backend (OTLP export); **TB12** MCP clients to the read-only MCP server.

| ID | Boundary | Threat | Planned mitigation | Status |
|---|---|---|---|---|
| T-57 | TB1/A14 | Real posting text or recruiter data is committed through eval files, breaching source terms or UK GDPR | Ids, hashes and labels only; text cache git-ignored; hygiene test and gitleaks scan `docs/evals/human`; `aggregate_ok` sources only (FR-1, FR-3, FR-6) | Planned |
| T-58 | A14 | Gold labels are contaminated: a pre-filled or suggested value, or held-out labels leaking into prompts, so a method looks better than it is (extends T-31) | No-suggestion rule with tests; no LLM import in labelling; held-out never used for prompts; split frozen (FR-5, FR-7) | Planned |
| T-59 | TB11/A15 | Prompt, CV or posting text leaks through traces, recordings or transcripts | Content off by default; redacted-only opt-in; hashes in transcripts; canary tests across artefacts (FR-11, FR-26) | Planned |
| T-60 | TB10 | Indirect prompt injection from careers pages, posting titles or tool results steers an agent | Fenced untrusted data; executor-enforced allowlist; no write tool; schema-validated output; red-team gating subset (FR-35, FR-36, FR-41) | Planned |
| T-61 | TB10 | Excessive agency: an agent writes, sends or publishes without approval | Only `read` and `propose` effects; human approval; no delivery import; static tests (FR-37, FR-45) | Planned |
| T-62 | TB1/TB10 | SSRF or abusive crawling: the discovery agent fetches internal or arbitrary addresses, or hammers third-party boards | `verify_board` limited to declared ATS hosts through the shared client; optional page fetch with public-address, HTTPS and same-domain rules, robots and rate limits (FR-38) | Planned |
| T-63 | TB6 | The analyst reveals a suppressed cell, invents a figure or sends text unreviewed | Tools never return suppressed values; deterministic numeric checker; draft only (FR-43 to FR-45) | Planned |
| T-64 | TB12 | The MCP server is abused: writes, arbitrary fetch, DNS rebinding on HTTP, stdout corruption, CV exposure | Read-only handles, three fixed tools, no CV tables, stdio default, stderr logs, Host and Origin checks, pinned tool list (FR-47, FR-48) | Planned |
| T-65 | A3 | Runaway spend from an agent loop, a live eval or a CI trigger on a fork | Step, call, cost and time caps; approval and estimate; live workflow never on PRs and capped (FR-14, FR-34, FR-57) | Planned |
| T-66 | TB7 | The regression gate is weakened or masked (loosened tolerance, stale recordings, replay hiding a live regression) | Tolerance hash in ADR; prompt and model id checks; scheduled live evals (FR-54, FR-55, FR-57) | Planned |
| T-67 | TB11/TB7 | A self-hosted trace backend or dashboard is exposed without authentication, or brings a risky licence or dependency | Comparison and licence check before adoption; compose example binds to loopback with credentials from the environment; read-only database role (FR-30, FR-52) | Planned |

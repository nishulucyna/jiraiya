# Akatsuki | Claude Code implementation order

Read this entire document and implement the app in the current project directory. You are the sole implementer on a different laptop. Preserve existing work. Start coding after a brief environment check. Do not stop at a plan. Scope is implementation only. Leave testing, experiments, judging and submission to the user. No delegation. Budget at most 180 minutes, shortened to the remaining Phase 2 time if the event is live. The event brief ends Phase 2 at 2:45 PM local time. Do not assume the planning machine's clock, environment, paths, tokenizer, runtime, credentials or model.

## Product

Keep the locked Phase 1 title “Smart Dynamic Optimization of Context Window for Storytelling” under AI/ML & Intelligent Systems. Build a single-user desktop story editor. A writer can start a story or open an example, pick a cast and place, request a continuation, inspect the memories included, generate with either a local model or a hosted API, edit the draft, confirm changes and continue. Persist the manuscript and structured memory in SQLite independently of the inference provider. The main action is Generate scene. Copy prompt and manual drafting remain available offline.

## Build sequence and time limits

| Minutes | Implement |
|---|---|
| 0–10 | Inspect project, OS, Python, Tk and local model runner. Choose the simplest installed stack. Create app shell and provider controls. |
| 10–35 | Implement both HTTP paths, model selection, masked key input, background generation and editable draft. |
| 35–65 | Implement SQLite schema, example story, new story, profile forms and transactional acceptance. |
| 65–100 | Implement budget calculation, ranking, whole-prompt packing and memory inspector. Connect the same compiled request to both providers. |
| 100–140 | Complete editor workflow, scene changes, autosaved working draft, reopening and refreshing current state. |
| 140–165 | Adapt to the actual local runtime, finish errors, switching, context overflow and cancellation handling. |
| 165–180 | Finish launch instructions and usability. If spare time remains add optional memory suggestions described below. |

If short of time, cut suggestions, model auto-discovery, custom styling and elaborate forms first. Keep both generation paths, author-controlled updates, real persistence and budgeted memory. Editable structured JSON is acceptable for advanced changes. Avoid accounts, deployment, vector databases, model downloads, training and unrelated features.

## Stack and project layout

Prefer Python 3.10+ with tkinter/ttk, sqlite3, json, pathlib, urllib.request, concurrent.futures or threading plus queue. No front-end build chain. Use existing project conventions if an equivalent stack is already there. If Tk is unavailable, use an installed desktop toolkit or a loopback-only local app with server-side provider calls, no browser storage of secrets and no external assets. Keep the app local. Do not ask the user to paste secrets into Claude Code. Do not make paid calls while implementing.

- app.py owns UI and in-memory connection state. Launch with python app.py or platform equivalent.
- providers.py owns provider configuration, discovery, serialization, HTTP, response parsing and sanitized errors.
- memory.py owns pure scoring, token estimation and prompt construction. It must not import any provider SDK or SQL driver.
- store.py and schema.sql own database creation, story loading and writes. sample.json contains the optional original sample below.
- README.md gives launch commands, dependencies, local runner setup for the detected machine, API mode fields, budget semantics, where stories live and what leaves the machine. Include a short note tying the implementation refinements to the Phase 1 design. No team or evaluation sections.

## Provider contract

UI has a prominent Local | API segmented control, default Local on launch. Keep separate in-memory configurations. Model selection never changes the story database. Switching invalidates the compiled preview and recalculates the budget. Preserve draft text. Do not send anything on switch. No automatic cloud fallback. A provider object implements list_models() when supported and generate(messages, config) returning text, optional reported input/output usage, finish reason and model ID. Treat messages as ordered role/content pairs. Use one user message containing the complete compiled text for maximum compatibility. No prior provider conversation, hidden transcript, tools, streaming or required JSON mode.

### Local

Inspect available runner commands and project config without reading secrets. Probe only known loopback model-list endpoints with short timeouts, no port scans. Do not install or pull weights. If the runner is identifiable, select its adapter and show detected model IDs. Always allow a manually typed model ID, editable loopback URL, Refresh models and connection instructions. Do not assume that a model file implies a running service.

1. Ollama native. Default http://127.0.0.1:11434. GET /api/tags reads models[].name. POST /api/chat with {"model":id,"messages":messages,"stream":false,"options":{"num_predict":O}}. Supply num_ctx only if the user explicitly requests a runner context override. Read message.content, prompt_eval_count, eval_count and done_reason when present. Prefer installed local models. Do not select hosted models automatically.
2. Local OpenAI-compatible chat server, including LM Studio or llama.cpp when configured. Default http://127.0.0.1:1234/v1 with editable port. GET /models reads data[].id. POST /chat/completions using the compatible mapping below, default max_tokens. No cloud credentials, even if API mode was previously active.
3. If the installed runtime is different, use its existing local HTTP interface through a small adapter if feasible. If only weights exist, display the actual runner setup needed. Keep manual drafting, API mode and local endpoint configuration usable. Do not claim local generation is connected until it is. Restrict local endpoints to loopback hosts, bypass environment proxies for local calls, and reject redirects.

### API

Provide provider preset, HTTPS base URL, model ID, masked API key field, Clear key, and output-limit parameter choice. Default OpenAI-compatible Chat Completions at https://api.openai.com/v1. No hardcoded model requirement. Display destination host and model beside Generate. Allow custom compatible HTTPS bases with an explicit destination confirmation before first send. Clear key on host change, leaving API mode and exit. Never copy the hosted key to Local. Do not persist keys in SQLite, settings, URLs, command lines, telemetry, logs or error text. Do not display raw request bodies or exception dumps. Do not follow HTTP redirects. Use normal TLS certificate checks. No calls on typing or preview. Inform the writer that Generate sends the packed prompt to the selected host and may incur charges.

Compatible mapping: strip trailing slash from base, append /chat/completions exactly once. POST JSON {"model":id,"messages":messages,"stream":false,"max_completion_tokens":O}. Send Content-Type application/json and hosted Authorization header with Bearer plus the supplied key. Provide a max_tokens compatibility setting replacing that one field for older servers. Never send both. Omit optional sampling fields. Read choices[0].message.content, choices[0].finish_reason and optional usage.prompt_tokens / completion_tokens. Treat empty content as a recoverable error. If the target hosted provider uses a different protocol, support it by adding a serializer/parser adapter, not by changing retrieval. Do not promise every vendor accepts this endpoint.

Run requests off the UI thread. Set a finite timeout, e.g. 120 seconds for local inference. Marshal results onto the main thread via a queue and after(). Disable duplicate Generate clicks. Provide Cancel that ignores late responses via a request ID and warns the server may continue. Bind results to the original story, draft revision and provider. Never overwrite intervening edits. On timeout, authentication error, unavailable model, quota, unsupported parameter, oversized context or malformed response, retain all text and show a short corrective action. No silent retries or billable background actions. Flag truncated drafts and allow editing.

## SQLite story memory

One database file per story, opened via New, Open or Open example. Create example in a new file without overwriting user work. Use parameterized SQL, foreign keys enabled on each connection, stable integer keys and unique sequence numbers. Keep SQLite writes on the UI thread.

- story(title, premise, style) one row. Keep premise and style concise.
- characters(id, name UNIQUE, role, personality, importance 1..5).
- relationships(src FK, dst FK, state, PRIMARY KEY(src,dst)). Directional, distinct endpoints.
- environments(id, name UNIQUE, setting, tone, rule).
- scenes(id, seq UNIQUE, env_id FK, prose, summary, importance 1..5, changes_json). Store complete accepted prose and a short one-sentence event separately.
- scene_cast(scene_id FK, character_id FK) composite primary key.
- draft(singleton_id, direction, cast_json, env_id, prose, summary, importance, pending_changes_json). Never store connection configuration here.

New story lets the user enter title, premise, style, characters, directed links and places. Permit adding cast and places during writing. Seed an example from initial state once. Show the full accepted manuscript in chronological order and current profiles separately. Autosave working text locally without treating it as accepted history.

Accept scene requires prose, short event summary, importance, cast and environment. Provide optional structured change controls showing current and proposed values. Example change objects:

    {"kind":"relationship","src":1,"dst":2,"before":"distrusts","after":"trusts"}
    {"kind":"character","id":1,"field":"role","before":"ferryman","after":"captain"}
    {"kind":"environment","id":1,"field":"tone","before":"tense","after":"hopeful"}

Allow role, personality, importance and setting, tone, rule through explicit field mappings. New links have null before. Require existing IDs and consistent current values. In one transaction assign next seq, store prose and summary, insert cast, record change history, apply confirmed changes and clear draft. Roll back on conflict. Never change the reverse relationship implicitly. Refresh profiles and rebuild the next preview. Generation, edits, cancellation and rejection never mutate canon. One chronological storyline, no automatic resolution of inconsistent prose.

## Model-independent context engine

Separate the app's memory budget from the model's real limit. Keep per-connection editable values W (active total context), O (output reserve), H (chat overhead and safety margin) and B (optional writer input cap). Ask for the active limit if unknown. Offer clearly labeled provisional values W=4096, O=512, H=256, B=unset, never claim detected capacity. Cap = min(B if set else W, W-O-H). If a provider has a separate input ceiling, also clamp to that ceiling less applicable input overhead. Refuse nonpositive space. Show values and units. Use the same O for the provider request.

Use an exact matching tokenizer when already available and explicitly associated with the selected model. Count the full rendered text with truncation disabled. If a matching chat template is used to count the entire request, reserve only remaining safety overhead. Otherwise label raw text count and reserve wrapper overhead. Never reuse a previous model's tokenizer by accident. Without a matching tokenizer, use a conservative planning estimate such as ceil(UTF-8 byte length / 2) for ordinary prose and label it approximate. This is no guarantee. Show actual provider usage separately when available. On context rejection offer a smaller cap and rebuild locally before the writer retries. Never crop the manuscript or silently reduce the requested output.

Compile a single prompt in this order, omitting empty sections and using stable order within each section.

    Write the next scene in prose only. Preserve current facts. Earlier events describe the past.
    Story | title | premise | style
    Place | name | setting | tone | rule
    Cast | name | role | personality
    Links | source | relationship | target
    Earlier events | chronological S-numbered summaries
    Last passage | exact ending excerpt
    Writer direction | user's request

Mandatory parts are instructions, concise story profile, selected place, selected cast, current links among them and direction. If these alone exceed the cap, show required versus available and let the writer reduce scope. Never silently cut mandatory facts. Reserve up to 30% of remaining space for the latest accepted prose ending, taking consecutive complete sentences from the end that fit. If none fit, use its short summary if possible. Return unused room to ranked events. Skip a duplicated latest summary when represented by the ending. Keep earlier prose out of requests.

For each remaining accepted scene calculate I=(importance-1)/4, C=number of requested characters in the scene divided by number requested, E=1 for same environment else 0, R=1/(1+latest_seq-scene_seq). Require at least one requested character. Score = 0.40*I + 0.30*C + 0.20*E + 0.10*R. These are transparent initial heuristics. Sort by descending score then newer sequence. Try each candidate once. Re-render the complete prompt with selected events in chronological order and count it including headers and separators. Keep only whole events that fit. Continue past a long skipped event. Never hardcode example IDs. Return the exact messages, counter label, used/cap, selected scene IDs and score breakdown with inclusion or exclusion reason. Send that exact preview to either adapter. Recompile after any relevant input changes.

## Workspace

Use a single resizable window with connection controls at top, manuscript and editable draft in the centre, compact profile and memory inspector at the side, scene direction and Generate below. Keep Accept scene visually distinct. Include Copy prompt, Discard draft with confirmation, and a collapsible raw preview. Show selected provider, model, remaining space and estimated or measured units. Start with Local selected. No dashboard or separate onboarding flow. Allow manual prose even with no model available.

## Example story
Use original fictional data. Cast 1 Mira, ferryman, cautious, 5. Cast 2 Dev, archivist, impatient, 4. Cast 3 Nila, courier, observant, 3. Mira distrusts Dev, Dev respects Mira. Place 1 Bell Quay, flooded steps, tense, no flame on water. Place 2 Hill Market, canvas roofs, lively, stalls close at dusk. Use the following summaries, invent one short prose paragraph each without changing facts. Each line is seq / place / cast / importance / summary.

    1 / 1 / 1,2 / 5 / Mira swore to Dev never to ring the submerged bell.
    2 / 2 / 3 / 5 / Nila hid the missing registry beneath the blue spice stall.
    3 / 1 / 1 / 4 / Mira discovered that three knocks open the ferry gate.
    4 / 2 / 2,3 / 3 / Dev gave Nila a folded map of the upper roads.
    5 / 2 / 3 / 1 / Nila counted baskets while the fruit sellers packed their carts.
    6 / 2 / 2 / 1 / Dev exchanged a bent coin for a cup of tea.
    7 / 2 / 3 / 1 / Nila tied a green ribbon around her empty satchel.
    8 / 1 / 1,2 / 2 / Dev pulled the ferry rope while Mira watched the rising tide.


Default to Mira and Dev at Bell Quay with “Dev reaches for the rope. What does Mira do?” Let the writer generate a continuation and freely edit it. Do not script a response or apply a relationship change unless the writer accepts it.

## Optional only after the full workflow exists

Add a separate Suggest changes action using the selected provider. Send only the editable draft and relevant current profiles under the same cap, with explicit user action for any hosted request. Ask for a summary, importance and proposed changes as JSON. Parse strictly against the same supported fields. Show editable suggestions and require approval. Keep manual entry available on any failure. Never execute model output as code or SQL.

Finish with concise launch instructions, supported connection types, any unmet local runtime prerequisites and a factual list of implemented features. Do not add evaluation tools or presentation materials.

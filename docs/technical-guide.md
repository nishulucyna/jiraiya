# Jiraiya: technical guide and viva preparation

**Project:** Smart Dynamic Optimization of Context Window for Storytelling (AI/ML & Intelligent Systems)

## 1. The problem and the idea in one minute

Long stories written in chat tools break down in two ways:
- The thread hits its limit, so the story can't continue.
- Older details silently fall out of the model's attention.

Starting a new chat means rebuilding by hand who trusts whom, who knows what, and what was promised.

Jiraiya separates **story memory** from the **model**:
- The full manuscript and the *current* facts live in a SQLite file that belongs to the writer: characters, one-way relationships, places, world notes and accepted scenes.
- For every new scene, Jiraiya builds a **fresh, budgeted prompt**. It contains the facts that matter now, the ending of the last scene, and the most relevant earlier events, ranked by a transparent formula.
- No chat history is sent, so any model can continue the story: a small local model today, a hosted API tomorrow.
- Nothing becomes canon until the writer **accepts** it.

---

## 2. Architecture

```
┌──────────────────────────── Jiraiya.exe (Tauri 2, Rust) ───────────────────────────┐
│  Native window (WebView2)                                                           │
│  ┌───────────────────────── React + TypeScript interface ────────────────────────┐ │
│  │ Rail (stories, scenes, cast, places, notes) │ Desk (manuscript, draft, composer)│ │
│  │ Drawer: Memory · Scene changes · Profile · Search · Story · History            │ │
│  └───────────────────────────────┬────────────────────────────────────────────────┘ │
│        invoke("backend_info") → {port, token}      fetch http://127.0.0.1:port/api/* │
│  Rust shell: starts the backend, reads "JIRAIYA_READY port token", stops it on exit │
└───────────────────────────────────┬──────────────────────────────────────────────────┘
                                    │ local HTTP + one-time token (loopback only)
┌───────────────────────── jiraiya-backend.exe (Python, stdlib only) ──────────────────┐
│ server.py   local API, security checks, calibration, backups, start-up and shutdown │
│ memory.py   PURE logic: budget, ranking, prompt packing, duplicate hints, suggestion │
│             parsing (no SQL, no HTTP)                                                │
│ store.py    SQLite storage, schema migrations, transactional change engine, undo    │
│ providers.py model adapters: Ollama native, OpenAI-compatible (local or hosted)     │
└─────────────┬──────────────────────────────────────────────────────┬────────────────┘
              │                                                      │
     Documents\Jiraiya\stories\*.db                    Ollama (127.0.0.1:11434) or an
     (one SQLite file per story, plus .backups\)       HTTPS API (OpenAI-compatible)
```

**Why each part:**
- **Tauri:** a small native Windows window, 3 MB, compared with about 150 MB for Electron.
- **React:** a rich interface.
- **Python backend:** the core logic stays testable and separate from the interface.
- **Standard-library-only Python:** nothing to install, a single 8.6 MB `.exe`, and a smaller attack surface.
- **Layering rule:** `memory.py` must not import SQL or HTTP code. The same ranking and packing serve every model; only the adapter and the token counter change.

### Process lifecycle

1. **Launch.** Jiraiya.exe starts `jiraiya-backend.exe` hidden, with its input and output connected to the shell.
2. **Backend start-up.** The backend binds to `127.0.0.1` on a free port, makes a 256-bit random token, and prints `JIRAIYA_READY <port> <token>`.
3. **Connection.** The shell reads that line; the interface asks for it with `invoke("backend_info")`. From then on, every request carries the token.
4. **Exit.** On close, the shell closes the backend's input. The backend asks Ollama to unload the model from GPU memory, closes the story and exits, or is killed after 4 seconds.
5. **Single instance.** A second launch only focuses the existing window, so two windows can never write to the same story.

---

## 3. Data model (SQLite, one file per story)

| Table | Holds | Notes |
|---|---|---|
| `story` | Title, premise, style, genre, tone, point of view, tense, main character, temperature, target length, major-event threshold | One row |
| `characters` | Name, role, personality (stable core), **state** (current condition), importance 1–5, tier (main, supporting, background), status (active, absent, dead, retired), named flag | Name unique among non-retired characters |
| `character_aliases` | Old names and descriptions ("the bartender") | Earlier summaries still match |
| `relationships` | (src, dst) → state | **One direction only**: Mira→Dev says nothing about Dev→Mira |
| `environments` | Places: setting, tone, rule, optional parent place (one level) | Plus `environment_aliases` |
| `notes` | World notes: title, kind, body, trigger words, pinned, status | |
| `scenes` | Full prose, one-sentence summary, importance, the changes applied | `seq` is unique and ordered |
| `scene_cast`, `scene_places` | Who was in each scene and where | A scene can have several places |
| `history` | Every profile change, with its scene, or blank for a direct edit | Audit trail |
| `draft` | The autosaved working draft | Never canon; never holds connection settings or keys |

- Foreign keys are on, and all SQL is parameterized.
- Schema version 4. Older files are migrated automatically. One migration rebuilds the characters table, because SQLite can't drop a column constraint; it checks foreign keys afterwards.

---

## 4. How each step works

### Step 1: The writer sets up the scene
The writer picks who is **present** and **where** (chips at the bottom), then types a **direction** in the bottom box. The interface autosaves this to the draft every 600 ms and asks the backend to compile a preview (step 2) 250 ms after each change.

### Step 2: Budget

Each connection has its own:
- **W:** active context window.
- **O:** output reserve, also sent as the output limit.
- **H:** chat-template overhead plus a safety margin.
- **B:** optional writer cap.

```
cap = min(B if set else W,  W − O − H)      (API mode: also ≤ provider input ceiling − H)
example: W 4096, O 512, H 256  →  cap 3328
```

A cap of zero or less is refused.

### Step 3: Counting tokens
- **Planning estimate:** `ceil(UTF-8 bytes / 2)`. It's deliberately pessimistic and labelled approximate.
- **Calibration:** after each reply, the provider's reported prompt tokens give the real ratio for that model. Gemma reported 362 tokens for an estimated 740, a ratio of 0.49.
- Jiraiya counts with the **highest of the last 12 ratios × 1.10**, kept between 0.35 and 1.0.
- **Why the highest?** Ollama reports fewer tokens when it reuses a cached prompt prefix, which would look optimistic. Using the highest ratio keeps the count safe.
- **Result:** about twice as much history fits, with no risk of overflow.

### Step 4: Packing the prompt (`memory.compile_prompt`)
The prompt is a single user message, with sections in this fixed order:

```
Instructions (POV, tense, target length, narrator rules)
Story | title | premise | style | genre | tone
Place | … (and parent Area)           ┐
Cast | name | role | personality | now: state | earlier called: aliases
Links | A | state | B                 │ required facts — never cut
Note | pinned notes                   ┘
Note | notes that are mentioned       ← optional
Earlier events | S-numbered summaries ← optional, ranked
Last passage | ending of the last scene ← optional (up to 30%)
Writer direction                      ← required
```

How the space is filled, in priority order:
1. **Required facts.** If they don't fit, generation is blocked and the app shows "required X, available Y". Nothing is silently cut.
2. **Last passage.** Up to 30% of the remaining space: whole sentences taken from the end of the latest scene, falling back to its summary.
3. **World notes that are mentioned** by the direction or the last scene (title or a trigger word), or whose trigger is the full name of a present character or place. Each note goes in whole or not at all.
4. **Earlier events.** Each accepted scene gets a score:

   ```
   score = 0.40·I + 0.30·C + 0.20·E + 0.10·R
   I = (importance − 1) / 4
   C = cast overlap, weighted by each present character's importance
   E = 1 same place, 0.5 same parent area, else 0
   R = 1 / (1 + latest_seq − seq)
   ```

   - **Worked example:** S1, "Mira swore never to ring the bell": I = 1, C = 1, E = 1, R = 0.125, so score = 0.4 + 0.3 + 0.2 + 0.0125 = 0.91, the top-ranked scene.
   - **Eligibility:** a scene needs at least one present character, or it must be a "major event" if that story setting is on.
   - **Selection:** candidates are tried from best to worst. For each, the **whole prompt is re-rendered and recounted**, and the scene is kept only if it fits.
   - **Order:** selected events are listed chronologically.
   - **Prose:** earlier prose is never sent, only summaries.
5. **Point of view.** In first person, events the narrator didn't witness, including a last passage from a closed-door scene, are tagged `[narrator did not witness]`. The model is told the narrator doesn't know them.

The Memory tab shows every score, every reason for inclusion or exclusion, and the exact prompt. Generate and Copy prompt send exactly that text.

### Step 5: Generation (`providers.py`)

| Adapter | Request | Details |
|---|---|---|
| **Ollama native** | `POST /api/chat` | `stream: false`, `options.num_predict = O`, optional `temperature`, optional `num_ctx`, `think: false` when "Disable thinking" is on |
| **OpenAI-compatible** | `POST {base}/chat/completions` | Local servers (LM Studio, llama.cpp) or hosted APIs. Sends `max_completion_tokens` *or* `max_tokens`, never both |

- **Safety:**
  - Local URLs must be loopback addresses, and proxies are bypassed.
  - Hosted URLs must be HTTPS, with normal certificate checks.
  - Redirects are refused.
  - The API key is kept in the window's memory only, cleared on host change, mode switch and exit, and scrubbed from error text.
  - The first send to a host asks for confirmation.
- **Errors** (timeout, authentication, unknown model, quota, unsupported parameter, prompt too large, empty reply) become short messages with a corrective step. "Prompt too large" offers a smaller cap.
- **After a reply:**
  - The backend asks Ollama which context it actually used, and warns if the prompt was near it, since Ollama silently truncates overlong prompts.
  - It flags output that was cut off at the limit.
  - It records a calibration sample.
- **Cancel** ignores a late reply, matched by request id. A reply never overwrites edits made while it was generating; the writer chooses Replace, Append or Keep.

### Step 6: Suggest changes (optional)
- The selected model is asked for JSON: a summary, an importance and changes.
- The reply is **strictly validated**: only supported kinds, existing ids or names, and known fields. Model output is never run as code or SQL.
- **Identity reconciliation:** if the model proposes both "new character Elya" and "rename the bartender to Elya", the rename wins and the duplicate is dropped.
- **Offline name-reveal check:** cues like "signed Orren" or "my name is Elya", with exactly one unnamed person present, produce a proposed rename even if the model missed it.
- Every suggestion stays editable and is applied only on Accept.

### Step 7: Accepting a scene (`store.accept_scene`, one transaction)
1. A **backup** is made first.
2. The next `seq` is assigned, and the prose and summary are stored.
3. Each change is applied **in order**, checking its `before` value against the current value. Changes can refer to entities created earlier in the same list (refs such as `new1`).
4. Cast and places are linked, and the history is recorded.
5. The draft is cleared.
6. **Any** problem rolls the whole transaction back: a stale `before`, an unknown id, a taken name, a two-level sub-place, a missing summary.
7. Background extras who now appear in 2 or more scenes are offered promotion. It's never automatic.

### Step 8: Undo, backups, restore
- **Undo accept** works on the latest scene only. It reverts that scene's changes in reverse order, deletes the entities it created, and returns the scene to the draft. It's refused if a later edit touched the same values, or if the scene contained a merge.
- **Backups:** a SQLite online backup before every accept, rename, merge, delete, undo and restore. The newest 20 are kept. Restore backs up the current file first, and accepts only file names from the story's own backup folder.

---

## 5. Identity handling (the bartender → Elya problem)

| Situation | What Jiraiya does |
|---|---|
| An unnamed extra reveals their name | **Rename**: same id, scenes and relationships; the old name becomes an alias; the prompt says `earlier called: the bartender` |
| The writer adds a "new" person who exists | Duplicate hints: same name or alias, similar spelling (difflib ≥ 0.8), or an unnamed or background profile with the same role. The writer is offered "It's X: update that profile" |
| Two profiles already exist | **Merge**: scenes, relationships (the writer chooses per conflict), aliases and blank fields move to the survivor; the higher importance and tier are kept; the main character follows the survivor |
| Renaming to a taken name | Refused, and a merge is offered instead |
| Two different "guards" | Allowed: two separate profiles with the same description |
| A retired name is reused | Allowed. Names are unique only among non-retired characters |
| A description becomes a description ("the guard" → "the quay guard") | Still unnamed. Only a real name marks someone as named |

---

## 6. Testing we did

- **Replay test:** an independent AI (Astra) wrote a 301-turn story script covering 60 named edge cases, with expected outcomes and 15 full-state checkpoints. `testing/replay.py` replays it against the real backend.
- **Final result:** all checkpoints match except three, where the script itself left out characters and a place it had added. Two more flagged turns are deliberate design differences:
  - A scene you write yourself doesn't need a direction.
  - The app doesn't judge whether prose contradicts a world rule.
- **Real bugs the replay found and we fixed:**
  - The main character was being forced into every scene.
  - The last passage of a closed-door scene wasn't tagged as unwitnessed.
  - Retired names couldn't be reused.
  - A description rename marked the person as named.
  - World notes could crowd out the last passage.
  - Duplicate field changes were merged silently.
- **Live model run:** the same replay with gemma4 writing the generated scenes. It took 6.5 seconds per scene on average and had no generation failures.
- **Real window:** we drove the app with computer use (open the example, generate, accept, duplicate prompt, rename, undo, light theme) and checked clean shutdown with the GPU freed (0 MiB VRAM after exit).
- **Security checks:**
  - A wrong token gets 401.
  - A foreign web page origin and a spoofed Host header both get 403.
  - A restore path-escape attempt is refused.

---

## 7. Design decisions and trade-offs (good viva material)

- **Summaries instead of embeddings or a vector database.** The ranking is transparent and explainable, works offline, has no model dependence and is deterministic. The trade-off: a detail that only appears in prose can be missed. World notes and a visible prompt compensate, because the writer can see what was sent and add a missing detail to the direction.
- **Writer approval for every change.** Automatic extraction can quietly corrupt canon (wrong merges, invented facts). Approval keeps the database trustworthy across model switches.
- **One user message, no chat history.** This is maximally compatible across providers and makes switching models trivial.
- **A pessimistic estimate, then calibration.** The app is never optimistic about fitting. It becomes accurate only from evidence, with a safety margin.
- **The main character is never forced into a scene.** Closed-door interludes must stay unwitnessed for first-person stories to work.
- **Local first.** Nothing leaves the machine in Local mode. API mode is explicit, confirmed per host, and keeps the key in memory only.

**Known limitations:**
- Bytes ÷ 2 is not an exact tokenizer.
- Ranking uses summaries only.
- Undo reaches back only one scene, though backups cover everything else.
- Generation isn't streamed.
- There's no installer yet; it's a portable folder.
- Semantic contradictions with world rules aren't detected.

---

## 8. Likely viva questions and how to answer them

**Q1. Why not just use a model with a huge context window?**
- Context is finite and costly: hosted APIs charge per token, and a local GPU runs out of memory.
- Models also attend worse to the middle of long inputs.
- Our approach sends only what matters, works with a 4K-context laptop model, and scales to a story of any length.
- When a bigger window is available, the same engine simply fits more.

**Q2. How do you decide which past events to include?**
The transparent score (0.40 importance + 0.30 weighted cast overlap + 0.20 place match + 0.10 recency) and greedy packing: try the best first, recount the whole prompt, keep a scene only if it fits. Give the S1 worked example (score 0.91).

**Q3. Why those weights?**
- They're a design preference for **lasting consequences**: importance dominates, so an oath from chapter one beats yesterday's small talk.
- Cast overlap and place make the selection follow the current scene.
- Recency is a tiebreaker.
- They're documented as initial heuristics and visible per scene in the Memory tab, so they can be tuned.

**Q4. What happens when even the essentials don't fit?**
Generation is blocked with "required X, available Y". We never truncate profiles or the direction; the writer reduces the cast or raises the budget.

**Q5. How do you count tokens without the model's tokenizer?**
A pessimistic bytes ÷ 2 estimate, calibrated from real token counts the provider reports. We use the highest recent ratio plus 10%, because cached prompts make Ollama under-report.

**Q6. How do you avoid duplicate characters?**
Three layers:
1. Rename with aliases, so a profile keeps its identity.
2. Offline duplicate hints when adding someone: name or alias match, similar spelling, or a role overlap with an unnamed or background profile.
3. Reconciliation of model suggestions (rename beats a new profile), plus the name-reveal check.

Merge is the fallback for duplicates that already exist.

**Q7. Why are relationships one-way?**
Real relationships are asymmetric (Mira distrusts Dev while Dev respects Mira). Storing (src, dst) separately means a change in one direction never silently rewrites the other. The replay checks this.

**Q8. How do you guarantee consistency when a scene changes several facts?**
- One SQLite transaction per acceptance.
- Every change carries the `before` value it expects. If current facts differ (a stale change), the whole acceptance rolls back.
- Foreign keys and checks protect the rest.

**Q9. What makes it model-agnostic?**
- Story state and ranking live in SQLite and in pure Python with no model code.
- The model receives one self-contained user message.
- Adapters only serialize the request and parse the reply. Adding a provider means adding an adapter; retrieval doesn't change.
- Copy prompt even works with any chat website.

**Q10. How is the user's data and API key protected?**
- Local mode sends nothing off the machine.
- The backend listens only on loopback, requires a one-time token, checks Host and Origin (which defeats DNS-rebinding web pages), and logs nothing.
- The key lives only in the window's memory and is cleared on host change, mode switch and exit. It's never stored and is scrubbed from errors.
- Hosted calls use HTTPS with certificate checks, no redirects, and a confirmation per host.

**Q11. What if the model returns garbage or malicious JSON in Suggest?**
Strict parsing:
- The first JSON object is extracted.
- Only known change kinds and fields are accepted.
- Ids are resolved against the database.
- Lengths are limited.
- Nothing is applied until the writer approves.

Model output is never executed as code or SQL. The replay includes text like `'; DROP TABLE scenes; --`, and the database stayed intact; all SQL is parameterized.

**Q12. How does first-person narration avoid the narrator "knowing" things?**
Each earlier scene is checked for whether the main character was in its cast. If not, it's tagged `[narrator did not witness]`, and the instructions forbid the narrator knowing it. If the main character is left out of the current scene, the prompt asks for a third-person interlude.

**Q13. Why Tauri plus a Python sidecar instead of one language?**
- Python suits the logic: it's quick to change and easy to test with the replay.
- Tauri gives a modern native window that's tiny compared with Electron.
- They talk over a token-protected loopback API, and the sidecar's lifetime is tied to the window.

**Q14. How did you test it?**
- A 301-turn adversarial replay script with checkpoints.
- A run with live model generation.
- Driving the real window through computer use.
- Security probes.
- Migration tests on copies of real story files.

Mention the bugs it found (section 6).

**Q15. What are the limitations, and what would you do next?**
Be honest; see the limitations list in section 7. Next steps:
- Streaming text, plus multiple versions to flip between.
- Manuscript export.
- An installer.
- Optional retrieval over prose for details that never made it into summaries.
- Speed-ups for 1,000+ scene stories (load prose only when needed, incremental counting).

**Q16. Why does Ollama need "Disable thinking"?**
Gemma 4 is a reasoning model. With a 512–600 token output limit it can spend the whole budget on hidden reasoning and return no prose; we observed this. `think: false` fixes it, and the app gives a specific error if it happens.

**Q17. What happens if the model's real context is smaller than W?**
Ollama silently truncates the beginning of the prompt. After each reply we ask Ollama for the context it actually used (`/api/ps`), offer "Use as W", and warn when the reported input nearly filled it.

**Q18. How does Undo work safely?**
- It works on the latest scene only.
- It reverts each recorded change in reverse order, verifying that the current value still equals what the scene set; if not, it refuses.
- It deletes the entities the scene created and returns the scene's text and changes to the draft.
- A backup is made first.

**Q19. What is the complexity of packing?**
For each candidate scene we re-render and recount the whole prompt, which is O(n²) in the number of scenes. That's trivially fast for hundreds of scenes (the 301-turn replay takes about 20 seconds in total). For thousands, incremental counting would make it O(n log n).

**Q20. Why SQLite and not a server database?**
It's single-user, offline and portable: one file per story that the writer owns, can copy and can back up. It has transactions and foreign keys, needs no server, and its online backup API gives consistent snapshots.

---

## 9. Key numbers to remember

| What | Value |
|---|---|
| Default budget | W 4096 · O 512 · H 256 → cap 3328 |
| Ranking weights | 0.40 / 0.30 / 0.20 / 0.10 |
| Last-passage share | Up to 30% of the space left after required facts |
| Calibration | Highest of the last 12 ratios × 1.10, kept within [0.35, 1.0]; gemma measured 0.49 |
| gemma4:e4b | 131,072-token maximum; the runner uses 4,096 by default |
| Replay | 301 turns · 131 scenes · 60 edge cases · 15 checkpoints |
| Build size | ~12 MB (3.1 MB window + 8.6 MB backend) |
| Backups | Newest 20 per story |

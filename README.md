# Jiraiya

**Smart Dynamic Optimization of Context Window for Storytelling** (AI/ML & Intelligent Systems)

A single-user Windows desktop story editor. The manuscript and its current facts live in a
SQLite file that belongs to the writer. Every continuation is a fresh, budgeted request built
from current facts, the ending of the last scene and ranked earlier events, so the story
survives a full chat thread or a change of model. Local and hosted models can be switched
at any time without losing anything.

## Launch

Run `dist\Jiraiya\Jiraiya.exe`. Keep `jiraiya-backend.exe` in the same folder; the window starts
it and stops it.

## Architecture

| Part | Folder | Role |
|---|---|---|
| Window | `frontend/src-tauri` | Tauri 2 shell in Rust. Starts the backend, hands the interface its port and token, stops the backend on exit. |
| Interface | `frontend/src` | React and TypeScript, built with Vite: rail, manuscript, composer, drawer, dialogs. |
| Backend | `backend/jiraiya_backend` | Python standard library only. `server.py` is the local API; `store.py`, `memory.py` and `providers.py` are the core. |

How the backend is protected:
- It listens on `127.0.0.1`, on a free port the operating system picks.
- Every request needs a one-time token that the window receives at start-up.
- Requests are refused if the Host header is wrong or the Origin is foreign, so a web page
  can't reach it.
- It logs nothing.
- Closing its input asks it to shut down. Before exiting, it frees the local model's memory
  (if that setting is on) and closes the story.

## Build

Requirements: Python 3.10+ with PyInstaller, Node.js, Rust.

```powershell
.\build.ps1
```

The output goes to `dist\Jiraiya\` (about 12 MB).

To run from source during development, run the window build at
`frontend\src-tauri\target\release\jiraiya.exe`. It finds `backend\jiraiya_backend` in the
repository and starts it with `python`.

## Connections

The **Local | API** switch at the top always starts on Local. Each mode keeps its own settings.
Switching modes never sends anything, never changes the story, keeps the draft, and recalculates
the budget. There is no automatic cloud fallback.

### Local (default)

- **Ollama** (detected on this laptop: Ollama 0.40, model `gemma4:e4b`). Start the Ollama app or
  run `ollama serve`, keep the URL `http://127.0.0.1:11434`, then click Refresh. The installed
  models are listed, and you can also type a model ID.
  - Keep **Disable thinking** on for Gemma 4 and other reasoning models. Without it, gemma4
    spent its whole output reserve on hidden reasoning and returned no prose. This was checked on
    this machine.
  - Ollama **silently truncates** prompts longer than its active context. After each generation,
    Jiraiya asks Ollama for the context the loaded model actually uses (this machine reports
    4096), shows it next to W and offers a **Use as W** button. The optional `num_ctx` override is
    sent only if you fill it in.
- **OpenAI-compatible local server** (LM Studio at `http://127.0.0.1:1234/v1`, llama.cpp at
  `http://127.0.0.1:8080/v1`). It uses Chat Completions with `max_tokens` and never sends cloud
  credentials.
- Local URLs must be loopback addresses (localhost, 127.0.0.1, ::1). Environment proxies are
  bypassed and redirects are refused. Jiraiya never downloads models. A model file on its own
  (for example a `.gguf`) has to be loaded by one of the runners above.

### API

Fields: Preset, HTTPS base URL, Model ID, masked **Key**, Clear key, and the output-limit field
(`max_completion_tokens` by default, or `max_tokens` for older servers; only one is ever sent).

- The request is `POST {base}/chat/completions` with `{"model", "messages", "stream": false,
  <limit>}`. `temperature` is added only if it is set in Story settings. The `Authorization:
  Bearer` header carries the key.
- The destination host and model are always shown above the editor. The first send to a host in
  each session asks for confirmation. Generate sends the packed prompt to that host and may
  incur charges.
- The key is kept in memory only. It is cleared when the host changes, when you leave API mode,
  and on exit. It is never written to the story, settings, URLs, logs or error text, and it is
  removed from any error message the server returns. TLS certificates are checked and
  redirects are refused.
- Other protocols would need a new serializer/parser adapter in `providers.py`. Retrieval
  doesn't change.

When a request fails (timeout, authentication, unknown model, quota, unsupported parameter,
oversized prompt, empty or malformed reply), all text is kept and a short corrective step is
shown. If the prompt was too large, Jiraiya offers a smaller writer cap and rebuilds locally.
Cancel ignores late replies, although the server may still finish the work. Truncated output
is flagged.

## Budget semantics

Each connection has its own values:

| Value | Meaning |
|---|---|
| W | Active total context |
| O | Output reserve, also sent as the output limit |
| H | Chat-template overhead plus a safety margin |
| B | Optional writer cap |
| Input ceiling | Optional, API only |

`cap = min(B or W, W − O − H)`, further limited to `ceiling − H` when a ceiling is set. A cap of
zero or less is refused. The defaults (4096 / 512 / 256) are labelled as provisional; they are
not detected values.

Counting uses a conservative planning estimate, **ceil(UTF-8 bytes / 2)**, labelled
"approx. units". No tokenizer matching the model is installed, so nothing is presented as an
exact count. The token usage the provider reports comes back with the reply and is shown
separately. Example: the sample prompt counted 624 approx. units, and Ollama reported 311 real
tokens.

### Calibrated counting

The cautious estimate (bytes ÷ 2) is roughly twice the real token count for English: 740
estimated against 362 reported by gemma4. After each reply, Jiraiya stores the ratio of reported
prompt tokens to the estimate, separately for each connection and model, in
`settings.json → calibration`, keeping the last 12 replies.

The count then uses the **highest** recent ratio plus a 10% margin, never below 35% of the
estimate and never above it. Taking the highest matters because Ollama reports fewer tokens
when it reuses a cached prompt prefix.

In practice the same prompt counts about 400 units instead of 740, so roughly twice as much
history fits. You can turn calibration off or reset it in the Memory tab.

### Larger local context

The Memory tab shows the context length the model supports, read from Ollama's `/api/show`:
131,072 tokens for gemma4:e4b, against the 4,096 the runner uses by default. Buttons set
`num_ctx` and W together to 8,192, 16,384 or 32,768. A larger context uses more GPU memory;
the Hardware panel shows the effect after the next reply.

### Major events (optional story setting)

By default, as BUILD.md specifies, an earlier scene can enter the prompt only if someone in it is
present now. Story settings → **Major events** keeps scenes at or above a chosen importance
(5, 4+ or 3+) eligible even when none of their people are present. They're labelled "major
event" in the Memory tab and still compete for space by score.

## How the prompt is built (`memory.py`)

The sections, in order: instructions (including point of view, tense and target length) ·
Story · Place (and the parent Area) · Cast · Links · Earlier events · Last passage · Writer
direction.

1. **Mandatory facts are never cut.** These are the instructions, story profile, selected places,
   selected cast and the links among them, and the direction. If they don't fit, Jiraiya shows
   required versus available.
2. **The last passage** takes up to 30% of the remaining space. It is built from whole
   sentences taken from the end of the latest accepted scene, falling back to its summary.
3. **Earlier events** are scored as `0.40·I + 0.30·C + 0.20·E + 0.10·R`:
   - I is the scene's importance.
   - C is overlap with the selected cast, weighted by each character's current importance.
   - E is 1 for the same place, or 0.5 for the same parent area.
   - R is `1/(1+latest−seq)`.

   A scene needs at least one selected character to be considered. Candidates are tried once
   each, from the best score down, and a scene is kept only if the whole prompt, re-rendered and
   recounted, still fits. Kept scenes are listed in chronological order. Earlier prose never
   goes into a request.
4. The **Memory** tab shows every scene's score parts and the reason it was included or left out.
   You can also open the exact raw prompt. Generate and Copy prompt use that same text.

## Story memory (SQLite)

There is one `.db` file per story, in `Documents\Jiraiya\stories`. Settings (never keys) are in
`%APPDATA%\Jiraiya\settings.json`.

| Table | Holds |
|---|---|
| `story` | Title, premise, style, genre, tone, POV, tense, MC, temperature, target words |
| `characters` | Name, role, personality, importance 1–5, tier (main, supporting, background), status (active, absent, dead, retired), named flag |
| `character_aliases` | Earlier names |
| `relationships` | One-way links: (src, dst) state |
| `environments` | Name, setting, tone, rule, one optional parent, status |
| `environment_aliases` | Earlier place names |
| `scenes` | Full prose, one-sentence summary, importance, applied changes |
| `scene_cast` | Who is in each scene |
| `scene_places` | Where each scene happens (a scene can have several places) |
| `history` | Every profile change |
| `draft` | The autosaved draft, which is not canon |

Foreign keys are on and all SQL is parameterized.

**Accept scene** runs as one transaction:
1. Assigns the next sequence number.
2. Stores the prose and summary.
3. Applies every confirmed change, checking that each "before" value matches the current value.
4. Records the history.
5. Links the cast and places.
6. Clears the draft.

Any conflict rolls back the whole acceptance. Changing a relationship never changes the
reverse direction.

**Undo accept** appears on the latest scene. It removes the scene, reverts its profile changes
in reverse order, deletes the profiles it created, and puts its prose, summary, cast and
changes back into the draft so you can edit and accept it again.

Undo is refused, and nothing changes, when:
- The scene contained a merge.
- A later edit changed a value the scene had set.

Generation, editing, cancelling and discarding never change accepted scenes or profiles.

**Backups.** Before every accept, rename, merge, delete, undo and restore, the story file is
copied with SQLite's online backup to `stories\.backups\<story>\`. The newest 20 are kept.

Story settings lists them with their scene counts. **Restore** first backs up the current
version, so a restore can itself be reversed. Only file names from that folder are accepted, so
a restore can't be pointed anywhere else.

**One window.** A second launch brings the existing Jiraiya window to the front instead of
opening another, so two windows can never write to the same story.

### Identity edge cases

- **An unnamed extra is revealed by name** ("the bartender" becomes Elya). Use **Rename / reveal
  name**. The profile keeps its id, scenes and relationships, and the old name becomes an alias,
  so earlier summaries still match and the prompt says `earlier called: the bartender`. The same
  dialog can promote importance and tier.
- **Adding a "new" person who already exists.** New character checks for likely matches: same
  name or alias, similar spelling, or an unnamed or background profile with the same role. It
  then offers "It's X: rename/update that profile" instead of creating a duplicate.
- **Duplicates that already exist.** **Merge** moves scene membership and relationships to the
  survivor. You choose per conflict when both had a link to the same person. Aliases are
  combined, blank fields are filled in, the higher importance and tier are kept, and the MC
  follows the survivor. Merging something into itself is refused. Places merge the same way,
  keeping nesting to one level.
- **Name collisions.** Renaming to a name that's already used is refused, with an offer to merge.
- **Cleanup.** Characters and places used in accepted scenes can't be deleted; retire them
  instead. The MC can't be deleted or retired.
- **Model suggestions.** **Suggest changes** asks the selected model for a summary, importance
  and changes as JSON. The reply is checked strictly: only supported kinds, existing ids or
  names, known fields. It is never run as code or SQL. If the model proposes both a new "Elya"
  and a rename of the bartender to Elya, Jiraiya keeps the rename, drops the duplicate and points
  its links at the renamed profile. Every suggestion stays editable and is applied only when you
  click Accept scene.

### Current state, minor figures and world notes

- **Personality and current state are separate fields.** Personality holds a character's
  stable traits. **Current state** holds how they are right now (soaked, wounded, carrying the
  registry). State goes into the prompt as `now: …` and can change through scene changes.
- **In passing.** A background character seen in at most one scene is marked *in passing*. If
  selected, they get a one-line cast entry instead of a full profile. When one appears in a
  second accepted scene, Jiraiya offers to promote them to supporting or main. It never
  promotes anyone automatically.
- **World notes** record objects, oaths, rules and facts.
  - A note goes into the prompt when the direction or the last scene mentions its title or one
    of its trigger words, or when a trigger is the full name of a present character or place.
  - Pinned notes are always sent and count as required facts. Triggered notes are added whole,
    before the last passage and earlier events, and the Memory tab says why each one was
    included or left out.
  - Notes can be changed with an accepted scene, and **Suggest changes** can propose new ones.

### Story settings

You can set point of view (first, second, third limited, third omniscient), the main character
(whose lens the story follows), tense, genre, tone, style, temperature and target length.

- The MC always stays in the main tier, but is only in a scene when you select them. Leave them
  out to write a closed-door interlude; in first or second person the prompt then asks for an
  interlude the narrator doesn't witness.
- In first person, earlier events the narrator wasn't present for are tagged
  `[narrator did not witness]`, and the model is told the narrator doesn't know them.

### Search

Search finds scenes by character, by place (optionally including sub-places), by text, or by
any combination. Text search covers prose, summaries, names and old names, so "bartender" finds
Elya's scenes. A character's or place's Profile tab shows relationships in both directions and
every scene they appear in.

## Workspace

- **Top bar:**
  - Local | API switch.
  - The connection chip, which opens connection settings: runner, URL, model, key.
  - Buttons to show or hide the rail and drawer, focus mode, and dark/light theme. The theme
    choice is remembered.
- **Left rail:**
  - Stories in the story folder (click to switch) and scenes (click to jump, double-click to read).
  - Cast grouped by tier, with an *In passing* tray for minor figures.
  - Places as a tree, and world notes.
- **Centre:**
  - The continuous manuscript in a serif reading font.
  - The editable draft card, with summary, importance and Accept scene.
  - The composer: chips for who is present and where, the direction box, Generate, Suggest
    changes and Copy prompt. The status line shows the destination and a budget meter.
- **Right drawer** tabs:

  | Tab | Contents |
  |---|---|
  | Memory | Budget, world notes in the prompt, ranked scenes, hardware, exact prompt |
  | Scene changes | Pending changes, as cards |
  | Profile | The selected character, place or note, with its actions |
  | Search | Scene search |
  | Story | Story settings |
  | History | Every profile change |

- **Shortcuts:**

  | Keys | Action |
  |---|---|
  | Ctrl+Enter | Generate |
  | Ctrl+[ / Ctrl+] | Show or hide the rail / drawer |
  | Ctrl+Shift+F | Focus mode |
  | Esc | Close a dialog or leave focus mode |

- **Memory tab:**
  - Shows GPU memory use (from `nvidia-smi`) and which models Ollama has loaded.
  - "Free local model memory on exit" tells Ollama to unload the models Jiraiya used
    (`keep_alive: 0`), so they don't hold VRAM after you close the app.

Story files from the first version are upgraded automatically when opened (current-state
field and world notes table added).

## What leaves this machine

- **Local mode:** nothing.
- **API mode:** only on an explicit **Generate scene** or **Suggest changes**, and only the packed
  prompt shown in the Memory tab. **List models** sends only the key, after you confirm.

## Link to the Phase 1 design

| Phase 1 idea | How it is implemented |
|---|---|
| Character profiles | Current profiles for the selected cast are always sent. Tiers and importance set the order. |
| C1 ↔ C2 relationships | Stored one way at a time. |
| Environmental profile | The selected place, plus its parent area's rule. |
| Scene profile | Stored scenes with full prose. |
| Hierarchical context | Current facts first, then the ending passage, then ranked events. |
| Dynamic updates | Approved changes are committed in the same transaction as the scene. |
| SQL rules applicable across models | SQL and ranking are identical for every model. Only the adapter and the counter differ. |

Refinements added in this version:
- Cast overlap is weighted by each character's importance.
- Partial place credit for sub-places.
- Aliases and merges, so one person never ends up split across two profiles.

## Testing with a replay script

`testing/replay.md` is a 301-turn story script. Each turn is a writer action: a setup, a scene,
a rename, a merge, a search, a budget change, or a checkpoint of the expected story state.
`testing/replay.py` starts the real backend with a throwaway story folder, performs every turn
through the same API the window uses, and checks it.

What it checks:
- The expected scene numbers.
- That refusals happen where the script expects them.
- Search results.
- Prompt contents.
- Every checkpoint: characters, aliases, relationships, places and notes.

```powershell
python testing\replay.py testing\replay.md
```

The `--generate` flag writes "generate" scenes with the local model instead of placeholder text.

The output is `testing/replay-report.md` (one line per turn, plus anything to check by hand) and
`testing/replay-prompts.json` (the exact prompt built for each scene).

When the script expects a refusal, the runner validates the scene without saving it (a dry run).
If the app disagrees, it's reported and the replay stays on the script's storyline.

Decisions settled by the replay:
- **The main character is never added to a scene automatically.** A first-person story can have
  a closed-door scene without the narrator. Such scenes, including when one is the last
  passage, are labelled as not witnessed by the narrator.
- **A scene you write yourself doesn't need a direction.** A direction is needed only to
  generate.
- **Contradicting a world rule is not refused.** The app doesn't judge prose. Pinned notes keep
  the rule in front of the model.
- **A retired character's name can be reused by someone new.** Names must still be unique among
  everyone not retired.
- **Renaming to a description ("the quay guard") leaves the person unnamed.** Only a real name
  marks them as named.
- **Prompt space is filled in this order:** required facts, then the ending of the last scene,
  then world notes that are mentioned, then ranked earlier events.
- **Only one change per field per scene.** A second change to the same field replaces the first,
  and the window tells you.

## Files

| File | Contents |
|---|---|
| `backend/jiraiya_backend/server.py` | Local API, security checks, start-up and shutdown |
| `backend/jiraiya_backend/providers.py` | Model adapters, URL safety, clean error messages, GPU readout |
| `backend/jiraiya_backend/memory.py` | Scoring, counting, prompt building, duplicate hints, suggestion parsing (no SQL or HTTP) |
| `backend/jiraiya_backend/store.py` + `schema.sql` | Database, migrations and the change engine |
| `backend/jiraiya_backend/sample.json` | The original example story |
| `frontend/src/App.tsx` | Interface state, backend calls and every dialog |
| `frontend/src/views.tsx` | Top bar, rail, desk, composer, drawer tabs, connection settings |
| `frontend/src/ui.tsx` | Dialog, form, choice and toast building blocks |
| `frontend/src/styles.css` | Darkroom and paper themes |
| `frontend/src-tauri/src/main.rs` | The window, and the backend's start-up and shutdown |
| `build.ps1` | One-step Windows build |

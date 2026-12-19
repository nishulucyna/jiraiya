"""Local HTTP API between the Jiraiya window and the Python core.

Security model:
- Binds 127.0.0.1 only, on a free port chosen by the OS.
- Every request must carry the one-time token printed at start-up (X-Jiraiya-Token).
- The Host header must be 127.0.0.1:<port> (defeats DNS-rebinding pages) and a browser
  Origin, when present, must be the Tauri window or the Vite dev server.
- API keys arrive per request from the window's memory and are never stored or logged.

The process prints "JIRAIYA_READY <port> <token>" once, then serves until stdin closes.
"""

from __future__ import annotations

import hmac
import json
import math
import os
import secrets
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import memory, providers, store

APP = "Jiraiya"
MAX_BODY = 32 * 1024 * 1024
ALLOWED_ORIGINS = {"http://tauri.localhost", "https://tauri.localhost", "tauri://localhost",
                   "http://localhost:5173"}

DEFAULT_SETTINGS = {
    "theme": "dark",
    "last_story": "",
    "local": {"runner": "Ollama", "url": providers.LOCAL_RUNNERS["Ollama"], "model": "",
              "W": "4096", "O": "512", "H": "256", "B": "", "num_ctx": "", "disable_thinking": True,
              "unload_on_exit": True, "calibrate": True},
    "api": {"preset": "OpenAI", "url": providers.API_PRESETS["OpenAI"], "model": "",
            "W": "4096", "O": "512", "H": "256", "B": "", "ceiling": "",
            "token_field": "max_completion_tokens", "calibrate": True},
    # Written only by the backend: observed (reported prompt tokens / planning estimate) per model.
    "calibration": {},
}

# Calibration: the planning estimate (UTF-8 bytes / 2) is deliberately pessimistic. After each reply
# the provider's reported prompt tokens give the real ratio for that model. Ollama may report fewer
# tokens when it reuses a cached prompt prefix, which would make the ratio look too optimistic, so
# the counter uses the HIGHEST recent ratio plus a margin, never goes below a floor, and never
# counts fewer units than a known-safe share of the estimate.
CAL_SAMPLES = 12
CAL_MARGIN = 1.10
CAL_FLOOR = 0.35


def app_dir() -> Path:
    return Path(os.environ.get("JIRAIYA_CONFIG") or Path(os.environ.get("APPDATA") or Path.home()) / APP)


def stories_dir() -> Path:
    return Path(os.environ.get("JIRAIYA_STORIES") or Path.home() / "Documents" / APP / "stories")


class ApiError(Exception):
    def __init__(self, message, action="", kind="error", status=400, extra=None):
        super().__init__(message)
        self.payload = {"message": message, "action": action, "kind": kind, **(extra or {})}
        self.status = status


# ---------------------------------------------------------------------- engine
class Engine:
    """All story state lives here; one lock serializes every database operation."""

    def __init__(self):
        self.lock = threading.RLock()
        self.story: store.Story | None = None
        self.used_local: set = set()
        self.settings = self._load_settings()

    # ----- settings (never keys)
    def _load_settings(self):
        s = json.loads(json.dumps(DEFAULT_SETTINGS))
        try:
            data = json.loads((app_dir() / "settings.json").read_text("utf-8"))
        except (OSError, ValueError):
            return s
        return self._merge_settings(s, data, trusted=True)

    @staticmethod
    def _merge_settings(s, data, trusted=False):
        if not isinstance(data, dict):
            return s
        if trusted and isinstance(data.get("calibration"), dict):  # never taken from the window
            s["calibration"] = {k: v for k, v in data["calibration"].items()
                                if isinstance(v, dict) and isinstance(v.get("samples"), list)}
        for sec in ("local", "api"):
            if isinstance(data.get(sec), dict):
                for k in s[sec]:
                    if k in data[sec] and k != "key":
                        s[sec][k] = data[sec][k]
        if data.get("theme") in ("dark", "light"):
            s["theme"] = data["theme"]
        if isinstance(data.get("last_story"), str):
            s["last_story"] = data["last_story"]
        return s

    def save_settings(self, data=None):
        if data is not None:
            self.settings = self._merge_settings(self.settings, data)
        try:
            app_dir().mkdir(parents=True, exist_ok=True)
            (app_dir() / "settings.json").write_text(json.dumps(self.settings, indent=2), "utf-8")
        except OSError:
            pass
        return self.settings

    # ----- stories
    def list_stories(self):
        out = []
        try:
            if stories_dir().exists():
                files = sorted(stories_dir().glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
                out = [{"path": str(p.resolve()), "name": p.stem, "modified": p.stat().st_mtime} for p in files]
        except OSError:
            pass
        if self.story:
            cur = str(self.story.path.resolve())
            if cur not in [o["path"] for o in out]:
                out.insert(0, {"path": cur, "name": self.story.path.stem, "modified": 0})
        return out

    def _set_story(self, st):
        if self.story:
            self.story.close()
        self.story = st
        self.settings["last_story"] = str(st.path.resolve())
        self.save_settings()

    def open_story(self, path):
        st = store.Story.open(path)
        self._set_story(st)
        return self.state()

    def new_story(self, v):
        title = (v.get("title") or "").strip()
        path = store.unique_path(stories_dir(), title or "story")
        pov = v.get("pov") if v.get("pov") in store.POVS else "third_limited"
        st = store.Story.create(path, title, v.get("premise", ""), v.get("style", ""), pov=pov)
        try:
            for line in (v.get("characters") or "").splitlines():
                parts = [p.strip() for p in line.split("|")]
                if parts and parts[0]:
                    imp = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 3
                    unnamed = parts[0].lower().startswith(("the ", "a ", "an "))
                    st.add_character(parts[0], parts[1] if len(parts) > 1 else "",
                                     parts[2] if len(parts) > 2 else "", imp,
                                     "background" if unnamed else "supporting", named=not unnamed)
            for line in (v.get("places") or "").splitlines():
                parts = [p.strip() for p in line.split("|")] + ["", "", ""]
                if parts[0]:
                    st.add_environment(parts[0], parts[1], parts[2], parts[3])
        except store.StoreError:
            st.close()
            path.unlink(missing_ok=True)
            raise
        self._set_story(st)
        return self.state()

    def open_example(self):
        sample = json.loads(store.resource_path("sample.json").read_text("utf-8"))
        path = store.unique_path(stories_dir(), "Example - " + sample["story"]["title"])
        self._set_story(store.Story.create_example(path, sample))
        return self.state()

    def need_story(self) -> store.Story:
        if not self.story:
            raise ApiError("No story is open.", "Open a story or the example.", kind="no_story")
        return self.story

    def state(self):
        st = self.need_story()
        snap = st.snapshot()
        draft = st.get_draft()
        return {
            "path": str(st.path.resolve()), "name": st.path.stem,
            "story": snap["story"],
            "characters": list(snap["characters"].values()),
            "relationships": snap["relationships"],
            "environments": list(snap["environments"].values()),
            "scenes": snap["scenes"],
            "notes": list(snap["notes"].values()),
            "draft": draft,
            "draft_descriptions": [memory.describe_change(snap, c) for c in draft["changes"]],
            "history": [self._history_row(snap, h) for h in st.history(300)],
            "in_passing": [c["id"] for c in snap["characters"].values() if memory.in_passing(c)],
        }

    @staticmethod
    def _history_row(snap, h):
        try:
            ch = json.loads(h["change_json"])
            if h["kind"] == "merge":
                desc = f"Merged {ch.get('drop_name')} into {ch.get('keep_name')} as {ch.get('name')}"
            elif h["kind"] in store.CHANGE_KINDS:
                desc = memory.describe_change(snap, ch)
            else:
                desc = f"{h['kind'].replace('_', ' ')}: {ch.get('name', '')}"
        except (ValueError, KeyError, TypeError):
            desc = h["change_json"][:160]
        return {"id": h["id"], "when": h["created_at"], "seq": h["seq"], "kind": h["kind"], "description": desc}

    # ----- connection helpers
    def budget(self, conn):
        return memory.compute_budget(conn.get("W") or 0, conn.get("O") or 0, conn.get("H") or 0,
                                     conn.get("B"), conn.get("ceiling") if conn.get("mode") == "api" else None)

    def provider(self, conn):
        if conn.get("mode") == "api":
            return providers.OpenAICompatProvider(conn.get("url", ""), (conn.get("key") or "").strip(), local=False)
        if conn.get("runner", "Ollama") == "Ollama":
            return providers.OllamaProvider(conn.get("url", ""))
        return providers.OpenAICompatProvider(conn.get("url", ""), local=True)

    def gen_config(self, conn, kind, story_row):
        local = conn.get("mode") != "api"
        ollama = local and conn.get("runner", "Ollama") == "Ollama"
        budget = self.budget(conn)
        return providers.GenConfig(
            model=(conn.get("model") or "").strip(),
            max_output=budget.get("O") or 512,
            temperature=story_row.get("temperature") if kind == "generate" else None,
            num_ctx=memory._opt_int(conn.get("num_ctx")) if ollama else None,
            disable_thinking=bool(conn.get("disable_thinking")) if ollama else False,
            token_field="max_tokens" if (local and not ollama) else conn.get("token_field", "max_completion_tokens"))

    # ----- calibrated counting
    @staticmethod
    def _cal_key(conn):
        return f"{conn.get('mode', 'local')}|{providers.host_of(conn.get('url', ''))}|{(conn.get('model') or '').strip()}"

    def calibration(self, conn):
        cal = self.settings.get("calibration", {}).get(self._cal_key(conn))
        samples = cal.get("samples", []) if cal else []
        if not samples:
            return None
        ratio = min(1.0, max(CAL_FLOOR, max(samples) * CAL_MARGIN))
        return {"ratio": round(ratio, 3), "samples": len(samples), "observed_max": round(max(samples), 3)}

    def counter(self, conn):
        cal = self.calibration(conn) if conn.get("calibrate", True) else None
        if not cal or cal["ratio"] >= 0.999:
            return memory.APPROX
        ratio, model = cal["ratio"], (conn.get("model") or "model").strip()
        return memory.Counter(
            f"calibrated units (≈ {model} tokens: bytes/2 × {ratio:.2f}, from {cal['samples']} replies, 10% margin)",
            lambda text: math.ceil(memory.approx_units(text) * ratio))

    def _record_sample(self, conn, prompt_text, input_tokens):
        est = memory.approx_units(prompt_text)
        if not input_tokens or est <= 0:
            return
        r = input_tokens / est
        if not 0.1 <= r <= 3:  # implausible (fully cached prompt, or a runner reporting something else)
            return
        with self.lock:
            cal = self.settings.setdefault("calibration", {}).setdefault(self._cal_key(conn), {"samples": []})
            cal["samples"] = (cal["samples"] + [round(r, 4)])[-CAL_SAMPLES:]
            self.save_settings()

    def reset_calibration(self, v):
        self.settings.get("calibration", {}).pop(self._cal_key(v.get("conn", {})), None)
        self.save_settings()
        return {"ok": True}

    # ----- prompt and generation
    def compile(self, v):
        with self.lock:
            snap = self.need_story().snapshot()
        conn = v.get("conn", {})
        r = memory.compile_prompt(snap, v.get("cast", []), v.get("places", []), v.get("direction", ""),
                                  self.budget(conn), self.counter(conn))
        r.pop("messages", None)
        r["budget"] = self.budget(conn)
        r["calibration"] = self.calibration(conn)
        return r

    def generate(self, v):
        conn = v.get("conn", {})
        kind = v.get("kind", "generate")
        with self.lock:
            snap = self.need_story().snapshot()
        budget = self.budget(conn)
        counter = self.counter(conn)
        if kind == "suggest":
            r = memory.build_suggest_prompt(snap, v.get("cast", []), v.get("places", []), v.get("draft", ""), budget,
                                            counter)
        else:
            r = memory.compile_prompt(snap, v.get("cast", []), v.get("places", []), v.get("direction", ""), budget,
                                      counter)
        if r.get("error"):
            raise ApiError(r["error"], kind="prompt")
        try:
            prov = self.provider(conn)
            cfg = self.gen_config(conn, kind, snap["story"])
            if not cfg.model:
                raise providers.ProviderError("No model selected.", "Choose or type a model ID.", kind="config")
            res = prov.generate(r["messages"], cfg)
        except providers.ProviderError as e:
            extra = {}
            if e.kind == "context":
                extra["smaller_cap"] = max(64, int(r["used"] * 0.75))
            raise ApiError(e.message, e.action, e.kind, status=502, extra=extra) from None
        ctx = None
        if isinstance(prov, providers.OllamaProvider):
            self.used_local.add(cfg.model)
            ctx = prov.running_context(cfg.model)
        self._record_sample(conn, r["text"], res.input_tokens)
        warnings = []
        if ctx and res.input_tokens and res.input_tokens + cfg.max_output >= ctx * 0.97:
            warnings.append("The prompt nearly filled the runner's context; Ollama may have silently dropped"
                            " its beginning. Lower W or the writer cap.")
        if res.truncated:
            warnings.append("The output limit was reached, so the text may stop mid-scene. Edit it or raise O.")
        out = {"text": res.text, "model": res.model, "finish_reason": res.finish_reason,
               "input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
               "truncated": res.truncated, "runner_ctx": ctx, "warnings": warnings,
               "sent_units": r["used"], "destination": prov.destination()}
        if kind == "suggest":
            with self.lock:
                snap = self.need_story().snapshot()
            parsed = memory.parse_suggestions(res.text, snap)
            if parsed.get("error"):
                parsed = {"error": None, "summary": "", "importance": None, "changes": [],
                          "notes": [parsed["error"]]}
            # The offline name-reveal check complements the model (small local models often miss it).
            # A model rename that only lacks the right target is replaced; a duplicate new profile is dropped.
            extra, extra_notes = memory.name_reveal_hints(snap, v.get("cast", []), v.get("draft", ""), parsed["changes"])
            revealed = {c["after"].casefold() for c in extra}
            parsed["changes"] = [c for c in parsed["changes"]
                                 if not (c["kind"] == "new_character" and c["name"].casefold() in revealed)] + extra
            parsed["notes"] += extra_notes
            if not parsed["changes"] and not parsed["summary"] and len(parsed["notes"]) == 1 and not extra_notes:
                raise ApiError(parsed["notes"][0], "Enter the changes manually.", kind="malformed", status=502)
            parsed["descriptions"] = [memory.describe_change(snap, c) for c in parsed["changes"]]
            out["suggestions"] = parsed
        return out

    def list_models(self, v):
        try:
            return {"models": self.provider(v.get("conn", {})).list_models()}
        except providers.ProviderError as e:
            raise ApiError(e.message, e.action, e.kind, status=502) from None

    def hardware(self, v):
        conn = v.get("conn", {})
        loaded, max_ctx = None, None
        if conn.get("runner", "Ollama") == "Ollama":
            try:
                prov = providers.OllamaProvider(conn.get("url", ""))
                loaded = prov.loaded_models()
                if conn.get("model"):
                    max_ctx = prov.model_max_context(conn["model"])
            except providers.ProviderError:
                loaded = None
        return {"gpus": providers.gpu_memory(), "loaded": loaded, "model_max_context": max_ctx}

    # ----- canon changes
    def save_draft(self, v):
        with self.lock:
            self.need_story().save_draft(v.get("direction", ""), v.get("cast", []), v.get("places", []),
                                         v.get("prose", ""), v.get("summary", ""), v.get("importance", 3),
                                         v.get("changes", []))
            snap = self.story.snapshot()
            return {"descriptions": [memory.describe_change(snap, c) for c in v.get("changes", [])]}

    def accept(self, v):
        with self.lock:
            st = self.need_story()
            snap = st.snapshot()
            cast = memory.effective_cast(snap, v.get("cast", []))
            changes = v.get("changes", [])
            cast += [c["ref"] for c in changes if c.get("kind") == "new_character" and c.get("in_scene") and c.get("ref")]
            places = list(v.get("places", []))
            places += [c["ref"] for c in changes if c.get("kind") == "new_environment" and c.get("in_scene") and c.get("ref")]
            clean = [{k: val for k, val in c.items() if k != "in_scene"} for c in changes]
            if v.get("dry_run"):  # validate everything, change nothing
                seq = st.check_scene(v.get("prose", ""), v.get("summary", ""), v.get("importance", 3), cast,
                                     places, clean)
                return {"dry_run": True, "seq": seq}
            st.backup(f"before-S{len(st.scenes()) + 1}")
            sid = st.accept_scene(v.get("prose", ""), v.get("summary", ""), v.get("importance", 3), cast, places, clean)
            state = self.state()
            scene = next(s for s in state["scenes"] if s["id"] == sid)
            snap = st.snapshot()
            promos = memory.promotion_candidates(snap, scene["cast"])
            return {"state": state, "scene": {"id": sid, "seq": scene["seq"]},
                    "promotions": [{"id": c["id"], "name": c["name"], "scenes": c["scene_count"],
                                    "importance": c["importance"], "named": c["named"]} for c in promos]}

    def apply(self, v):
        with self.lock:
            st = self.need_story()
            d = v.get("draft")
            if d:  # save first so merges/deletes remap the up-to-date draft selection
                st.save_draft(d.get("direction", ""), d.get("cast", []), d.get("places", []), d.get("prose", ""),
                              d.get("summary", ""), d.get("importance", 3), d.get("changes", []))
            errors = []
            risky = [c.get("kind") for c in v.get("changes", []) if c.get("kind") in ("merge", "rename")]
            if risky:
                st.backup(f"before-{risky[0]}")
            for ch in v.get("changes", []):
                try:
                    st.apply_now(ch)
                except store.StoreError as e:
                    errors.append(str(e))
                    break
            out = self.state()
            out["errors"] = errors
            return out

    def backups(self, _v):
        with self.lock:
            st = self.need_story()
            return {"backups": st.backups(), "folder": str(st.backup_dir())}

    def restore_backup(self, v):
        """Replace the open story with a backup; the current file is backed up first."""
        with self.lock:
            st = self.need_story()
            name = Path(str(v.get("file", ""))).name  # a bare file name only: no paths from the window
            src = st.backup_dir() / name
            if not name.endswith(".db") or not src.is_file():
                raise ApiError("That backup no longer exists.", kind="conflict", status=409)
            try:
                check = store.Story.open(src)  # also upgrades an older backup's schema in place
                check.close()
            except store.StoreError:
                raise ApiError("That backup is damaged or not a Jiraiya story.", kind="conflict", status=409)
            path = st.path
            st.backup("before-restore")
            st.close()
            self.story = None
            shutil.copyfile(src, path)
            self.story = store.Story.open(path)
            return self.state()

    def undo(self, _v):
        with self.lock:
            self.need_story().backup("before-undo")
            r = self.need_story().undo_last_scene()
            out = self.state()
            out["undone"] = r["seq"]
            return out

    def delete(self, v):
        with self.lock:
            st = self.need_story()
            entity, iid = v.get("entity"), int(v.get("id"))
            st.backup(f"before-delete-{entity}")
            {"character": st.delete_character, "environment": st.delete_environment,
             "note": st.delete_note}[entity](iid)
            return self.state()

    def update_story(self, v):
        with self.lock:
            self.need_story().update_story(v.get("fields", {}))
            return self.state()

    def search(self, v):
        with self.lock:
            res = self.need_story().search(v.get("character_id"), v.get("env_id"), bool(v.get("include_sub", True)),
                                           v.get("text", ""))
            return {"ids": [s["id"] for s in res]}

    def duplicates(self, v):
        with self.lock:
            chars = self.need_story().characters()
        if v.get("all"):
            return {"pairs": memory.all_duplicate_pairs(chars)}
        return {"candidates": memory.duplicate_candidates(v.get("name", ""), v.get("role", ""), chars,
                                                          exclude_id=v.get("exclude_id"))}

    def describe(self, v):
        with self.lock:
            snap = self.need_story().snapshot()
        return {"descriptions": [memory.describe_change(snap, c) for c in v.get("changes", [])]}

    # ----- lifecycle
    def shutdown(self):
        if self.settings["local"].get("unload_on_exit", True) and self.used_local:
            try:
                prov = providers.OllamaProvider(self.settings["local"].get("url") or providers.LOCAL_RUNNERS["Ollama"])
                for m in self.used_local:
                    try:
                        prov.unload(m, timeout=2)
                    except providers.ProviderError:
                        pass
            except providers.ProviderError:
                pass
        with self.lock:
            if self.story:
                self.story.close()
                self.story = None

    def boot(self, _v):
        state = None
        last = self.settings.get("last_story")
        with self.lock:
            if not self.story and last and Path(last).exists():
                try:
                    self.story = store.Story.open(last)
                except store.StoreError:
                    self.story = None
            if self.story:
                state = self.state()
        return {"settings": self.settings, "stories": self.list_stories(), "state": state,
                "stories_dir": str(stories_dir()), "settings_dir": str(app_dir()),
                "presets": providers.API_PRESETS, "runners": providers.LOCAL_RUNNERS,
                "pov_labels": memory.POV_LABELS, "tiers": store.TIERS, "char_statuses": store.CHAR_STATUSES,
                "note_kinds": store.NOTE_KINDS}


ROUTES = {
    "/api/boot": "boot", "/api/settings": "save_settings_route", "/api/stories": "stories_route",
    "/api/story/open": "open_route", "/api/story/new": "new_route", "/api/story/example": "example_route",
    "/api/state": "state_route", "/api/story/update": "update_story", "/api/draft": "save_draft",
    "/api/compile": "compile", "/api/generate": "generate", "/api/models": "list_models",
    "/api/hardware": "hardware", "/api/accept": "accept", "/api/apply": "apply", "/api/delete": "delete", "/api/undo": "undo",
    "/api/calibration/reset": "reset_calibration", "/api/backups": "backups", "/api/backups/restore": "restore_backup",
    "/api/search": "search", "/api/duplicates": "duplicates", "/api/describe": "describe",
}


class Api(Engine):
    """Route adapters that need small argument shaping."""

    def save_settings_route(self, v):
        return {"settings": self.save_settings(v.get("settings"))}

    def stories_route(self, _v):
        return {"stories": self.list_stories(), "stories_dir": str(stories_dir())}

    def open_route(self, v):
        with self.lock:
            return self.open_story(v.get("path", ""))

    def new_route(self, v):
        with self.lock:
            return self.new_story(v)

    def example_route(self, _v):
        with self.lock:
            return self.open_example()

    def state_route(self, _v):
        with self.lock:
            return self.state()


def make_handler(api: Api, token: str, port_ref: list):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Jiraiya"
        sys_version = ""

        def log_message(self, *args):  # never log requests (they may carry story text or keys)
            pass

        def _origin_ok(self):
            origin = self.headers.get("Origin")
            return origin is None or origin in ALLOWED_ORIGINS

        def _cors(self):
            origin = self.headers.get("Origin")
            if origin in ALLOWED_ORIGINS:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")

        def _send(self, status, body):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _guard(self):
            host = self.headers.get("Host", "")
            if host not in (f"127.0.0.1:{port_ref[0]}", f"localhost:{port_ref[0]}"):
                return False
            return self._origin_ok()

        def do_OPTIONS(self):
            if not self._guard():
                self.send_response(403)
                self.end_headers()
                return
            self.send_response(204)
            self._cors()
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Jiraiya-Token")
            self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()

        def do_POST(self):
            if not self._guard():
                return self._send(403, {"error": {"message": "Forbidden."}})
            if not hmac.compare_digest(self.headers.get("X-Jiraiya-Token", ""), token):
                return self._send(401, {"error": {"message": "Missing or wrong token."}})
            method = ROUTES.get(self.path)
            if not method:
                return self._send(404, {"error": {"message": "Unknown endpoint."}})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                return self._send(413, {"error": {"message": "Request too large."}})
            try:
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"error": {"message": "Request body must be a JSON object."}})
            try:
                return self._send(200, getattr(api, method)(body))
            except ApiError as e:
                return self._send(e.status, {"error": e.payload})
            except store.StoreError as e:
                return self._send(409, {"error": {"message": str(e), "kind": "conflict"}})
            except Exception as e:  # never leak internals or request contents
                return self._send(500, {"error": {"message": f"Unexpected backend error ({type(e).__name__})."}})

        do_GET = do_POST

    return Handler


def main():
    api = Api()
    token = secrets.token_urlsafe(32)
    port_ref = [0]
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api, token, port_ref))
    server.daemon_threads = True
    port_ref[0] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"JIRAIYA_READY {port_ref[0]} {token}", flush=True)
    try:
        while sys.stdin.buffer.read(4096):  # the shell closes stdin to ask us to exit
            pass
    except (OSError, ValueError, AttributeError):
        pass
    api.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()

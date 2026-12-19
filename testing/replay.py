"""Replay a Jiraiya test script against the real backend and check its expectations.

Usage:
    python testing/replay.py testing/replay.md [--generate] [--stop-at T123]

Starts the backend exactly as the app does (its own process, one-time token), with a
throwaway story folder and settings folder, then performs every turn through the same API
calls the window makes. Writes testing/replay-report.md and prints a summary.

Without --generate, "mode: generate" scenes use placeholder prose (fast, deterministic).
With --generate they are written by the local Ollama model.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARROW = "→"
TIERS = ("main", "supporting", "background")
STATUSES = ("active", "absent", "dead", "retired")


# ---------------------------------------------------------------------- parsing
def parse(path: Path):
    turns, cur, key, block = [], None, None, None
    final = False
    for raw in path.read_text("utf-8").splitlines():
        line = raw.rstrip("\n")
        if block is not None:
            if line.strip() == ">>>":
                cur["fields"][key] = "\n".join(block).strip()
                block = None
            else:
                block.append(line)
            continue
        m = re.match(r"^### T(\d+) · (\w+)", line)
        if m:
            cur = {"id": f"T{m.group(1)}", "type": m.group(2), "fields": {}, "lists": {}}
            turns.append(cur)
            key = None
            continue
        if line.startswith("## Coverage index"):
            cur = None
            continue
        if line.startswith("## Final ledger"):
            cur = {"id": "FINAL", "type": "LEDGER", "fields": {}, "lists": {}}
            turns.append(cur)
            final = True
            continue
        if cur is None:
            continue
        if line.strip() == "<<<":
            block = []
            continue
        if line.startswith("- ") and key:
            cur["lists"].setdefault(key, []).append(line[2:].strip())
            continue
        m = re.match(r"^([A-Za-z_]+):\s?(.*)$", line)
        if m:
            key = m.group(1)
            cur["fields"][key] = m.group(2).strip()
    return turns


# ---------------------------------------------------------------------- backend
class Backend:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="jiraiya-replay-")
        env = dict(os.environ, JIRAIYA_STORIES=os.path.join(self.tmp, "stories"),
                   JIRAIYA_CONFIG=os.path.join(self.tmp, "config"))
        self.proc = subprocess.Popen([sys.executable, "-m", "jiraiya_backend"], cwd=str(ROOT / "backend"),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True,
                                     encoding="utf-8")
        parts = self.proc.stdout.readline().split()
        if not parts or parts[0] != "JIRAIYA_READY":
            raise SystemExit("backend did not start")
        self.port, self.token = int(parts[1]), parts[2]

    def call(self, path, body=None, timeout=300):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/{path}",
                                     data=json.dumps(body or {}).encode("utf-8"), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Jiraiya-Token", self.token)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return True, json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                return False, json.loads(e.read()).get("error", {})
            except ValueError:
                return False, {"message": f"HTTP {e.code}"}

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


# ---------------------------------------------------------------------- runner
def norm(s):
    return " ".join(str(s or "").replace("’", "'").split()).casefold()


class Runner:
    def __init__(self, be: Backend, generate: bool):
        self.be, self.generate_live = be, generate
        self.state = None
        self.conn = {"mode": "local", "runner": "Ollama", "url": "http://127.0.0.1:11434", "model": "gemma4:e4b",
                     "W": 4096, "O": 512, "H": 256, "B": "", "disable_thinking": True}
        self.draft = None  # last unaccepted scene attempt (for SUGGEST)
        self.results = []

    # ----- lookups
    def refresh(self):
        ok, s = self.be.call("state")
        if ok:
            self.state = s
        return self.state

    def scene_count(self):
        return len(self.state["scenes"]) if self.state else 0

    def find(self, kind, name, prefer_active=True):
        if not self.state or not name:
            return None
        name = name.split(">")[-1].strip()
        n = norm(name)
        rows = {"character": self.state["characters"], "environment": self.state["environments"],
                "note": [dict(x, name=x["title"]) for x in self.state["notes"]]}[kind]
        exact = [r for r in rows if norm(r["name"]) == n]
        if not exact:
            exact = [r for r in rows if any(norm(a) == n for a in r.get("aliases", []))]
        if not exact:
            return None
        if prefer_active:
            exact.sort(key=lambda r: r.get("status") == "retired")
        return exact[0]

    def any_entity(self, name):
        for kind in ("character", "environment", "note"):
            r = self.find(kind, name)
            if r:
                return kind, r
        return None, None

    # ----- change translation (plain language -> change objects)
    def translate(self, lines, new_refs):
        out, problems = [], []
        local = {}  # names introduced by renames/new characters within this scene

        def cid(name):
            n = norm(name)
            if n in local:
                return local[n]
            r = self.find("character", name)
            return r["id"] if r else None

        for raw in lines:
            line = raw.strip().rstrip(".")
            m = re.match(r"^(.+?)['’]s real name is (.+?)(\s*\(keep old name as alias\))?$", line)
            if m:
                who, new = m.group(1), m.group(2).strip()
                i = cid(who)
                cur = next((c["name"] for c in self.state["characters"] if c["id"] == i), who)
                out.append({"kind": "rename", "entity": "character", "id": i, "before": cur, "after": new,
                            "keep_alias": True})
                local[norm(new)] = i
                continue
            m = re.match(r"^new character:\s*(.+)$", line)
            if m:
                parts = [p.strip() for p in m.group(1).split(",")]
                ch = {"kind": "new_character", "name": parts[0], "role": parts[1] if len(parts) > 1 else "",
                      "personality": parts[2] if len(parts) > 2 else "", "importance": 3, "tier": "supporting",
                      "named": True, "status": "active", "state": ""}
                for p in parts[3:]:
                    if p in TIERS:
                        ch["tier"] = p
                    elif p in STATUSES:
                        ch["status"] = p
                    elif p.startswith("named "):
                        ch["named"] = p.endswith("yes")
                    elif p.startswith("importance "):
                        ch["importance"] = int(p.split()[1])
                    elif p.startswith("state "):
                        ch["state"] = p[6:]
                ref = f"new{len(new_refs) + 1}"
                ch["ref"] = ref
                new_refs[norm(parts[0])] = ref
                local[norm(parts[0])] = ref
                out.append(ch)
                continue
            m = re.match(r"^new world note:\s*(.+?)\s*\((\w+),\s*triggers\s+(.+)\)$", line)
            if m:
                out.append({"kind": "new_note", "title": m.group(1), "note_kind": m.group(2), "body": m.group(1),
                            "triggers": m.group(3)})
                continue
            m = re.match(rf"^([^{ARROW}]+?) (tier|importance|state|status|role|personality): (.*?) {ARROW} (.+)$", line)
            if m:
                who, field, before, after = m.groups()
                i = cid(who)
                if i is None:
                    problems.append(f"unknown character in change: {raw}")
                    continue
                if field == "importance":
                    before, after = int(before), int(after)
                out.append({"kind": "character", "id": i, "field": field, "before": before, "after": after})
                continue
            m = re.match(rf"^(.+?) {ARROW} (.+?): (.*?) {ARROW} (.*)$", line)
            if m:
                a, b, before, after = m.groups()
                ia, ib = cid(a), cid(b)
                if ia is None or ib is None:
                    problems.append(f"unknown character in change: {raw}")
                    continue
                out.append({"kind": "relationship", "src": ia, "dst": ib,
                            "before": None if norm(before) in ("none", "") else before,
                            "after": None if norm(after) in ("none", "") else after})
                continue
            problems.append(f"untranslated change: {raw}")
        return out, problems

    # ----- turn handlers
    def run(self, t):
        f, L = t["fields"], t["lists"]
        res = {"id": t["id"], "type": t["type"], "ok": None, "info": [], "fail": [], "manual": [],
               "trap": f.get("trap", "")}
        try:
            getattr(self, "do_" + t["type"].lower())(t, f, L, res)
        except Exception as e:  # a crash in the runner or an unexpected backend reply
            res["fail"].append(f"runner error: {type(e).__name__}: {e}")
        self.check_expect(t, L.get("expect", []), res)
        self.results.append(res)
        return res

    def do_setup(self, t, f, L, res):
        if self.state is None:
            ok, s = self.be.call("story/new", {"title": f["title"], "premise": f.get("premise", ""),
                                                "style": f.get("style", ""), "pov": f.get("pov", "third_limited")})
            res["ok"] = ok
            if not ok:
                res["fail"].append(f"could not create story: {s.get('message')}")
                return
            self.state = s
        fields = {}
        for k in ("premise", "style", "genre", "tone", "pov", "tense", "temperature", "target_words"):
            if k in f:
                fields[k] = f[k]
        if f.get("title") and f["title"] != self.state["story"]["title"]:
            fields["title"] = f["title"]
        if "mc" in f:
            c = self.find("character", f["mc"])
            fields["mc_id"] = c["id"] if c else None
            if not c:
                res["fail"].append(f"mc not found: {f['mc']}")
        if fields:
            ok, s = self.be.call("story/update", {"fields": fields})
            res["ok"] = ok
            if ok:
                self.state = s
            else:
                res["info"].append(f"refused: {s.get('message')}")
        self.refresh()

    def do_budget(self, t, f, L, res):
        for k in ("W", "O", "H", "B"):
            if k in f:
                self.conn[k] = f[k]
        if f.get("mode"):
            self.conn["mode"] = f["mode"]
        ok, r = self.be.call("compile", {"cast": [], "places": [], "direction": "x", "conn": self.conn})
        b = r.get("budget", {}) if ok else {}
        res["ok"] = True
        res["info"].append(f"cap {b.get('cap')} {b.get('error') or ''}".strip())

    def _apply(self, changes, res, label):
        ok, s = self.be.call("apply", {"changes": changes})
        if not ok:
            res["ok"] = False
            res["info"].append(f"refused: {s.get('message')}")
            return False
        self.state = s
        if s.get("errors"):
            res["ok"] = False
            res["info"].append(f"refused: {s['errors'][0]}")
            return False
        res["ok"] = True
        res["info"].append(label)
        return True

    def do_add_character(self, t, f, L, res):
        ok, d = self.be.call("duplicates", {"name": f["name"], "role": f.get("role", "")})
        hints = d.get("candidates", []) if ok else []
        if hints:
            res["info"].append("duplicate hints: " + "; ".join(f"{h['name']} ({', '.join(h['reasons'])})" for h in hints[:3]))
        self._apply([{"kind": "new_character", "name": f["name"], "role": f.get("role", ""),
                      "personality": f.get("personality", ""), "state": f.get("state", ""),
                      "importance": int(f.get("importance") or 3), "tier": f.get("tier") or "supporting",
                      "named": f.get("named", "yes") != "no"}], res, f"added {f['name']}")

    def do_add_place(self, t, f, L, res):
        parent = None
        if f.get("inside"):
            p = self.find("environment", f["inside"])
            parent = p["id"] if p else None
            if not p:
                res["fail"].append(f"parent not found: {f['inside']}")
        self._apply([{"kind": "new_environment", "name": f["name"], "setting": f.get("setting", ""),
                      "tone": f.get("tone", ""), "rule": f.get("rule", ""), "parent_id": parent}], res,
                    f"added {f['name']}")

    def do_add_note(self, t, f, L, res):
        self._apply([{"kind": "new_note", "title": f["title"], "note_kind": f.get("kind") or "fact",
                      "body": f.get("body", ""), "triggers": f.get("triggers", ""),
                      "pinned": f.get("pinned") == "yes"}], res, f"added note {f['title']}")

    def do_link(self, t, f, L, res):
        a, b = self.find("character", f["from"]), self.find("character", f["to"])
        if not a or not b:
            res["fail"].append(f"unknown character: {f['from']} / {f['to']}")
            return
        before = next((r["state"] for r in self.state["relationships"] if r["src"] == a["id"] and r["dst"] == b["id"]), None)
        after = f.get("state") or None
        self._apply([{"kind": "relationship", "src": a["id"], "dst": b["id"], "before": before, "after": after}],
                    res, f"{a['name']} -> {b['name']}: {after}")

    def do_edit(self, t, f, L, res):
        kind, row = self.any_entity(f["target"])
        if not row:
            res["fail"].append(f"unknown target {f['target']}")
            return
        field, value = f["field"], f.get("value", "")
        if kind == "note" and field == "archived":
            field, value = "status", "archived" if value == "yes" else "active"
        k = {"character": "character", "environment": "environment", "note": "note"}[kind]
        self._apply([{"kind": k, "id": row["id"], "field": field, "before": row.get(field), "after": value}],
                    res, f"edited {f['target']}.{field}")

    def do_rename(self, t, f, L, res):
        kind, row = self.any_entity(f["target"])
        if kind not in ("character", "environment"):
            res["fail"].append(f"unknown target {f['target']}")
            return
        self._apply([{"kind": "rename", "entity": kind, "id": row["id"], "before": row["name"],
                      "after": f["new_name"], "keep_alias": f.get("keep_alias", "yes") != "no"}],
                    res, f"renamed to {f['new_name']}")

    def do_merge(self, t, f, L, res):
        for kind in ("character", "environment"):
            a, b = self.find(kind, f["keep"]), self.find(kind, f["drop"])
            if a and b:
                ch = {"kind": "merge", "entity": kind, "keep": a["id"], "drop": b["id"]}
                if f.get("final_name"):
                    ch["name"] = f["final_name"]
                self._apply([ch], res, f"merged {f['drop']} into {f['keep']}")
                return
        res["fail"].append(f"could not resolve merge {f['keep']} / {f['drop']}")

    def do_retire(self, t, f, L, res):
        kind, row = self.any_entity(f["target"])
        if kind not in ("character", "environment"):
            res["fail"].append(f"unknown target {f['target']}")
            return
        self._apply([{"kind": kind, "id": row["id"], "field": "status", "before": row["status"], "after": "retired"}],
                    res, f"retired {f['target']}")

    def do_delete(self, t, f, L, res):
        kind, row = self.any_entity(f["target"])
        if not row:
            res["fail"].append(f"unknown target {f['target']}")
            return
        ok, s = self.be.call("delete", {"entity": kind, "id": row["id"]})
        res["ok"] = ok
        if ok:
            self.state = s
            res["info"].append("deleted")
        else:
            res["info"].append(f"refused: {s.get('message')}")

    def do_scene(self, t, f, L, res):
        new_refs = {}
        changes, problems = self.translate(L.get("changes", []), new_refs)
        res["fail"] += problems
        cast, places, unknown = [], [], []
        for name in [x.strip() for x in f.get("cast", "").split(",") if x.strip()]:
            c = self.find("character", name)
            if c:
                cast.append(c["id"])
            elif norm(name) in new_refs:
                for ch in changes:
                    if ch.get("ref") == new_refs[norm(name)]:
                        ch["in_scene"] = True
            else:
                unknown.append(name)
        for name in [x.strip() for x in f.get("places", "").split(",") if x.strip()]:
            e = self.find("environment", name)
            (places.append(e["id"]) if e else unknown.append(name))
        if unknown:
            res["info"].append("unknown names: " + ", ".join(unknown))
        direction = f.get("direction", "")
        self.be.call("draft", {"direction": direction, "cast": cast, "places": places, "prose": "", "summary": "",
                               "importance": 3, "changes": []})
        ok, comp = self.be.call("compile", {"cast": cast, "places": places, "direction": direction, "conn": self.conn})
        res["compiled"] = comp if ok else {"error": comp.get("message")}
        if ok and comp.get("error"):
            res["info"].append(f"prompt error: {comp['error']}")
        elif ok:
            inc = [n["title"] for n in comp.get("notes", []) if n["included"]]
            res["info"].append(f"prompt {comp['used']}/{comp['cap']}, events {comp['selected']}, notes {inc}")
        prose = f.get("prose", "")
        if f.get("mode") == "generate":
            if self.generate_live and ok and not comp.get("error"):
                gconn = dict(self.conn, mode="local", url="http://127.0.0.1:11434", runner="Ollama")
                t0 = time.time()
                gok, g = self.be.call("generate", {"kind": "generate", "cast": cast, "places": places,
                                                   "direction": direction, "conn": gconn})
                if gok:
                    prose = g["text"]
                    res["info"].append(f"generated {len(prose)} chars in {time.time() - t0:.0f}s "
                                       f"({g.get('input_tokens')} in / {g.get('output_tokens')} out)")
                    if g.get("warnings"):
                        res["info"].append("warnings: " + " ".join(g["warnings"]))
                else:
                    res["fail"].append(f"generation failed: {g.get('message')}")
            if not prose:
                prose = f"(Placeholder prose for {t['id']}.) {f.get('summary', '')}"
        accept = {"prose": prose, "summary": f.get("summary", ""), "importance": f.get("importance", "3"),
                  "cast": cast, "places": places, "changes": changes}
        try:
            accept["importance"] = int(accept["importance"])
        except (TypeError, ValueError):
            pass
        if any(e.lower().startswith("refused") for e in L.get("expect", [])):
            # The script expects a refusal. Check without committing, so that if the app
            # disagrees (a design difference) the replay still follows the script's story.
            ok, r = self.be.call("accept", dict(accept, dry_run=True))
            res["ok"] = ok
            if ok:
                res["info"].append(f"app would accept this as S{r['seq']:03d} (not committed)")
            else:
                res["info"].append(f"refused: {r.get('message')}")
            self.draft = {"cast": cast, "places": places, "prose": prose, "direction": direction}
            return
        ok, r = self.be.call("accept", accept)
        res["ok"] = ok
        if ok:
            self.state = r["state"]
            res["seq"] = r["scene"]["seq"]
            res["info"].append(f"accepted as S{r['scene']['seq']:03d}")
            if r.get("promotions"):
                res["info"].append("promotion offered: " + ", ".join(p["name"] for p in r["promotions"]))
                res["promotions"] = [p["name"] for p in r["promotions"]]
            self.draft = None
        else:
            res["info"].append(f"refused: {r.get('message')}")
            self.draft = {"cast": cast, "places": places, "prose": prose, "direction": direction}
            self.refresh()

    def do_suggest(self, t, f, L, res):
        if not self.draft:
            res["fail"].append("no open draft to suggest changes for")
            return
        if not self.generate_live:
            res["manual"].append("skipped (needs --generate)")
            return
        gconn = dict(self.conn, mode="local", url="http://127.0.0.1:11434", runner="Ollama")
        ok, g = self.be.call("generate", {"kind": "suggest", "cast": self.draft["cast"], "places": self.draft["places"],
                                          "draft": self.draft["prose"], "conn": gconn})
        res["ok"] = ok
        if ok:
            s = g["suggestions"]
            res["info"].append("suggested: " + " | ".join(s["descriptions"]) + (" | notes: " + " ".join(s["notes"]) if s["notes"] else ""))
        else:
            res["info"].append(f"suggest failed: {g.get('message')}")
        before = self.scene_count()
        self.refresh()
        if self.scene_count() != before:
            res["fail"].append("suggestion changed canon")

    def do_discard(self, t, f, L, res):
        self.be.call("draft", {"direction": "", "cast": [], "places": [], "prose": "", "summary": "", "importance": 3,
                               "changes": []})
        self.draft = None
        res["ok"] = True

    def do_search(self, t, f, L, res):
        body = {"include_sub": f.get("include_sub", "yes") != "no", "text": f.get("text", "")}
        if f.get("character"):
            c = self.find("character", f["character"], prefer_active=False)
            body["character_id"] = c["id"] if c else -1
            if not c:
                res["info"].append(f"character not found: {f['character']}")
        if f.get("place"):
            e = self.find("environment", f["place"], prefer_active=False)
            body["env_id"] = e["id"] if e else -1
        ok, r = self.be.call("search", body)
        seqs = sorted(s["seq"] for s in self.state["scenes"] if s["id"] in set(r.get("ids", [])))
        res["ok"] = ok
        res["seqs"] = seqs
        res["info"].append("returned " + (", ".join(f"S{x:03d}" for x in seqs) or "nothing"))

    def do_check(self, t, f, L, res):
        res["ok"] = True

    def do_ledger(self, t, f, L, res):
        self.refresh()
        res["ok"] = True
        diffs = compare_ledger(L, f, self.state)
        res["fail"] += diffs
        if not diffs:
            res["info"].append("ledger matches")

    # ----- expectations
    def check_expect(self, t, expects, res):
        info = " ".join(res["info"])
        for e in expects:
            m = re.search(r"accepted as S(\d+)", e)
            if m and not e.lower().startswith("refused"):
                want = int(m.group(1))
                if res.get("seq") != want:
                    res["fail"].append(f"expected accepted as S{want:03d}, got {('S%03d' % res['seq']) if res.get('seq') else 'refused/none'}")
                continue
            if e.lower().startswith("refused"):
                if res.get("ok"):
                    res["fail"].append(f"expected refusal ({e}), but it succeeded")
                continue
            m = re.search(r"(?:still|exactly) (\d+) accepted scenes", e, re.I)
            if m:
                if self.scene_count() != int(m.group(1)):
                    res["fail"].append(f"expected {m.group(1)} scenes, have {self.scene_count()}")
                continue
            m = re.match(r"search returns (.*)$", e)
            if m:
                want = sorted(int(x) for x in re.findall(r"S(\d+)", m.group(1)))
                if res.get("seqs") != want:
                    got = res.get("seqs") or []
                    res["fail"].append(f"search mismatch: missing {sorted(set(want) - set(got))}, extra {sorted(set(got) - set(want))}")
                continue
            m = re.search(r"(?:preview|prompt) includes (.+?)(?: because| note|$)", e)
            if m and res.get("compiled") and not res["compiled"].get("error"):
                title = m.group(1).strip()
                inc = [n["title"] for n in res["compiled"].get("notes", []) if n["included"]]
                if not any(norm(title) in norm(x) or norm(x) in norm(title) for x in inc) and norm(title) not in norm(res["compiled"].get("text", "")):
                    res["fail"].append(f"prompt should include {title}; notes in prompt: {inc}")
                continue
            res["manual"].append(e)


# ---------------------------------------------------------------------- ledger comparison
def compare_ledger(L, f, state):
    diffs = []
    chars = {c["id"]: c for c in state["characters"]}
    envs = {e["id"]: e for e in state["environments"]}
    want_c = []
    for line in L.get("characters", []):
        m = re.match(r"^(.*?) \(aliases (.*?), (main|supporting|background), (\d), (active|absent|dead|retired), (.*), named (yes|no)\)$", line)
        if not m:
            diffs.append(f"unparsed ledger character: {line}")
            continue
        name, aliases, tier, imp, status, st, named = m.groups()
        al = [] if aliases.strip() == "none" else [a.strip() for a in aliases.split(",")]
        want_c.append((norm(name), tuple(sorted(norm(a) for a in al)), tier, int(imp), status, norm(st), named == "yes"))
    have_c = [(norm(c["name"]), tuple(sorted(norm(a) for a in c["aliases"])), c["tier"], c["importance"], c["status"],
               norm(c["state"]), bool(c["named"])) for c in chars.values()]
    for w in want_c:
        if w in have_c:
            have_c.remove(w)
        else:
            near = [h for h in have_c if h[0] == w[0]]
            diffs.append(f"character differs: want {fmt_c(w)}; app has {fmt_c(near[0]) if near else 'nothing by that name'}")
            if near:
                have_c.remove(near[0])
    for h in have_c:
        diffs.append(f"extra character in app: {fmt_c(h)}")

    want_r = set()
    for line in L.get("relationships", []):
        m = re.match(rf"^(.+?) {ARROW} (.+?): (.+)$", line)
        if m:
            want_r.add((norm(m.group(1)), norm(m.group(2)), norm(m.group(3))))
    have_r = {(norm(chars[r["src"]]["name"]), norm(chars[r["dst"]]["name"]), norm(r["state"])) for r in state["relationships"]}
    for w in sorted(want_r - have_r):
        diffs.append(f"missing relationship: {w[0]} -> {w[1]}: {w[2]}")
    for h in sorted(have_r - want_r):
        diffs.append(f"extra relationship in app: {h[0]} -> {h[1]}: {h[2]}")

    want_p = set()
    for line in L.get("places", []):
        m = re.match(r"^(.*?) \(parent (.*?), (active|retired), aliases (.*)\)$", line)
        if not m:
            diffs.append(f"unparsed ledger place: {line}")
            continue
        name, parent, status, aliases = m.groups()
        al = () if aliases.strip() == "none" else tuple(sorted(norm(a) for a in aliases.split(",")))
        want_p.add((norm(name), "" if parent == "none" else norm(parent), status, al))
    have_p = {(norm(e["name"]), norm(envs[e["parent_id"]]["name"]) if e["parent_id"] in envs else "", e["status"],
               tuple(sorted(norm(a) for a in e["aliases"]))) for e in envs.values()}
    for w in sorted(want_p - have_p):
        diffs.append(f"place differs/missing: {w}")
    for h in sorted(have_p - want_p):
        diffs.append(f"place in app not in ledger: {h}")

    want_n = set()
    for line in L.get("notes", []):
        m = re.match(r"^(.*?) \((\w+), (pinned|active|archived), triggers (.*?)\) (.*)$", line)
        if not m:
            diffs.append(f"unparsed ledger note: {line}")
            continue
        title, kind, flag, trig, body = m.groups()
        want_n.add((norm(title), kind, flag, tuple(sorted(norm(x) for x in trig.split(",") if x.strip())), norm(body)))
    have_n = set()
    for n in state["notes"]:
        flag = "archived" if n["status"] == "archived" else ("pinned" if n["pinned"] else "active")
        have_n.add((norm(n["title"]), n["kind"], flag, tuple(sorted(norm(x) for x in n["triggers"].split(",") if x.strip())),
                    norm(n["body"])))
    for w in sorted(want_n - have_n):
        diffs.append(f"note differs/missing: {w[0]} ({w[1]}, {w[2]}, triggers {', '.join(w[3])}) {w[4]}")
    for h in sorted(have_n - want_n):
        diffs.append(f"note in app not in ledger: {h[0]} ({h[1]}, {h[2]}, triggers {', '.join(h[3])}) {h[4]}")

    if f.get("scene_count") and int(f["scene_count"]) != len(state["scenes"]):
        diffs.append(f"scene count: ledger {f['scene_count']}, app {len(state['scenes'])}")
    return diffs


def fmt_c(c):
    return f"{c[0]} (aliases {', '.join(c[1]) or 'none'}, {c[2]}, {c[3]}, {c[4]}, {c[5]}, named {'yes' if c[6] else 'no'})"


# ---------------------------------------------------------------------- report
def write_report(results, path, started):
    fails = [r for r in results if r["fail"]]
    lines = [f"# Replay report", "", f"Turns run: {len(results)} · turns with failures: {len(fails)} · "
             f"time {time.time() - started:.0f}s", ""]
    lines.append("## Failures")
    for r in fails:
        lines.append(f"- **{r['id']} {r['type']}**: " + " / ".join(r["fail"]) + (f"  _(trap: {r['trap']})_" if r["trap"] else ""))
    lines.append("")
    lines.append("## All turns")
    for r in results:
        mark = "FAIL" if r["fail"] else "ok"
        lines.append(f"- {r['id']} {r['type']} [{mark}] " + " · ".join(r["info"]) +
                     (f"  — check by hand: {' | '.join(r['manual'])}" if r["manual"] else "") +
                     (f"  — trap: {r['trap']}" if r["trap"] else ""))
    path.write_text("\n".join(lines) + "\n", "utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("script")
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--stop-at")
    ap.add_argument("--report", default=str(ROOT / "testing" / "replay-report.md"))
    a = ap.parse_args()
    turns = parse(Path(a.script))
    be = Backend()
    runner = Runner(be, a.generate)
    started = time.time()
    try:
        for t in turns:
            r = runner.run(t)
            print(f"{r['id']} {r['type']:<13} {'FAIL' if r['fail'] else 'ok  '} {' · '.join(r['info'])[:150]}", flush=True)
            for x in r["fail"]:
                print(f"      ! {x}", flush=True)
            if a.stop_at and t["id"] == a.stop_at:
                break
    finally:
        be.close()
        write_report(runner.results, Path(a.report), started)
        prompts = {r["id"]: r["compiled"] for r in runner.results if r.get("compiled")}
        Path(a.report).with_name("replay-prompts.json").write_text(json.dumps(prompts, ensure_ascii=False), "utf-8")
    fails = sum(1 for r in runner.results if r["fail"])
    print(f"\n{len(runner.results)} turns, {fails} with failures. Report: {a.report}")


if __name__ == "__main__":
    main()

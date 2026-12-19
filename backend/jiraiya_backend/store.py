"""SQLite story storage for Jiraiya.

One database file per story. All writes go through explicit transactions and
are made on the UI thread. Nothing in this module knows about models,
providers or keys.

Supported change objects (used by scene acceptance and direct author edits):

  {"kind":"relationship","src":1,"dst":2,"before":"distrusts","after":"trusts"}
      before null = new link, after null = remove link. Never touches dst->src.
  {"kind":"character","id":1,"field":"role","before":"ferryman","after":"captain"}
      fields: role, personality, importance, tier, status
  {"kind":"environment","id":1,"field":"tone","before":"tense","after":"hopeful"}
      fields: setting, tone, rule, parent_id, status
  {"kind":"rename","entity":"character","id":4,"before":"the bartender","after":"Elya",
   "keep_alias":true}
  {"kind":"alias","entity":"character","id":4,"alias":"the barkeep"}
  {"kind":"merge","entity":"character","keep":4,"drop":7,"name":"Elya",
   "prefer":{"out:2":"drop","in:3":"keep"}}
  {"kind":"new_character","ref":"new1","name":"Elya","role":"bartender",
   "personality":"","importance":3,"tier":"supporting","named":true}
  {"kind":"new_environment","ref":"newp1","name":"Back room","setting":"","tone":"",
   "rule":"","parent_id":3}

Inside one acceptance, ids may be the "ref" string of an entity created
earlier in the same change list.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = "4"
SUPPORTED_VERSIONS = ("1", "2", "3", "4")
BACKUPS_KEPT = 20

CHAR_FIELDS = {"role", "personality", "state", "importance", "tier", "status"}
NOTE_FIELDS = {"title", "kind", "body", "triggers", "pinned", "status"}
NOTE_KINDS = ("fact", "object", "promise", "rule", "group", "event")
NOTE_STATUSES = ("active", "archived")
ENV_FIELDS = {"setting", "tone", "rule", "parent_id", "status"}
TIERS = ("main", "supporting", "background")
CHAR_STATUSES = ("active", "absent", "dead", "retired")
ENV_STATUSES = ("active", "retired")
POVS = ("first", "second", "third_limited", "third_omniscient")
TENSES = ("past", "present")
STORY_FIELDS = ("title", "premise", "style", "genre", "tone", "pov", "tense",
                "mc_id", "temperature", "target_words", "major_min")
CHANGE_KINDS = ("relationship", "character", "environment", "rename", "alias",
                "merge", "new_character", "new_environment", "note", "new_note")


class StoreError(Exception):
    """A user-correctable problem: invalid input or a conflict with current state."""


class _DryRun(Exception):
    def __init__(self, seq):
        super().__init__("dry run")
        self.seq = seq


_DESCRIPTOR = re.compile(r"^(the|a|an)\s", re.I)


def resource_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def _norm(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value if value != "" else None
    return value


def _same(a, b) -> bool:
    a, b = _norm(a), _norm(b)
    if a is None or b is None:
        return a is None and b is None
    return str(a).strip().casefold() == str(b).strip().casefold()


def _clean_name(name) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise StoreError("A name is required.")
    if len(name) > 80:
        raise StoreError("Names are limited to 80 characters.")
    return name


def _importance(value) -> int:
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise StoreError("Importance must be a whole number from 1 to 5.")
    if not 1 <= value <= 5:
        raise StoreError("Importance must be from 1 to 5.")
    return value


class Story:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        # The backend serves requests on several threads but serializes every story call
        # behind one lock, so sharing this connection across threads is safe.
        self.conn = sqlite3.connect(str(self.path), isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise StoreError("This SQLite build cannot enforce foreign keys.")

    # ------------------------------------------------------------------ lifecycle
    @classmethod
    def create(cls, path, title, premise="", style="", **story_fields) -> "Story":
        path = Path(path)
        if path.exists():
            raise StoreError(f"{path.name} already exists; choose another file name.")
        path.parent.mkdir(parents=True, exist_ok=True)
        st = cls(path)
        try:
            with st.tx() as cur:
                for stmt in _split_sql(resource_path("schema.sql").read_text("utf-8")):
                    cur.execute(stmt)
                cur.execute("INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
                            (SCHEMA_VERSION,))
                cur.execute("INSERT INTO story(id, title, premise, style) VALUES (1, ?, ?, ?)",
                            (_clean_title(title), premise.strip(), style.strip()))
                cur.execute("INSERT INTO draft(singleton_id) VALUES (1)")
        except Exception:
            st.close()
            try:
                path.unlink()
            except OSError:
                pass
            raise
        if story_fields:
            st.update_story(story_fields)
        return st

    @classmethod
    def open(cls, path) -> "Story":
        path = Path(path)
        if not path.exists():
            raise StoreError(f"{path} does not exist.")
        st = cls(path)
        try:
            row = st.conn.execute(
                "SELECT value FROM meta WHERE key='schema_version'").fetchone()
        except sqlite3.DatabaseError:
            st.close()
            raise StoreError("This file is not a Jiraiya story.")
        if not row or row[0] not in SUPPORTED_VERSIONS:
            st.close()
            raise StoreError("This file is not a Jiraiya story of a supported version.")
        if row[0] != SCHEMA_VERSION:
            st._migrate()
        return st

    def _migrate(self):
        """Upgrade an older story file in place."""
        # v1/v2 declared characters.name UNIQUE on the column; v3 only requires it among
        # non-retired characters. SQLite cannot drop a column constraint, so rebuild the
        # table (foreign keys off while ids are copied unchanged, then re-checked).
        table_sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='characters'").fetchone()[0]
        if "UNIQUE" in table_sql.upper():
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(characters)")}
            state_col = "state" if "state" in cols else "''"
            self.conn.execute("PRAGMA foreign_keys = OFF")
            try:
                with self.tx() as cur:
                    cur.execute("""CREATE TABLE characters_v3 (
                        id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE,
                        role TEXT NOT NULL DEFAULT '', personality TEXT NOT NULL DEFAULT '',
                        importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
                        tier TEXT NOT NULL DEFAULT 'supporting' CHECK (tier IN ('main', 'supporting', 'background')),
                        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'absent', 'dead', 'retired')),
                        named INTEGER NOT NULL DEFAULT 1 CHECK (named IN (0, 1)),
                        state TEXT NOT NULL DEFAULT '')""")
                    cur.execute("INSERT INTO characters_v3(id, name, role, personality, importance, tier, status,"
                                f" named, state) SELECT id, name, role, personality, importance, tier, status,"
                                f" named, {state_col} FROM characters")
                    cur.execute("DROP TABLE characters")
                    cur.execute("ALTER TABLE characters_v3 RENAME TO characters")
                    if cur.execute("PRAGMA foreign_key_check").fetchall():
                        raise StoreError("Upgrading this story file failed a consistency check; it was left unchanged.")
            finally:
                self.conn.execute("PRAGMA foreign_keys = ON")
        with self.tx() as cur:
            if "major_min" not in {r[1] for r in cur.execute("PRAGMA table_info(story)")}:
                cur.execute("ALTER TABLE story ADD COLUMN major_min INTEGER"
                            " CHECK (major_min IS NULL OR major_min BETWEEN 3 AND 5)")
            cols = {r[1] for r in cur.execute("PRAGMA table_info(characters)")}
            if "state" not in cols:
                cur.execute("ALTER TABLE characters ADD COLUMN state TEXT NOT NULL DEFAULT ''")
            for stmt in _split_sql(resource_path("schema.sql").read_text("utf-8")):
                if stmt.upper().startswith("CREATE"):
                    cur.execute(stmt)  # every CREATE is IF NOT EXISTS
            cur.execute("UPDATE meta SET value=? WHERE key='schema_version'", (SCHEMA_VERSION,))

    @classmethod
    def create_example(cls, path, sample: dict) -> "Story":
        s = sample["story"]
        st = cls.create(path, s["title"], s.get("premise", ""), s.get("style", ""))
        try:
            with st.tx() as cur:
                for c in sample["characters"]:
                    cur.execute(
                        "INSERT INTO characters(id, name, role, personality, importance, tier, named, state)"
                        " VALUES (?,?,?,?,?,?,?,?)",
                        (c["id"], c["name"], c.get("role", ""), c.get("personality", ""),
                         c.get("importance", 3), c.get("tier", "supporting"),
                         1 if c.get("named", True) else 0, c.get("state", "")))
                for n in sample.get("notes", []):
                    cur.execute("INSERT INTO notes(title, kind, body, triggers, pinned) VALUES (?,?,?,?,?)",
                                (n["title"], n.get("kind", "fact"), n.get("body", ""),
                                 n.get("triggers", ""), 1 if n.get("pinned") else 0))
                for r in sample["relationships"]:
                    cur.execute("INSERT INTO relationships(src, dst, state) VALUES (?,?,?)",
                                (r["src"], r["dst"], r["state"]))
                for e in sample["environments"]:
                    cur.execute(
                        "INSERT INTO environments(id, name, setting, tone, rule, parent_id)"
                        " VALUES (?,?,?,?,?,?)",
                        (e["id"], e["name"], e.get("setting", ""), e.get("tone", ""),
                         e.get("rule", ""), e.get("parent_id")))
                for sc in sample["scenes"]:
                    cur.execute(
                        "INSERT INTO scenes(seq, prose, summary, importance) VALUES (?,?,?,?)",
                        (sc["seq"], sc["prose"], sc["summary"], sc["importance"]))
                    sid = cur.lastrowid
                    for cid in sc["cast"]:
                        cur.execute("INSERT INTO scene_cast VALUES (?,?)", (sid, cid))
                    for eid in sc["places"]:
                        cur.execute("INSERT INTO scene_places VALUES (?,?)", (sid, eid))
                fields = {k: v for k, v in s.items() if k in STORY_FIELDS}
                d = sample.get("draft", {})
                cur.execute(
                    "UPDATE draft SET direction=?, cast_json=?, env_json=? WHERE singleton_id=1",
                    (d.get("direction", ""), json.dumps(d.get("cast", [])),
                     json.dumps(d.get("places", []))))
            if fields:
                st.update_story(fields)
        except Exception:
            st.close()
            try:
                Path(path).unlink()
            except OSError:
                pass
            raise
        return st

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ backups
    def backup_dir(self) -> Path:
        return self.path.parent / ".backups" / self.path.stem

    def backup(self, reason: str) -> Path | None:
        """Consistent snapshot of the story file (SQLite online backup), keeping the newest 20."""
        folder = self.backup_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
            safe = "".join(ch for ch in reason if ch.isalnum() or ch in "-_")[:40] or "change"
            dest = folder / f"{stamp}-{safe}.db"
            target = sqlite3.connect(str(dest))
            with target:
                self.conn.backup(target)
            target.close()
            for old in sorted(folder.glob("*.db"))[:-BACKUPS_KEPT]:
                old.unlink(missing_ok=True)
            return dest
        except (OSError, sqlite3.Error):
            return None  # a failed backup never blocks writing

    def backups(self) -> list[dict]:
        folder = self.backup_dir()
        out = []
        for p in sorted(folder.glob("*.db"), reverse=True) if folder.exists() else []:
            parts = p.stem.split("-", 3)
            try:
                c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
                scenes = c.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]
                c.close()
            except sqlite3.Error:
                scenes = None
            out.append({"file": p.name, "when": f"{parts[0][:4]}-{parts[0][4:6]}-{parts[0][6:8]} "
                                                 f"{parts[1][:2]}:{parts[1][2:4]}:{parts[1][4:6]}" if len(parts) > 1 else p.stem,
                        "reason": parts[3] if len(parts) > 3 else "", "scenes": scenes, "size": p.stat().st_size})
        return out

    @contextmanager
    def tx(self):
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            yield cur
        except Exception:
            cur.execute("ROLLBACK")
            raise
        else:
            cur.execute("COMMIT")

    # ------------------------------------------------------------------ reads
    def get_story(self) -> dict:
        return dict(self.conn.execute("SELECT * FROM story WHERE id=1").fetchone())

    def characters(self, include_retired=True) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM characters ORDER BY id").fetchall()
        aliases = {}
        for r in self.conn.execute(
                "SELECT character_id, alias FROM character_aliases ORDER BY rowid"):
            aliases.setdefault(r[0], []).append(r[1])
        counts = dict(self.conn.execute(
            "SELECT character_id, COUNT(*) FROM scene_cast GROUP BY character_id").fetchall())
        out = []
        for r in rows:
            d = dict(r)
            d["aliases"] = aliases.get(d["id"], [])
            d["scene_count"] = counts.get(d["id"], 0)
            if include_retired or d["status"] != "retired":
                out.append(d)
        return out

    def character(self, cid) -> dict | None:
        for c in self.characters():
            if c["id"] == cid:
                return c
        return None

    def environments(self, include_retired=True) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM environments ORDER BY id").fetchall()
        aliases = {}
        for r in self.conn.execute(
                "SELECT environment_id, alias FROM environment_aliases ORDER BY rowid"):
            aliases.setdefault(r[0], []).append(r[1])
        counts = dict(self.conn.execute(
            "SELECT env_id, COUNT(*) FROM scene_places GROUP BY env_id").fetchall())
        out = []
        for r in rows:
            d = dict(r)
            d["aliases"] = aliases.get(d["id"], [])
            d["scene_count"] = counts.get(d["id"], 0)
            if include_retired or d["status"] != "retired":
                out.append(d)
        return out

    def relationships(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT src, dst, state FROM relationships ORDER BY src, dst")]

    def scenes(self) -> list[dict]:
        cast, places = {}, {}
        for r in self.conn.execute("SELECT scene_id, character_id FROM scene_cast ORDER BY character_id"):
            cast.setdefault(r[0], []).append(r[1])
        for r in self.conn.execute("SELECT scene_id, env_id FROM scene_places ORDER BY env_id"):
            places.setdefault(r[0], []).append(r[1])
        out = []
        for r in self.conn.execute("SELECT * FROM scenes ORDER BY seq"):
            d = dict(r)
            d["cast"] = cast.get(d["id"], [])
            d["places"] = places.get(d["id"], [])
            d["changes"] = json.loads(d.pop("changes_json") or "[]")
            out.append(d)
        return out

    def history(self, limit=200) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT h.id, h.kind, h.change_json, h.created_at, s.seq FROM history h"
            " LEFT JOIN scenes s ON s.id = h.scene_id ORDER BY h.id DESC LIMIT ?", (limit,))]

    def notes(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM notes ORDER BY pinned DESC, title")]

    def snapshot(self) -> dict:
        """Plain data for the memory engine (which never touches SQL)."""
        return {
            "story": self.get_story(),
            "characters": {c["id"]: c for c in self.characters()},
            "relationships": self.relationships(),
            "environments": {e["id"]: e for e in self.environments()},
            "scenes": self.scenes(),
            "notes": {n["id"]: n for n in self.notes()},
        }

    def delete_note(self, nid):
        with self.tx() as cur:
            row = cur.execute("SELECT title FROM notes WHERE id=?", (nid,)).fetchone()
            if not row:
                raise StoreError("That note no longer exists.")
            cur.execute("DELETE FROM notes WHERE id=?", (nid,))
            cur.execute("INSERT INTO history(kind, change_json) VALUES (?, ?)",
                        ("delete_note", json.dumps({"id": nid, "name": row[0]})))

    # ------------------------------------------------------------------ draft
    def get_draft(self) -> dict:
        d = dict(self.conn.execute("SELECT * FROM draft WHERE singleton_id=1").fetchone())
        d["cast"] = _json_list(d.pop("cast_json"))
        d["places"] = _json_list(d.pop("env_json"))
        d["changes"] = _json_list(d.pop("pending_changes_json"))
        return d

    def save_draft(self, direction, cast, places, prose, summary, importance, changes):
        try:
            importance = _importance(importance)
        except StoreError:
            importance = 3
        with self.tx() as cur:
            cur.execute(
                "UPDATE draft SET direction=?, cast_json=?, env_json=?, prose=?, summary=?,"
                " importance=?, pending_changes_json=? WHERE singleton_id=1",
                (direction, json.dumps(list(cast)), json.dumps(list(places)), prose, summary,
                 importance, json.dumps(changes, ensure_ascii=False)))

    def clear_draft_text(self):
        with self.tx() as cur:
            cur.execute("UPDATE draft SET prose='', summary='', importance=3,"
                        " pending_changes_json='[]' WHERE singleton_id=1")

    # ------------------------------------------------------------------ story settings
    def update_story(self, fields: dict):
        sets, vals = [], []
        for k, v in fields.items():
            if k not in STORY_FIELDS:
                raise StoreError(f"Unknown story field {k}.")
            if k == "title":
                v = _clean_title(v)
            elif k == "pov" and v not in POVS:
                raise StoreError("Unknown point of view.")
            elif k == "tense" and v not in TENSES:
                raise StoreError("Tense must be past or present.")
            elif k == "mc_id":
                if v in ("", None):
                    v = None
                else:
                    v = int(v)
                    row = self.conn.execute("SELECT status FROM characters WHERE id=?", (v,)).fetchone()
                    if not row:
                        raise StoreError("The main character must be an existing character.")
            elif k == "temperature":
                if v in ("", None):
                    v = None
                else:
                    try:
                        v = float(v)
                    except ValueError:
                        raise StoreError("Temperature must be a number from 0 to 2, or blank.")
                    if not 0 <= v <= 2:
                        raise StoreError("Temperature must be from 0 to 2.")
            elif k == "target_words":
                if v in ("", None):
                    v = None
                else:
                    try:
                        v = int(v)
                    except ValueError:
                        raise StoreError("Target length must be a whole number of words, or blank.")
                    if v <= 0:
                        raise StoreError("Target length must be positive.")
            elif k == "major_min":
                v = None if v in ("", None, 0, "0", "off") else v
                if v is not None:
                    try:
                        v = int(v)
                    except (TypeError, ValueError):
                        raise StoreError("Major events threshold must be 3, 4, 5 or off.")
                    if not 3 <= v <= 5:
                        raise StoreError("Major events threshold must be 3, 4, 5 or off.")
            elif isinstance(v, str):
                v = v.strip()
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return
        with self.tx() as cur:
            cur.execute(f"UPDATE story SET {', '.join(sets)} WHERE id=1", vals)
            if "mc_id" in fields and fields.get("mc_id") not in ("", None):
                # The narrator is always main cast.
                cur.execute("UPDATE characters SET tier='main' WHERE id=?", (int(fields["mc_id"]),))

    # ------------------------------------------------------------------ direct author edits
    def apply_now(self, change: dict) -> dict:
        """Apply one change immediately (author edit outside a scene), with history."""
        with self.tx() as cur:
            refs: dict = {}
            merge_map: dict = {"character": {}, "environment": {}}
            result = self._apply(cur, change, refs, merge_map, scene_id=None)
            self._remap_draft(cur, merge_map)
        return result

    def add_character(self, name, role="", personality="", importance=3, tier="supporting",
                      named=True) -> int:
        res = self.apply_now({"kind": "new_character", "name": name, "role": role,
                              "personality": personality, "importance": importance,
                              "tier": tier, "named": named})
        return res["id"]

    def add_environment(self, name, setting="", tone="", rule="", parent_id=None) -> int:
        res = self.apply_now({"kind": "new_environment", "name": name, "setting": setting,
                              "tone": tone, "rule": rule, "parent_id": parent_id})
        return res["id"]

    def delete_character(self, cid):
        """Delete only characters never used in accepted scenes; otherwise retire them."""
        with self.tx() as cur:
            row = cur.execute("SELECT name FROM characters WHERE id=?", (cid,)).fetchone()
            if not row:
                raise StoreError("That character no longer exists.")
            if cur.execute("SELECT 1 FROM scene_cast WHERE character_id=? LIMIT 1", (cid,)).fetchone():
                raise StoreError(f"{row[0]} appears in accepted scenes. Set status to 'retired'"
                                 " instead, so story history stays intact.")
            if cur.execute("SELECT 1 FROM story WHERE mc_id=?", (cid,)).fetchone():
                raise StoreError(f"{row[0]} is the main character. Choose another MC first.")
            cur.execute("DELETE FROM characters WHERE id=?", (cid,))
            cur.execute("INSERT INTO history(kind, change_json) VALUES (?, ?)",
                        ("delete_character", json.dumps({"id": cid, "name": row[0]})))
            self._remap_draft(cur, {"character": {cid: None}, "environment": {}})

    def delete_environment(self, eid):
        with self.tx() as cur:
            row = cur.execute("SELECT name FROM environments WHERE id=?", (eid,)).fetchone()
            if not row:
                raise StoreError("That place no longer exists.")
            if cur.execute("SELECT 1 FROM scene_places WHERE env_id=? LIMIT 1", (eid,)).fetchone():
                raise StoreError(f"{row[0]} is used by accepted scenes. Set status to 'retired' instead.")
            if cur.execute("SELECT 1 FROM environments WHERE parent_id=? LIMIT 1", (eid,)).fetchone():
                raise StoreError(f"{row[0]} contains sub-places. Move or delete them first.")
            cur.execute("DELETE FROM environments WHERE id=?", (eid,))
            cur.execute("INSERT INTO history(kind, change_json) VALUES (?, ?)",
                        ("delete_environment", json.dumps({"id": eid, "name": row[0]})))
            self._remap_draft(cur, {"character": {}, "environment": {eid: None}})

    # ------------------------------------------------------------------ acceptance
    def check_scene(self, prose, summary, importance, cast, places, changes) -> int:
        """Run every acceptance check, then roll back. Returns the sequence number it would get."""
        try:
            self.accept_scene(prose, summary, importance, cast, places, changes, dry_run=True)
        except _DryRun as d:
            return d.seq
        raise StoreError("Check did not complete.")  # unreachable

    def accept_scene(self, prose, summary, importance, cast, places, changes, dry_run=False) -> int:
        prose = (prose or "").strip()
        summary = " ".join((summary or "").split())
        if not prose:
            raise StoreError("The scene has no prose.")
        if not summary:
            raise StoreError("Add a short one-sentence event summary.")
        importance = _importance(importance)
        if not cast:
            raise StoreError("Select at least one character present in the scene.")
        if not places:
            raise StoreError("Select at least one place for the scene.")
        if not isinstance(changes, list):
            raise StoreError("Changes must be a list.")
        with self.tx() as cur:
            seq = cur.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM scenes").fetchone()[0]
            cur.execute(
                "INSERT INTO scenes(seq, prose, summary, importance, changes_json) VALUES (?,?,?,?,?)",
                (seq, prose, summary, importance, json.dumps(changes, ensure_ascii=False)))
            sid = cur.lastrowid
            refs: dict = {}
            merge_map: dict = {"character": {}, "environment": {}}
            applied = []
            for i, ch in enumerate(changes, 1):
                try:
                    applied.append(self._apply(cur, ch, refs, merge_map, scene_id=sid))
                except StoreError as e:
                    raise StoreError(f"Change {i} ({_describe_kind(ch)}): {e}")
            cast_ids = self._resolve_members(cur, cast, refs, merge_map["character"], "characters")
            place_ids = self._resolve_members(cur, places, refs, merge_map["environment"], "environments")
            for cid in cast_ids:
                cur.execute("INSERT OR IGNORE INTO scene_cast VALUES (?,?)", (sid, cid))
            for eid in place_ids:
                cur.execute("INSERT OR IGNORE INTO scene_places VALUES (?,?)", (sid, eid))
            cur.execute("UPDATE scenes SET changes_json=? WHERE id=?",
                        (json.dumps(applied, ensure_ascii=False), sid))
            if dry_run:
                raise _DryRun(seq)  # every check passed; roll the whole transaction back
            cur.execute(
                "UPDATE draft SET prose='', summary='', importance=3, pending_changes_json='[]',"
                " direction='', cast_json=?, env_json=? WHERE singleton_id=1",
                (json.dumps(cast_ids), json.dumps(place_ids)))
        return sid

    # ------------------------------------------------------------------ undo
    def undo_last_scene(self) -> dict:
        """Take back the latest accepted scene: revert its profile changes and return it to the draft.

        Refused (nothing changes) when the scene contained a merge, or when a later direct edit has
        changed a value the scene had set: undoing would then overwrite newer facts.
        """
        with self.tx() as cur:
            row = cur.execute("SELECT * FROM scenes ORDER BY seq DESC LIMIT 1").fetchone()
            if not row:
                raise StoreError("There is no accepted scene to undo.")
            sc = dict(row)
            label = f"S{sc['seq']}"
            changes = json.loads(sc["changes_json"] or "[]")
            if any(c.get("kind") == "merge" for c in changes):
                raise StoreError(f"{label} included a merge, which cannot be undone automatically. Split the profiles"
                                 " by hand if the merge was wrong.")
            cast = [r[0] for r in cur.execute("SELECT character_id FROM scene_cast WHERE scene_id=? ORDER BY rowid",
                                              (sc["id"],))]
            places = [r[0] for r in cur.execute("SELECT env_id FROM scene_places WHERE scene_id=? ORDER BY rowid",
                                                (sc["id"],))]
            cur.execute("DELETE FROM history WHERE scene_id=?", (sc["id"],))
            cur.execute("DELETE FROM scenes WHERE id=?", (sc["id"],))  # cascades its cast and places
            for c in reversed(changes):
                try:
                    self._revert(cur, c)
                except StoreError as e:
                    raise StoreError(f"Cannot undo {label}: {e}")
            pending, cast, places = _changes_back_to_pending(changes, cast, places)
            cur.execute("UPDATE draft SET prose=?, summary=?, importance=?, cast_json=?, env_json=?,"
                        " pending_changes_json=? WHERE singleton_id=1",
                        (sc["prose"], sc["summary"], sc["importance"], json.dumps(cast), json.dumps(places),
                         json.dumps(pending, ensure_ascii=False)))
            cur.execute("INSERT INTO history(kind, change_json) VALUES (?, ?)",
                        ("undo_scene", json.dumps({"name": f"{label}: {sc['summary']}", "changes": changes},
                                                  ensure_ascii=False)))
        return {"seq": sc["seq"]}

    def _revert(self, cur, c):
        k = c.get("kind")
        if k == "relationship":
            row = cur.execute("SELECT state FROM relationships WHERE src=? AND dst=?", (c["src"], c["dst"])).fetchone()
            if not _same(row[0] if row else None, c.get("after")):
                raise StoreError(f"{c.get('label', 'a relationship')} has changed since ('{row[0] if row else 'no link'}').")
            if c.get("before") is None:
                cur.execute("DELETE FROM relationships WHERE src=? AND dst=?", (c["src"], c["dst"]))
            else:
                cur.execute("INSERT INTO relationships(src, dst, state) VALUES (?,?,?) ON CONFLICT(src, dst)"
                            " DO UPDATE SET state=excluded.state", (c["src"], c["dst"], c["before"]))
        elif k in ("character", "environment", "note"):
            table = {"character": "characters", "environment": "environments", "note": "notes"}[k]
            row = cur.execute(f"SELECT {c['field']} FROM {table} WHERE id=?", (c["id"],)).fetchone()
            if not row:
                raise StoreError(f"{c.get('label', k)} no longer exists.")
            if not _same(row[0], c.get("after")):
                raise StoreError(f"{c.get('label', k)}'s {c['field']} has changed since ('{row[0]}').")
            cur.execute(f"UPDATE {table} SET {c['field']}=? WHERE id=?", (c.get("before"), c["id"]))
        elif k == "rename":
            table, alias_table, fk = _tables(c.get("entity", "character"))
            row = cur.execute(f"SELECT name FROM {table} WHERE id=?", (c["id"],)).fetchone()
            if not row or not _same(row[0], c["after"]):
                raise StoreError(f"'{c['after']}' has been renamed again since.")
            self._check_name_free(cur, table, c["before"], except_id=c["id"])
            cur.execute(f"UPDATE {table} SET name=? WHERE id=?", (c["before"], c["id"]))
            if c.get("keep_alias", True):
                cur.execute(f"DELETE FROM {alias_table} WHERE {fk}=? AND alias=? COLLATE NOCASE", (c["id"], c["before"]))
            if table == "characters" and c.get("named_before") is not None:
                cur.execute("UPDATE characters SET named=? WHERE id=?", (c["named_before"], c["id"]))
        elif k == "alias":
            _table, alias_table, fk = _tables(c.get("entity", "character"))
            if c.get("remove"):
                cur.execute(f"INSERT OR IGNORE INTO {alias_table}({fk}, alias) VALUES (?, ?)", (c["id"], c["alias"]))
            else:
                cur.execute(f"DELETE FROM {alias_table} WHERE {fk}=? AND alias=? COLLATE NOCASE", (c["id"], c["alias"]))
        elif k == "new_character":
            if cur.execute("SELECT 1 FROM scene_cast WHERE character_id=? LIMIT 1", (c["id"],)).fetchone():
                raise StoreError(f"{c['name']} now appears in another scene.")
            if cur.execute("SELECT 1 FROM story WHERE mc_id=?", (c["id"],)).fetchone():
                raise StoreError(f"{c['name']} has since become the main character.")
            cur.execute("DELETE FROM characters WHERE id=?", (c["id"],))
        elif k == "new_environment":
            if cur.execute("SELECT 1 FROM scene_places WHERE env_id=? LIMIT 1", (c["id"],)).fetchone() or \
                    cur.execute("SELECT 1 FROM environments WHERE parent_id=? LIMIT 1", (c["id"],)).fetchone():
                raise StoreError(f"{c['name']} is now used elsewhere.")
            cur.execute("DELETE FROM environments WHERE id=?", (c["id"],))
        elif k == "new_note":
            cur.execute("DELETE FROM notes WHERE id=?", (c["id"],))

    def _resolve_members(self, cur, items, refs, merge_map, table):
        out = []
        for it in items:
            iid = self._resolve(it, refs)
            while iid in merge_map:
                iid = merge_map[iid]
            if iid is None:
                continue
            if not cur.execute(f"SELECT 1 FROM {table} WHERE id=?", (iid,)).fetchone():
                what = "character" if table == "characters" else "place"
                raise StoreError(f"A selected {what} (#{iid}) no longer exists.")
            if iid not in out:
                out.append(iid)
        if not out:
            raise StoreError("The scene needs at least one existing character and place.")
        return out

    @staticmethod
    def _resolve(value, refs):
        if isinstance(value, str) and not value.lstrip("-").isdigit():
            if value not in refs:
                raise StoreError(f"Unknown reference '{value}'. New entities must be created"
                                 " earlier in the change list.")
            return refs[value]
        try:
            return int(value)
        except (TypeError, ValueError):
            raise StoreError(f"'{value}' is not a valid id.")

    # ------------------------------------------------------------------ change engine
    def _apply(self, cur, ch, refs, merge_map, scene_id):
        if not isinstance(ch, dict) or ch.get("kind") not in CHANGE_KINDS:
            raise StoreError("Unsupported change kind.")
        kind = ch["kind"]
        fn = getattr(self, f"_ch_{kind}")
        record = fn(cur, ch, refs, merge_map)
        cur.execute("INSERT INTO history(scene_id, kind, change_json) VALUES (?,?,?)",
                    (scene_id, kind, json.dumps(record, ensure_ascii=False)))
        return record

    def _char(self, cur, cid):
        row = cur.execute("SELECT * FROM characters WHERE id=?", (cid,)).fetchone()
        if not row:
            raise StoreError(f"Character #{cid} does not exist.")
        return dict(row)

    def _env(self, cur, eid):
        row = cur.execute("SELECT * FROM environments WHERE id=?", (eid,)).fetchone()
        if not row:
            raise StoreError(f"Place #{eid} does not exist.")
        return dict(row)

    def _check_name_free(self, cur, table, name, except_id=None):
        alias_table, fk = (("character_aliases", "character_id") if table == "characters"
                           else ("environment_aliases", "environment_id"))
        live = " AND status <> 'retired'" if table == "characters" else ""
        row = cur.execute(f"SELECT id FROM {table} WHERE name=? COLLATE NOCASE{live} AND id IS NOT ?",
                          (name, except_id)).fetchone()
        if row:
            what = "character" if table == "characters" else "place"
            raise StoreError(f"Another {what} is already called '{name}' (#{row[0]})."
                             f" If they are the same {what}, merge them instead.")

    def _ch_new_character(self, cur, ch, refs, merge_map):
        name = _clean_name(ch.get("name"))
        self._check_name_free(cur, "characters", name)
        tier = ch.get("tier") or "supporting"
        if tier not in TIERS:
            raise StoreError(f"Tier must be one of {', '.join(TIERS)}.")
        status = ch.get("status") or "active"
        if status not in CHAR_STATUSES:
            raise StoreError("Unknown character status.")
        imp = _importance(ch.get("importance", 3))
        named = 1 if ch.get("named", True) not in (False, 0, "0", "false") else 0
        cur.execute(
            "INSERT INTO characters(name, role, personality, importance, tier, status, named, state)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (name, str(ch.get("role") or "").strip(), str(ch.get("personality") or "").strip(),
             imp, tier, status, named, str(ch.get("state") or "").strip()))
        cid = cur.lastrowid
        ref = ch.get("ref")
        if ref:
            if ref in refs:
                raise StoreError(f"Reference '{ref}' is used twice.")
            refs[str(ref)] = cid
        rec = dict(ch)
        rec["id"] = cid
        rec["name"] = name
        return rec

    def _ch_new_environment(self, cur, ch, refs, merge_map):
        name = _clean_name(ch.get("name"))
        self._check_name_free(cur, "environments", name)
        parent = ch.get("parent_id")
        parent = None if parent in (None, "", 0) else self._resolve(parent, refs)
        if parent is not None:
            p = self._env(cur, parent)
            if p["parent_id"] is not None:
                raise StoreError(f"{p['name']} is already a sub-place; only one level of nesting"
                                 " is supported.")
        cur.execute("INSERT INTO environments(name, setting, tone, rule, parent_id) VALUES (?,?,?,?,?)",
                    (name, str(ch.get("setting") or "").strip(), str(ch.get("tone") or "").strip(),
                     str(ch.get("rule") or "").strip(), parent))
        eid = cur.lastrowid
        ref = ch.get("ref")
        if ref:
            if ref in refs:
                raise StoreError(f"Reference '{ref}' is used twice.")
            refs[str(ref)] = eid
        rec = dict(ch)
        rec["id"] = eid
        rec["name"] = name
        rec["parent_id"] = parent
        return rec

    def _ch_new_note(self, cur, ch, refs, merge_map):
        title = _clean_name(ch.get("title"))
        if cur.execute("SELECT id FROM notes WHERE title=? COLLATE NOCASE", (title,)).fetchone():
            raise StoreError(f"A world note called '{title}' already exists; edit it instead.")
        kind = ch.get("note_kind") or "fact"
        if kind not in NOTE_KINDS:
            raise StoreError(f"Note kind must be one of {', '.join(NOTE_KINDS)}.")
        cur.execute("INSERT INTO notes(title, kind, body, triggers, pinned) VALUES (?,?,?,?,?)",
                    (title, kind, str(ch.get("body") or "").strip(), _clean_triggers(ch.get("triggers")),
                     1 if ch.get("pinned") else 0))
        nid = cur.lastrowid
        if ch.get("ref"):
            refs[str(ch["ref"])] = nid
        rec = dict(ch)
        rec.update(id=nid, title=title)
        return rec

    def _ch_note(self, cur, ch, refs, merge_map):
        nid = self._resolve(ch.get("id"), refs)
        field = ch.get("field")
        if field not in NOTE_FIELDS:
            raise StoreError(f"Note field must be one of {', '.join(sorted(NOTE_FIELDS))}.")
        row = cur.execute("SELECT * FROM notes WHERE id=?", (nid,)).fetchone()
        if not row:
            raise StoreError(f"World note #{nid} does not exist.")
        n = dict(row)
        if "before" not in ch:
            raise StoreError("Missing 'before' value.")
        if not _same(n[field], ch.get("before")):
            raise StoreError(f"Note '{n['title']}' {field} is currently '{n[field]}', not '{ch.get('before')}'.")
        after = ch.get("after")
        if field == "title":
            after = _clean_name(after)
            clash = cur.execute("SELECT id FROM notes WHERE title=? COLLATE NOCASE AND id<>?",
                                (after, nid)).fetchone()
            if clash:
                raise StoreError(f"Another note is already called '{after}'.")
        elif field == "kind" and after not in NOTE_KINDS:
            raise StoreError(f"Note kind must be one of {', '.join(NOTE_KINDS)}.")
        elif field == "status" and after not in NOTE_STATUSES:
            raise StoreError("Note status must be active or archived.")
        elif field == "pinned":
            after = 1 if after in (True, 1, "1", "true", "yes") else 0
        elif field == "triggers":
            after = _clean_triggers(after)
        else:
            after = str(after or "").strip()
        cur.execute(f"UPDATE notes SET {field}=? WHERE id=?", (after, nid))
        return {"kind": "note", "id": nid, "field": field, "before": n[field], "after": after,
                "label": n["title"]}

    def _ch_relationship(self, cur, ch, refs, merge_map):
        src = self._resolve(ch.get("src"), refs)
        dst = self._resolve(ch.get("dst"), refs)
        if src == dst:
            raise StoreError("A relationship needs two different characters.")
        a, b = self._char(cur, src), self._char(cur, dst)
        row = cur.execute("SELECT state FROM relationships WHERE src=? AND dst=?", (src, dst)).fetchone()
        current = row[0] if row else None
        if "before" not in ch:
            raise StoreError("Missing 'before' value.")
        if not _same(current, ch.get("before")):
            raise StoreError(f"{a['name']} -> {b['name']} is currently "
                             f"'{current if current else 'no link'}', not "
                             f"'{_norm(ch.get('before')) or 'no link'}'. Refresh the change.")
        after = _norm(ch.get("after"))
        if after is None:
            cur.execute("DELETE FROM relationships WHERE src=? AND dst=?", (src, dst))
        else:
            cur.execute("INSERT INTO relationships(src, dst, state) VALUES (?,?,?)"
                        " ON CONFLICT(src, dst) DO UPDATE SET state=excluded.state",
                        (src, dst, str(after)))
        return {"kind": "relationship", "src": src, "dst": dst, "before": current, "after": after,
                "label": f"{a['name']} -> {b['name']}"}

    def _ch_character(self, cur, ch, refs, merge_map):
        cid = self._resolve(ch.get("id"), refs)
        field = ch.get("field")
        if field not in CHAR_FIELDS:
            raise StoreError(f"Character field must be one of {', '.join(sorted(CHAR_FIELDS))}.")
        c = self._char(cur, cid)
        if "before" not in ch:
            raise StoreError("Missing 'before' value.")
        if not _same(c[field], ch.get("before")):
            raise StoreError(f"{c['name']}'s {field} is currently '{c[field]}', not '{ch.get('before')}'.")
        after = ch.get("after")
        if field == "importance":
            after = _importance(after)
        elif field == "tier":
            if after not in TIERS:
                raise StoreError(f"Tier must be one of {', '.join(TIERS)}.")
            if after != "main" and cur.execute("SELECT 1 FROM story WHERE mc_id=?", (cid,)).fetchone():
                raise StoreError(f"{c['name']} is the main character and must stay in the main tier.")
        elif field == "status":
            if after not in CHAR_STATUSES:
                raise StoreError(f"Status must be one of {', '.join(CHAR_STATUSES)}.")
            if after == "retired" and cur.execute("SELECT 1 FROM story WHERE mc_id=?", (cid,)).fetchone():
                raise StoreError(f"{c['name']} is the main character; choose another MC before retiring.")
            if c["status"] == "retired" and after != "retired":
                self._check_name_free(cur, "characters", c["name"], except_id=cid)  # name may be reused now
        else:
            after = str(after or "").strip()
        cur.execute(f"UPDATE characters SET {field}=? WHERE id=?", (after, cid))
        return {"kind": "character", "id": cid, "field": field, "before": c[field], "after": after,
                "label": c["name"]}

    def _ch_environment(self, cur, ch, refs, merge_map):
        eid = self._resolve(ch.get("id"), refs)
        field = ch.get("field")
        if field not in ENV_FIELDS:
            raise StoreError(f"Place field must be one of {', '.join(sorted(ENV_FIELDS))}.")
        e = self._env(cur, eid)
        if "before" not in ch:
            raise StoreError("Missing 'before' value.")
        if not _same(e[field], ch.get("before")):
            raise StoreError(f"{e['name']}'s {field} is currently '{e[field]}', not '{ch.get('before')}'.")
        after = ch.get("after")
        if field == "parent_id":
            after = None if after in (None, "", 0) else self._resolve(after, refs)
            if after is not None:
                if after == eid:
                    raise StoreError("A place cannot contain itself.")
                p = self._env(cur, after)
                if p["parent_id"] is not None:
                    raise StoreError(f"{p['name']} is already a sub-place; only one level of nesting.")
                if cur.execute("SELECT 1 FROM environments WHERE parent_id=? LIMIT 1", (eid,)).fetchone():
                    raise StoreError(f"{e['name']} contains sub-places, so it cannot become a sub-place.")
        elif field == "status":
            if after not in ENV_STATUSES:
                raise StoreError("Place status must be active or retired.")
        else:
            after = str(after or "").strip()
        cur.execute(f"UPDATE environments SET {field}=? WHERE id=?", (after, eid))
        return {"kind": "environment", "id": eid, "field": field, "before": e[field], "after": after,
                "label": e["name"]}

    def _ch_rename(self, cur, ch, refs, merge_map):
        entity = ch.get("entity", "character")
        table, alias_table, fk = _tables(entity)
        iid = self._resolve(ch.get("id"), refs)
        cur_row = self._char(cur, iid) if entity == "character" else self._env(cur, iid)
        if "before" in ch and not _same(cur_row["name"], ch.get("before")):
            raise StoreError(f"#{iid} is currently called '{cur_row['name']}', not '{ch.get('before')}'.")
        new = _clean_name(ch.get("after"))
        if new == cur_row["name"]:
            raise StoreError("The new name is the same as the current one.")
        self._check_name_free(cur, table, new, except_id=iid)
        cur.execute(f"UPDATE {table} SET name=? WHERE id=?", (new, iid))
        if entity == "character":
            # A revealed name ("Elya") marks them named; a new description ("the quay guard") does not.
            named = ch.get("named")
            if named is None:
                named = cur_row["named"] if _DESCRIPTOR.match(new) else 1
            cur.execute("UPDATE characters SET named=? WHERE id=?", (1 if named else 0, iid))
        if ch.get("keep_alias", True):
            cur.execute(f"INSERT OR IGNORE INTO {alias_table}({fk}, alias) VALUES (?, ?)",
                        (iid, cur_row["name"]))
        cur.execute(f"DELETE FROM {alias_table} WHERE {fk}=? AND alias=? COLLATE NOCASE", (iid, new))
        return {"kind": "rename", "entity": entity, "id": iid, "before": cur_row["name"],
                "after": new, "keep_alias": bool(ch.get("keep_alias", True)),
                "named_before": cur_row.get("named")}

    def _ch_alias(self, cur, ch, refs, merge_map):
        entity = ch.get("entity", "character")
        table, alias_table, fk = _tables(entity)
        iid = self._resolve(ch.get("id"), refs)
        row = self._char(cur, iid) if entity == "character" else self._env(cur, iid)
        alias = _clean_name(ch.get("alias"))
        if _same(alias, row["name"]):
            raise StoreError("An alias must differ from the current name.")
        if ch.get("remove"):
            cur.execute(f"DELETE FROM {alias_table} WHERE {fk}=? AND alias=? COLLATE NOCASE", (iid, alias))
        else:
            cur.execute(f"INSERT OR IGNORE INTO {alias_table}({fk}, alias) VALUES (?, ?)", (iid, alias))
        return {"kind": "alias", "entity": entity, "id": iid, "alias": alias,
                "remove": bool(ch.get("remove")), "label": row["name"]}

    def _ch_merge(self, cur, ch, refs, merge_map):
        entity = ch.get("entity", "character")
        keep = self._resolve(ch.get("keep"), refs)
        drop = self._resolve(ch.get("drop"), refs)
        if keep == drop:
            raise StoreError("Choose two different profiles to merge.")
        if entity == "character":
            rec = self._merge_characters(cur, keep, drop, ch)
        elif entity == "environment":
            rec = self._merge_environments(cur, keep, drop, ch)
        else:
            raise StoreError("Merge entity must be character or environment.")
        merge_map[entity][drop] = keep
        for r, v in list(refs.items()):
            if v == drop:
                refs[r] = keep
        return rec

    def _merge_characters(self, cur, keep, drop, ch):
        k, d = self._char(cur, keep), self._char(cur, drop)
        prefer = ch.get("prefer") or {}
        moved = {"scenes": 0, "relationships": [], "conflicts": []}
        # Scene membership: the drop's scenes now include the survivor.
        rows = cur.execute("SELECT scene_id FROM scene_cast WHERE character_id=?", (drop,)).fetchall()
        for (sid,) in rows:
            cur.execute("INSERT OR IGNORE INTO scene_cast VALUES (?,?)", (sid, keep))
        moved["scenes"] = len(rows)
        cur.execute("DELETE FROM scene_cast WHERE character_id=?", (drop,))
        # Relationships, each direction handled separately.
        for direction, col, other_col in (("out", "src", "dst"), ("in", "dst", "src")):
            for row in cur.execute(f"SELECT {other_col}, state FROM relationships WHERE {col}=?",
                                   (drop,)).fetchall():
                other, state = row[0], row[1]
                if other == keep:
                    continue  # a link between the two merged profiles disappears
                if direction == "out":
                    existing = cur.execute("SELECT state FROM relationships WHERE src=? AND dst=?",
                                           (keep, other)).fetchone()
                else:
                    existing = cur.execute("SELECT state FROM relationships WHERE src=? AND dst=?",
                                           (other, keep)).fetchone()
                if existing and not _same(existing[0], state):
                    choice = prefer.get(f"{direction}:{other}", "keep")
                    moved["conflicts"].append({"direction": direction, "other": other,
                                               "keep_state": existing[0], "drop_state": state,
                                               "chosen": choice})
                    if choice != "drop":
                        continue
                pair = (keep, other) if direction == "out" else (other, keep)
                cur.execute("INSERT INTO relationships(src, dst, state) VALUES (?,?,?)"
                            " ON CONFLICT(src, dst) DO UPDATE SET state=excluded.state",
                            (pair[0], pair[1], state))
                moved["relationships"].append({"src": pair[0], "dst": pair[1], "state": state})
        cur.execute("DELETE FROM relationships WHERE src=? OR dst=?", (drop, drop))
        # Aliases: the dropped name and its aliases point at the survivor.
        drop_aliases = [r[0] for r in cur.execute(
            "SELECT alias FROM character_aliases WHERE character_id=?", (drop,))]
        # Profile: keep survivor values, fill blanks from the duplicate, keep the higher rank.
        role = k["role"] or d["role"]
        personality = k["personality"] or d["personality"]
        if k["personality"] and d["personality"] and not _same(k["personality"], d["personality"]):
            personality = k["personality"]
        importance = max(k["importance"], d["importance"])
        tier = min((k["tier"], d["tier"]), key=TIERS.index)
        status = k["status"]
        named = 1 if (k["named"] or d["named"]) else 0
        final_name = _clean_name(ch.get("name") or k["name"])
        if not (_same(final_name, k["name"]) or _same(final_name, d["name"])):
            self._check_name_free(cur, "characters", final_name, except_id=keep)
        # The MC follows the survivor.
        cur.execute("UPDATE story SET mc_id=? WHERE mc_id=?", (keep, drop))
        cur.execute("DELETE FROM characters WHERE id=?", (drop,))
        if not _same(final_name, k["name"]):
            cur.execute("UPDATE characters SET name=? WHERE id=?", (final_name, keep))
        cur.execute("UPDATE characters SET role=?, personality=?, importance=?, tier=?, status=?,"
                    " named=?, state=? WHERE id=?",
                    (role, personality, importance, tier, status, named, k["state"] or d["state"], keep))
        for a in [k["name"], d["name"], *drop_aliases]:
            if not _same(a, final_name):
                cur.execute("INSERT OR IGNORE INTO character_aliases(character_id, alias) VALUES (?,?)",
                            (keep, a))
        cur.execute("DELETE FROM character_aliases WHERE character_id=? AND alias=? COLLATE NOCASE",
                    (keep, final_name))
        return {"kind": "merge", "entity": "character", "keep": keep, "drop": drop,
                "keep_name": k["name"], "drop_name": d["name"], "name": final_name, **moved}

    def _merge_environments(self, cur, keep, drop, ch):
        k, d = self._env(cur, keep), self._env(cur, drop)
        rows = cur.execute("SELECT scene_id FROM scene_places WHERE env_id=?", (drop,)).fetchall()
        for (sid,) in rows:
            cur.execute("INSERT OR IGNORE INTO scene_places VALUES (?,?)", (sid, keep))
        cur.execute("DELETE FROM scene_places WHERE env_id=?", (drop,))
        # Keep nesting at one level.
        keep_parent = k["parent_id"]
        if keep_parent == drop:
            keep_parent = d["parent_id"]  # drop is top level, so this is None
        children = [r[0] for r in cur.execute("SELECT id FROM environments WHERE parent_id=?", (drop,))]
        if children and keep_parent is not None:
            # Survivor is a sub-place; adopting children would nest two levels.
            new_parent_for_children = keep_parent
        else:
            new_parent_for_children = keep
        for c in children:
            target = None if c == keep else new_parent_for_children
            cur.execute("UPDATE environments SET parent_id=? WHERE id=?", (target, c))
        drop_aliases = [r[0] for r in cur.execute(
            "SELECT alias FROM environment_aliases WHERE environment_id=?", (drop,))]
        final_name = _clean_name(ch.get("name") or k["name"])
        if not (_same(final_name, k["name"]) or _same(final_name, d["name"])):
            self._check_name_free(cur, "environments", final_name, except_id=keep)
        cur.execute("DELETE FROM environments WHERE id=?", (drop,))
        cur.execute("UPDATE environments SET name=?, setting=?, tone=?, rule=?, parent_id=? WHERE id=?",
                    (final_name, k["setting"] or d["setting"], k["tone"] or d["tone"],
                     k["rule"] or d["rule"], keep_parent, keep))
        for a in [k["name"], d["name"], *drop_aliases]:
            if not _same(a, final_name):
                cur.execute("INSERT OR IGNORE INTO environment_aliases(environment_id, alias) VALUES (?,?)",
                            (keep, a))
        cur.execute("DELETE FROM environment_aliases WHERE environment_id=? AND alias=? COLLATE NOCASE",
                    (keep, final_name))
        return {"kind": "merge", "entity": "environment", "keep": keep, "drop": drop,
                "keep_name": k["name"], "drop_name": d["name"], "name": final_name,
                "scenes": len(rows), "children": children}

    def _remap_draft(self, cur, merge_map):
        """Point the working draft at survivors after merges/deletes (draft is not canon)."""
        row = cur.execute("SELECT cast_json, env_json, pending_changes_json FROM draft"
                          " WHERE singleton_id=1").fetchone()
        if not row:
            return
        cmap, emap = merge_map.get("character", {}), merge_map.get("environment", {})
        if not cmap and not emap:
            return

        def remap(ids, m):
            out = []
            for i in ids:
                while i in m and m[i] is not None:
                    i = m[i]
                if i in m and m[i] is None:
                    continue
                if i not in out:
                    out.append(i)
            return out

        cast = remap(_json_list(row[0]), cmap)
        places = remap(_json_list(row[1]), emap)
        changes = []
        for ch in _json_list(row[2]):
            if not isinstance(ch, dict):
                continue
            ch = dict(ch)
            ent = ch.get("entity") or ("environment" if ch.get("kind") == "environment" else "character")
            m = cmap if ent == "character" else emap
            dead = False
            for key in ("id", "src", "dst", "keep", "drop"):
                v = ch.get(key)
                if isinstance(v, int) and v in m:
                    if m[v] is None:
                        dead = True
                    else:
                        ch[key] = m[v]
            if dead or (ch.get("kind") == "relationship" and ch.get("src") == ch.get("dst")) or \
                    (ch.get("kind") == "merge" and ch.get("keep") == ch.get("drop")):
                continue
            changes.append(ch)
        cur.execute("UPDATE draft SET cast_json=?, env_json=?, pending_changes_json=? WHERE singleton_id=1",
                    (json.dumps(cast), json.dumps(places), json.dumps(changes, ensure_ascii=False)))

    # ------------------------------------------------------------------ search
    def search(self, character_id=None, env_id=None, include_sub=True, text="") -> list[dict]:
        where, args = [], []
        if character_id:
            where.append("EXISTS (SELECT 1 FROM scene_cast sc WHERE sc.scene_id=s.id AND sc.character_id=?)")
            args.append(int(character_id))
        if env_id:
            if include_sub:
                where.append("EXISTS (SELECT 1 FROM scene_places sp JOIN environments e ON e.id=sp.env_id"
                             " WHERE sp.scene_id=s.id AND (e.id=? OR e.parent_id=?))")
                args += [int(env_id), int(env_id)]
            else:
                where.append("EXISTS (SELECT 1 FROM scene_places sp WHERE sp.scene_id=s.id AND sp.env_id=?)")
                args.append(int(env_id))
        text = (text or "").strip()
        if text:
            pat = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append(
                "(s.prose LIKE ? ESCAPE '\\' OR s.summary LIKE ? ESCAPE '\\'"
                " OR EXISTS (SELECT 1 FROM scene_cast sc JOIN characters c ON c.id=sc.character_id"
                "   LEFT JOIN character_aliases a ON a.character_id=c.id"
                "   WHERE sc.scene_id=s.id AND (c.name LIKE ? ESCAPE '\\' OR a.alias LIKE ? ESCAPE '\\'))"
                " OR EXISTS (SELECT 1 FROM scene_places sp JOIN environments e ON e.id=sp.env_id"
                "   LEFT JOIN environment_aliases ea ON ea.environment_id=e.id"
                "   WHERE sp.scene_id=s.id AND (e.name LIKE ? ESCAPE '\\' OR ea.alias LIKE ? ESCAPE '\\')))")
            args += [pat] * 6
        sql = "SELECT s.id FROM scenes s"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY s.seq"
        ids = {r[0] for r in self.conn.execute(sql, args)}
        return [s for s in self.scenes() if s["id"] in ids]


# ---------------------------------------------------------------------- helpers
def _tables(entity):
    if entity == "character":
        return "characters", "character_aliases", "character_id"
    if entity == "environment":
        return "environments", "environment_aliases", "environment_id"
    raise StoreError("Entity must be character or environment.")


def _changes_back_to_pending(records, cast, places):
    """Turn a scene's applied change records back into editable pending changes.

    Entities the scene created no longer exist after an undo, so they get refs again and every
    change that pointed at their ids points at the ref instead.
    """
    id_to_ref = {}
    pending = []
    for i, r in enumerate(records, 1):
        c = {k: v for k, v in r.items() if k not in ("label", "named_before", "scenes", "relationships",
                                                   "conflicts", "keep_name", "drop_name", "children")}
        if c.get("kind") in ("new_character", "new_environment", "new_note"):
            ref = c.get("ref") or f"undo{i}"
            id_to_ref[(c["kind"], c.pop("id", None))] = ref
            c["ref"] = ref
        pending.append(c)
    char_refs = {i: ref for (kind, i), ref in id_to_ref.items() if kind == "new_character"}
    env_refs = {i: ref for (kind, i), ref in id_to_ref.items() if kind == "new_environment"}
    note_refs = {i: ref for (kind, i), ref in id_to_ref.items() if kind == "new_note"}
    for c in pending:
        if c["kind"] == "relationship":
            c["src"], c["dst"] = char_refs.get(c["src"], c["src"]), char_refs.get(c["dst"], c["dst"])
        elif c["kind"] in ("character", "rename", "alias") and c.get("entity", "character") == "character":
            c["id"] = char_refs.get(c.get("id"), c.get("id"))
        elif c["kind"] in ("environment",) or c.get("entity") == "environment":
            c["id"] = env_refs.get(c.get("id"), c.get("id"))
        elif c["kind"] == "note":
            c["id"] = note_refs.get(c.get("id"), c.get("id"))
        if c["kind"] == "new_environment" and c.get("parent_id") in env_refs:
            c["parent_id"] = env_refs[c["parent_id"]]
        if c["kind"] == "new_character" and any(char_refs.get(x) == c["ref"] for x in cast):
            c["in_scene"] = True
        if c["kind"] == "new_environment" and any(env_refs.get(x) == c["ref"] for x in places):
            c["in_scene"] = True
    cast = [x for x in cast if x not in char_refs]
    places = [x for x in places if x not in env_refs]
    return pending, cast, places


def _clean_triggers(value) -> str:
    """Comma-separated trigger words, trimmed and de-duplicated (case-insensitive)."""
    seen, out = set(), []
    for t in str(value or "").split(","):
        t = " ".join(t.split())
        if t and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append(t[:60])
    return ", ".join(out[:20])


def _clean_title(title) -> str:
    title = " ".join(str(title or "").split())
    if not title:
        raise StoreError("The story needs a title.")
    return title[:200]


def _json_list(text):
    try:
        v = json.loads(text or "[]")
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def _describe_kind(ch):
    return ch.get("kind", "?") if isinstance(ch, dict) else "invalid"


def _split_sql(script: str):
    lines = [ln for ln in script.splitlines() if not ln.strip().startswith("--")]
    for stmt in "\n".join(lines).split(";"):
        if stmt.strip():
            yield stmt.strip()


def unique_path(folder: Path, stem: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in stem if ch.isalnum() or ch in " -_").strip() or "story"
    p = folder / f"{safe}.db"
    n = 2
    while p.exists():
        p = folder / f"{safe} ({n}).db"
        n += 1
    return p

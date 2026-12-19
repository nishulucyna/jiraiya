"""Model-independent context engine for Jiraiya.

Pure functions over plain data. This module must not import a provider SDK, an
HTTP library or a SQL driver: the same ranking and packing serve every model.
"""

from __future__ import annotations

import difflib
import json
import math
import re

POV_LABELS = {
    "first": "First person",
    "second": "Second person",
    "third_limited": "Third person limited",
    "third_omniscient": "Third person omniscient",
}
TIER_ORDER = {"main": 0, "supporting": 1, "background": 2}
WEIGHTS = {"I": 0.40, "C": 0.30, "E": 0.20, "R": 0.10}
ENDING_SHARE = 0.30
UNWITNESSED = "[narrator did not witness]"


# ---------------------------------------------------------------------- counting
class Counter:
    """A text counter plus an honest label of what it measures."""

    def __init__(self, label: str, fn, exact: bool = False):
        self.label = label
        self.fn = fn
        self.exact = exact

    def count(self, text: str) -> int:
        return self.fn(text)


def approx_units(text: str) -> int:
    return math.ceil(len(text.encode("utf-8")) / 2)


APPROX = Counter("approx. units (UTF-8 bytes / 2, planning estimate)", approx_units)


# ---------------------------------------------------------------------- budget
def compute_budget(W, O, H, B=None, input_ceiling=None) -> dict:
    """cap = min(B if set else W, W - O - H), also clamped to a provider input ceiling."""
    try:
        W, O, H = int(W), int(O), int(H)
    except (TypeError, ValueError):
        return {"cap": 0, "error": "Context (W), output reserve (O) and overhead (H) must be whole numbers."}
    if W <= 0 or O <= 0 or H < 0:
        return {"cap": 0, "error": "W and O must be positive and H cannot be negative."}
    B = _opt_int(B)
    ceiling = _opt_int(input_ceiling)
    space = W - O - H
    cap = min(B if B else W, space)
    if ceiling:
        cap = min(cap, ceiling - H)
    if cap <= 0:
        return {"cap": cap, "error": f"No input space: W {W} - O {O} - H {H} leaves {space}."
                                       " Increase W or reduce O/H."}
    return {"cap": cap, "W": W, "O": O, "H": H, "B": B, "ceiling": ceiling, "error": None}


def _opt_int(v):
    if v in (None, ""):
        return None
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


# ---------------------------------------------------------------------- helpers
def effective_cast(snapshot, cast_ids) -> list[int]:
    """The selected cast in stable hierarchy order (MC first).

    The MC is never added automatically: even a first-person story can have a closed-door
    scene the narrator does not witness, and such scenes must stay unwitnessed in memory.
    """
    chars = snapshot["characters"]
    story = snapshot["story"]
    ids = [c for c in dict.fromkeys(int(x) for x in cast_ids) if c in chars]
    mc = story.get("mc_id")

    def key(cid):
        c = chars[cid]
        return (0 if cid == mc else 1, TIER_ORDER.get(c["tier"], 3), -c["importance"], cid)

    return sorted(ids, key=key)


def place_ids(snapshot, ids) -> list[int]:
    envs = snapshot["environments"]
    return [e for e in dict.fromkeys(int(x) for x in ids) if e in envs]


def place_match(snapshot, scene_places, selected) -> float:
    """1 for a shared place, 0.5 when they share a parent area (one level), else 0."""
    envs = snapshot["environments"]
    best = 0.0
    for a in scene_places:
        for b in selected:
            if a == b:
                return 1.0
            pa = envs.get(a, {}).get("parent_id")
            pb = envs.get(b, {}).get("parent_id")
            if pa == b or pb == a or (pa is not None and pa == pb):
                best = 0.5
    return best


def split_sentences(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return []
    # A sentence ends at . ! ? or an ellipsis, keeping closing quotes/brackets attached.
    out = []
    for m in re.finditer(r'.+?(?:[.!?\u2026]+["\'\u201d\u2019)\]]*(?=\s|$)|$)', text, flags=re.S):
        s = m.group(0).strip()
        if s:
            out.append(s)
    return out


def _name(snapshot, cid):
    return snapshot["characters"][cid]["name"]


def _place_name(snapshot, eid):
    return snapshot["environments"][eid]["name"]


# ---------------------------------------------------------------------- rendering
def _join(*fields):
    return " | ".join(str(f).strip() for f in fields if f not in (None, "") and str(f).strip())


def _instructions(snapshot, cast, include_unwitnessed_note):
    story = snapshot["story"]
    lines = ["Write the next scene in prose only. Preserve current facts. Earlier events describe the past."]
    mc = story.get("mc_id")
    mc_name = _name(snapshot, mc) if mc in snapshot["characters"] else None
    pov = story.get("pov") or "third_limited"
    if pov in ("first", "second") and mc_name and mc not in cast:
        lines.append(f"{mc_name}, the narrator, is not present: write this scene as an interlude in third"
                     f" person that {mc_name} does not witness.")
    elif pov == "first":
        lines.append(f"Narrate in first person as {mc_name}." if mc_name else "Narrate in first person.")
    elif pov == "second":
        lines.append(f"Narrate in second person, addressing {mc_name} as \"you\"." if mc_name
                     else "Narrate in second person.")
    elif pov == "third_limited":
        lines.append(f"Narrate in third person limited, staying in {mc_name}'s perspective." if mc_name
                     else "Narrate in third person limited.")
    else:
        lines.append("Narrate in third person omniscient.")
    lines.append(f"Use {story.get('tense') or 'past'} tense.")
    if story.get("target_words"):
        lines.append(f"Aim for about {story['target_words']} words.")
    if include_unwitnessed_note and mc_name:
        lines.append(f"Events marked {UNWITNESSED} are unknown to {mc_name}; {mc_name} must not know"
                     " or mention them.")
    return "\n".join(lines)


def _story_line(story):
    return "Story | " + _join(story.get("title"), story.get("premise"), story.get("style"),
                              f"genre: {story['genre']}" if story.get("genre") else "",
                              f"tone: {story['tone']}" if story.get("tone") else "")


def _place_lines(snapshot, places):
    envs = snapshot["environments"]
    lines, areas = [], []
    for eid in places:
        e = envs[eid]
        label = e["name"]
        if e.get("parent_id") in envs:
            label += f" (inside {envs[e['parent_id']]['name']})"
            if e["parent_id"] not in places and e["parent_id"] not in areas:
                areas.append(e["parent_id"])
        lines.append("Place | " + _join(label, e["setting"], e["tone"], e["rule"]))
    for aid in areas:
        a = envs[aid]
        lines.append("Area | " + _join(a["name"], a["setting"], a["tone"], a["rule"]))
    return lines


def in_passing(c) -> bool:
    """A background extra seen in at most one accepted scene (e.g. a shopkeeper)."""
    return c.get("tier") == "background" and c.get("scene_count", 0) <= 1


def _cast_lines(snapshot, cast):
    story = snapshot["story"]
    chars = snapshot["characters"]
    lines = []
    for cid in cast:
        c = chars[cid]
        extra = []
        if cid == story.get("mc_id"):
            extra.append("narrator" if story.get("pov") == "first" else "main character")
        if c.get("state"):
            extra.append(f"now: {c['state']}")
        if c.get("aliases"):
            extra.append("earlier called: " + ", ".join(c["aliases"]))
        if not c.get("named"):
            extra.append("name not yet known")
        if c["status"] != "active":
            extra.append(f"status: {c['status']}")
        if in_passing(c) and cid != story.get("mc_id"):
            # Minor figures get a compact line: who they are, not a full character sheet.
            lines.append("Cast | " + _join(c["name"], c["role"], *extra, "minor figure"))
        else:
            lines.append("Cast | " + _join(c["name"], c["role"], c["personality"], *extra))
    return lines


def _note_lines(notes):
    return ["Note | " + _join(n["title"], n["kind"], n["body"]) for n in notes]


def note_terms(note) -> list[str]:
    terms = [note["title"]] + [t.strip() for t in (note.get("triggers") or "").split(",")]
    return [t for t in dict.fromkeys(terms) if len(t) >= 2]


def _mentions(text, term) -> bool:
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, flags=re.I) is not None


def triggered_notes(snapshot, cast, places, direction) -> list[tuple[dict, str, int]]:
    """Active, unpinned notes mentioned by the direction, the scene's names or the last scene.

    Returns (note, reason, priority) sorted by priority: direction first, then present
    characters/places, then the latest accepted scene.
    """
    chars, envs = snapshot["characters"], snapshot["environments"]
    names = []
    for cid in cast:
        names += [chars[cid]["name"], *chars[cid].get("aliases", [])]
    for eid in places:
        names += [envs[eid]["name"], *envs[eid].get("aliases", [])]
    scenes = snapshot["scenes"]
    latest = scenes[-1]["prose"] + " " + scenes[-1]["summary"] if scenes else ""
    name_set = {x.casefold() for x in names}
    sources = [(0, "direction", direction), (2, "last scene", latest)]
    out = []
    for n in snapshot.get("notes", {}).values():
        if n["status"] != "active" or n["pinned"]:
            continue
        hit = None
        terms = note_terms(n)
        for prio, label, text in sources:
            for term in terms:
                if _mentions(text, term):
                    hit = (prio, f"mentioned in {label}: '{term}'")
                    break
            if hit:
                break
        if not hit or hit[0] > 1:
            # A trigger equal to a present character's or place's full name ("Mira", "Bell Quay").
            for term in terms:
                if term.casefold() in name_set:
                    hit = (1, f"about present '{term}'")
                    break
        if hit:
            out.append((n, hit[1], hit[0]))
    out.sort(key=lambda t: (t[2], t[0]["title"].casefold()))
    return out


def pinned_notes(snapshot) -> list[dict]:
    return sorted([n for n in snapshot.get("notes", {}).values() if n["pinned"] and n["status"] == "active"],
                  key=lambda n: n["title"].casefold())


def promotion_candidates(snapshot, cast_ids) -> list[dict]:
    """Background extras who have now appeared in two or more accepted scenes."""
    chars = snapshot["characters"]
    return [chars[c] for c in cast_ids if c in chars and chars[c]["tier"] == "background"
            and chars[c].get("scene_count", 0) >= 2]


def _link_lines(snapshot, cast):
    s = set(cast)
    order = {cid: i for i, cid in enumerate(cast)}
    rels = [r for r in snapshot["relationships"] if r["src"] in s and r["dst"] in s]
    rels.sort(key=lambda r: (order[r["src"]], order[r["dst"]]))
    return ["Links | " + _join(_name(snapshot, r["src"]), r["state"], _name(snapshot, r["dst"]))
            for r in rels]


def _event_line(snapshot, sc, unwitnessed):
    places = ", ".join(_place_name(snapshot, e) for e in sc["places"] if e in snapshot["environments"])
    cast = ", ".join(_name(snapshot, c) for c in sc["cast"] if c in snapshot["characters"])
    line = _join(f"S{sc['seq']}", places, cast, sc["summary"])
    return f"{line} {UNWITNESSED}" if unwitnessed else line


def render(snapshot, cast, places, direction, events, ending, mc_unwitnessed, notes=()):
    """Render the complete prompt. `events` are (scene, unwitnessed) tuples."""
    ending_unwitnessed = bool(ending and ending.startswith(UNWITNESSED))
    sections = [_instructions(snapshot, cast, (any(u for _, u in events) or ending_unwitnessed) and mc_unwitnessed)]
    facts = [_story_line(snapshot["story"])]
    facts += _place_lines(snapshot, places)
    facts += _cast_lines(snapshot, cast)
    facts += _link_lines(snapshot, cast)
    facts += _note_lines(notes)
    sections.append("\n".join(facts))
    if events:
        chrono = sorted(events, key=lambda t: t[0]["seq"])
        sections.append("Earlier events\n" + "\n".join(_event_line(snapshot, s, u) for s, u in chrono))
    if ending:
        sections.append("Last passage\n" + ending)
    sections.append("Writer direction\n" + direction.strip())
    return "\n\n".join(sections)


# ---------------------------------------------------------------------- compile
def compile_prompt(snapshot, cast_ids, place_ids_, direction, budget, counter=APPROX) -> dict:
    """Build the exact request text both adapters receive, with a full explanation."""
    result = {"messages": None, "text": "", "used": 0, "cap": budget.get("cap", 0),
              "counter": counter.label, "exact": counter.exact, "selected": [], "breakdown": [],
              "ending": None, "error": None, "mandatory": 0, "notes": []}
    if budget.get("error"):
        result["error"] = budget["error"]
        return result
    cap = budget["cap"]
    cast = effective_cast(snapshot, cast_ids)
    places = place_ids(snapshot, place_ids_)
    direction = (direction or "").strip()
    if not cast:
        result["error"] = "Select at least one character present in the scene."
        return result
    if not places:
        result["error"] = "Select at least one place for the scene."
        return result
    if not direction:
        result["error"] = "Write a direction for the next scene."
        return result

    story = snapshot["story"]
    mc = story.get("mc_id")
    first_person = story.get("pov") == "first" and mc in snapshot["characters"]

    pinned = pinned_notes(snapshot)
    note_sel: list = []  # triggered notes that fit, in priority order

    def count(events, ending, notes=None):
        ns = pinned + (note_sel if notes is None else notes)
        return counter.count(render(snapshot, cast, places, direction, events, ending, first_person, ns))

    mandatory = count([], None, [])
    result["mandatory"] = mandatory
    if mandatory > cap:
        result["error"] = (f"Required facts need {mandatory} units but only {cap} are available."
                           " Select fewer characters or places, shorten the direction, profiles or"
                           " pinned notes, or raise the budget.")
        result["used"] = mandatory
        return result

    # Order of the optional space: the ending passage (up to 30% of what is left after the
    # required facts) first, because it carries the very next sentence; then mentioned world
    # notes, whole or not at all; then ranked earlier events in whatever remains.
    scenes = snapshot["scenes"]
    latest = scenes[-1] if scenes else None
    remaining = cap - mandatory
    ending_text, represented = None, None
    if latest:
        ending_budget = int(remaining * ENDING_SHARE)
        sentences = split_sentences(latest["prose"])
        taken = []
        for s in reversed(sentences):
            candidate = " ".join([s] + taken)
            if count([], candidate, []) - mandatory <= ending_budget:
                taken.insert(0, s)
            else:
                break
        if taken:
            ending_text = " ".join(taken)
            result["ending"] = {"scene_id": latest["id"], "seq": latest["seq"], "kind": "prose",
                                "sentences": len(taken), "of": len(sentences)}
            represented = latest["id"]
        else:
            alt = f"(summary of S{latest['seq']}) {latest['summary']}"
            if count([], alt, []) <= cap:
                ending_text = alt
                result["ending"] = {"scene_id": latest["id"], "seq": latest["seq"], "kind": "summary"}
                represented = latest["id"]

    if ending_text and first_person and mc not in latest["cast"]:
        # The latest scene was a closed-door interlude: its ending is continuity, not memory.
        ending_text = f"{UNWITNESSED} {ending_text}"
        if count([], ending_text, []) > cap:
            ending_text, represented, result["ending"] = None, None, None
        else:
            result["ending"]["unwitnessed"] = True

    note_report = [{"id": n["id"], "title": n["title"], "included": True, "reason": "pinned"} for n in pinned]
    for n, why, _prio in triggered_notes(snapshot, cast, places, direction):
        if count([], ending_text, note_sel + [n]) <= cap:
            note_sel.append(n)
            note_report.append({"id": n["id"], "title": n["title"], "included": True, "reason": why})
        else:
            note_report.append({"id": n["id"], "title": n["title"], "included": False,
                                "reason": why + " (did not fit)"})
    result["notes"] = note_report
    latest_seq = latest["seq"] if latest else 0
    weights = {cid: max(1, snapshot["characters"][cid]["importance"]) for cid in cast}
    total_w = sum(weights.values())
    cast_set = set(cast)
    candidates, breakdown = [], []
    for sc in scenes:
        entry = {"scene_id": sc["id"], "seq": sc["seq"], "summary": sc["summary"]}
        if sc["id"] == represented:
            entry.update(included=True, reason="last passage" if result["ending"]["kind"] == "prose"
                         else "last passage (summary)", score=None)
            breakdown.append(entry)
            continue
        overlap = cast_set.intersection(sc["cast"])
        I = (sc["importance"] - 1) / 4
        C = sum(weights[c] for c in overlap) / total_w if total_w else 0.0
        E = place_match(snapshot, sc["places"], places)
        R = 1 / (1 + latest_seq - sc["seq"])
        score = WEIGHTS["I"] * I + WEIGHTS["C"] * C + WEIGHTS["E"] * E + WEIGHTS["R"] * R
        entry.update(I=round(I, 3), C=round(C, 3), E=E, R=round(R, 3), score=round(score, 4))
        unwitnessed = first_person and mc not in sc["cast"]
        entry["unwitnessed"] = unwitnessed
        major = story.get("major_min")
        if not overlap and not (major and sc["importance"] >= major):
            entry.update(included=False, reason="no selected character present")
            breakdown.append(entry)
            continue
        entry["major"] = not overlap
        candidates.append((score, sc, unwitnessed, entry))
        breakdown.append(entry)

    candidates.sort(key=lambda t: (-t[0], -t[1]["seq"]))
    chosen = []
    for score, sc, unwitnessed, entry in candidates:
        trial = chosen + [(sc, unwitnessed)]
        if count(trial, ending_text) <= cap:
            chosen = trial
            entry.update(included=True, reason=("major event (none of the present cast)" if entry.get("major")
                                                else "ranked event")
                         + (" (narrator did not witness)" if unwitnessed else ""))
        else:
            entry.update(included=False, reason="did not fit remaining space")

    text = render(snapshot, cast, places, direction, chosen, ending_text, first_person, pinned + note_sel)
    used = counter.count(text)
    breakdown.sort(key=lambda e: (e["score"] is None, -(e["score"] or 0), -e["seq"]))
    result.update(
        messages=[{"role": "user", "content": text}],
        text=text, used=used, selected=[sc["id"] for sc, _ in sorted(chosen, key=lambda t: t[0]["seq"])],
        breakdown=breakdown, cast=cast, places=places)
    return result


# ---------------------------------------------------------------------- duplicates
_STOP = {"the", "a", "an", "of", "and", "old", "young", "man", "woman", "girl", "boy", "who", "with"}


def _tokens(*texts):
    out = set()
    for t in texts:
        for w in re.findall(r"[a-zA-Z\u00c0-\uffff]{3,}", (t or "").casefold()):
            if w not in _STOP:
                out.add(w.rstrip("s") if len(w) > 4 else w)
    return out


def duplicate_candidates(name, role, characters, exclude_id=None) -> list[dict]:
    """Offline hints that a new or existing profile may be someone already known."""
    name_cf = " ".join((name or "").split()).casefold()
    new_tokens = _tokens(name, role)
    hits = []
    for c in characters:
        if c["id"] == exclude_id:
            continue
        reasons, score = [], 0.0
        names = [c["name"], *c.get("aliases", [])]
        for n in names:
            if n.casefold() == name_cf:
                reasons.append(f"same name or alias '{n}'")
                score = max(score, 1.0)
            elif name_cf:
                r = difflib.SequenceMatcher(None, name_cf, n.casefold()).ratio()
                if r >= 0.8:
                    reasons.append(f"similar name '{n}' ({r:.0%})")
                    score = max(score, r * 0.9)
        unnamed = not c.get("named", True) or c.get("tier") == "background"
        if unnamed:
            shared = new_tokens & _tokens(c["name"], c["role"], *c.get("aliases", []))
            if shared:
                label = "unnamed" if not c.get("named", True) else "background"
                reasons.append(f"{label} '{c['name']}' shares: {', '.join(sorted(shared))}")
                score = max(score, 0.7)
        if reasons:
            hits.append({"id": c["id"], "name": c["name"], "score": round(score, 2),
                         "reasons": reasons})
    hits.sort(key=lambda h: -h["score"])
    return hits


def all_duplicate_pairs(characters) -> list[dict]:
    pairs, seen = [], set()
    for c in characters:
        if c["status"] == "retired":
            continue
        for h in duplicate_candidates(c["name"], c["role"], characters, exclude_id=c["id"]):
            key = tuple(sorted((c["id"], h["id"])))
            if key in seen:
                continue
            seen.add(key)
            pairs.append({"a": c["id"], "a_name": c["name"], "b": h["id"], "b_name": h["name"],
                          "score": h["score"], "reasons": h["reasons"]})
    pairs.sort(key=lambda p: -p["score"])
    return pairs


# ---------------------------------------------------------------------- change helpers
def current_value(snapshot, change):
    """The current canonical value a change would replace (its 'before')."""
    k = change.get("kind")
    if k == "relationship":
        for r in snapshot["relationships"]:
            if r["src"] == change.get("src") and r["dst"] == change.get("dst"):
                return r["state"]
        return None
    if k == "character":
        c = snapshot["characters"].get(change.get("id"))
        return c.get(change.get("field")) if c else None
    if k == "environment":
        e = snapshot["environments"].get(change.get("id"))
        return e.get(change.get("field")) if e else None
    if k == "rename":
        table = snapshot["characters"] if change.get("entity", "character") == "character" \
            else snapshot["environments"]
        row = table.get(change.get("id"))
        return row["name"] if row else None
    if k == "note":
        n = snapshot.get("notes", {}).get(change.get("id"))
        return n.get(change.get("field")) if n else None
    return None


def change_target(change):
    k = change.get("kind")
    if k == "relationship":
        return ("relationship", change.get("src"), change.get("dst"))
    if k in ("character", "environment", "note"):
        return (k, change.get("id"), change.get("field"))
    if k == "rename":
        return ("rename", change.get("entity", "character"), change.get("id"))
    return None


def upsert_change(pending, change):
    """Add a change; a second change to the same target updates the first's 'after'."""
    target = change_target(change)
    if target is not None:
        for existing in pending:
            if change_target(existing) == target:
                existing["after"] = change.get("after")
                return pending
    pending.append(change)
    return pending


def describe_change(snapshot, ch) -> str:
    chars, envs = snapshot["characters"], snapshot["environments"]

    def cn(i):
        return chars[i]["name"] if isinstance(i, int) and i in chars else str(i)

    def en(i):
        return envs[i]["name"] if isinstance(i, int) and i in envs else str(i)

    k = ch.get("kind")
    if k == "relationship":
        return f"{cn(ch.get('src'))} -> {cn(ch.get('dst'))}: {ch.get('before') or '(no link)'} => " \
               f"{ch.get('after') or '(remove link)'}"
    if k == "character":
        return f"{cn(ch.get('id'))}.{ch.get('field')}: {ch.get('before')} => {ch.get('after')}"
    if k == "environment":
        return f"{en(ch.get('id'))}.{ch.get('field')}: {ch.get('before')} => {ch.get('after')}"
    if k == "rename":
        f = cn if ch.get("entity", "character") == "character" else en
        return f"Rename {f(ch.get('id'))} => {ch.get('after')} (keeps old name as alias)"
    if k == "alias":
        f = cn if ch.get("entity", "character") == "character" else en
        return f"Alias for {f(ch.get('id'))}: {ch.get('alias')}"
    if k == "merge":
        f = cn if ch.get("entity", "character") == "character" else en
        return f"Merge {f(ch.get('drop'))} into {f(ch.get('keep'))}" + \
               (f" as '{ch['name']}'" if ch.get("name") else "")
    if k == "new_character":
        return f"New character {ch.get('name')} ({ch.get('role') or 'no role'}, " \
               f"{ch.get('tier', 'supporting')}, importance {ch.get('importance', 3)})"
    if k == "new_environment":
        return f"New place {ch.get('name')}"
    if k == "note":
        n = snapshot.get("notes", {}).get(ch.get("id"))
        return f"Note '{n['title'] if n else ch.get('id')}'.{ch.get('field')}: {ch.get('before')} => {ch.get('after')}"
    if k == "new_note":
        return f"New world note '{ch.get('title')}' ({ch.get('note_kind', 'fact')}): {ch.get('body', '')[:80]}"
    return json.dumps(ch)


# ---------------------------------------------------------------------- suggestions
SUGGEST_INSTRUCTIONS = """You review a draft scene for a story editor. Reply with ONE JSON object and nothing else.
Schema:
{"summary": "one sentence describing what happens", "importance": 1-5, "changes": [ ... ]}
Allowed change objects (use existing #ids):
{"kind":"relationship","src":ID,"dst":ID,"after":"new state"}   one direction only; src feels about dst
{"kind":"character","id":ID,"field":"role|personality|state|importance|tier|status","after":VALUE}
  state is their condition right now (mood, injuries, what they carry); personality is stable.
  tier is main|supporting|background; status is active|absent|dead
{"kind":"new_note","title":"Short title","note_kind":"fact|object|promise|rule|group|event","body":"one or two sentences","triggers":"comma, separated, words"}
  for a lasting fact, object, oath or rule the story must remember
{"kind":"note","id":NOTE_ID,"field":"body|status","after":"value"}   status is active|archived
{"kind":"environment","id":ID,"field":"setting|tone|rule","after":"value"}
{"kind":"rename","entity":"character","id":ID,"after":"Revealed name"}
{"kind":"merge","entity":"character","keep":ID,"drop":ID}   only if two profiles are the same person
{"kind":"new_character","ref":"new1","name":"Name","role":"role","personality":"traits","importance":1-5,"tier":"supporting","named":true}
Rules: propose only changes the draft clearly shows. If someone in the draft is an existing profile
under another name (for example an unnamed "the bartender" who reveals her name), use rename or
merge, never new_character. Promote a character's importance or tier if the draft makes them central.
Return {"summary": "...", "importance": N, "changes": []} if nothing changed."""


def build_suggest_prompt(snapshot, cast_ids, place_ids_, draft, budget, counter=APPROX) -> dict:
    if budget.get("error"):
        return {"error": budget["error"]}
    cap = budget["cap"]
    draft = (draft or "").strip()
    if not draft:
        return {"error": "The draft is empty."}
    cast = effective_cast(snapshot, cast_ids)
    places = place_ids(snapshot, place_ids_)
    chars = snapshot["characters"]

    def char_line(c):
        return "#{} ".format(c["id"]) + _join(
            c["name"], c["role"], c["personality"], f"now: {c['state']}" if c.get("state") else "",
            f"importance {c['importance']}", c["tier"],
            c["status"], "unnamed" if not c.get("named") else "",
            ("aliases: " + ", ".join(c["aliases"])) if c.get("aliases") else "")

    others = [c for cid, c in chars.items() if cid not in cast and c["status"] != "retired"]
    others.sort(key=lambda c: (c.get("named", 1), TIER_ORDER.get(c["tier"], 3), -c["importance"]))

    def text_for(extra, extra_notes=()):
        lines = [SUGGEST_INSTRUCTIONS, "", "Characters present:"]
        lines += [char_line(chars[c]) for c in cast]
        if extra:
            lines += ["Other known characters:"] + [char_line(c) for c in extra]
        rels = [r for r in snapshot["relationships"] if r["src"] in cast or r["dst"] in cast]
        if rels:
            lines.append("Current relationships:")
            lines += [f"#{r['src']} {_name(snapshot, r['src'])} -> #{r['dst']} "
                      f"{_name(snapshot, r['dst'])}: {r['state']}" for r in rels]
        if places:
            lines.append("Places:")
            for e in places:
                env = snapshot["environments"][e]
                lines.append(f"#{e} " + _join(env["name"], env["setting"], env["tone"], env["rule"]))
        if extra_notes:
            lines.append("World notes:")
            lines += [f"#{n['id']} " + _join(n["title"], n["kind"], n["body"]) for n in extra_notes]
        lines += ["", "Draft scene:", draft]
        return "\n".join(lines)

    base = counter.count(text_for([]))
    if base > cap:
        return {"error": f"The draft and present cast need {base} units; only {cap} are available."}
    extra = []
    for c in others:
        if counter.count(text_for(extra + [c])) <= cap:
            extra.append(c)
    notes_in = []
    active_notes = sorted([n for n in snapshot.get("notes", {}).values() if n["status"] == "active"],
                          key=lambda n: (not n["pinned"], n["title"].casefold()))
    for n in active_notes:
        if counter.count(text_for(extra, notes_in + [n])) <= cap:
            notes_in.append(n)
    text = text_for(extra, notes_in)
    return {"error": None, "messages": [{"role": "user", "content": text}], "text": text,
            "used": counter.count(text), "cap": cap, "omitted_characters": len(others) - len(extra)}


def _extract_json(text):
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in the reply")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("unterminated JSON object")


def _short(v, limit=200):
    v = " ".join(str(v).split())
    return v[:limit]


def parse_suggestions(reply, snapshot) -> dict:
    """Strictly validate model output into editable, unapplied suggestions. Never executes it."""
    try:
        data = _extract_json(reply)
    except (ValueError, json.JSONDecodeError) as e:
        return {"error": f"The model's reply was not valid JSON ({e}). Enter changes manually."}
    if not isinstance(data, dict):
        return {"error": "The model's reply was not a JSON object."}
    chars, envs = snapshot["characters"], snapshot["environments"]
    notes, changes, refs = [], [], {}
    summary = _short(data.get("summary", ""), 300) if isinstance(data.get("summary"), str) else ""
    try:
        importance = int(data.get("importance"))
        importance = importance if 1 <= importance <= 5 else None
    except (TypeError, ValueError):
        importance = None

    by_name = {}
    for c in chars.values():
        for n in [c["name"], *c.get("aliases", [])]:
            by_name.setdefault(n.casefold(), c["id"])
    ref_by_name = {}

    def cid(v):
        if isinstance(v, str) and v in refs:
            return v
        if isinstance(v, str) and v.strip().casefold() in ref_by_name:
            return ref_by_name[v.strip().casefold()]
        try:
            n = int(str(v).strip().lstrip("#").split()[0])
            return n if n in chars else None
        except (TypeError, ValueError, IndexError):
            pass
        if isinstance(v, str):
            # Models often answer with a name ("Mira" or "#1 Mira"); resolve names and aliases.
            return by_name.get(v.strip().lstrip("#").strip().casefold())
        return None

    raw = data.get("changes") if isinstance(data.get("changes"), list) else []
    for i, ch in enumerate(raw[:30], 1):
        if not isinstance(ch, dict):
            notes.append(f"Ignored item {i}: not an object.")
            continue
        k = ch.get("kind")
        clean = None
        if k == "relationship":
            s, d = cid(ch.get("src")), cid(ch.get("dst"))
            after = ch.get("after")
            if s is None or d is None or s == d or not isinstance(after, str) or not after.strip():
                notes.append(f"Ignored relationship {i}: unknown or identical characters.")
                continue
            clean = {"kind": k, "src": s, "dst": d, "after": _short(after)}
        elif k == "character":
            c, f = cid(ch.get("id")), ch.get("field")
            if c is None or isinstance(c, str) or f not in ("role", "personality", "state", "importance",
                                                            "tier", "status"):
                notes.append(f"Ignored character change {i}: unknown character or field.")
                continue
            after = ch.get("after")
            if f == "importance":
                try:
                    after = int(after)
                    assert 1 <= after <= 5
                except (TypeError, ValueError, AssertionError):
                    notes.append(f"Ignored change {i}: importance must be 1-5.")
                    continue
            elif f == "tier" and after not in TIER_ORDER:
                notes.append(f"Ignored change {i}: invalid tier.")
                continue
            elif f == "status" and after not in ("active", "absent", "dead"):
                notes.append(f"Ignored change {i}: invalid status.")
                continue
            elif f in ("role", "personality", "state"):
                if not isinstance(after, str):
                    continue
                after = _short(after)
            clean = {"kind": k, "id": c, "field": f, "after": after}
        elif k == "environment":
            try:
                e = int(str(ch.get("id")).lstrip("#"))
            except (TypeError, ValueError):
                e = None
            f = ch.get("field")
            if e not in envs or f not in ("setting", "tone", "rule") or not isinstance(ch.get("after"), str):
                notes.append(f"Ignored place change {i}: unknown place or field.")
                continue
            clean = {"kind": k, "id": e, "field": f, "after": _short(ch["after"])}
        elif k == "rename":
            c = cid(ch.get("id"))
            new = ch.get("after")
            if c is None or isinstance(c, str) or not isinstance(new, str) or not new.strip():
                notes.append(f"Ignored rename {i}: unknown character.")
                continue
            new = _short(new, 80)
            taken = [x for x in chars.values() if x["name"].casefold() == new.casefold() and x["id"] != c]
            if taken:
                clean = {"kind": "merge", "entity": "character", "keep": c, "drop": taken[0]["id"],
                         "name": new}
                notes.append(f"Rename to '{new}' collides with #{taken[0]['id']}; suggested a merge instead.")
            else:
                clean = {"kind": "rename", "entity": "character", "id": c, "after": new, "keep_alias": True}
        elif k == "merge":
            a, b = cid(ch.get("keep")), cid(ch.get("drop"))
            if a is None or b is None or a == b or isinstance(a, str) or isinstance(b, str):
                notes.append(f"Ignored merge {i}: needs two different existing characters.")
                continue
            clean = {"kind": "merge", "entity": "character", "keep": a, "drop": b}
        elif k == "new_character":
            name = ch.get("name")
            if not isinstance(name, str) or not name.strip():
                notes.append(f"Ignored new character {i}: no name.")
                continue
            name = _short(name, 80)
            hints = duplicate_candidates(name, str(ch.get("role") or ""), list(chars.values()))
            if hints and hints[0]["score"] >= 1.0:
                notes.append(f"'{name}' already exists as #{hints[0]['id']}; not creating a duplicate.")
                continue
            ref = f"new{len(refs) + 1}"
            refs[ref] = name
            ref_by_name[name.casefold()] = ref
            if isinstance(ch.get("ref"), str) and ch["ref"].strip():
                ref_by_name[ch["ref"].strip().casefold()] = ref  # the model's own ref label
            try:
                imp = int(ch.get("importance", 3))
                imp = imp if 1 <= imp <= 5 else 3
            except (TypeError, ValueError):
                imp = 3
            tier = ch.get("tier") if ch.get("tier") in TIER_ORDER else "supporting"
            clean = {"kind": "new_character", "ref": ref, "name": name,
                     "role": _short(ch.get("role") or ""), "personality": _short(ch.get("personality") or ""),
                     "importance": imp, "tier": tier, "named": bool(ch.get("named", True))}
            if hints:
                notes.append(f"'{name}' may be an existing profile: " + "; ".join(
                    f"#{h['id']} {h['name']} ({', '.join(h['reasons'])})" for h in hints[:3]) +
                    ". Consider rename/merge instead.")
        elif k == "new_note":
            title, body = ch.get("title"), ch.get("body")
            if not isinstance(title, str) or not title.strip() or not isinstance(body, str):
                notes.append(f"Ignored note {i}: needs a title and body.")
                continue
            title = _short(title, 80)
            existing = [n for n in snapshot.get("notes", {}).values() if n["title"].casefold() == title.casefold()]
            if existing:
                n = existing[0]
                if not _eq(n["body"], body):
                    upsert_change(changes, {"kind": "note", "id": n["id"], "field": "body",
                                            "before": n["body"], "after": _short(body, 400)})
                continue
            nk = ch.get("note_kind") if ch.get("note_kind") in ("fact", "object", "promise", "rule", "group",
                                                                "event") else "fact"
            clean = {"kind": "new_note", "title": title, "note_kind": nk, "body": _short(body, 400),
                     "triggers": _short(ch.get("triggers") or "", 200) if isinstance(ch.get("triggers"), str) else ""}
        elif k == "note":
            try:
                nid = int(str(ch.get("id")).lstrip("#"))
            except (TypeError, ValueError):
                nid = None
            f = ch.get("field")
            if nid not in snapshot.get("notes", {}) or f not in ("body", "status") or not isinstance(ch.get("after"), str):
                notes.append(f"Ignored note change {i}: unknown note or field.")
                continue
            if f == "status" and ch["after"] not in ("active", "archived"):
                continue
            clean = {"kind": "note", "id": nid, "field": f, "after": _short(ch["after"], 400)}
        else:
            notes.append(f"Ignored item {i}: unsupported kind '{k}'.")
            continue
        if clean["kind"] in ("relationship", "character", "environment", "rename", "note"):
            if any(isinstance(clean.get(x), str) and clean.get(x) in refs for x in ("src", "dst", "id")):
                clean["before"] = None
            else:
                clean["before"] = current_value(snapshot, clean)
            if clean["kind"] != "rename" and _eq(clean["before"], clean["after"]):
                continue
        upsert_change(changes, clean)
    changes = _reconcile_identities(changes, notes, snapshot)
    # A background extra whose importance is raised to 3+ is promoted in the hierarchy too.
    for ch in list(changes):
        if ch["kind"] == "character" and ch["field"] == "importance" and isinstance(ch["after"], int) \
                and ch["after"] >= 3 and ch["id"] in chars and chars[ch["id"]]["tier"] == "background" \
                and not any(c["kind"] == "character" and c["id"] == ch["id"] and c["field"] == "tier"
                            for c in changes):
            changes.append({"kind": "character", "id": ch["id"], "field": "tier", "before": "background",
                            "after": "main" if ch["after"] == 5 else "supporting"})
            notes.append(f"Promoted {chars[ch['id']]['name']} out of the background tier.")
    return {"error": None, "summary": summary, "importance": importance, "changes": changes,
            "notes": notes}


_REVEAL = re.compile(
    r"(?:\bsigned(?: as)?|\bnamed|\bcalled|\bname is|\bname was|\bname's|\bI am|\bI'm|\bI’m|"
    r"introduc(?:ed|es) (?:herself|himself|themselves|myself) as)\s+[\"“']?([A-Z\u00C0-\u024F\u4e00-\u9fff][\w'’\-]+"
    r"(?:\s+[A-Z\u00C0-\u024F][\w'’\-]+)?)")
_NOT_NAMES = {"The", "A", "An", "He", "She", "They", "It", "We", "You", "Me", "Him", "Her", "Them", "Here", "There",
              "Sir", "Madam", "Miss", "Mister", "Nobody", "Someone", "Anyone"}


def name_reveal_hints(snapshot, cast_ids, draft, existing_changes=()):
    """Offline check: does the draft reveal the name of an unnamed person who is present?

    Looks for cues such as "signed Orren", "my name is Elya" or "called Rhee". A name already used
    by anyone (name or alias) is ignored. With exactly one unnamed person present, a rename is
    proposed for the writer to approve; with several, a note lists them. Never applied directly.
    """
    chars = snapshot["characters"]
    known = {norm_name for c in chars.values() for norm_name in [c["name"].casefold(), *[a.casefold() for a in c.get("aliases", [])]]}
    present_unnamed = [chars[c] for c in effective_cast(snapshot, cast_ids) if not chars[c].get("named", True)]
    renamed_ids = {c.get("id") for c in existing_changes if c.get("kind") == "rename"}
    found = []
    for m in _REVEAL.finditer(draft or ""):
        name = re.sub(r"['’]s$", "", m.group(1).strip("'’\"”"))  # "Finn's name" -> Finn
        first = name.split()[0]
        if first in _NOT_NAMES or name.casefold() in known or any(name.casefold() == f.casefold() for f in found):
            continue
        found.append(name)
    changes, notes = [], []
    for name in found[:3]:
        if len(present_unnamed) == 1 and present_unnamed[0]["id"] not in renamed_ids:
            who = present_unnamed[0]
            changes.append({"kind": "rename", "entity": "character", "id": who["id"], "before": who["name"],
                            "after": name, "keep_alias": True})
            notes.append(f"Offline check: the draft reveals the name '{name}' and {who['name']} is the only unnamed"
                         f" person present, so a rename is proposed. Remove it if they are someone else.")
            renamed_ids.add(who["id"])
        elif present_unnamed:
            notes.append(f"Offline check: the draft reveals the name '{name}'. It may belong to one of: "
                         + ", ".join(c["name"] for c in present_unnamed) + ". Use Rename if so.")
    return changes, notes


def _reconcile_identities(changes, notes, snapshot):
    """A rename/merge of an existing profile wins over a new profile with the same name.

    Models often propose both "new character Elya" and "rename the bartender to Elya".
    Keeping both would create a duplicate, so the new profile is dropped and anything
    that referred to it is pointed at the renamed profile.
    """
    renamed = {}
    for ch in changes:
        if ch["kind"] == "rename" and ch.get("entity", "character") == "character":
            renamed[str(ch["after"]).casefold()] = ch["id"]
        elif ch["kind"] == "merge" and ch.get("name"):
            renamed[str(ch["name"]).casefold()] = ch["keep"]
    if not renamed:
        return changes
    ref_map, out, extra = {}, [], []
    chars = snapshot["characters"]
    for ch in changes:
        if ch["kind"] == "new_character" and ch["name"].casefold() in renamed:
            target = renamed[ch["name"].casefold()]
            ref_map[ch["ref"]] = target
            # Keep details the model gave for the "new" person if the profile lacks them.
            for f in ("role", "personality"):
                cur = chars.get(target, {}).get(f)
                if ch.get(f) and not cur and not any(c["kind"] == "character" and c.get("id") == target
                                                     and c.get("field") == f for c in changes):
                    extra.append({"kind": "character", "id": target, "field": f, "before": cur or "",
                                  "after": ch[f]})
            notes.append(f"Dropped new profile '{ch['name']}': it is the renamed existing character"
                         f" #{renamed[ch['name'].casefold()]}.")
            continue
        out.append(ch)
    out += extra
    for ch in out:
        for k in ("src", "dst", "id"):
            if ch.get(k) in ref_map:
                ch[k] = ref_map[ch[k]]
        if ch["kind"] == "relationship" and ch["src"] == ch["dst"]:
            ch["drop_me"] = True
    return [c for c in out if not c.pop("drop_me", False)]


def _eq(a, b):
    return str(a or "").strip().casefold() == str(b or "").strip().casefold()

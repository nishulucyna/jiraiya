import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, connectBackend } from "./api";
import { Choice, Field, useModals, useToasts } from "./ui";
import { ConnectionModal, Desk, Drawer, Rail, TopBar } from "./views";

export type Conn = Record<string, any>;
const opt = (items: any[], label = (x: any) => `#${x.id} ${x.name}`) =>
  items.map((x) => ({ value: String(x.id), label: label(x) }));
const TIERS = ["main", "supporting", "background"];
const TIER_RANK: Record<string, number> = { main: 0, supporting: 1, background: 2 };

function changeTarget(c: any): string | null {
  if (c.kind === "relationship") return `r:${c.src}:${c.dst}`;
  if (["character", "environment", "note"].includes(c.kind)) return `${c.kind}:${c.id}:${c.field}`;
  if (c.kind === "rename") return `rename:${c.entity || "character"}:${c.id}`;
  return null;
}
function upsert(list: any[], c: any) {
  const t = changeTarget(c);
  if (t) {
    const i = list.findIndex((x) => changeTarget(x) === t);
    if (i >= 0) { const copy = [...list]; copy[i] = { ...copy[i], after: c.after }; return copy; }
  }
  return [...list, c];
}
const hostOf = (url: string) => { try { return new URL(url).host; } catch { return ""; } };

export default function App() {
  const modals = useModals();
  const { toast, view: toastView } = useToasts();
  const [ready, setReady] = useState<"wait" | "ok" | string>("wait");
  const [boot, setBoot] = useState<any>(null);
  const [state, setState] = useState<any>(null);
  const [stories, setStories] = useState<any[]>([]);
  const [settings, setSettings] = useState<any>(null);
  const [mode, setMode] = useState<"local" | "api">("local");
  const [apiKey, setApiKey] = useState("");
  const [models, setModels] = useState<{ local: string[]; api: string[] }>({ local: [], api: [] });
  const [localStatus, setLocalStatus] = useState<"unknown" | "ok" | "down">("unknown");

  const [cast, setCast] = useState<number[]>([]);
  const [places, setPlaces] = useState<number[]>([]);
  const [direction, setDirection] = useState("");
  const [prose, setProse] = useState("");
  const [summary, setSummary] = useState("");
  const [importance, setImportance] = useState(3);
  const [changes, setChanges] = useState<any[]>([]);
  const [descriptions, setDescriptions] = useState<string[]>([]);
  const [notes, setNotes] = useState<string[]>([]);

  const [compiled, setCompiled] = useState<any>(null);
  const [pending, setPending] = useState<any>(null);
  const [lastReply, setLastReply] = useState<any>(null);
  const [hardware, setHardware] = useState<any>(null);
  const [panels, setPanels] = useState({ rail: true, drawer: true, focus: false });
  const [tab, setTab] = useState("memory");
  const [flash, setFlash] = useState<number | null>(null);
  const [inspect, setInspect] = useState<any>(null);

  const draftRev = useRef(0);
  const reqSeq = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const confirmedHosts = useRef<Set<string>>(new Set());
  const loading = useRef(false);
  const apiHost = useRef("");

  const cfg = settings ? settings[mode] : null;
  const conn: Conn = useMemo(() => (cfg ? { ...cfg, mode, ...(mode === "api" ? { key: apiKey } : {}) } : {}),
    [cfg, mode, apiKey]);

  // ------------------------------------------------------------------ boot
  useEffect(() => {
    (async () => {
      try {
        await connectBackend();
        const b = await api("boot");
        setBoot(b);
        setSettings(b.settings);
        setStories(b.stories);
        document.documentElement.dataset.theme = b.settings.theme || "dark";
        apiHost.current = hostOf(b.settings.api.url);
        if (b.state) loadState(b.state, true);
        setReady("ok");
      } catch (e: any) {
        setReady(e?.message || String(e));
      }
    })();
  }, []);

  const loadState = useCallback((s: any, withDraft: boolean) => {
    setState(s);
    if (withDraft) {
      loading.current = true;
      const d = s.draft;
      setCast(d.cast); setPlaces(d.places); setDirection(d.direction); setProse(d.prose);
      setSummary(d.summary); setImportance(d.importance || 3); setChanges(d.changes);
      setDescriptions(s.draft_descriptions || []); setNotes([]);
      draftRev.current++;
      setTimeout(() => { loading.current = false; }, 0);
    }
  }, []);

  const refreshStories = useCallback(async () => {
    try { setStories((await api("stories")).stories); } catch { /* ignore */ }
  }, []);

  // ------------------------------------------------------------------ settings
  const saveSettings = useCallback((next: any) => {
    setSettings(next);
    const clean = JSON.parse(JSON.stringify(next));
    delete clean.api.key; // never persisted
    api("settings", { settings: clean }).catch(() => {});
  }, []);
  const setCfg = useCallback((patch: Record<string, any>, which: "local" | "api" = mode) => {
    if (!settings) return;
    const next = { ...settings, [which]: { ...settings[which], ...patch } };
    if (which === "api" && patch.url !== undefined) {
      const h = hostOf(patch.url);
      if (h !== apiHost.current) {
        if (apiKey) toast("API host changed: the key was cleared. Re-enter it for the new host.", "warn");
        setApiKey("");
        apiHost.current = h;
      }
    }
    saveSettings(next);
  }, [settings, mode, apiKey, saveSettings, toast]);

  const switchMode = (m: "local" | "api") => {
    if (m === mode) return;
    if (pending) cancel(true);
    if (m === "local") setApiKey(""); // leaving API mode clears the hosted key
    setMode(m);
    setLastReply(null);
  };
  const setTheme = (t: string) => {
    document.documentElement.dataset.theme = t;
    saveSettings({ ...settings, theme: t });
  };

  // ------------------------------------------------------------------ models & hardware
  const refreshModels = useCallback(async (quiet = false) => {
    if (!settings) return;
    if (mode === "api") {
      const host = hostOf(conn.url);
      if (!(await confirmHost(host, true))) return;
    }
    try {
      const r = await api("models", { conn });
      setModels((m) => ({ ...m, [mode]: r.models }));
      if (mode === "local") {
        setLocalStatus("ok");
        if (!settings.local.model && r.models.length) setCfg({ model: r.models[0] }, "local");
      }
      if (!quiet) toast(`${r.models.length} model(s) found${r.models.length ? ": " + r.models.slice(0, 5).join(", ") : ""}.`);
    } catch (e: any) {
      if (mode === "local") setLocalStatus("down");
      if (!quiet) toast(`${e.message} ${e.action || ""}`, "error", 7000);
    }
  }, [settings, mode, conn]);

  useEffect(() => { if (ready === "ok" && mode === "local") refreshModels(true); }, [ready, mode, settings?.local?.url, settings?.local?.runner]);

  const refreshHardware = useCallback(async () => {
    if (!settings) return;
    try { setHardware(await api("hardware", { conn: { ...settings.local, mode: "local" } })); } catch { /* optional */ }
  }, [settings]);
  useEffect(() => { if (ready === "ok") refreshHardware(); }, [ready]);

  // ------------------------------------------------------------------ compile & autosave
  useEffect(() => {
    if (!state || !settings) { setCompiled(null); return; }
    const t = setTimeout(async () => {
      try { setCompiled(await api("compile", { cast, places, direction, conn })); } catch (e: any) {
        setCompiled({ error: e.message });
      }
    }, 250);
    return () => clearTimeout(t);
  }, [state, cast, places, direction, conn]);

  useEffect(() => {
    if (!state || loading.current) return;
    const t = setTimeout(async () => {
      try {
        const r = await api("draft", { direction, cast, places, prose, summary, importance, changes });
        setDescriptions(r.descriptions);
      } catch { toast("Autosave failed; your text is still in the editor.", "error"); }
    }, 600);
    return () => clearTimeout(t);
  }, [direction, cast, places, prose, summary, importance, changes]);

  const draftPayload = () => ({ direction, cast, places, prose, summary, importance, changes });

  // ------------------------------------------------------------------ stories
  const openStory = async (path: string) => {
    if (state && path === state.path) return;
    if (pending) cancel(true);
    try { loadState(await api("story/open", { path }), true); refreshStories(); } catch (e: any) { toast(e.message, "error"); }
  };
  const openExample = async () => {
    try { loadState(await api("story/example"), true); refreshStories(); toast("Example story created in your story folder."); }
    catch (e: any) { toast(e.message, "error"); }
  };
  const newStory = async () => {
    const labels = boot.pov_labels;
    const v = await modals.form({
      title: "New story", subtitle: "Unnamed people can start as e.g. “the bartender” and be renamed when revealed.",
      fields: [
        { key: "title", label: "Title", placeholder: "e.g. The Drowned Bell" },
        { key: "premise", label: "Premise", kind: "textarea", rows: 2 },
        { key: "style", label: "Style", half: true, placeholder: "Close, atmospheric prose" },
        { key: "pov", label: "Narration", kind: "select", half: true, options: Object.keys(labels).map((k) => ({ value: k, label: labels[k] })) },
        { key: "characters", label: "Characters — one per line: Name | role | personality | importance", kind: "textarea", rows: 4 },
        { key: "places", label: "Places — one per line: Name | setting | tone | rule", kind: "textarea", rows: 3 },
      ],
      initial: { pov: "third_limited" }, submitLabel: "Create story",
      validate: (x) => (x.title.trim() ? null : "Give the story a title."),
    });
    if (!v) return;
    try { loadState(await api("story/new", v), true); refreshStories(); setTab("story"); }
    catch (e: any) { toast(e.message, "error"); }
  };

  // ------------------------------------------------------------------ change routing
  // Pending changes wait for Accept scene; immediate ones are applied now. Returns the new
  // story state for immediate changes, true for pending ones, null on failure.
  const route = async (list: any[], pendingChange: boolean): Promise<any> => {
    if (!list.length) return true;
    if (pendingChange) {
      let next = changes;
      for (const c of list) {
        const t = changeTarget(c);
        const prev = t ? next.find((x) => changeTarget(x) === t) : null;
        if (prev) toast(`This scene already changes that value (to “${prev.after ?? "nothing"}”). Replaced it with “${c.after ?? "nothing"}”: one value per field per scene.`, "warn", 8000);
        next = upsert(next, c);
      }
      setChanges(next);
      setTab("changes");
      return true;
    }
    try {
      const r = await api("apply", { changes: list, draft: draftPayload() });
      loadState(r, true);
      if (r.errors?.length) { toast(r.errors[0], "error", 7000); return null; }
      return r;
    } catch (e: any) { toast(e.message, "error", 7000); return null; }
  };

  const chars = state ? state.characters : [];
  const envs = state ? state.environments : [];
  const charById = useMemo(() => Object.fromEntries(chars.map((c: any) => [c.id, c])), [chars]);
  const envById = useMemo(() => Object.fromEntries(envs.map((e: any) => [e.id, e])), [envs]);
  const recordField = (dflt = false): Field => ({ key: "pending", kind: "checkbox", label: "Record as a story change with the next accepted scene",
    help: "Unticked: correct the profile now.", ...(dflt ? {} : {}) });

  const dlgRelationship = async (src?: number, dst?: number, pendingOnly = false) => {
    const rels: Record<string, string> = Object.fromEntries(state.relationships.map((r: any) => [`${r.src}:${r.dst}`, r.state]));
    const live = chars.filter((c: any) => c.status !== "retired");
    const v = await modals.form({
      title: "Relationship", subtitle: "One direction only: how the first person feels about the second.",
      fields: [
        { key: "src", label: "Who feels", kind: "select", half: true, options: [{ value: "", label: "Choose…" }, ...opt(live)] },
        { key: "dst", label: "Towards", kind: "select", half: true, options: [{ value: "", label: "Choose…" }, ...opt(live)] },
        { key: "now", kind: "info", dynamic: (x) => x.src && x.dst && x.src !== x.dst ?
          `Now: ${rels[`${x.src}:${x.dst}`] || "(no link)"}\nReverse (left unchanged): ${rels[`${x.dst}:${x.src}`] || "(no link)"}` : "" },
        { key: "after", label: "New state (blank removes the link)", placeholder: "e.g. trusts warily" },
        ...(pendingOnly ? [] : [recordField()]),
      ],
      initial: { src: src ? String(src) : "", dst: dst ? String(dst) : "" },
      validate: (x) => (x.src && x.dst && x.src !== x.dst ? null : "Choose two different characters."),
    });
    if (!v) return;
    const before = rels[`${v.src}:${v.dst}`] ?? null;
    const after = v.after.trim() || null;
    if ((before || null) === after) return;
    await route([{ kind: "relationship", src: +v.src, dst: +v.dst, before, after }], pendingOnly || v.pending);
  };

  const dlgCharacter = async (cid?: number, pendingOnly = false) => {
    const list = chars;
    const c0 = cid ? charById[cid] : list[0];
    if (!c0) return;
    const fill = (id: string) => { const c = charById[+id]; return c ? { role: c.role, personality: c.personality, state: c.state,
      importance: String(c.importance), tier: c.tier, status: c.status } : {}; };
    const v = await modals.form({
      title: "Character profile", subtitle: "Personality is who they always are; current state is how the last scene left them.",
      fields: [
        { key: "who", label: "Character", kind: "select", options: opt(list) },
        { key: "role", label: "Role", half: true }, { key: "importance", label: "Importance (1–5)", kind: "select", half: true,
          options: ["1", "2", "3", "4", "5"].map((x) => ({ value: x, label: x })) },
        { key: "personality", label: "Personality (stable core)", kind: "textarea", rows: 2 },
        { key: "state", label: "Current state", kind: "textarea", rows: 2, placeholder: "Soaked, exhausted, carrying the registry…" },
        { key: "tier", label: "Tier", kind: "select", half: true, options: TIERS.map((t) => ({ value: t, label: t })) },
        { key: "status", label: "Status", kind: "select", half: true, options: boot.char_statuses.map((t: string) => ({ value: t, label: t })) },
        ...(pendingOnly ? [] : [recordField()]),
      ],
      initial: { who: String(c0.id), ...fill(String(c0.id)) },
      onChange: (n, p) => (n.who !== p.who ? fill(n.who) : undefined),
    });
    if (!v) return;
    const c = charById[+v.who];
    const out: any[] = [];
    for (const k of ["role", "personality", "state", "importance", "tier", "status"]) {
      const after = k === "importance" ? +v[k] : v[k];
      if (String(c[k]) !== String(after)) out.push({ kind: "character", id: c.id, field: k, before: c[k], after });
    }
    await route(out, pendingOnly || v.pending);
  };

  const dlgPlace = async (eid?: number, pendingOnly = false) => {
    const e0 = eid ? envById[eid] : envs[0];
    if (!e0) return;
    const tops = envs.filter((e: any) => e.parent_id == null);
    const fill = (id: string) => { const e = envById[+id]; return e ? { setting: e.setting, tone: e.tone, rule: e.rule,
      status: e.status, parent: e.parent_id ? String(e.parent_id) : "" } : {}; };
    const v = await modals.form({
      title: "Place", fields: [
        { key: "which", label: "Place", kind: "select", options: opt(envs) },
        { key: "setting", label: "Setting", kind: "textarea", rows: 2 },
        { key: "tone", label: "Tone", half: true }, { key: "rule", label: "World rule", half: true },
        { key: "parent", label: "Inside (parent area)", kind: "select", half: true,
          options: [{ value: "", label: "(none)" }, ...opt(tops)] },
        { key: "status", label: "Status", kind: "select", half: true, options: [{ value: "active", label: "active" }, { value: "retired", label: "retired" }] },
        ...(pendingOnly ? [] : [recordField()]),
      ],
      initial: { which: String(e0.id), ...fill(String(e0.id)) },
      onChange: (n, p) => (n.which !== p.which ? fill(n.which) : undefined),
    });
    if (!v) return;
    const e = envById[+v.which];
    const out: any[] = [];
    for (const k of ["setting", "tone", "rule", "status"]) if (String(e[k]) !== v[k]) out.push({ kind: "environment", id: e.id, field: k, before: e[k], after: v[k] });
    const np = v.parent ? +v.parent : null;
    if (np !== (e.parent_id ?? null)) out.push({ kind: "environment", id: e.id, field: "parent_id", before: e.parent_id, after: np });
    await route(out, pendingOnly || v.pending);
  };

  const dlgRename = async (entity: "character" | "environment", iid?: number, pendingOnly = false) => {
    const table = entity === "character" ? chars : envs;
    const byId = entity === "character" ? charById : envById;
    const what = entity === "character" ? "character" : "place";
    const v = await modals.form({
      title: `Rename ${what}`, subtitle: "For a revealed name: the profile keeps its scenes and relationships, and the old name stays as an alias.",
      fields: [
        { key: "who", label: what[0].toUpperCase() + what.slice(1), kind: "select", options: opt(table) },
        { key: "name", label: "New or revealed name" },
        { key: "alias", kind: "checkbox", label: "Keep the old name as an alias (so earlier scenes still match)" },
        ...(entity === "character" ? [{ key: "promote", label: "Promote importance to", kind: "select" as const,
          options: [{ value: "", label: "(unchanged)" }, ...["1", "2", "3", "4", "5"].map((x) => ({ value: x, label: x }))] }] : []),
        ...(pendingOnly ? [] : [{ ...recordField(), help: "Ticked: the name is revealed in this scene." }]),
      ],
      initial: { who: String(iid || table[0]?.id), alias: true, pending: entity === "character" },
      validate: (x) => (x.name.trim() ? null : "Enter the new name."),
    });
    if (!v) return;
    const tid = +v.who; const name = v.name.trim().replace(/\s+/g, " ");
    const clash = table.find((x: any) => x.name.toLowerCase() === name.toLowerCase() && x.id !== tid
      && !(entity === "character" && x.status === "retired"));
    if (clash) {
      if (await modals.confirm("Name already used", `#${clash.id} is already called ${name}. If they are the same ${what}, merge the two profiles instead.`, "Merge them"))
        await dlgMerge(entity, tid, clash.id, name);
      return;
    }
    const cur = byId[tid];
    const out: any[] = [{ kind: "rename", entity, id: tid, before: cur.name, after: name, keep_alias: !!v.alias }];
    if (entity === "character" && v.promote && +v.promote !== cur.importance) {
      out.push({ kind: "character", id: tid, field: "importance", before: cur.importance, after: +v.promote });
      if (cur.tier === "background" && +v.promote >= 3) out.push({ kind: "character", id: tid, field: "tier", before: "background", after: +v.promote === 5 ? "main" : "supporting" });
    }
    await route(out, pendingOnly || v.pending);
  };

  const dlgNewCharacter = async (pendingOnly = false) => {
    const v = await modals.form({
      title: pendingOnly ? "New character in this scene" : "New character",
      fields: [
        { key: "name", label: "Name or description", placeholder: "Elya — or “the bartender”" },
        { key: "named", kind: "checkbox", label: "This is their real name (untick for a description like “the bartender”)" },
        { key: "role", label: "Role", half: true }, { key: "importance", label: "Importance", kind: "select", half: true, options: ["1", "2", "3", "4", "5"].map((x) => ({ value: x, label: x })) },
        { key: "personality", label: "Personality" }, { key: "state", label: "Current state" },
        { key: "tier", label: "Tier", kind: "select", options: TIERS.map((t) => ({ value: t, label: t })) },
        { key: "in_scene", kind: "checkbox", label: "Present in the current scene" },
      ],
      initial: { named: true, importance: "3", tier: "supporting", in_scene: true }, submitLabel: "Add",
      validate: (x) => (x.name.trim() ? null : "Enter a name or description."),
    });
    if (!v) return;
    const { candidates } = await api("duplicates", { name: v.name, role: v.role });
    const pendingDup = changes.find((c) => c.kind === "new_character" && c.name?.toLowerCase() === v.name.toLowerCase());
    if (candidates.length || pendingDup) {
      const top = candidates[0];
      const choices: Choice[] = [];
      if (top) choices.push({ key: "same", label: `It's ${top.name}: update that profile`, primary: true });
      choices.push({ key: "new", label: "A different person" }, { key: "cancel", label: "Cancel" });
      const detail = [...candidates.slice(0, 5).map((h: any) => `#${h.id} ${h.name}: ${h.reasons.join("; ")}`),
        ...(pendingDup ? [`${pendingDup.name}: already added to this scene's changes`] : [])].join("\n");
      const pick = await modals.choose("Possible duplicate", `“${v.name}” may already exist.`, choices, detail);
      if (!pick || pick === "cancel") return;
      if (pick === "same") return revealIdentity(top.id, v, pendingOnly);
    }
    if (chars.some((c: any) => c.status !== "retired" && c.name.toLowerCase() === v.name.trim().toLowerCase())) {
      toast("That exact name is taken by someone active. Use Rename or Merge.", "error"); return;
    }
    const change: any = { kind: "new_character", name: v.name.trim(), role: v.role, personality: v.personality, state: v.state,
      importance: +v.importance, tier: v.tier, named: !!v.named };
    if (pendingOnly) {
      const refs = new Set(changes.map((c) => c.ref)); let n = 1; while (refs.has(`new${n}`)) n++;
      await route([{ ...change, ref: `new${n}`, in_scene: !!v.in_scene }], true);
    } else {
      const res = await route([change], false);
      const c = res?.characters?.find((x: any) => x.name.toLowerCase() === change.name.toLowerCase());
      if (c) {
        if (v.in_scene) setCast((cs) => (cs.includes(c.id) ? cs : [...cs, c.id]));
        setInspect({ type: "character", id: c.id });
      }
    }
  };

  const revealIdentity = async (cid: number, v: any, pendingOnly: boolean) => {
    const c = charById[cid];
    const out: any[] = [];
    if (v.named && v.name.trim().toLowerCase() !== c.name.toLowerCase())
      out.push({ kind: "rename", entity: "character", id: cid, before: c.name, after: v.name.trim(), keep_alias: true });
    for (const k of ["role", "personality", "state"]) if (v[k] && v[k] !== c[k]) out.push({ kind: "character", id: cid, field: k, before: c[k], after: v[k] });
    if (+v.importance > c.importance) out.push({ kind: "character", id: cid, field: "importance", before: c.importance, after: +v.importance });
    if (TIER_RANK[v.tier] < TIER_RANK[c.tier]) out.push({ kind: "character", id: cid, field: "tier", before: c.tier, after: v.tier });
    await route(out, pendingOnly);
    if (v.in_scene) setCast((cs) => (cs.includes(cid) ? cs : [...cs, cid]));
  };

  const dlgNewPlace = async (pendingOnly = false) => {
    const tops = envs.filter((e: any) => e.parent_id == null);
    const v = await modals.form({
      title: "New place", fields: [
        { key: "name", label: "Name" }, { key: "setting", label: "Setting", kind: "textarea", rows: 2 },
        { key: "tone", label: "Tone", half: true }, { key: "rule", label: "World rule", half: true },
        { key: "parent", label: "Inside (parent area)", kind: "select", options: [{ value: "", label: "(none)" }, ...opt(tops)] },
        { key: "in_scene", kind: "checkbox", label: "The current scene takes place here" },
      ], initial: { in_scene: pendingOnly }, submitLabel: "Add",
      validate: (x) => (x.name.trim() ? null : "Enter a name."),
    });
    if (!v) return;
    const clash = envs.find((e: any) => e.name.toLowerCase() === v.name.trim().toLowerCase() || e.aliases.some((a: string) => a.toLowerCase() === v.name.trim().toLowerCase()));
    if (clash) { toast(`${clash.name} already uses that name or alias. Rename or merge instead.`, "error"); return; }
    const change: any = { kind: "new_environment", name: v.name.trim(), setting: v.setting, tone: v.tone, rule: v.rule, parent_id: v.parent ? +v.parent : null };
    if (pendingOnly) await route([{ ...change, ref: `newplace${1 + changes.filter((c) => c.kind === "new_environment").length}`, in_scene: !!v.in_scene }], true);
    else {
      const res = await route([change], false);
      const e = res?.environments?.find((x: any) => x.name.toLowerCase() === change.name.toLowerCase());
      if (e && v.in_scene) setPlaces((ps) => (ps.includes(e.id) ? ps : [...ps, e.id]));
    }
  };

  const dlgMerge = async (entity: "character" | "environment", keep?: number, drop?: number, name?: string, pendingOnly = false) => {
    const table = entity === "character" ? chars : envs;
    const byId = entity === "character" ? charById : envById;
    const v = await modals.form({
      title: entity === "character" ? "Merge duplicate characters" : "Merge duplicate places",
      subtitle: "Scenes, relationships and names move to the survivor. The removed name becomes an alias.",
      fields: [
        { key: "keep", label: "Keep (survivor)", kind: "select", half: true, options: [{ value: "", label: "Choose…" }, ...opt(table)] },
        { key: "drop", label: "Merge in and remove", kind: "select", half: true, options: [{ value: "", label: "Choose…" }, ...opt(table)] },
        { key: "name", label: "Final name (blank keeps the survivor's)" },
        { key: "info", kind: "info", dynamic: (x) => {
          if (!x.keep || !x.drop || x.keep === x.drop) return "Choose two different profiles.";
          const n = state.scenes.filter((s: any) => (entity === "character" ? s.cast : s.places).includes(+x.drop)).length;
          return `${byId[+x.drop].name}'s ${n} scene(s) and links move to ${byId[+x.keep].name}. Blank profile fields are filled from the duplicate; the higher importance and tier are kept.`;
        } },
        ...(pendingOnly ? [] : [{ key: "pending", kind: "checkbox" as const, label: "Apply with the next accepted scene instead of now" }]),
      ],
      initial: { keep: keep ? String(keep) : "", drop: drop ? String(drop) : "", name: name || "" }, submitLabel: "Merge",
      validate: (x) => (x.keep && x.drop && x.keep !== x.drop ? null : "Choose two different profiles."),
    });
    if (!v) return;
    const a = +v.keep, b = +v.drop;
    const change: any = { kind: "merge", entity, keep: a, drop: b };
    if (v.name.trim()) change.name = v.name.trim();
    if (entity === "character") {
      const rels: Record<string, string> = Object.fromEntries(state.relationships.map((r: any) => [`${r.src}:${r.dst}`, r.state]));
      const prefer: Record<string, string> = {};
      for (const r of state.relationships) {
        if (r.src === b && r.dst !== a && rels[`${a}:${r.dst}`] && rels[`${a}:${r.dst}`] !== r.state) {
          prefer[`out:${r.dst}`] = (await modals.choose("Relationship conflict", `How does the merged person feel about ${charById[r.dst].name}?`,
            [{ key: "keep", label: rels[`${a}:${r.dst}`] }, { key: "drop", label: r.state }])) || "keep";
        }
        if (r.dst === b && r.src !== a && rels[`${r.src}:${a}`] && rels[`${r.src}:${a}`] !== r.state) {
          prefer[`in:${r.src}`] = (await modals.choose("Relationship conflict", `How does ${charById[r.src].name} feel about the merged person?`,
            [{ key: "keep", label: rels[`${r.src}:${a}`] }, { key: "drop", label: r.state }])) || "keep";
        }
      }
      if (Object.keys(prefer).length) change.prefer = prefer;
    }
    const later = pendingOnly || v.pending;
    if (!later && !(await modals.confirm("Merge now?", `Merge ${byId[b].name} into ${byId[a].name}? This rewrites scene membership and cannot be undone.`, "Merge", true))) return;
    await route([change], later);
  };

  const dlgNote = async (nid?: number) => {
    const n0 = nid ? state.notes.find((n: any) => n.id === nid) : null;
    const v = await modals.form({
      title: n0 ? "World note" : "New world note", subtitle: "Sent only when mentioned (title or trigger words), or always if pinned.",
      fields: [
        { key: "title", label: "Title", half: true }, { key: "kind", label: "Kind", kind: "select", half: true, options: boot.note_kinds.map((k: string) => ({ value: k, label: k })) },
        { key: "body", label: "What must be remembered", kind: "textarea", rows: 3 },
        { key: "triggers", label: "Trigger words (comma-separated)", placeholder: "bell, oath, ring" },
        { key: "pinned", kind: "checkbox", label: "Pinned: include in every prompt" },
        { key: "status", label: "Status", kind: "select", options: [{ value: "active", label: "active" }, { value: "archived", label: "archived" }] },
        { key: "pending", kind: "checkbox", label: "Record as a story change with the next accepted scene" },
      ],
      initial: n0 ? { ...n0, pinned: !!n0.pinned } : { kind: "fact", status: "active" },
      validate: (x) => (x.title.trim() && x.body.trim() ? null : "Enter a title and the note."),
    });
    if (!v) return;
    if (!n0) {
      const c: any = { kind: "new_note", title: v.title.trim(), note_kind: v.kind, body: v.body, triggers: v.triggers, pinned: !!v.pinned };
      if (v.pending) c.ref = `newnote${1 + changes.filter((x) => x.kind === "new_note").length}`;
      return route([c], v.pending);
    }
    const out: any[] = [];
    for (const k of ["title", "kind", "body", "triggers", "status"]) if (String(n0[k]) !== String(v[k])) out.push({ kind: "note", id: n0.id, field: k, before: n0[k], after: v[k] });
    if (!!n0.pinned !== !!v.pinned) out.push({ kind: "note", id: n0.id, field: "pinned", before: n0.pinned, after: v.pinned ? 1 : 0 });
    await route(out, v.pending);
  };

  const deleteEntity = async (entity: "character" | "environment" | "note", id: number, name: string) => {
    const msg = entity === "note" ? `Delete the world note “${name}”? Archiving keeps it but stops sending it.`
      : `Delete ${name}? Only ${entity === "character" ? "characters" : "places"} never used in an accepted scene can be deleted; otherwise retire them.`;
    if (!(await modals.confirm("Delete", msg, "Delete", true))) return;
    try {
      await api("draft", draftPayload());
      loadState(await api("delete", { entity, id }), true);
    } catch (e: any) { toast(e.message, "error", 7000); }
  };

  const findDuplicates = async () => {
    const { pairs } = await api("duplicates", { all: true });
    if (!pairs.length) { toast("No likely duplicate characters found."); return; }
    const p = pairs[0];
    const pick = await modals.choose("Possible duplicates", "These profiles may be the same person.",
      [{ key: "close", label: "Close" }, { key: "merge", label: `Merge ${p.b_name} into ${p.a_name}…`, primary: true }],
      pairs.slice(0, 12).map((x: any) => `#${x.a} ${x.a_name}  ~  #${x.b} ${x.b_name}: ${x.reasons.join("; ")}`).join("\n"));
    if (pick === "merge") dlgMerge("character", p.a, p.b);
  };

  const saveStorySettings = async (fields: Record<string, any>) => {
    try { loadState(await api("story/update", { fields }), false); toast("Story settings saved. The next prompt uses them."); }
    catch (e: any) { toast(e.message, "error", 7000); }
  };

  // ------------------------------------------------------------------ generation
  async function confirmHost(host: string, listing = false, units?: number) {
    if (confirmedHosts.current.has(host)) return true;
    const what = listing ? "Listing models sends your API key (no story text) to" :
      `Generate will send the packed prompt (${units} units: story facts, selected history and your direction) to`;
    const ok = await modals.confirm("Confirm destination", `${what}\n\n    ${host}\n\nThis is a hosted service outside this computer and may incur charges. Trust this host for this session?`, "Send");
    if (ok) confirmedHosts.current.add(host);
    return ok;
  }

  const generate = async (kind: "generate" | "suggest") => {
    if (!state || pending) return;
    if (kind === "generate" && compiled?.error) { toast(compiled.error, "error", 7000); return; }
    if (kind === "suggest" && !prose.trim()) { toast("Write or generate a draft first.", "error"); return; }
    if (!conn.model) { toast("Choose or type a model first (connection settings).", "error"); openConnection(); return; }
    if (mode === "api") {
      if (!apiKey.trim()) { toast("Enter your API key in connection settings.", "error"); openConnection(); return; }
      if (!(await confirmHost(hostOf(conn.url), false, compiled?.used))) return;
    }
    const id = ++reqSeq.current;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const binding = { id, kind, rev: draftRev.current, path: state.path, mode, model: conn.model };
    setPending(binding);
    try {
      const r = await api("generate", { kind, cast, places, direction, draft: prose, conn }, ctrl.signal);
      if (reqSeq.current !== id) return; // superseded or cancelled
      setPending(null);
      setLastReply({ ...r, mode });
      if (r.warnings?.length) toast(r.warnings.join(" "), "warn", 9000);
      if (kind === "generate") await placeGenerated(r.text, binding);
      else await applySuggestions(r.suggestions);
      if (binding.mode === "local") refreshHardware();
    } catch (e: any) {
      if (e?.name === "AbortError" || reqSeq.current !== id) return;
      setPending(null);
      if (e instanceof ApiError && e.kind === "context" && e.extra.smaller_cap) {
        if (await modals.confirm("Prompt too large", `${e.message}\n\nSet the writer cap B to ${e.extra.smaller_cap} and rebuild the prompt locally? Nothing is sent until you press Generate again.`, "Lower the cap"))
          setCfg({ B: String(e.extra.smaller_cap) });
        return;
      }
      toast(`${e.message}${e.action ? " " + e.action : ""} Your draft is unchanged.`, "error", 9000);
    }
  };

  const cancel = (silent = false) => {
    reqSeq.current++;
    abortRef.current?.abort();
    setPending(null);
    if (!silent) toast("Cancelled. The server may keep working; its late reply will be ignored.");
  };

  const placeGenerated = async (text: string, binding: any) => {
    const current = proseRef.current;
    if (current.trim()) {
      const edited = draftRev.current !== binding.rev;
      const pick = await modals.choose("New take", `The draft already has text${edited ? " (edited while generating)" : ""}. What should happen with the new text?`,
        [{ key: "keep", label: "Keep my draft" }, { key: "append", label: "Append" }, { key: "replace", label: "Replace draft", primary: true }], text.slice(0, 5000));
      if (pick === "replace") setProse(text);
      else if (pick === "append") setProse(current + "\n\n" + text);
      else return;
    } else setProse(text);
    draftRev.current++;
  };
  const proseRef = useRef(prose);
  useEffect(() => { proseRef.current = prose; }, [prose]);

  const applySuggestions = async (s: any) => {
    if (s.summary && (!summary.trim() || await modals.confirm("Suggested summary", `Replace your summary with:\n\n${s.summary}`, "Use it")))
      setSummary(s.summary);
    if (s.importance) setImportance(s.importance);
    let next = changes;
    const taken = new Set(changes.map((c) => c.ref).filter(Boolean));
    for (const c of s.changes) {
      if (c.ref && taken.has(c.ref)) {
        const old = c.ref; let n = 100; while (taken.has(`new${n}`)) n++;
        c.ref = `new${n}`;
        for (const o of s.changes) for (const k of ["src", "dst", "id"]) if (o[k] === old) o[k] = c.ref;
      }
      if (c.kind === "new_character") c.in_scene = true;
      next = upsert(next, c);
    }
    setChanges(next);
    setNotes([`The model suggested ${s.changes.length} change(s). Review, edit or remove them before accepting.`, ...s.notes]);
    setTab("changes");
  };

  // ------------------------------------------------------------------ accept / discard
  const accept = async () => {
    if (!state) return;
    try {
      const r = await api("accept", { prose, summary, importance, cast, places, changes });
      loadState(r.state, true);
      toast(`Accepted as S${r.scene.seq}. Profiles updated; the next prompt reflects current facts.`);
      setFlash(r.scene.id);
      for (const c of r.promotions) {
        const pick = await modals.choose("Recurring character", `${c.name} has now appeared in ${c.scenes} scenes. Promote them out of the background, so their full profile and earlier scenes count more?`,
          [{ key: "no", label: "Keep in background" }, { key: "supporting", label: "Promote to supporting", primary: true }, { key: "main", label: "Promote to main cast" }]);
        if (pick !== "supporting" && pick !== "main") continue;
        const out: any[] = [{ kind: "character", id: c.id, field: "tier", before: "background", after: pick }];
        const target = pick === "main" ? 4 : 3;
        if (c.importance < target) out.push({ kind: "character", id: c.id, field: "importance", before: c.importance, after: target });
        const res = await api("apply", { changes: out });
        loadState(res, true);
        if (!c.named) toast(`${c.name} promoted. When their name is revealed, use Rename so their scenes stay together.`);
      }
      refreshStories();
    } catch (e: any) { toast(e.message, "error", 9000); }
  };

  const undoLast = async () => {
    const last = state?.scenes[state.scenes.length - 1];
    if (!last) return;
    const warn = prose.trim() ? "\n\nYour current draft will be replaced by that scene's text." : "";
    if (!(await modals.confirm(`Undo S${last.seq}?`, `Take back “${last.summary}”: its profile changes are reverted and it returns to the draft so you can edit and accept it again.${warn}`, "Undo accept", true))) return;
    try {
      loadState(await api("undo"), true);
      toast(`S${last.seq} is back in the draft. Nothing else changed.`);
    } catch (e: any) { toast(e.message, "error", 9000); }
  };

  const discard = async () => {
    if (!(await modals.confirm("Discard draft", "Discard the draft prose, summary and pending scene changes? Accepted scenes are not affected.", "Discard", true))) return;
    setProse(""); setSummary(""); setImportance(3); setChanges([]); setNotes([]); draftRev.current++;
  };

  const copyPrompt = async () => {
    if (!compiled || compiled.error) { toast(compiled?.error || "Nothing to copy.", "error"); return; }
    try { await navigator.clipboard.writeText(compiled.text); toast(`Prompt copied (${compiled.used} approx. units). Paste it into any model.`); }
    catch { toast("Clipboard is not available.", "error"); }
  };

  const openConnection = () => modals.custom((close) => (
    <ConnectionModal close={close} mode={mode} settings={settings} setCfg={setCfg} boot={boot} apiKey={apiKey}
      setApiKey={setApiKey} models={models} refreshModels={refreshModels} />
  ));

  const readScene = (sid: number) => {
    const sc = state.scenes.find((s: any) => s.id === sid);
    if (!sc) return;
    setFlash(sid);
    modals.choose(`Scene S${sc.seq}`, `${sc.places.map((e: number) => envById[e]?.name).join(", ")} · ${sc.cast.map((c: number) => charById[c]?.name).join(", ")} · importance ${sc.importance}\nEvent: ${sc.summary}\n\n${sc.prose}`,
      [{ key: "close", label: "Close", primary: true }],
      sc.changes.length ? "Changes accepted with this scene:\n" + sc.changes.map((c: any) => `• ${c.label ? c.label + ": " : ""}${c.kind} ${c.field || ""} ${c.before ?? ""} → ${c.after ?? c.name ?? ""}`).join("\n") : undefined);
  };

  // ------------------------------------------------------------------ keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key === "Enter") { e.preventDefault(); generate("generate"); }
      else if (mod && e.shiftKey && e.key.toLowerCase() === "f") { e.preventDefault(); setPanels((p) => ({ ...p, focus: !p.focus })); }
      else if (mod && e.key === "[") { e.preventDefault(); setPanels((p) => ({ ...p, rail: !p.rail, focus: false })); }
      else if (mod && e.key === "]") { e.preventDefault(); setPanels((p) => ({ ...p, drawer: !p.drawer, focus: false })); }
      else if (e.key === "Escape" && panels.focus && !modals.nodes.length) setPanels((p) => ({ ...p, focus: false }));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // ------------------------------------------------------------------ render
  if (ready !== "ok") {
    return <div className="splash"><div><h1>Jiraiya</h1>
      <div>{ready === "wait" ? "Opening the story desk…" : `Could not start: ${ready}`}</div></div></div>;
  }

  const ctx = {
    boot, state, stories, settings, mode, conn, cfg, apiKey, models, localStatus, cast, setCast, places, setPlaces,
    direction, setDirection, prose, setProse: (t: string) => { draftRev.current++; setProse(t); }, summary, setSummary,
    importance, setImportance, changes, setChanges, descriptions, notes, compiled, pending, lastReply, hardware,
    tab, setTab, flash, setFlash, charById, envById, inspect, setInspect,
    actions: {
      switchMode, setTheme, openConnection, openStory, openExample, newStory, refreshStories, generate, cancel, accept, undoLast,
      discard, copyPrompt, dlgRelationship, dlgCharacter, dlgPlace, dlgRename, dlgNewCharacter, dlgNewPlace, dlgMerge,
      dlgNote, deleteEntity, findDuplicates, saveStorySettings, readScene, refreshHardware, setCfg, saveSettings,
      togglePanel: (k: "rail" | "drawer" | "focus") => setPanels((p) => ({ ...p, [k]: !p[k], ...(k !== "focus" ? { focus: false } : {}) })),
      resetCalibration: async () => { await api("calibration/reset", { conn }); setCompiled(null); setState((s: any) => ({ ...s })); toast("Calibration cleared; counting uses the cautious estimate until the next reply."); },
      listBackups: () => api("backups"),
      restoreBackup: async (b: any) => {
        if (!(await modals.confirm("Restore backup?", `Replace the open story with the backup from ${b.when} (${b.scenes ?? "?"} scenes, made ${b.reason.replace(/-/g, " ")})?\n\nThe current story is backed up first, so this can be reversed.`, "Restore", true))) return false;
        try { loadState(await api("backups/restore", { file: b.file }), true); toast(`Restored the backup from ${b.when}.`); return true; }
        catch (e: any) { toast(e.message, "error", 8000); return false; }
      },
      search: (body: any) => api("search", body), editChangesJson: async () => {
        const v = await modals.form({ title: "Scene changes (JSON)", wide: true, subtitle: "Advanced. Each change is validated against current profiles when you accept; any conflict rolls back the whole acceptance.",
          fields: [{ key: "json", kind: "textarea", rows: 18 }], initial: { json: JSON.stringify(changes, null, 2) },
          validate: (x) => { try { const p = JSON.parse(x.json || "[]"); return Array.isArray(p) && p.every((c) => c && typeof c === "object") ? null : "Must be a JSON list of objects."; } catch (err: any) { return err.message; } } });
        if (v) setChanges(JSON.parse(v.json || "[]"));
      },
    },
    panels,
  };

  const wsClass = "workspace" + (panels.focus ? " focus" : "") + (!panels.rail ? " no-rail" : "") + (!panels.drawer ? " no-drawer" : "");
  return (
    <div className="app">
      <TopBar ctx={ctx} />
      <div className={wsClass}>
        <Rail ctx={ctx} />
        <Desk ctx={ctx} />
        <Drawer ctx={ctx} />
      </div>
      {modals.nodes}
      {toastView}
    </div>
  );
}

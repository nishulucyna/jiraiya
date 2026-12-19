import { useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen, ChevronDown, ChevronRight, Copy, Cpu, GitMerge, Link2, Loader2, Lock, Maximize2, Moon, PanelLeft,
  PanelRight, Pencil, Plus, RefreshCw, Search, Settings2, Sparkles, Square, Sun, Trash2, Wand2, Type, X,
} from "lucide-react";
import { Modal } from "./ui";

type Ctx = any;
const TIER_RANK: Record<string, number> = { main: 0, supporting: 1, background: 2 };
// The MC is never forced into a scene: a closed-door scene away from them must stay unwitnessed.
const followsMc = (_story: any) => false;
const fmt = (x: any) => (x == null ? "" : typeof x === "number" ? (Number.isInteger(x) ? String(x) : x.toFixed(2)) : String(x));

function hierarchy(chars: any[], mc: number | null) {
  return [...chars].sort((a, b) => (Number(b.id === mc) - Number(a.id === mc)) || (TIER_RANK[a.tier] - TIER_RANK[b.tier])
    || (b.importance - a.importance) || a.name.localeCompare(b.name));
}
function placeTree(envs: any[]) {
  const live = envs.filter((e) => e.status !== "retired");
  const out: { e: any; depth: number }[] = [];
  for (const t of live.filter((e) => e.parent_id == null).sort((a, b) => a.name.localeCompare(b.name))) {
    out.push({ e: t, depth: 0 });
    for (const c of live.filter((e) => e.parent_id === t.id).sort((a, b) => a.name.localeCompare(b.name))) out.push({ e: c, depth: 1 });
  }
  for (const e of live) if (!out.some((x) => x.e.id === e.id)) out.push({ e, depth: 1 });
  return out;
}

// ====================================================================== top bar
export function TopBar({ ctx }: { ctx: Ctx }) {
  const { mode, conn, state, actions, settings, localStatus, panels } = ctx;
  const dest = mode === "local" ? `${conn.runner === "Ollama" ? "Ollama" : "Local server"} · ${conn.model || "no model"}`
    : `${(() => { try { return new URL(conn.url).host; } catch { return "?"; } })()} · ${conn.model || "no model"}`;
  const dot = mode === "local" ? (localStatus === "ok" ? "ok" : localStatus === "down" ? "bad" : "") : (ctx.apiKey ? "ok" : "bad");
  return (
    <div className="topbar">
      <div className="brand"><div className="brand-mark">J</div>Jiraiya</div>
      {state && <div className="story-name">— {state.story.title}</div>}
      <div className="spacer" />
      <div className="segmented" title="Where Generate sends the prompt">
        <button className={mode === "local" ? "on" : ""} onClick={() => actions.switchMode("local")}>Local</button>
        <button className={mode === "api" ? "on" : ""} onClick={() => actions.switchMode("api")}>API</button>
      </div>
      <button className="chip-btn" onClick={actions.openConnection} title="Connection settings">
        <span className={"dot " + dot} /><span className="t">{dest}</span><Settings2 size={13} />
      </button>
      <div className="spacer" />
      <button className={"icon-btn" + (panels.rail ? " on" : "")} title="Story rail (Ctrl+[)" onClick={() => actions.togglePanel("rail")}><PanelLeft size={16} /></button>
      <button className={"icon-btn" + (panels.drawer ? " on" : "")} title="Memory drawer (Ctrl+])" onClick={() => actions.togglePanel("drawer")}><PanelRight size={16} /></button>
      <button className={"icon-btn" + (panels.focus ? " on" : "")} title="Focus mode (Ctrl+Shift+F)" onClick={() => actions.togglePanel("focus")}><Maximize2 size={15} /></button>
      <button className="icon-btn" title="Dark / light" onClick={() => actions.setTheme(settings.theme === "dark" ? "light" : "dark")}>
        {settings.theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
      </button>
    </div>
  );
}

// ====================================================================== rail
function Section({ title, count, onAdd, addTitle, children, defaultOpen = true }: any) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="section">
      <div className="section-head" onClick={() => setOpen(!open)}>
        <div className="section-title">{open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}{title}
          {count != null && <span className="count">{count}</span>}</div>
        {onAdd && <button className="mini" title={addTitle} onClick={(e) => { e.stopPropagation(); onAdd(); }}><Plus size={14} /></button>}
      </div>
      {open && children}
    </div>
  );
}

export function Rail({ ctx }: { ctx: Ctx }) {
  const { state, stories, actions } = ctx;
  const mc = state?.story.mc_id ?? null;
  const chars = state ? hierarchy(state.characters.filter((c: any) => c.status !== "retired"), mc) : [];
  const passing = new Set(state?.in_passing || []);
  const groups = [["Main", chars.filter((c) => c.tier === "main")], ["Supporting", chars.filter((c) => c.tier === "supporting")],
    ["Background", chars.filter((c) => c.tier === "background" && !passing.has(c.id))]] as [string, any[]][];
  const passers = chars.filter((c) => passing.has(c.id));
  const inspect = (type: string, id: number) => { ctx.setInspect({ type, id }); ctx.setTab("inspect"); };
  return (
    <aside className="rail">
      <div className="rail-scroll">
        <Section title="Stories" count={stories.length} onAdd={actions.newStory} addTitle="New story">
          {stories.map((s: any) => (
            <div key={s.path} className={"row" + (state?.path === s.path ? " active" : "")} onClick={() => actions.openStory(s.path)} title={s.path}>
              <BookOpen size={13} /><span className="grow">{s.name}</span>
            </div>))}
          <div className="row" onClick={actions.openExample}><Sparkles size={13} /><span className="grow">Open the example story</span></div>
        </Section>
        {state && <>
          <Section title="Scenes" count={state.scenes.length}>
            {!state.scenes.length && <div className="empty">No accepted scenes yet.</div>}
            {state.scenes.map((s: any) => (
              <div key={s.id} className="row" onClick={() => ctx.setFlash(s.id)} onDoubleClick={() => actions.readScene(s.id)} title="Click to jump, double-click to read">
                <span className="meta">S{String(s.seq).padStart(2, "0")}</span><span className="grow">{s.summary}</span>
              </div>))}
          </Section>
          <Section title="Cast" count={chars.length} onAdd={() => actions.dlgNewCharacter(false)} addTitle="Add a character">
            {groups.map(([label, list]) => list.length ? (
              <div key={label}>
                <div className="subhead">{label}</div>
                {list.map((c: any) => (
                  <div key={c.id} className="row" onClick={() => inspect("character", c.id)}>
                    <span className={"tier " + c.tier} /><span className="grow">{c.name}{!c.named && " ?"}</span>
                    {c.id === mc && <span className="meta">MC</span>}
                    {c.status !== "active" && <span className="meta">{c.status}</span>}
                    <span className="meta">{c.scene_count}</span>
                  </div>))}
              </div>) : null)}
            {passers.length > 0 && (
              <div className="tray">
                <div className="subhead">In passing</div>
                <div className="tray-note">Seen once. Sent as a one-line mention; offered promotion if they return.</div>
                {passers.map((c: any) => (
                  <div key={c.id} className="row" onClick={() => inspect("character", c.id)}>
                    <span className="tier background" /><span className="grow">{c.name}</span><span className="meta">{c.role}</span>
                  </div>))}
              </div>)}
            <div className="btns" style={{ padding: "6px 6px 0" }}>
              <button className="btn sm ghost" onClick={actions.findDuplicates}><GitMerge size={12} />Find duplicates</button>
            </div>
          </Section>
          <Section title="Places" count={state.environments.length} onAdd={() => actions.dlgNewPlace(false)} addTitle="Add a place">
            {placeTree(state.environments).map(({ e, depth }) => (
              <div key={e.id} className={"row" + (depth ? " sub" : "")} onClick={() => inspect("environment", e.id)}>
                <span className="grow">{e.name}</span><span className="meta">{e.scene_count}</span>
              </div>))}
          </Section>
          <Section title="World notes" count={state.notes.length} onAdd={() => actions.dlgNote()} addTitle="Add a world note">
            {!state.notes.length && <div className="empty">Oaths, objects and rules the story must remember.</div>}
            {state.notes.map((n: any) => (
              <div key={n.id} className="row" onClick={() => inspect("note", n.id)} style={{ opacity: n.status === "archived" ? 0.5 : 1 }}>
                <span className="grow">{n.title}</span>{!!n.pinned && <span className="meta">pinned</span>}<span className="meta">{n.kind}</span>
              </div>))}
          </Section>
        </>}
      </div>
    </aside>
  );
}

// ====================================================================== desk
export function Desk({ ctx }: { ctx: Ctx }) {
  const { state, actions, pending, compiled, lastReply, boot } = ctx;
  const scroller = useRef<HTMLDivElement>(null);
  const [flashing, setFlashing] = useState<number | null>(null);
  useEffect(() => {
    if (!ctx.flash) return;
    document.getElementById(`scene-${ctx.flash}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
    setFlashing(ctx.flash);
    const t = setTimeout(() => { setFlashing(null); ctx.setFlash(null); }, 1600);
    return () => clearTimeout(t);
  }, [ctx.flash]);
  useEffect(() => { if (state && !ctx.flash) scroller.current?.scrollTo({ top: scroller.current.scrollHeight }); }, [state?.path, state?.scenes.length]);

  if (!state) {
    return (
      <main className="desk"><div className="desk-scroll"><div className="page">
        <div className="empty-page">
          <div className="story-title" style={{ fontSize: 34 }}>A quiet desk for long stories.</div>
          <p>Your manuscript and its memory live in a file you own. Any model can continue it.</p>
          <div className="btns" style={{ justifyContent: "center", marginTop: 18 }}>
            <button className="btn primary" onClick={actions.newStory}><Plus size={14} />New story</button>
            <button className="btn" onClick={actions.openExample}><Sparkles size={14} />Open the example</button>
          </div>
        </div>
      </div></div></main>
    );
  }
  const s = state.story;
  const mc = state.characters.find((c: any) => c.id === s.mc_id);
  const env = ctx.envById, ch = ctx.charById;
  return (
    <main className="desk">
      <div className="desk-scroll" ref={scroller}>
        <div className="page">
          <header className="story-head">
            <div className="kicker">Manuscript · {state.scenes.length} accepted scene{state.scenes.length === 1 ? "" : "s"}</div>
            <h1 className="story-title">{s.title}</h1>
            {s.premise && <p className="story-premise">{s.premise}</p>}
            <div className="story-tags">
              <span className="tag">{boot.pov_labels[s.pov]}</span><span className="tag">{s.tense} tense</span>
              {mc && <span className="tag">through {mc.name}</span>}
              {s.genre && <span className="tag">{s.genre}</span>}{s.tone && <span className="tag">{s.tone}</span>}
              {s.temperature != null && <span className="tag">temperature {s.temperature}</span>}
            </div>
          </header>
          {!state.scenes.length && <div className="empty-page">No accepted scenes yet. Write or generate a draft below, then accept it.</div>}
          {state.scenes.map((sc: any, i: number) => (
            <section key={sc.id} id={`scene-${sc.id}`} className={"scene" + (flashing === sc.id ? " flash" : "")}>
              <div className="scene-meta"><span className="num">S{String(sc.seq).padStart(2, "0")}</span>
                <span>{sc.places.map((e: number) => env[e]?.name).join(" · ")}</span><span>—</span>
                <span>{sc.cast.map((c: number) => ch[c]?.name).join(", ")}</span>
                {i === state.scenes.length - 1 && !pending &&
                  <button className="btn sm ghost" style={{ marginLeft: "auto" }} onClick={actions.undoLast}
                    title="Take back this scene and its profile changes">Undo accept</button>}</div>
              <p className="prose">{sc.prose}</p>
            </section>))}
          {state.scenes.length > 0 && <div className="ornament">· · ·</div>}
          <div className={"draft-card" + (pending ? " busy" : "")}>
            <div className="draft-head">
              <span>Draft</span><span className="note">— nothing becomes canon until you accept it</span>
              <span className="spacer" />
              {pending && <span className="note" style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
                <Loader2 size={12} className="spin" />{pending.kind === "suggest" ? "Reading the draft" : "Writing"} with {pending.model}… keep editing if you like</span>}
              {!pending && lastReply && <span className="note">{lastReply.model} · {lastReply.input_tokens ?? "?"} in / {lastReply.output_tokens ?? "?"} out tokens</span>}
            </div>
            <textarea className="draft-text" value={ctx.prose} onChange={(e) => ctx.setProse(e.target.value)}
              placeholder="Write the next scene yourself, or press Generate (Ctrl+Enter)…" />
            {lastReply?.truncated && <div className="warn">The output limit was reached, so this take may stop mid-scene. Edit it, or raise O in Memory.</div>}
            <div className="draft-foot">
              <input className="summary" value={ctx.summary} onChange={(e) => ctx.setSummary(e.target.value)} placeholder="One-sentence event summary (required to accept)" />
              <div className="imp" title="Scene importance">
                {[1, 2, 3, 4, 5].map((n) => <button key={n} className={ctx.importance === n ? "on" : ""} onClick={() => ctx.setImportance(n)}>{n}</button>)}
              </div>
              <button className="btn ghost" onClick={actions.discard}><Trash2 size={13} />Discard</button>
              <button className="btn accept" onClick={actions.accept}>Accept scene{ctx.changes.length ? ` + ${ctx.changes.length} change${ctx.changes.length > 1 ? "s" : ""}` : ""}</button>
            </div>
          </div>
        </div>
      </div>
      <Composer ctx={ctx} />
    </main>
  );
}

function Composer({ ctx }: { ctx: Ctx }) {
  const { state, cast, setCast, places, setPlaces, compiled, pending, actions, mode, conn } = ctx;
  const s = state.story;
  const mcLocked = followsMc(s) && s.mc_id;
  const chars = hierarchy(state.characters.filter((c: any) => c.status !== "retired"), s.mc_id);
  const toggle = (list: number[], set: any, id: number) => set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  const pct = compiled && !compiled.error && compiled.cap ? Math.min(100, (compiled.used / compiled.cap) * 100) : compiled?.error ? 100 : 0;
  const host = (() => { try { return new URL(conn.url).host; } catch { return "?"; } })();
  return (
    <div className="composer"><div className="composer-inner">
      <div className="pick-row"><span className="pick-label">Present</span>
        {chars.map((c: any) => {
          const locked = mcLocked && c.id === s.mc_id;
          const on = locked || cast.includes(c.id);
          return <button key={c.id} className={"pick" + (on ? " on" : "") + (locked ? " locked" : "")}
            title={locked ? "The main character narrates this story, so they are always present" : c.role}
            onClick={() => !locked && toggle(cast, setCast, c.id)}>{locked && <Lock size={10} />}{c.name}
            {(state.in_passing || []).includes(c.id) && <span className="sm">passing</span>}</button>;
        })}
        <button className="pick" onClick={() => actions.dlgNewCharacter(true)} title="Someone new appears in this scene"><Plus size={11} />new</button>
      </div>
      <div className="pick-row"><span className="pick-label">Where</span>
        {placeTree(state.environments).map(({ e, depth }) => (
          <button key={e.id} className={"pick" + (places.includes(e.id) ? " on" : "")} onClick={() => toggle(places, setPlaces, e.id)}>
            {depth ? <span className="sm">↳</span> : null}{e.name}</button>))}
        <button className="pick" onClick={() => actions.dlgNewPlace(true)}><Plus size={11} />new</button>
      </div>
      <div className="compose-box">
        <textarea value={ctx.direction} onChange={(e) => ctx.setDirection(e.target.value)} placeholder="Direction for the next scene — what happens, what you want to see…" />
        <div className="compose-actions">
          {pending ? <button className="btn" onClick={() => actions.cancel()}><Square size={12} />Cancel</button>
            : <button className="btn primary" onClick={() => actions.generate("generate")} title="Ctrl+Enter"><Wand2 size={14} />Generate scene</button>}
          <button className="btn" disabled={!!pending} onClick={() => actions.generate("suggest")} title="Ask the model for a summary and profile changes"><Sparkles size={13} />Suggest changes</button>
          <button className="btn ghost" onClick={actions.copyPrompt}><Copy size={13} />Copy prompt</button>
        </div>
      </div>
      <div className="statusline">
        <span className="dest">{mode === "local" ? `On this computer · ${conn.model || "no model"} · nothing leaves this machine`
          : `Sends to ${host} · ${conn.model || "no model"} · may incur charges · key kept in memory only`}</span>
        <span>{compiled?.error ? <span className="error-text">{compiled.error}</span> : compiled ? `${compiled.used} / ${compiled.cap} approx. units` : "…"}</span>
        <div className={"meter" + (compiled?.error ? " over" : "")}><i style={{ width: `${pct}%` }} /></div>
      </div>
    </div></div>
  );
}

// ====================================================================== drawer
export function Drawer({ ctx }: { ctx: Ctx }) {
  const { tab, setTab, state, changes } = ctx;
  const tabs: [string, string][] = [["memory", "Memory"], ["changes", "Scene changes"], ["inspect", "Profile"], ["search", "Search"], ["story", "Story"], ["history", "History"]];
  return (
    <aside className="drawer">
      <div className="tabs">{tabs.map(([k, label]) => (
        <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{label}
          {k === "changes" && changes.length > 0 && <span className="badge">{changes.length}</span>}</button>))}</div>
      <div className="drawer-body">
        {!state ? <div className="empty">Open a story to see its memory.</div> :
          tab === "memory" ? <MemoryTab ctx={ctx} /> : tab === "changes" ? <ChangesTab ctx={ctx} /> :
            tab === "inspect" ? <InspectTab ctx={ctx} /> : tab === "search" ? <SearchTab ctx={ctx} /> :
              tab === "story" ? <StoryTab ctx={ctx} key={state.path} /> : <HistoryTab ctx={ctx} />}
      </div>
    </aside>
  );
}

function NumField({ label, value, onChange, placeholder }: any) {
  return <label>{label}<input type="text" inputMode="numeric" value={value ?? ""} placeholder={placeholder}
    onChange={(e) => onChange(e.target.value.replace(/[^0-9]/g, ""))} /></label>;
}

function MemoryTab({ ctx }: { ctx: Ctx }) {
  const { cfg, mode, compiled: r, lastReply, hardware, actions, settings } = ctx;
  const [raw, setRaw] = useState(false);
  const b = r?.budget;
  return (
    <>
      <div className="panel-title">Budget for this connection</div>
      <div className="kv">
        <NumField label="Active context W" value={cfg.W} onChange={(v: string) => actions.setCfg({ W: v })} />
        <NumField label="Output reserve O" value={cfg.O} onChange={(v: string) => actions.setCfg({ O: v })} />
        <NumField label="Overhead H" value={cfg.H} onChange={(v: string) => actions.setCfg({ H: v })} />
        <NumField label="Writer cap B" value={cfg.B} placeholder="none" onChange={(v: string) => actions.setCfg({ B: v })} />
        {mode === "api" ? <NumField label="Provider input ceiling" value={cfg.ceiling} placeholder="none" onChange={(v: string) => actions.setCfg({ ceiling: v })} />
          : cfg.runner === "Ollama" ? <NumField label="Runner num_ctx override" value={cfg.num_ctx} placeholder="runner default" onChange={(v: string) => actions.setCfg({ num_ctx: v })} /> : null}
      </div>
      <div className="hint">4096 / 512 / 256 are provisional defaults, not detected capacity.</div>
      <label className="check" style={{ marginTop: 6 }}><input type="checkbox" checked={cfg.calibrate !== false}
        onChange={(e) => actions.setCfg({ calibrate: e.target.checked })} />
        <span>Calibrated counting
          <div className="hint" style={{ margin: 0 }}>{r?.calibration
            ? `Learned from ${r.calibration.samples} repl${r.calibration.samples === 1 ? "y" : "ies"} of this model: real tokens ≈ ${Math.round(r.calibration.observed_max * 100)}% of the cautious estimate; counting at ${Math.round(r.calibration.ratio * 100)}% (10% margin, never below 35%).`
            : "No replies from this model yet: using the cautious estimate (UTF-8 bytes ÷ 2). Each reply teaches the real token ratio."}
            {r?.calibration && <button className="btn sm ghost" style={{ marginLeft: 6 }} onClick={actions.resetCalibration}>Reset</button>}</div></span></label>
      {mode === "local" && cfg.runner === "Ollama" && hardware?.model_max_context && (() => {
        const runnerCtx = lastReply?.runner_ctx || hardware.loaded?.find((m: any) => m.name === cfg.model)?.context || null;
        const max = hardware.model_max_context;
        const current = Number(cfg.num_ctx) || runnerCtx || 4096;
        const options = [8192, 16384, 32768].filter((n) => n > current && n <= max);
        return <div className="info" style={{ marginTop: 8 }}>
          {cfg.model} supports up to {max.toLocaleString()} tokens; the runner {runnerCtx ? `is using ${runnerCtx.toLocaleString()}` : "default is usually 4,096"}.
          {options.length > 0 && <> A bigger window fits more history but uses more GPU memory (check Hardware below after the next reply).
            <div className="btns" style={{ marginTop: 6 }}>{options.map((n) => (
              <button key={n} className="btn sm" onClick={() => actions.setCfg({ num_ctx: String(n), W: String(n) })}>Use {n.toLocaleString()}</button>))}
              {cfg.num_ctx && <button className="btn sm ghost" onClick={() => actions.setCfg({ num_ctx: "", W: String(runnerCtx || 4096) })}>Back to runner default</button>}</div></>}
        </div>;
      })()}
      {r && (r.error && !r.text ? <div className="error-text">{r.error}</div> : r.text != null && (
        <div className="stat">
          {b && !b.error && <div>cap <b>{b.cap}</b> = min({b.B ? `B ${b.B}` : `W ${b.W}`}, W−O−H {b.W - b.O - b.H})</div>}
          <div>used <b>{r.used}</b> / {r.cap} · required facts {r.mandatory} · <b>{r.cap - r.used}</b> left</div>
          <div style={{ color: "var(--muted)" }}>{r.counter}</div>
          {r.ending && <div>last passage: S{r.ending.seq} {r.ending.kind === "prose" ? `prose, last ${r.ending.sentences} of ${r.ending.of} sentences` : "summary only"}</div>}
        </div>))}
      {lastReply && <div className="stat" style={{ marginTop: 6 }}>last reply: {lastReply.model} reported input <b>{lastReply.input_tokens ?? "–"}</b>, output <b>{lastReply.output_tokens ?? "–"}</b> tokens{lastReply.finish_reason ? ` · ${lastReply.finish_reason}` : ""}
        {lastReply.runner_ctx && <div>runner active context <b>{lastReply.runner_ctx}</b>{String(lastReply.runner_ctx) !== String(settings.local.W) &&
          <button className="btn sm" style={{ marginLeft: 8 }} onClick={() => actions.setCfg({ W: String(lastReply.runner_ctx) }, "local")}>Use as W</button>}</div>}
      </div>}

      <div className="panel-title">World notes in this prompt</div>
      {!r?.notes?.length ? <div className="hint">None pinned or mentioned.</div> : r.notes.map((n: any) => (
        <div key={n.id} className="stat" style={{ opacity: n.included ? 1 : 0.55 }}>
          <span className={"pill " + (n.included ? "good" : "bad")}>{n.included ? "in" : "out"}</span> {n.title} <span style={{ color: "var(--muted)" }}>— {n.reason}</span></div>))}

      <div className="panel-title">Earlier scenes, ranked</div>
      <div className="hint">0.40 importance + 0.30 cast overlap (weighted by character importance) + 0.20 place + 0.10 recency</div>
      <table className="rank"><thead><tr><th>S</th><th>score</th><th>I</th><th>C</th><th>E</th><th>R</th><th>event</th></tr></thead>
        <tbody>{(r?.breakdown || []).map((e: any) => (
          <tr key={e.scene_id} className={e.included ? "in" : "out"} title={e.reason}>
            <td>{e.seq}</td><td>{fmt(e.score)}</td><td>{fmt(e.I)}</td><td>{fmt(e.C)}</td><td>{fmt(e.E)}</td><td>{fmt(e.R)}</td>
            <td className="sum">{e.summary}<div className="m" style={{ color: "var(--muted)", fontSize: 10.5 }}>{e.reason}</div></td></tr>))}</tbody></table>

      <div className="panel-title">Hardware</div>
      <div className="stat">{hardware ? <>
        {(hardware.gpus || []).map((g: any) => <div key={g.name}><Cpu size={11} /> {g.name}: <b>{(g.used / 1024).toFixed(1)}</b> / {(g.total / 1024).toFixed(1)} GB VRAM in use</div>)}
        {!hardware.gpus?.length && <div>No NVIDIA GPU information.</div>}
        {hardware.loaded == null ? <div>Ollama not reachable.</div> : hardware.loaded.length ? hardware.loaded.map((m: any) =>
          <div key={m.name}>{m.name} loaded (Ollama reports {(m.vram / 2 ** 30).toFixed(1)} GB in VRAM){m.context ? `, context ${m.context}` : ""}</div>) : <div>No local model loaded right now.</div>}
      </> : "Not checked yet."}</div>
      <div className="btns" style={{ marginTop: 6, alignItems: "center" }}>
        <button className="btn sm" onClick={actions.refreshHardware}><RefreshCw size={11} />Check</button>
        <label className="check"><input type="checkbox" checked={!!settings.local.unload_on_exit}
          onChange={(e) => actions.setCfg({ unload_on_exit: e.target.checked }, "local")} />Free local model memory on exit</label>
      </div>

      <div className="panel-title">Exact prompt</div>
      <button className="btn sm" onClick={() => setRaw(!raw)}><Type size={11} />{raw ? "Hide" : "Show"} what Generate sends</button>
      {raw && <pre className="raw" style={{ marginTop: 8 }}>{r?.text || r?.error}</pre>}
    </>
  );
}

function ChangesTab({ ctx }: { ctx: Ctx }) {
  const { changes, setChanges, descriptions, notes, actions } = ctx;
  const remove = (i: number) => {
    const gone = changes[i];
    let next = changes.filter((_: any, j: number) => j !== i);
    if (gone.ref) next = next.filter((c: any) => ![c.src, c.dst, c.id, c.keep, c.drop, c.parent_id].includes(gone.ref));
    setChanges(next);
  };
  return (
    <>
      <div className="hint">Profile changes committed together with the accepted scene, in one transaction. Any conflict with current facts rolls back the whole acceptance.</div>
      {!changes.length && <div className="empty">No pending changes.</div>}
      {changes.map((c: any, i: number) => (
        <div key={i} className="card">
          <div className="ttl"><span className="pill acc">{c.kind.replace("_", " ")}</span>{c.in_scene && <span className="pill">in this scene</span>}
            <span className="spacer" style={{ flex: 1 }} /><button className="mini" title="Remove" onClick={() => remove(i)}><X size={13} /></button></div>
          <div>{descriptions[i] || c.kind}</div>
        </div>))}
      <div className="panel-title">Add a change</div>
      <div className="btns">
        <button className="btn sm" onClick={() => actions.dlgRelationship(undefined, undefined, true)}><Link2 size={11} />Relationship</button>
        <button className="btn sm" onClick={() => actions.dlgCharacter(undefined, true)}><Pencil size={11} />Character</button>
        <button className="btn sm" onClick={() => actions.dlgPlace(undefined, true)}><Pencil size={11} />Place</button>
        <button className="btn sm" onClick={() => actions.dlgRename("character", undefined, true)}>Reveal a name</button>
        <button className="btn sm" onClick={() => actions.dlgNewCharacter(true)}><Plus size={11} />New character</button>
        <button className="btn sm" onClick={() => actions.dlgNewPlace(true)}><Plus size={11} />New place</button>
        <button className="btn sm" onClick={() => actions.dlgMerge("character", undefined, undefined, undefined, true)}><GitMerge size={11} />Merge</button>
        <button className="btn sm" onClick={() => actions.dlgNote()}><Plus size={11} />World note</button>
      </div>
      <div className="btns" style={{ marginTop: 8 }}>
        <button className="btn sm" onClick={() => actions.generate("suggest")}><Sparkles size={11} />Suggest with the model</button>
        <button className="btn sm ghost" onClick={actions.editChangesJson}>Edit as JSON</button>
      </div>
      {notes.length > 0 && <><div className="panel-title">Notes</div><ul className="detail-list">{notes.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul></>}
    </>
  );
}

function InspectTab({ ctx }: { ctx: Ctx }) {
  const { inspect, state, actions, charById, envById } = ctx;
  if (!inspect) return <div className="empty">Choose a character, place or world note in the left rail.</div>;
  const scenesWith = (pred: (s: any) => boolean) => state.scenes.filter(pred);
  const sceneList = (list: any[]) => list.length ? list.map((s: any) => (
    <div key={s.id} className="result" onClick={() => ctx.setFlash(s.id)} onDoubleClick={() => actions.readScene(s.id)}>
      <span className="m">S{String(s.seq).padStart(2, "0")}</span> {s.summary}</div>)) : <div className="empty">None yet.</div>;
  if (inspect.type === "character") {
    const c = charById[inspect.id];
    if (!c) return <div className="empty">That character no longer exists.</div>;
    const out = state.relationships.filter((r: any) => r.src === c.id);
    const inc = state.relationships.filter((r: any) => r.dst === c.id);
    return (<>
      <h2 className="story-title" style={{ fontSize: 26, margin: "0 0 4px" }}>{c.name}</h2>
      <div className="btns" style={{ marginBottom: 6 }}><span className="pill acc">{c.tier}</span><span className="pill">importance {c.importance}</span>
        <span className="pill">{c.status}</span>{c.id === state.story.mc_id && <span className="pill good">main character</span>}
        {(state.in_passing || []).includes(c.id) && <span className="pill">in passing</span>}{!c.named && <span className="pill bad">name unknown</span>}</div>
      <div className="stat">Role: {c.role || "—"}</div>
      <div className="stat">Personality: {c.personality || "—"}</div>
      <div className="stat">Current state: {c.state || "—"}</div>
      {c.aliases.length > 0 && <div className="stat">Also known as: {c.aliases.join(", ")}</div>}
      <div className="btns" style={{ marginTop: 10 }}>
        <button className="btn sm" onClick={() => actions.dlgCharacter(c.id)}><Pencil size={11} />Edit</button>
        <button className="btn sm" onClick={() => actions.dlgRename("character", c.id)}>Rename / reveal</button>
        <button className="btn sm" onClick={() => actions.dlgRelationship(c.id)}><Link2 size={11} />Link</button>
        <button className="btn sm" onClick={() => actions.dlgMerge("character", c.id)}><GitMerge size={11} />Merge</button>
        <button className="btn sm danger" onClick={() => actions.deleteEntity("character", c.id, c.name)}><Trash2 size={11} />Delete</button>
      </div>
      <div className="panel-title">How they feel about others</div>
      {out.length ? out.map((r: any) => <div key={r.dst} className="stat">→ {charById[r.dst]?.name}: <b>{r.state}</b></div>) : <div className="empty">No links.</div>}
      <div className="panel-title">How others feel about them</div>
      {inc.length ? inc.map((r: any) => <div key={r.src} className="stat">← {charById[r.src]?.name}: <b>{r.state}</b></div>) : <div className="empty">No links.</div>}
      <div className="panel-title">Scenes</div>{sceneList(scenesWith((s) => s.cast.includes(c.id)))}
    </>);
  }
  if (inspect.type === "environment") {
    const e = envById[inspect.id];
    if (!e) return <div className="empty">That place no longer exists.</div>;
    const kids = state.environments.filter((x: any) => x.parent_id === e.id);
    const ids = new Set([e.id, ...kids.map((k: any) => k.id)]);
    return (<>
      <h2 className="story-title" style={{ fontSize: 26, margin: "0 0 4px" }}>{e.name}</h2>
      <div className="btns" style={{ marginBottom: 6 }}><span className="pill">{e.status}</span>{e.parent_id && <span className="pill acc">inside {envById[e.parent_id]?.name}</span>}</div>
      <div className="stat">Setting: {e.setting || "—"}</div><div className="stat">Tone: {e.tone || "—"}</div><div className="stat">Rule: {e.rule || "—"}</div>
      {kids.length > 0 && <div className="stat">Contains: {kids.map((k: any) => k.name).join(", ")}</div>}
      {e.aliases.length > 0 && <div className="stat">Also known as: {e.aliases.join(", ")}</div>}
      <div className="btns" style={{ marginTop: 10 }}>
        <button className="btn sm" onClick={() => actions.dlgPlace(e.id)}><Pencil size={11} />Edit</button>
        <button className="btn sm" onClick={() => actions.dlgRename("environment", e.id)}>Rename</button>
        <button className="btn sm" onClick={() => actions.dlgMerge("environment", e.id)}><GitMerge size={11} />Merge</button>
        <button className="btn sm danger" onClick={() => actions.deleteEntity("environment", e.id, e.name)}><Trash2 size={11} />Delete</button>
      </div>
      <div className="panel-title">Scenes here (including sub-places)</div>{sceneList(scenesWith((s) => s.places.some((p: number) => ids.has(p))))}
    </>);
  }
  const n = state.notes.find((x: any) => x.id === inspect.id);
  if (!n) return <div className="empty">That note no longer exists.</div>;
  return (<>
    <h2 className="story-title" style={{ fontSize: 26, margin: "0 0 4px" }}>{n.title}</h2>
    <div className="btns" style={{ marginBottom: 6 }}><span className="pill acc">{n.kind}</span><span className="pill">{n.status}</span>{!!n.pinned && <span className="pill good">pinned</span>}</div>
    <p className="prose" style={{ fontSize: 15 }}>{n.body}</p>
    <div className="stat">Triggered by: {[n.title, ...n.triggers.split(",")].map((t: string) => t.trim()).filter(Boolean).join(", ")}</div>
    <div className="btns" style={{ marginTop: 10 }}>
      <button className="btn sm" onClick={() => actions.dlgNote(n.id)}><Pencil size={11} />Edit</button>
      <button className="btn sm danger" onClick={() => actions.deleteEntity("note", n.id, n.title)}><Trash2 size={11} />Delete</button>
    </div>
  </>);
}

function SearchTab({ ctx }: { ctx: Ctx }) {
  const { state, actions, charById, envById } = ctx;
  const [q, setQ] = useState({ character_id: "", env_id: "", include_sub: true, text: "" });
  const [ids, setIds] = useState<number[] | null>(null);
  useEffect(() => {
    const t = setTimeout(async () => {
      try {
        const r = await actions.search({ character_id: q.character_id ? +q.character_id : null, env_id: q.env_id ? +q.env_id : null,
          include_sub: q.include_sub, text: q.text });
        setIds(r.ids);
      } catch { setIds([]); }
    }, 200);
    return () => clearTimeout(t);
  }, [q, state]);
  const results = useMemo(() => (ids ? state.scenes.filter((s: any) => ids.includes(s.id)) : []), [ids, state]);
  return (<>
    <div className="kv">
      <label>Character<select value={q.character_id} onChange={(e) => setQ({ ...q, character_id: e.target.value })}>
        <option value="">any</option>{[...state.characters].sort((a, b) => a.name.localeCompare(b.name)).map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      <label>Place<select value={q.env_id} onChange={(e) => setQ({ ...q, env_id: e.target.value })}>
        <option value="">any</option>{placeTree(state.environments).map(({ e, depth }) => <option key={e.id} value={e.id}>{depth ? "↳ " : ""}{e.name}</option>)}</select></label>
    </div>
    <div style={{ marginTop: 8, display: "flex", gap: 8, alignItems: "center" }}>
      <Search size={14} style={{ color: "var(--muted)" }} />
      <input value={q.text} onChange={(e) => setQ({ ...q, text: e.target.value })} placeholder="Words in prose, summaries, names or old names" />
    </div>
    <label className="check" style={{ marginTop: 8 }}><input type="checkbox" checked={q.include_sub} onChange={(e) => setQ({ ...q, include_sub: e.target.checked })} />Include sub-places</label>
    <div className="panel-title">{results.length} scene{results.length === 1 ? "" : "s"}</div>
    {results.map((s: any) => (
      <div key={s.id} className="result" onClick={() => ctx.setFlash(s.id)} onDoubleClick={() => actions.readScene(s.id)}>
        <div className="m">S{String(s.seq).padStart(2, "0")} · {s.places.map((e: number) => envById[e]?.name).join(", ")} · {s.cast.map((c: number) => charById[c]?.name).join(", ")} · importance {s.importance}</div>
        <div>{s.summary}</div></div>))}
  </>);
}

function StoryTab({ ctx }: { ctx: Ctx }) {
  const { state, boot, actions } = ctx;
  const s = state.story;
  const [v, setV] = useState({ title: s.title, premise: s.premise, style: s.style, genre: s.genre, tone: s.tone, pov: s.pov,
    tense: s.tense, mc_id: s.mc_id ? String(s.mc_id) : "", temperature: s.temperature ?? "", target_words: s.target_words ?? "",
    major_min: s.major_min ? String(s.major_min) : "" });
  const [backups, setBackups] = useState<any[] | null>(null);
  const loadBackups = async () => { try { setBackups((await actions.listBackups()).backups); } catch { setBackups([]); } };
  useEffect(() => { loadBackups(); }, [state.scenes.length, state.path]);
  const set = (k: string, val: any) => setV({ ...v, [k]: val });
  const save = () => {
    if (v.pov === "first" && !v.mc_id) { alert("First person needs a main character (the narrator)."); return; }
    actions.saveStorySettings({ ...v, mc_id: v.mc_id ? +v.mc_id : null, temperature: String(v.temperature).trim(),
      target_words: String(v.target_words).trim(), major_min: v.major_min ? +v.major_min : null });
  };
  return (<div className="modal-body" style={{ padding: 0 }}>
    <label className="field"><span>Title</span><input value={v.title} onChange={(e) => set("title", e.target.value)} /></label>
    <label className="field"><span>Premise</span><textarea rows={3} value={v.premise} onChange={(e) => set("premise", e.target.value)} /></label>
    <label className="field"><span>Style</span><input value={v.style} onChange={(e) => set("style", e.target.value)} /></label>
    <div className="grid2">
      <label className="field"><span>Genre</span><input value={v.genre} onChange={(e) => set("genre", e.target.value)} /></label>
      <label className="field"><span>Overall tone</span><input value={v.tone} onChange={(e) => set("tone", e.target.value)} /></label>
      <label className="field"><span>Narration</span><select value={v.pov} onChange={(e) => set("pov", e.target.value)}>
        {Object.entries(boot.pov_labels).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="field"><span>Tense</span><select value={v.tense} onChange={(e) => set("tense", e.target.value)}>
        <option value="past">past</option><option value="present">present</option></select></label>
      <label className="field"><span>Main character (whose lens)</span><select value={v.mc_id} onChange={(e) => set("mc_id", e.target.value)}>
        <option value="">(none)</option>{state.characters.filter((c: any) => c.status !== "retired").map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      <label className="field"><span>Temperature (blank = model default)</span><input value={v.temperature} onChange={(e) => set("temperature", e.target.value)} placeholder="e.g. 0.8" /></label>
      <label className="field"><span>Target scene length (words)</span><input value={v.target_words} onChange={(e) => set("target_words", e.target.value.replace(/[^0-9]/g, ""))} placeholder="none" /></label>
      <label className="field"><span>Major events</span><select value={v.major_min} onChange={(e) => set("major_min", e.target.value)}>
        <option value="">off: earlier scenes need someone present (default)</option>
        <option value="5">importance 5 always eligible</option>
        <option value="4">importance 4+ always eligible</option>
        <option value="3">importance 3+ always eligible</option></select></label>
    </div>
    <div className="hint">Major events: by default an earlier scene can only enter the prompt when someone in it is present now. Turn this on so big plot events (a hidden registry, a death) can still be recalled when their people are elsewhere. They still compete for space by score.</div>
    <div className="hint">The main character is the lens of the story and always stays in the main tier. Leave them out of a scene to write a closed-door interlude they do not witness: in first person, such scenes are then labelled so the narrator never knows what happened there. In first person, earlier events the narrator did not witness are labelled so the model keeps them out of the narrator's knowledge. Temperature is sent only when set.</div>
    <div className="btns"><button className="btn primary" onClick={save}>Save story settings</button></div>
    <div className="panel-title" style={{ marginTop: 18 }}>Backups</div>
    <div className="hint">A copy of the story file is saved automatically before every accept, rename, merge, delete, undo and restore. The newest 20 are kept next to the story, in a .backups folder.</div>
    {backups == null ? <div className="empty">Loading…</div> : !backups.length ? <div className="empty">No backups yet: the first one is made on your next accept.</div> :
      backups.slice(0, 20).map((b: any) => (
        <div key={b.file} className="result" style={{ display: "flex", alignItems: "center", gap: 8, cursor: "default" }}>
          <div style={{ flex: 1 }}><div className="m">{b.when}</div><div>{b.reason.replace(/-/g, " ")} · {b.scenes ?? "?"} scenes</div></div>
          <button className="btn sm" onClick={async () => { if (await actions.restoreBackup(b)) loadBackups(); }}>Restore</button>
        </div>))}
  </div>);
}

function HistoryTab({ ctx }: { ctx: Ctx }) {
  const { state } = ctx;
  return (<>
    <div className="hint">Every profile change, with the scene it was accepted with. Blank scene = a direct author edit.</div>
    {state.history.map((h: any) => (
      <div key={h.id} className="result" style={{ cursor: "default" }}>
        <div className="m">{h.when} UTC · {h.seq ? `S${h.seq}` : "direct edit"} · {h.kind.replace("_", " ")}</div><div>{h.description}</div></div>))}
  </>);
}

// ====================================================================== connection settings
export function ConnectionModal({ close, mode, settings, setCfg, boot, apiKey, setApiKey, models, refreshModels }: any) {
  const [which, setWhich] = useState<"local" | "api">(mode);
  const c = settings[which];
  const [show, setShow] = useState(false);
  return (
    <Modal title="Connection" subtitle="Each mode keeps its own settings. Switching never sends anything and never changes your story." onClose={close}
      footer={<button className="btn primary" onClick={close}>Done</button>}>
      <div className="segmented" style={{ alignSelf: "flex-start" }}>
        <button className={which === "local" ? "on" : ""} onClick={() => setWhich("local")}>Local</button>
        <button className={which === "api" ? "on" : ""} onClick={() => setWhich("api")}>API</button>
      </div>
      {which !== mode && <div className="hint">You are editing {which === "local" ? "Local" : "API"} settings; the active mode is {mode === "local" ? "Local" : "API"} (switch in the top bar).</div>}
      {which === "local" ? (<>
        <div className="grid2">
          <label className="field"><span>Runner</span><select value={c.runner} onChange={(e) => setCfg({ runner: e.target.value, url: boot.runners[e.target.value] }, "local")}>
            {Object.keys(boot.runners).map((r) => <option key={r} value={r}>{r}</option>)}</select></label>
          <label className="field"><span>URL (this computer only)</span><input value={c.url} onChange={(e) => setCfg({ url: e.target.value }, "local")} /></label>
        </div>
        <label className="field"><span>Model</span>
          <div style={{ display: "flex", gap: 6 }}><input list="local-models" value={c.model} onChange={(e) => setCfg({ model: e.target.value }, "local")} placeholder="Type or pick an installed model" />
            <datalist id="local-models">{models.local.map((m: string) => <option key={m} value={m} />)}</datalist>
            <button className="btn" onClick={() => refreshModels(false)}><RefreshCw size={12} />Refresh</button></div>
          <span className="help">{models.local.length ? `Installed: ${models.local.join(", ")}` : "No models listed yet. Start the runner, then Refresh."}</span></label>
        {c.runner === "Ollama" && <label className="check"><input type="checkbox" checked={!!c.disable_thinking} onChange={(e) => setCfg({ disable_thinking: e.target.checked }, "local")} />
          <span>Disable thinking<div className="hint">Keep on for reasoning models such as Gemma 4; otherwise they can spend the whole output reserve thinking and return no prose.</div></span></label>}
        <div className="info">{`Jiraiya talks to a runner already running on this computer and never downloads models.
• Ollama: start the Ollama app (or \`ollama serve\`), check \`ollama list\`, then Refresh.
• LM Studio / llama.cpp: start the local server and choose the OpenAI-compatible runner (llama.cpp usually uses port 8080).
• Ollama silently truncates prompts longer than its active context; after a reply, Memory shows that context and offers “Use as W”.`}</div>
      </>) : (<>
        <div className="grid2">
          <label className="field"><span>Preset</span><select value={c.preset} onChange={(e) => setCfg({ preset: e.target.value, ...(boot.presets[e.target.value] ? { url: boot.presets[e.target.value] } : {}) }, "api")}>
            {Object.keys(boot.presets).map((p) => <option key={p} value={p}>{p}</option>)}</select></label>
          <label className="field"><span>Base URL (HTTPS)</span><input value={c.url} onChange={(e) => setCfg({ url: e.target.value }, "api")} /></label>
          <label className="field"><span>Model ID</span><input list="api-models" value={c.model} onChange={(e) => setCfg({ model: e.target.value }, "api")} placeholder="e.g. a chat model ID" />
            <datalist id="api-models">{models.api.map((m: string) => <option key={m} value={m} />)}</datalist></label>
          <label className="field"><span>Output-limit field</span><select value={c.token_field} onChange={(e) => setCfg({ token_field: e.target.value }, "api")}>
            <option value="max_completion_tokens">max_completion_tokens</option><option value="max_tokens">max_tokens (older servers)</option></select></label>
        </div>
        <label className="field"><span>API key</span>
          <div style={{ display: "flex", gap: 6 }}><input type={show ? "text" : "password"} value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="Kept in memory for this session only" autoComplete="off" spellCheck={false} />
            <button className="btn ghost" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</button>
            <button className="btn" onClick={() => setApiKey("")}>Clear</button>
            <button className="btn" onClick={() => refreshModels(false)} disabled={mode !== "api"} title={mode !== "api" ? "Switch to API mode first" : ""}><RefreshCw size={12} />List models</button></div></label>
        <div className="info">{`The key is never saved: it is cleared when the host changes, when you switch to Local and when you quit.
Generate sends the packed prompt shown in Memory to this host and may incur charges. The first send to each host asks for confirmation.`}</div>
      </>)}
    </Modal>
  );
}

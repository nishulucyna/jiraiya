// Shared UI primitives: modal shell, a declarative form modal, choice/confirm prompts, toasts.
import { ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";

export type Option = { value: string; label: string };
export type Field = {
  key: string;
  label?: string;
  kind?: "text" | "textarea" | "select" | "number" | "checkbox" | "info" | "password";
  options?: Option[];
  help?: string;
  rows?: number;
  placeholder?: string;
  half?: boolean;
  dynamic?: (v: Record<string, any>) => string;
  list?: string[]; // datalist suggestions for text fields
};

export function Modal(props: { title: string; subtitle?: string; wide?: boolean; onClose: () => void;
  children: ReactNode; footer?: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); props.onClose(); } };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [props.onClose]);
  return (
    <div className="scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) props.onClose(); }}>
      <div className={"modal" + (props.wide ? " wide" : "")} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div>
            <h2>{props.title}</h2>
            {props.subtitle && <p>{props.subtitle}</p>}
          </div>
          <button className="icon-btn" onClick={props.onClose} aria-label="Close"><X size={16} /></button>
        </div>
        <div className="modal-body">{props.children}</div>
        {props.footer && <div className="modal-foot">{props.footer}</div>}
      </div>
    </div>
  );
}

export type FormSpec = {
  title: string;
  subtitle?: string;
  fields: Field[];
  initial?: Record<string, any>;
  submitLabel?: string;
  wide?: boolean;
  validate?: (v: Record<string, any>) => string | null;
  onChange?: (v: Record<string, any>, prev: Record<string, any>) => Record<string, any> | void;
};

function FormModal({ spec, done }: { spec: FormSpec; done: (v: Record<string, any> | null) => void }) {
  const [vals, setVals] = useState<Record<string, any>>(() => {
    const v: Record<string, any> = {};
    for (const f of spec.fields) v[f.key] = spec.initial?.[f.key] ?? (f.kind === "checkbox" ? false : "");
    return v;
  });
  const [error, setError] = useState<string | null>(null);
  const set = (key: string, value: any) => setVals((prev) => {
    let next = { ...prev, [key]: value };
    const patch = spec.onChange?.(next, prev);
    if (patch) next = { ...next, ...patch };
    return next;
  });
  const submit = () => {
    const err = spec.validate?.(vals) ?? null;
    if (err) { setError(err); return; }
    done(vals);
  };
  const rows: Field[][] = [];
  for (const f of spec.fields) {
    const last = rows[rows.length - 1];
    if (f.half && last && last.length === 1 && last[0].half) last.push(f);
    else rows.push([f]);
  }
  return (
    <Modal title={spec.title} subtitle={spec.subtitle} wide={spec.wide} onClose={() => done(null)}
      footer={<>
        <button className="btn ghost" onClick={() => done(null)}>Cancel</button>
        <button className="btn primary" onClick={submit}>{spec.submitLabel || "Save"}</button>
      </>}>
      {rows.map((row, i) => (
        <div key={i} className={row.length > 1 ? "grid2" : undefined}>
          {row.map((f) => <FieldView key={f.key} f={f} vals={vals} set={set} onEnter={submit} />)}
        </div>
      ))}
      {error && <div className="error-text">{error}</div>}
    </Modal>
  );
}

function FieldView({ f, vals, set, onEnter }: { f: Field; vals: Record<string, any>; set: (k: string, v: any) => void;
  onEnter: () => void }) {
  const v = vals[f.key];
  const listId = f.list ? `dl-${f.key}` : undefined;
  if (f.kind === "info") {
    const text = f.dynamic ? f.dynamic(vals) : String(v ?? "");
    return text ? <div className="info">{text}</div> : null;
  }
  if (f.kind === "checkbox") {
    return <label className="check"><input type="checkbox" checked={!!v} onChange={(e) => set(f.key, e.target.checked)} />
      <span>{f.label}{f.help && <div className="hint">{f.help}</div>}</span></label>;
  }
  let control: ReactNode;
  if (f.kind === "textarea") {
    control = <textarea rows={f.rows || 3} value={v ?? ""} placeholder={f.placeholder} onChange={(e) => set(f.key, e.target.value)} />;
  } else if (f.kind === "select") {
    control = <select value={v ?? ""} onChange={(e) => set(f.key, e.target.value)}>
      {(f.options || []).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>;
  } else {
    control = <>
      <input type={f.kind === "password" ? "password" : f.kind === "number" ? "number" : "text"} value={v ?? ""}
        placeholder={f.placeholder} list={listId} onChange={(e) => set(f.key, e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") onEnter(); }} />
      {f.list && <datalist id={listId}>{f.list.map((x) => <option key={x} value={x} />)}</datalist>}
    </>;
  }
  return <label className="field"><span>{f.label}</span>{control}{f.help && <span className="help">{f.help}</span>}</label>;
}

export type Choice = { key: string; label: string; primary?: boolean; danger?: boolean };

function ChoiceModal({ title, message, detail, choices, done }: { title: string; message: string; detail?: string;
  choices: Choice[]; done: (k: string | null) => void }) {
  return (
    <Modal title={title} onClose={() => done(null)} footer={<>{choices.map((c) => (
      <button key={c.key} className={"btn" + (c.primary ? " primary" : "") + (c.danger ? " danger" : "")}
        onClick={() => done(c.key)}>{c.label}</button>))}</>}>
      <div style={{ whiteSpace: "pre-wrap" }}>{message}</div>
      {detail && <div className="info" style={{ maxHeight: 320, overflow: "auto" }}>{detail}</div>}
    </Modal>
  );
}

export function useModals() {
  const [stack, setStack] = useState<ReactNode[]>([]);
  const push = useCallback((make: (close: () => void) => ReactNode) => {
    let node: ReactNode = null;
    const close = () => setStack((s) => s.filter((n) => n !== node));
    node = make(close);
    setStack((s) => [...s, node]);
  }, []);
  const form = useCallback((spec: FormSpec) => new Promise<Record<string, any> | null>((resolve) => {
    push((close) => <FormModal key={Math.random()} spec={spec} done={(v) => { close(); resolve(v); }} />);
  }), [push]);
  const choose = useCallback((title: string, message: string, choices: Choice[], detail?: string) =>
    new Promise<string | null>((resolve) => {
      push((close) => <ChoiceModal key={Math.random()} title={title} message={message} detail={detail} choices={choices}
        done={(k) => { close(); resolve(k); }} />);
    }), [push]);
  const confirm = useCallback(async (title: string, message: string, yes = "Continue", danger = false) =>
    (await choose(title, message, [{ key: "no", label: "Cancel" }, { key: "yes", label: yes, primary: !danger, danger }])) === "yes",
  [choose]);
  const custom = useCallback((make: (close: () => void) => ReactNode) => push((close) => make(close)), [push]);
  return { nodes: stack, form, choose, confirm, custom };
}

export type Toast = { id: number; text: string; tone?: "error" | "warn" | "info" };
export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const seq = useRef(0);
  const toast = useCallback((text: string, tone: Toast["tone"] = "info", ms = 4500) => {
    const id = ++seq.current;
    setToasts((t) => [...t.slice(-3), { id, text, tone }]);
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), ms);
  }, []);
  const view = useMemo(() => (
    <div className="toasts">{toasts.map((t) => <div key={t.id} className={"toast " + (t.tone || "")}>{t.text}</div>)}</div>
  ), [toasts]);
  return { toast, view };
}

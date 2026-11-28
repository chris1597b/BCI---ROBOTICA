import { useEffect, useState } from "react";
import "./analysisWorkspace.css";

type View = "analysis" | "calibration" | "sessions";
type Band = "delta" | "theta" | "alpha" | "beta" | "gamma";
type Source = "recording" | "synthetic";
type Session = {
  id: string; name: string; created: string; source: Source; rate: number;
  samples: number; good_samples: number; windows: number; calibratable: boolean;
  kind?: "blink" | "attention"; outcome?: "complete" | "partial"; trials?: number; confirmed?: number;
  phase_windows: { rest: number; focus: number };
  powers: Record<"rest" | "focus", Record<Band, number | null>>;
  calibration: null | {
    threshold_on: number; threshold_off: number;
    holdout: { focus_detection_rate: number; rest_false_activation_rate: number; focus_windows: number; rest_windows: number };
  };
};
const BANDS: Band[] = ["delta", "theta", "alpha", "beta", "gamma"];
const PAGE_SIZE = 50;
const local = ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
const number = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });
const date = new Intl.DateTimeFormat("es-CO", { dateStyle: "medium", timeStyle: "short" });
const sourceLabel = (s: Source) => s === "synthetic" ? "Sintética" : "Grabación";
const errorText = (e: unknown) => e instanceof Error ? e.message : "No se pudo completar la operación.";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  if (!local) throw new Error("Abre el laboratorio en localhost para trabajar con archivos de esta laptop.");
  let response: Response;
  try { response = await fetch(url, init); }
  catch { throw new Error("Se perdió la conexión con el servidor local."); }
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw new Error("El servicio de análisis local no está disponible. Inicia el backend del laboratorio.");
  }
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Revisa los parámetros del archivo.");
  return result as T;
}

function AnalysisResult({ session }: { session: Session }) {
  const raw = session.kind && <span>Captura guardada automáticamente en el backend.</span>;
  if (session.kind === "blink") return <section className="lab-card"><h2>Resultado de parpadeos</h2>
    <p>{sourceLabel(session.source)} · {session.trials} ensayos · {session.confirmed} confirmados · {session.samples} muestras RAW</p>
    <div className="lab-actions">{raw}</div></section>;
  return <section className="lab-card">
    <div className="lab-title"><h2>Resultado del análisis</h2><span className="lab-tag">{sourceLabel(session.source)}</span></div>
    <p className="lab-file-name">{session.name}</p>
    <dl className="lab-stats">
      <div><dt>Muestras RAW</dt><dd>{number.format(session.samples)}</dd></div>
      <div><dt>Contacto óptimo</dt><dd>{number.format(100 * session.good_samples / session.samples)} %</dd></div>
      <div><dt>Ventanas útiles</dt><dd>{number.format(session.windows)}</dd></div>
    </dl>
    <h3>Potencia por banda</h3>
    <p>Mediana por condición en ventanas de 4 s, con 50 % de solapamiento.</p>
    <table className="lab-table"><thead><tr><th>Banda</th><th>Reposo · {session.phase_windows.rest} ventanas</th><th>Tarea · {session.phase_windows.focus} ventanas</th></tr></thead>
      <tbody>{BANDS.map(band => <tr key={band}><th scope="row">{band.toUpperCase()}</th>{(["rest", "focus"] as const).map(phase => {
        const value = session.powers[phase][band];
        return <td key={phase}>{value === null ? "—" : value.toLocaleString("es-CO", { maximumSignificantDigits: 4 })}</td>;
      })}</tr>)}</tbody></table>
    <div className="lab-actions">{raw}</div>
  </section>;
}

export function AnalysisWorkspace({ view }: { view: View }) {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [busy, setBusy] = useState<"analysis" | "calibration" | "history" | null>(null);
  const [loading, setLoading] = useState(true);
  const [more, setMore] = useState(false);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState("");
  const [analyzing, setAnalyzing] = useState<string | null>(null);
  const [calibrating, setCalibrating] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const candidates = view === "sessions" ? sessions : sessions.filter(s => s.kind !== "blink");
  const selected = candidates.find(item => item.id === selectedId) ?? candidates[0];

  useEffect(() => {
    const refresh = (e: Event) => { setSelectedId((e as CustomEvent<string>).detail); setReload(n => n + 1); };
    window.addEventListener("bci-training-saved", refresh);
    return () => window.removeEventListener("bci-training-saved", refresh);
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    request<Session[]>(`/api/v1/sessions?limit=${PAGE_SIZE}`).then(items => {
      if (active) { setSessions(items); setMore(items.length === PAGE_SIZE); setError(""); }
    }).catch(e => { if (active) setError(errorText(e)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [reload]);

  async function loadMore() {
    setBusy("history"); setError("");
    try {
      const items = await request<Session[]>(`/api/v1/sessions?limit=${PAGE_SIZE}&offset=${sessions.length}`);
      setSessions(prev => [...prev, ...items.filter(s => !prev.some(p => p.id === s.id))]);
      setMore(items.length === PAGE_SIZE);
    } catch (e) { setError(errorText(e)); } finally { setBusy(null); }
  }

  async function analyzeSession(session: Session) {
    if (busy) return;
    setAnalyzing(session.id);
    setBusy("analysis");
    setError("");
    try {
      const processed = await request<Session>(`/api/v1/analysis/auto?session_id=${session.id}`, {
        method: "POST",
      });
      setSessions(prev => prev.map(s => s.id === session.id ? processed : s));
      setSelectedId(processed.id);
    } catch (e) { setError(errorText(e)); } finally { setBusy(null); setAnalyzing(null); }
  }

  async function calibrateSession(session: Session) {
    if (busy) return;
    setCalibrating(session.id);
    setBusy("calibration");
    setError("");
    try {
      const processed = await request<Session>(`/api/v1/calibration/auto?session_id=${session.id}`, {
        method: "POST",
      });
      setSessions(prev => prev.map(s => s.id === session.id ? processed : s));
      setSelectedId(processed.id);
    } catch (e) { setError(errorText(e)); } finally { setBusy(null); setCalibrating(null); }
  }

  async function deleteSession(session: Session) {
    if (!window.confirm(`¿Eliminar la sesión "${session.name}"? Esta acción no se puede deshacer.`)) return;
    setDeleting(session.id);
    setError("");
    try {
      const response = await fetch(`/api/v1/sessions/${session.id}`, {
        method: "DELETE",
      });
      if (!response.ok) {
        const err = await response.json();
        throw new Error(err.detail || "No se pudo eliminar la sesión.");
      }
      setSessions(prev => prev.filter(s => s.id !== session.id));
      if (selectedId === session.id) setSelectedId("");
    } catch (e) { setError(errorText(e)); } finally { setDeleting(null); }
  }

  const selector = selected && <label className="lab-field">Sesión analizada
    <select value={selected.id} disabled={!!busy} onChange={e => setSelectedId(e.target.value)}>
      {candidates.map(s => <option key={s.id} value={s.id}>{s.name} · {sourceLabel(s.source)} · {date.format(new Date(s.created))}</option>)}
    </select></label>;

  return <div className="lab-workspace">
    {error && <div role="alert" className="lab-error">{error} <button type="button" onClick={() => setReload(x => x + 1)} disabled={!!busy || loading}>Actualizar historial</button></div>}
    {view === "analysis" && <>
      <section className="lab-card">
        <h2>Análisis de sesiones guardadas</h2>
        <p>Las sesiones de Attention Lab y Blink Lab se guardan automáticamente al terminar. Selecciona una para procesar con EEGProc.</p>
        {!sessions.length ? !error && <p>{loading ? "Cargando sesiones…" : "Aún no hay sesiones. Completa un entrenamiento en Attention Lab o Blink Lab para que aparezca aquí."}</p> :
          <div className="lab-history">{sessions.map(s => (
            <button type="button" className={s.id === selected?.id ? "selected" : ""} key={s.id} onClick={() => setSelectedId(s.id)} aria-pressed={s.id === selected?.id}>
              <span><strong>{s.name}</strong><small>{date.format(new Date(s.created))} · {s.kind === "blink" ? `${s.trials} ensayos` : `${s.rate} Hz · ${s.windows} ventanas`}{s.outcome === "partial" ? " · Parcial" : ""}</small></span>
              <span className="lab-tag">{sourceLabel(s.source)}</span>
              {s.kind === "attention" && s.outcome === "complete" && s.windows > 0 && !s.calibration && (
                <button className="button small" onClick={(e) => { e.stopPropagation(); analyzeSession(s); }} disabled={analyzing === s.id}>
                  {analyzing === s.id ? "Procesando…" : "Procesar EEGProc"}
                </button>
              )}
              {(s.kind === "attention" && s.windows > 0 && s.calibratable && !s.calibration) || (s.kind === "blink" && s.trials && s.trials > 0 && !s.calibration) && (
                <button className="button small" onClick={(e) => { e.stopPropagation(); calibrateSession(s); }} disabled={calibrating === s.id}>
                  {calibrating === s.id ? "Calibrando…" : "Calibrar detector automático"}
                </button>
              )}
            </button>
          ))}</div>}
        {more && <button className="lab-secondary" disabled={!!busy} onClick={loadMore}>Ver sesiones anteriores</button>}
      </section>
      {selected && <>{selector}<AnalysisResult session={selected} /></>}
    </>}
    {view === "calibration" && <section className="lab-card">
      <h2>Umbrales de atención</h2>
      <p>La calibración se calcula automáticamente al completar una sesión de seis ciclos con ventanas válidas de reposo y atención.</p>
      {selector}
      {selected ? <>
        <p><span className="lab-tag">{sourceLabel(selected.source)}</span></p>
        {selected.calibration ? <>
          <dl className="lab-stats"><div><dt>Activación eSense</dt><dd>{selected.calibration.threshold_on}</dd></div>
            <div><dt>Desactivación eSense</dt><dd>{selected.calibration.threshold_off}</dd></div></dl>
          <h3>Ciclos de prueba</h3>
          <p>Activación en reposo: <strong>{number.format(selected.calibration.holdout.rest_false_activation_rate * 100)} %</strong> de {selected.calibration.holdout.rest_windows} ventanas.<br />
            Detección en la tarea: <strong>{number.format(selected.calibration.holdout.focus_detection_rate * 100)} %</strong> de {selected.calibration.holdout.focus_windows} ventanas.</p>
          <p>Perfil guardado y listo para usar en el simulador.</p>
        </> : selected.calibratable ?
          <button className="lab-primary" disabled={!!busy} onClick={() => calibrateSession(selected)}>{busy === "calibration" ? "Calculando…" : "Calcular umbral automático"}</button> :
          <p>La calibración requiere una sesión de seis ciclos con ventanas válidas en ambas condiciones y atención eSense disponible.</p>} 
      </> : !error && <p>{loading ? "Cargando sesiones…" : "Procesa una sesión de atención en EEG Analysis para calibrar su umbral."}</p>}
      {more && <button className="lab-secondary" disabled={!!busy} onClick={loadMore}>Ver sesiones anteriores</button>}
    </section>}
    {view === "sessions" && <>
      <section className="lab-card"><div className="lab-title"><h2>Historial de análisis</h2><button className="lab-secondary" disabled={loading || !!busy} onClick={() => setReload(x => x + 1)}>Actualizar</button></div>
        {!sessions.length ? !error && <p>{loading ? "Cargando sesiones…" : "Aún no hay sesiones analizadas. Completa un entrenamiento para que aparezca aquí."}</p> :
          <div className="lab-history">{sessions.map(s => <button type="button" className={s.id === selected?.id ? "selected" : ""} key={s.id} onClick={() => setSelectedId(s.id)} aria-pressed={s.id === selected?.id}>
            <span><strong>{s.name}</strong><small>{date.format(new Date(s.created))} · {s.kind === "blink" ? `${s.trials} ensayos` : `${s.rate} Hz · ${s.windows} ventanas`}{s.outcome === "partial" ? " · Parcial" : ""}</small></span><span className="lab-tag">{sourceLabel(s.source)}</span>
          </button>)}</div>}
        {more && <button className="lab-secondary" onClick={loadMore} disabled={!!busy}>Ver sesiones anteriores</button>}
      </section>
      {selected && <AnalysisResult session={selected} />}
    </>}
  </div>;
}

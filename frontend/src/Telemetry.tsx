import { useState } from "react";
import { Icon, type Page } from "./LabShell";
import type { Snapshot } from "./types";

export function MetricStrip({ snapshot, blinkCount, source }: { snapshot: Snapshot; blinkCount: number | null; source: string }) {
  const quality = snapshot.connected ? snapshot.signal_quality : null;
  return <div className="metric-strip">
    <article className="readout cyan"><div><Icon name="cpu"/><span>Dispositivo</span></div><strong>{snapshot.connected ? "NeuroSky" : "—"}</strong><small>{source}</small></article>
    <article className="readout mint"><div><Icon name="attention"/><span>Atención</span></div><strong>{(snapshot.connected ? snapshot.attention : null) ?? "—"}<em> / 100</em></strong><small>Indicador eSense</small></article>
    <article className="readout violet"><div><Icon name="signal"/><span>Calidad EEG</span></div><strong>{quality ?? "—"}<em> / 200</em></strong><small>{quality === null ? "Esperando lectura" : quality === 0 ? "Contacto óptimo" : quality === 200 ? "Sin contacto" : "Contacto irregular"}</small></article>
    <article className="readout amber"><div><Icon name="blink"/><span>Parpadeos</span></div><strong>{blinkCount ?? "—"}</strong><small>{snapshot.source === "demo" ? "Eventos simulados" : blinkCount == null ? "Sin eventos recibidos" : "Eventos recibidos"}</small></article>
  </div>;
}

export function Scope({ snapshot, monitor }: { snapshot: Snapshot; monitor?: () => void }) {
  const data = snapshot.connected && snapshot.source !== "demo" ? snapshot.raw_window ?? [] : [];
  const limit = Math.max(10, Math.ceil(Math.max(0, ...data.map(Math.abs)) / 10) * 10);
  const points = data.map((n,i) => `${i * 1000 / Math.max(1,data.length-1)},${90 - 84*n/limit}`).join(" ");
  return <section className="scope-card plate"><header className="plate-head"><div className="panel-title"><span className="instrument-icon"><Icon name="monitor" size={21}/></span><div><h2>Señal EEG RAW</h2><p>Canal frontal · Fp1</p></div></div></header>
    <div className="scope-info"><span><i className={data.length ? "lit" : "lit idle"}/> Fp1</span><span>{data.length ? "EN TIEMPO REAL" : "SIN SEÑAL"}</span></div>
    <div className="oscilloscope"><div className="y-ticks"><span>+{limit}</span><span>0</span><span>−{limit}</span></div><div className="plot">{data.length > 1 ? <svg viewBox="0 0 1000 180" preserveAspectRatio="none" role="img" aria-label="Últimas muestras EEG recibidas"><polyline points={points}/></svg> : <span className="plot-empty">{snapshot.connected ? "Esperando muestras RAW" : "Conecta la banda para ver el EEG en tiempo real"}</span>}</div></div>
    <div className="axis"><span>0</span><span>Índice de muestra</span><span>{Math.max(0,data.length-1)}</span></div>
    <footer><span><i/> {data.length} muestras · amplitud RAW</span>{monitor && <button onClick={monitor}>Abrir monitor <Icon name="expand" size={13}/></button>}</footer>
  </section>;
}
export function Modules({ navigate, ready, demo, armed }: { navigate: (p: Page) => void; ready: boolean; demo: boolean; armed: boolean }) {
  const modules = [
    ["monitor", "Adquisición EEG", "Canal frontal Fp1", demo ? "Simulada" : ready ? "Recibiendo" : "En espera"],
    ["attention", "Entrenamiento", "Tareas de atención", "Abrir laboratorio"],
    ["blink", "Detector ocular", "Ensayos de parpadeo", "Abrir laboratorio"],
    ["simulator", "Simulador BCI", "Circuito virtual", armed ? "Armado" : "Desarmado"],
  ] as const;
  return <section className="plate modules"><header className="plate-head"><div><h2>Estado de módulos</h2><p>Herramientas del laboratorio</p></div><Icon name="layers"/></header>{modules.map(([id,title,sub,state])=><button key={id} onClick={()=>navigate(id)}><span className="module-icon"><Icon name={id}/></span><span className="module-name">{title}<small>{sub}</small></span><span className={id === "monitor" && (demo || ready) ? "module-state active" : "module-state"}>{state}</span><Icon name="expand" size={13}/></button>)}</section>;
}

export function Levitation({ snapshot, attention, setAttention, demo }: { snapshot: Snapshot; attention: number; setAttention: (n:number)=>void; demo:boolean }) {
  const [goal,setGoal]=useState(70);
  const valid=snapshot.connected && snapshot.signal_quality===0 && snapshot.attention!==null && snapshot.attention>0;
  const value=valid ? snapshot.attention! : 0;
  return <section className="plate levitation"><header className="plate-head"><div><h2>Levitación de la esfera</h2><p>Biofeedback de atención · {demo ? "demostración" : "banda"}</p></div><Icon name="attention"/></header>
    <div className="orb-space"><div className="orb-goal" style={{bottom:`${12+goal*.72}%`}}><span>Objetivo {goal}</span></div><div className={`orb ${valid && value>=goal ? "raised" : ""}`} style={{bottom:`calc(${12+value*.72}% - 16px)`}}/></div>
    <p className="orb-result">{!valid ? "Esperando atención válida y contacto óptimo" : value>=goal ? "Objetivo alcanzado" : "Por debajo del objetivo"} · {valid ? value : "—"} / 100</p>
    <label>Umbral de práctica <b>{goal}</b><input type="range" min="1" max="100" value={goal} onChange={e=>setGoal(+e.target.value)}/></label>
    {demo && <label>Atención simulada <b>{attention}</b><input type="range" min="0" max="100" value={attention} onChange={e=>setAttention(+e.target.value)}/></label>}
  </section>;
}


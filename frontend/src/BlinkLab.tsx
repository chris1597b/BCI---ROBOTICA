import { useEffect, useRef, useState } from "react";
import type { Snapshot } from "./types";
import type { PacketListener } from "./useSerialMonitor";
import { classify, isMatch, rawCsv, resultsCsv, shuffleCues, WINDOW_MS } from "./blinkProtocol";
import type { Cue, Prediction, Result, Source, Trial } from "./blinkProtocol";
import { UploadStatus, useTrainingUpload } from "./trainingUpload";
import "./blinkLab.css";

type Props = {
  snapshot: Snapshot;
  active?: boolean;
  subscribePackets: (listener: PacketListener) => () => void;
};
type Stage = "idle" | "ready" | "capture" | "review" | "break" | "done";
const LABEL: Record<Cue,string> = {
  SINGLE_BLINK: "Un parpadeo", DOUBLE_BLINK: "Dos parpadeos",
  NATURAL_BLINK: "Parpadeo espontáneo", REST: "Reposo",
};
const PROMPT: Record<Cue,string> = {
  SINGLE_BLINK: "Parpadea una vez de forma voluntaria.",
  DOUBLE_BLINK: "Parpadea dos veces seguidas.",
  NATURAL_BLINK: "Mira al frente. Al terminar, indica si parpadeaste espontáneamente.",
  REST: "Mira al frente sin emitir un comando.",
};
const DETECTION: Record<Prediction,string> = {
  SINGLE:"Simple", DOUBLE:"Doble", NONE:"Sin comando", AMBIGUOUS:"Patrón ambiguo", UNAVAILABLE:"Sin lectura válida",
};

function saveCsv(filename: string, contents: string) {
  const url = URL.createObjectURL(new Blob(["\uFEFF",contents],{type:"text/csv;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Trace({trial}: {trial: Trial | null}) {
  const samples = trial?.samples ?? [];
  const skip = Math.max(1,Math.ceil(samples.length / 600));
  let max = 1;
  for (const sample of samples) max = Math.max(max, Math.abs(sample.value));
  const path = samples.filter((_,i)=>i % skip === 0).map(s =>
    `${(s.offset / WINDOW_MS * 600).toFixed(1)},${(50 - s.value / max * 42).toFixed(1)}`).join(" ");
  return <div className="bl-trace">
    <svg viewBox="0 0 600 100" preserveAspectRatio="none" role="img" aria-label="EEG frontal y tiempos de los eventos en la ventana de captura">
      {[25,50,75].map(y=><line key={y} x1="0" x2="600" y1={y} y2={y} stroke="#253247" />)}
      {path && <polyline points={path} fill="none" stroke="#48d6e8" strokeWidth="1.5" />}
      {trial?.pulses.map((p,i)=><line key={i} x1={p.offset / WINDOW_MS * 600} x2={p.offset / WINDOW_MS * 600} y1="12" y2="88" stroke="#d7ba77" strokeWidth="2" />)}
    </svg>
    {!samples.length && !trial?.pulses.length && <span>{trial?.source === "demo" ? "Esperando evento simulado" : "Esperando muestras"}</span>}
  </div>;
}

export default function BlinkLab({snapshot,subscribePackets,active:isVisible=true}: Props) {
  const upload = useTrainingUpload();
  const [stage,setStage] = useState<Stage>("idle");
  const [cues,setCues] = useState<Cue[]>([]);
  const [source,setSource] = useState<Source>("demo");
  const [results,setResults] = useState<Result[]>([]);
  const [threshold,setThreshold] = useState(90);
  const [minInterval,setMinInterval] = useState(150);
  const [maxInterval,setMaxInterval] = useState(600);
  const [elapsed,setElapsed] = useState(0);
  const [restUntil,setRestUntil] = useState(0);
  const [restLeft,setRestLeft] = useState(0);
  const [review,setReview] = useState<Trial | null>(null);
  const [sessionId,setSessionId] = useState("");
  const [backendSessionId, setBackendSessionId] = useState<string | null>(null);
  const [calibratingBlink, setCalibratingBlink] = useState(false);
  const [blinkCalibration, setBlinkCalibration] = useState<{min_strength: number; min_interval_ms: number; max_interval_ms: number; accuracy: number} | null>(null);
  const active = useRef<Trial | null>(null);
  const seenNative = useRef(false);
  const mode = snapshot.source;
  const canCapture = snapshot.signal_quality === 0 && (mode === "demo" || (mode === "serial" && snapshot.connected));
  const sourceOK = source === mode && canCapture;
  const knobsOK = Number.isInteger(threshold) && threshold >= 1 && threshold <= 255 &&
    Number.isInteger(minInterval) && minInterval > 0 && Number.isInteger(maxInterval) &&
    minInterval < maxInterval && maxInterval < WINDOW_MS;

  useEffect(() => {
    if (mode !== "serial" || !snapshot.connected) seenNative.current = false;
  },[mode,snapshot.connected]);
  useEffect(() => subscribePackets((packet,now,quality) => {
    if ((packet.blinkStrength ?? 0) > 0) seenNative.current = true;
    const t = active.current;
    if (!t || t.source !== "serial") return;
    const offset = now - t.started;
    if (offset < 0 || offset >= WINDOW_MS) return;
    if (quality !== 0) t.signalOK = false;
    if (packet.rawEeg !== undefined) {
      const last = t.samples[t.samples.length-1]?.offset ?? 0;
      if (offset - last > 500) t.signalOK = false;
      t.samples.push({offset,value:packet.rawEeg,quality});
    }
    if (packet.blinkStrength !== undefined && packet.blinkStrength > 0) {
      t.nativeObserved = true;
      t.pulses.push({offset,strength:packet.blinkStrength});
    }
  }),[subscribePackets]);
  useEffect(() => {
    if (stage === "capture" && active.current && !sourceOK) active.current.signalOK = false;
  },[stage,sourceOK]);
  useEffect(() => {
    if (isVisible || stage !== "capture" || !active.current) return;
    active.current.signalOK = false;
    setReview(active.current);
    active.current = null;
    setStage("review");
  },[isVisible,stage]);
  useEffect(() => {
    if (stage !== "capture") return;
    const onVisibility = () => { if (document.hidden && active.current) active.current.signalOK = false; };
    document.addEventListener("visibilitychange",onVisibility);
    const timer = window.setInterval(() => {
      const t = active.current;
      if (!t) return;
      const ms = Date.now() - t.started;
      setElapsed(Math.min(ms,WINDOW_MS));
      if (ms < WINDOW_MS) return;
      if (t.source === "serial" && (t.samples[t.samples.length-1]?.offset ?? 0) < WINDOW_MS - 500) t.signalOK = false;
      active.current = null;
      setReview(t);
      setStage("review");
    },80);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange",onVisibility); };
  },[stage]);
  useEffect(() => {
    if (stage !== "break") return;
    const update = () => setRestLeft(Math.max(0,Math.ceil((restUntil-Date.now()) / 1000)));
    update();
    const timer = window.setInterval(update,300);
    return () => clearInterval(timer);
  },[stage,restUntil]);

  // Capturar el session_id real que genera el backend al guardar la captura
  useEffect(() => {
    const handler = (e: CustomEvent<string>) => {
      setBackendSessionId(e.detail);
    };
    window.addEventListener("bci-training-saved", handler as EventListener);
    return () => window.removeEventListener("bci-training-saved", handler as EventListener);
  }, []);

  // Auto-calibrar detector de parpadeos al terminar y guardar la sesión
  useEffect(() => {
    if (stage === "done" && backendSessionId && !blinkCalibration && !calibratingBlink) {
      autoCalibrateBlink();
    }
  }, [stage, backendSessionId, blinkCalibration, calibratingBlink]);

  function start() {
    if (mode === "thinkgear" || !canCapture || !knobsOK || upload.pending) return;
    upload.reset();
    setSource(mode);
    setResults([]);
    setCues(shuffleCues());
    setSessionId(crypto.randomUUID());
    setReview(null);
    setStage("ready");
  }
  function capture() {
    if (!sourceOK || !cues[results.length]) return;
    active.current = {
      number:results.length+1, cue:cues[results.length], source, started:Date.now(), pulses:[], samples:[],
      signalOK:true, nativeObserved:source === "demo" || seenNative.current, threshold,minInterval,maxInterval,
    };
    setElapsed(0);
    setReview(null);
    setStage("capture");
  }
  function simulate() {
    const t = active.current;
    if (t?.source !== "demo" || !sourceOK) return;
    const offset = Date.now() - t.started;
    if (offset < WINDOW_MS) t.pulses.push({offset,strength:150});
  }
  function finishSession(final: Result[]) {
    setStage("done");
    if (!final.length) return;
    upload.submit({
      version: 1, kind: "blink", source: source === "demo" ? "synthetic" : "recording",
      started_at: new Date(final[0].trial.started).toISOString(),
      outcome: final.length === cues.length ? "complete" : "partial",
      trials: final.map(({trial:t,prediction,confirmed}) => ({
        number:t.number, cue:t.cue, prediction, confirmed, started:t.started, signalOK:t.signalOK,
        nativeObserved:t.nativeObserved, threshold:t.threshold, minInterval:t.minInterval, maxInterval:t.maxInterval,
        pulses:t.pulses.map(p=>[p.offset,p.strength]), samples:t.samples.map(s=>[s.offset,s.value,s.quality]),
      })),
    });
  }
  async function autoCalibrateBlink() {
    if (!backendSessionId) return;
    setCalibratingBlink(true);
    try {
      const response = await fetch(`/api/v1/calibration/auto?session_id=${backendSessionId}`, {
        method: "POST",
      });
      if (!response.ok) {
        const err = await response.json();
        throw new Error(err.detail || "Error al calibrar");
      }
      const data = await response.json();
      setBlinkCalibration({
        min_strength: data.blink_min_strength,
        min_interval_ms: data.blink_min_interval_ms,
        max_interval_ms: data.blink_double_window_ms,
        accuracy: data.accuracy,
      });
    } catch (e) {
      setErrorPrev(e instanceof Error ? e.message : "Error de calibración");
    } finally {
      setCalibratingBlink(false);
    }
  }

  const [errorPrev, setErrorPrev] = useState("");

  function confirm(confirmed: boolean) {
    if (!review) return;
    const next = [...results,{trial:review,prediction:classify(review),confirmed}];
    setResults(next);
    if (next.length === cues.length) finishSession(next);
    else if (next.length % 10 === 0) { setRestUntil(Date.now()+15000); setRestLeft(15); setStage("break"); }
    else setStage("ready");
  }
  const eligible = results.filter(r => isMatch(r) !== null);
  const correct = eligible.filter(r => isMatch(r)).length;
  const preview = active.current ?? review;
  const configuring = stage === "idle" || stage === "done";
  return <section className="blink-lab" aria-label="Protocolo de parpadeos">
    <div className="bl-main">
      <div className="bl-heading"><h2>Entrenamiento ocular</h2><span className="bl-chip">{(configuring ? mode : source) === "demo" ? "Demo manual" : "Banda NeuroSky"}</span></div>
      <div className="bl-stimulus" aria-live="polite">
        <span className="bl-kicker">{stage === "capture" || stage === "review" ? `Ensayo ${results.length+1} de 120` : "Protocolo de parpadeos"}</span>
        <h3>{stage === "capture" && preview ? LABEL[preview.cue] : stage === "review" ? "Confirma el ensayo" : stage === "break" ? "Descanso" : stage === "done" ? "Sesión finalizada" : stage === "ready" ? "Prepara el siguiente ensayo" : "Entrena tu parpadeo"}</h3>
        <p>{stage === "capture" && preview ? PROMPT[preview.cue] : stage === "review" && review ? `Consigna: ${LABEL[review.cue]}. Indica si la realizaste.` :
          stage === "break" ? "Relaja la vista antes de continuar." : stage === "done" ? `${results.length} ensayos registrados. El guardado es automático si registraste ensayos.` :
          stage === "ready" ? "La consigna aparecerá al comenzar la ventana de tres segundos." :
          "Practica parpadeos simples, dobles, espontáneos y reposo en 120 ensayos aleatorios. Al finalizar se guardan en esta laptop."}</p>
        {stage === "capture" && <><progress value={elapsed} max={WINDOW_MS} aria-label="Tiempo del ensayo" />{source === "demo" && <button className="bl-primary" onClick={simulate}>Simular un pulso</button>}</>}
        {(stage === "idle" || stage === "done") && <>
          <button className="bl-primary" disabled={!canCapture || !knobsOK || upload.pending} onClick={start}>{stage === "done" ? "Iniciar otra sesión" : "Preparar sesión"}</button>
          {stage === "done" && results.length > 0 && calibratingBlink && (
            <p className="bl-notice">Calibrando detector automáticamente…</p>
          )}
          {stage === "done" && results.length > 0 && !calibratingBlink && !blinkCalibration && backendSessionId && (
            <button className="bl-primary" disabled={calibratingBlink} onClick={autoCalibrateBlink}>
              Calibrar detector automático
            </button>
          )}
          {stage === "done" && results.length > 0 && !calibratingBlink && !blinkCalibration && !backendSessionId && (
            <button className="bl-primary" disabled={calibratingBlink} onClick={autoCalibrateBlink}>
              Calibrar detector automático
            </button>
          )}
          {blinkCalibration && (
            <p className="bl-notice">Detector calibrado: intensidad ≥{blinkCalibration.min_strength}, intervalo {blinkCalibration.min_interval_ms}-{blinkCalibration.max_interval_ms} ms, precisión {Math.round(blinkCalibration.accuracy*100)} %.</p>
          )}
        </>}
        {stage === "ready" && <button className="bl-primary" disabled={!sourceOK} onClick={capture}>Comenzar ensayo</button>}
        {stage === "break" && <button className="bl-primary" disabled={restLeft>0} onClick={()=>setStage("ready")}>{restLeft>0 ? `Descanso · ${restLeft} s` : "Continuar"}</button>}
        {stage === "review" && <div className="bl-actions"><button className="bl-primary" onClick={()=>confirm(true)}>Sí, lo realicé</button><button onClick={()=>confirm(false)}>Marcar como no realizado</button></div>}
      </div>
      {(!canCapture || (!configuring && !sourceOK)) && <p className="bl-notice">{!configuring && source !== mode ? "Vuelve a la fuente con la que iniciaste la sesión." : mode === "thinkgear" ? "Para registrar los paquetes y el EEG completo del ensayo, conecta la banda por Bluetooth en el monitor EEG." : "El entrenamiento requiere conexión y calidad de contacto 0."}</p>}
      <div className="bl-heading"><h3>Ventana del ensayo</h3><span>0 – 3 s</span></div>
      <Trace trial={preview} />
      <p className="bl-caption">{(preview?.source ?? mode) === "demo" ? "Ámbar · pulsos simulados con el botón" : "Cian · EEG frontal    Ámbar · eventos blinkStrength"}</p>
      {stage === "review" && review && <p className="bl-notice">Resultado del detector · {DETECTION[classify(review)]}{!review.nativeObserved && " · La banda aún no ha enviado blinkStrength."}</p>}
    </div>
    <aside className="bl-side">
      <div className="bl-heading"><h2>Sesión</h2><span className="bl-chip">4 clases</span></div>
      <dl className="bl-metrics"><div><dt>Ensayos guardados</dt><dd>{results.length} / 120</dd></div><div><dt>Ensayos evaluables</dt><dd>{eligible.length}</dd></div><div><dt>Comandos esperados acertados</dt><dd>{eligible.length ? `${correct} / ${eligible.length}` : "—"}</dd></div></dl>
      <p className="bl-caption">Se espera un comando en las consignas simples y dobles. Los eventos espontáneos y el reposo sirven para medir activaciones accidentales.</p>
      <details className="bl-settings"><summary>Ajustes del detector</summary>
        <label>Intensidad mínima <input type="number" min="1" max="255" disabled={!configuring} value={threshold} onChange={e=>setThreshold(Number(e.target.value))} /></label>
        <label>Intervalo mínimo (ms) <input type="number" min="1" max="2998" disabled={!configuring} value={minInterval} onChange={e=>setMinInterval(Number(e.target.value))} /></label>
        <label>Intervalo máximo (ms) <input type="number" min="2" max="2999" disabled={!configuring} value={maxInterval} onChange={e=>setMaxInterval(Number(e.target.value))} /></label>
        {!knobsOK && <p>Usa intensidad de 1 a 255 e intervalos crecientes entre 1 y 2999 ms.</p>}
      </details>
      <UploadStatus upload={upload}/>
      <div className="bl-exports">
        {(stage === "ready" || stage === "break") && <button onClick={()=>finishSession(results)}>Finalizar sesión</button>}
      </div>
    </aside>
  </section>;
}

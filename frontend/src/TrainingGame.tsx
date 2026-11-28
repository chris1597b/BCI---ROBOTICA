import { useEffect, useRef, useState } from "react";
import { UploadStatus, useTrainingUpload } from "./trainingUpload";
import { TrainingRecorder } from "./trainingRecorder";

export type TrainingPhase = "rest" | "focus" | "response";
export type TrainingContext = { phase: TrainingPhase; cycle: number; targetPresent: boolean };
type GamePhase = "idle" | TrainingPhase | "complete";

type Props = {
  ready: boolean;
  sampleCount: number;
  onStart: () => void;
  onContext: (context: TrainingContext) => void;
  onAnswer: (cycle: number, targets: number, answer: number, correct: boolean) => void;
  onFinish: (outcome: "complete" | "partial", rate: number) => object | null;
  onExport: () => void;
  injectSample?: (packet: any) => void;
};

const CYCLES = 6;
const BLOCK_SECONDS = 20;

export default function TrainingGame({ ready, sampleCount, onStart, onContext, onAnswer, onFinish, onExport, injectSample }: Props) {
  const [phase, setPhase] = useState<GamePhase>("idle");
  const [cycle, setCycle] = useState(1);
  const [seconds, setSeconds] = useState(BLOCK_SECONDS);
  const [target, setTarget] = useState(false);
  const [answer, setAnswer] = useState("");
  const [correctBlocks, setCorrectBlocks] = useState(0);
  const [finishedReason, setFinishedReason] = useState("");
  const upload = useTrainingUpload();
  const [rate, setRate] = useState("512");
  const rateOK = Number(rate) > 90 && Number(rate) <= 4096;

  // Recorder propio: gestiona las muestras y genera el payload para el backend
  const recorderRef = useRef<TrainingRecorder | null>(null);
  const finishRef = useRef<(outcome: "complete" | "partial") => void>(finish);
  finishRef.current = finish;

  const finish = (outcome: "complete" | "partial") => {
    const payload = onFinish(outcome, Number(rate));
    if (payload) {
      upload.submit(payload);
    } else if (recorderRef.current) {
      // Generar payload automáticamente desde el recorder interno
      const capture = recorderRef.current.capture(outcome, Number(rate));
      if (capture.rows.length > 0) {
        upload.submit(capture);
      } else {
        // Payload mínimo sin muestras RAW (para sesiones de prueba sin señal real)
        upload.submit({
          version: 1, kind: "attention", outcome, sample_rate: Number(rate), source: "recording",
          started_at: new Date().toISOString(),
          rows: [],
        });
      }
    }
  };

  const callbackRef = useRef({ onContext, finish });
  useEffect(() => { callbackRef.current = { onContext, finish }; });

  useEffect(() => {
    if (phase !== "rest" && phase !== "focus") return;
    setSeconds(BLOCK_SECONDS);
    if (phase === "focus") {
      targetCountRef.current = 0;
      // Iniciar un nuevo segmento de muestras para este ciclo/fase
    }
    const start = performance.now();
    const showStimulus = () => {
      const isTarget = Math.random() < 0.38;
      if (phase === "focus" && isTarget) targetCountRef.current += 1;
      setTarget(isTarget);
      callbackRef.current.onContext({ phase, cycle, targetPresent: isTarget });
    };
    showStimulus();
    const stimulusTimer = setInterval(showStimulus, 1000);
    const countdownTimer = setInterval(() => {
      const remaining = Math.max(0, Math.ceil((BLOCK_SECONDS * 1000 - (performance.now() - start)) / 1000));
      setSeconds(remaining);
    }, 200);
    const endTimer = setTimeout(() => {
      setTarget(false);
      if (phase === "rest") setPhase("focus");
      else {
        callbackRef.current.onContext({ phase: "response", cycle, targetPresent: false });
        setPhase("response");
      }
    }, BLOCK_SECONDS * 1000);
    return () => { clearInterval(stimulusTimer); clearInterval(countdownTimer); clearTimeout(endTimer); };
  }, [phase, cycle]);

  const targetCountRef = useRef(0);

  useEffect(() => {
    if ((phase === "rest" || phase === "focus" || phase === "response") && !ready) {
      setFinishedReason("Captura interrumpida al salir del juego o perder la señal válida.");
      setPhase("complete");
      callbackRef.current.finish("partial");
    }
  }, [phase, ready]);

  const start = () => {
    if (!ready || !rateOK || upload.pending) return;
    upload.reset();
    recorderRef.current = new TrainingRecorder(Date.now(), 150_000);
    setCycle(1);
    setCorrectBlocks(0);
    setAnswer("");
    setFinishedReason("");
    targetCountRef.current = 0;
    onStart();
    setPhase("rest");
  };

  const submit = () => {
    if (!ready || !answer.trim()) return;
    const entered = Number(answer);
    if (!Number.isInteger(entered) || entered < 0 || entered > 20) return;
    const correct = entered === targetCountRef.current;
    onAnswer(cycle, targetCountRef.current, entered, correct);
    if (correct) setCorrectBlocks((count) => count + 1);
    setAnswer("");
    if (cycle === CYCLES) {
      setFinishedReason("Completaste las seis rondas.");
      setPhase("complete");
      finish("complete");
    } else {
      setCycle((value) => value + 1);
      setPhase("rest");
    }
  };

  const stop = () => {
    setFinishedReason("Sesión parcial detenida.");
    setPhase("complete");
    finish("partial");
  };

  // Inyectar muestras externas (desde WebSocket en App.tsx)
  useEffect(() => {
    if (!injectSample || !recorderRef.current) return;
    // La inyección se maneja vía ref externa; este efecto es un placeholder
  }, [injectSample]);

  return (
    <section className="training-card panel">
      <div className="panel-header"><div><div className="eyebrow">CALIBRACIÓN PERSONAL</div><h2>Juego de atención EEG</h2></div><span className="demo-tag">{phase === "idle" ? "LISTO" : phase === "complete" ? "TERMINADO" : `RONDA ${cycle}/${CYCLES}`}</span></div>
      {phase === "idle" ? <>
        <p className="training-copy">Alterna reposo y atención. En atención, cuenta las estrellas verdes sin tocar la pantalla; al terminar el bloque, escribe cuántas viste. En reposo, mira las figuras sin contarlas. Cada bloque dura 20 segundos.</p>
        <p className="training-meta">6 rondas · 4 minutos de señal + respuestas · RAW y métricas etiquetadas por bloque</p>
        <p className="training-meta">Al terminar se envían tus muestras y respuestas al backend de esta laptop.</p>
        <label className="training-meta">Frecuencia declarada de la banda (Hz) <input type="number" min="91" max="4096" value={rate} onChange={e=>setRate(e.target.value)}/></label>
        <button className="button primary" disabled={!ready || !rateOK || upload.pending} onClick={start}>Iniciar sesión de entrenamiento</button>
        {!ready && <p className="training-warning">Conecta la banda y espera calidad 0 para iniciar.</p>} 
      </> : phase === "rest" || phase === "focus" ? <>
        <div className="training-stage" aria-live="polite">
          <div className="training-instruction">{phase === "focus" ? "ATENCIÓN · cuenta solo las estrellas verdes" : "REPOSO · observa sin contar"}</div>
          <div className={`training-stimulus ${target ? "target" : "distractor"}`} aria-label={target ? "Estrella verde" : "Rombo azul"}>{target ? "★" : "◆"}</div>
          <div className="training-timer">{seconds} s</div>
        </div>
        <div className="training-progress"><div style={{ width: `${((cycle - 1) * 2 + (phase === "focus" ? 1 : 0)) / (CYCLES * 2) * 100}%` }} /></div>
        <p className="training-meta">{sampleCount.toLocaleString("es-CO")} muestras guardadas en memoria · control desarmado</p>
        <button className="button outline" onClick={stop}>Detener y guardar sesión parcial</button>
      </> : phase === "response" ? <>
        <div className="training-stage response"><div className="training-instruction">¿Cuántas estrellas verdes viste en el bloque de atención?</div><input autoFocus type="number" min="0" max="20" inputMode="numeric" value={answer} onChange={(event) => setAnswer(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") submit(); }} aria-label="Número de estrellas verdes" /><button className="button primary" onClick={submit}>Guardar respuesta</button></div>
        <p className="training-meta">La respuesta se etiqueta aparte para excluir su movimiento del análisis EEG.</p>
      </> : <>
        <p className="training-copy">{finishedReason}</p>
        <p className="training-meta">{sampleCount.toLocaleString("es-CO")} muestras RAW · {correctBlocks}/{CYCLES} respuestas exactas</p>
        <UploadStatus upload={upload}/>
        <div className="training-actions"><button className="button outline" disabled={!ready || !rateOK || upload.pending} onClick={start}>Nueva sesión</button></div>
      </>}
    </section>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Simulator from "./Simulator";
import { parseSnapshot, type BlinkEvent, type Command, type Snapshot } from "./types";
import TrainingGame from "./TrainingGame";
import { TrainingRecorder } from "./trainingRecorder";
import BlinkLab from "./BlinkLab";
import { AnalysisWorkspace } from "./AnalysisWorkspace";
import { Icon, LabShell, pageFromHash, type Page } from "./LabShell";
import { Levitation, MetricStrip, Modules, Scope } from "./Telemetry";
import "./lab.css";

type Mode = "demo" | "live";
type Connection = "offline" | "connecting" | "online";
type LogEntry = { id: number; time: string; text: string };

const SAFE_STOP: Snapshot = {
  connected: false,
  signal_quality: null,
  attention: null,
  meditation: null,
  blink_strength: null,
  blink_event: null,
  command: "STOP",
  safety_stop: true,
  reason: "Sin conexión con el backend",
  armed: false,
  source: "thinkgear",
  synthetic: false,
  time: 0,
  event_id: null,
  raw_window: [],
};

const COMMAND_LABEL: Record<Command, string> = {
  STOP: "DETENIDO",
  FORWARD: "AVANZAR",
  LEFT: "GIRAR IZQUIERDA",
  RIGHT: "GIRAR DERECHA",
};

const COMMAND_ICON: Record<Command, string> = {
  STOP: "■",
  FORWARD: "↑",
  LEFT: "↰",
  RIGHT: "↱",
};

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash);
  const [openedBlink, setOpenedBlink] = useState(page === "blink");
  const [openedAnalysis, setOpenedAnalysis] = useState(["analysis", "sessions", "calibration"].includes(page));
  const [analysisTab, setAnalysisTab] = useState<"analysis" | "sessions" | "calibration">(
    page === "sessions" || page === "calibration" ? page : "analysis");
  useEffect(() => {
    const handle = () => setPage(pageFromHash());
    window.addEventListener("hashchange", handle);
    return () => window.removeEventListener("hashchange", handle);
  }, []);
  const navigate = (next: Page) => {
    if (page === next) return;
    window.location.hash = next;
    setPage(next);
    window.scrollTo(0, 0);
  };
  useEffect(() => {
    if (page === "blink") setOpenedBlink(true);
    if (page === "analysis" || page === "sessions" || page === "calibration") {
      setOpenedAnalysis(true);
      setAnalysisTab(page);
    }
  }, [page]);

  const [connection, setConnection] = useState<Connection>("offline");
  const [liveSnapshot, setLiveSnapshot] = useState<Snapshot>(SAFE_STOP);
  const socketRef = useRef<WebSocket | null>(null);
  const lastFrameAtRef = useRef(0);
  const [pendingArm, setPendingArm] = useState(false);
  const [notice, setNotice] = useState("");
  const [collision, setCollision] = useState(false);
  const [resetKey, setResetKey] = useState(0);
  const [logs, setLogs] = useState<LogEntry[]>([{ id: 1, time: new Date().toLocaleTimeString("es-CO"), text: "Esperando conexión con la banda" }]);

  const [demoPage, setDemoPage] = useState<Page | null>(null);
  const mode: Mode = demoPage === page ? "demo" : "live";
  const [demoAttention, setDemoAttention] = useState(0);
  const [demoMeditation] = useState(0);
  const [demoPoorSignal, setDemoPoorSignal] = useState(false);
  const [showObstacles, setShowObstacles] = useState(true);
  const [demoArmed, setDemoArmed] = useState(false);
  const [demoCommand, setDemoCommand] = useState<Command>("STOP");
  const [demoBlink, setDemoBlink] = useState<BlinkEvent>(null);
  const [demoEventId, setDemoEventId] = useState(0);
  const [demoTime, setDemoTime] = useState(Date.now() / 1000);

  const modeRef = useRef(mode);
  const connectionRef = useRef(connection);
  const lastLogRef = useRef("");
  const blinkTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const recorderRef = useRef<TrainingRecorder | null>(null);

  useEffect(() => { modeRef.current = mode; connectionRef.current = connection; }, [mode, connection]);

  const addLog = useCallback((text: string) => {
    setLogs((old) => [{ id: Date.now() + Math.random(), time: new Date().toLocaleTimeString("es-CO"), text }, ...old].slice(0, 8));
  }, []);

  // Conectar WebSocket con el TrainingRecorder para guardar muestras automáticamente en Attention Lab
  useEffect(() => {
    if (page !== "attention") {
      recorderRef.current = null;
      return;
    }
    if (!recorderRef.current) {
      recorderRef.current = new TrainingRecorder(Date.now(), 150_000);
    }
    return () => { /* mantén el recorder vivo mientras se cambia de pestaña */ };
  }, [page]);

  const injectSample = useCallback((packet: any) => {
    if (!recorderRef.current) return;
    recorderRef.current.ingest(packet, Date.now());
  }, []);

  useEffect(() => {
    if (!demoArmed || demoPoorSignal || demoAttention <= 50) {
      setDemoBlink(null);
      setDemoCommand("STOP");
    } else if (!demoBlink) {
      setDemoCommand((previous) => demoAttention >= 70 ? "FORWARD" : demoAttention <= 50 ? "STOP" : previous === "FORWARD" ? "FORWARD" : "STOP");
    }
    setDemoTime(Date.now() / 1000);
  }, [demoArmed, demoPoorSignal, demoAttention, demoBlink]);

  useEffect(() => {
    if (demoPage !== null && demoPage !== page) {
      setDemoPage(null);
      setDemoArmed(false);
      setDemoBlink(null);
    }
  }, [page, demoPage]);

  const demoSnapshot = useMemo<Snapshot>(() => {
    const unsafe = !demoArmed || demoPoorSignal || demoAttention === 0;
    return {
      connected: demoArmed && demoAttention > 0,
      signal_quality: demoPoorSignal ? 200 : 0,
      attention: demoAttention,
      meditation: demoMeditation,
      blink_strength: demoBlink ? 145 : null,
      blink_event: unsafe || demoAttention <= 50 ? null : demoBlink,
      command: unsafe || demoAttention <= 50 ? "STOP" : demoCommand,
      safety_stop: unsafe,
      reason: !demoArmed ? "Control desarmado" : demoPoorSignal ? "Mala calidad de señal" : demoAttention === 0 ? "Atención no disponible" : "Control demo activo",
      armed: demoArmed,
      source: "demo",
      synthetic: true,
      time: demoTime,
      event_id: demoEventId,
      raw_window: [],
    };
  }, [demoArmed, demoAttention, demoBlink, demoCommand, demoEventId, demoMeditation, demoPoorSignal, demoTime]);

  const snapshot = mode === "demo" ? demoSnapshot : liveSnapshot;

  useEffect(() => {
    if (mode !== "live" || connection !== "online") return;
    const key = `${snapshot.command}:${snapshot.event_id ?? "none"}:${snapshot.armed}:${snapshot.safety_stop}`;
    if (key === lastLogRef.current) return;
    lastLogRef.current = key;
    if (snapshot.blink_event) addLog(`Parpadeo ${snapshot.blink_event === "SINGLE" ? "simple" : "doble"} · ${COMMAND_LABEL[snapshot.command]}`);
    else if (snapshot.command !== "STOP") addLog(`Comando recibido · ${COMMAND_LABEL[snapshot.command]}`);
    else if (snapshot.safety_stop) addLog(`Parada · ${snapshot.reason}`);
  }, [mode, connection, snapshot, addLog]);

  const connect = useCallback(async () => {
    socketRef.current?.close();
    setDemoArmed(false);
    setLiveSnapshot(SAFE_STOP);
    setDemoPage(null);
    setConnection("connecting");
    setNotice("");
    try {
      const response = await fetch("/api/device/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: "live", adapter: "thinkgear" }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!data.ok) {
        setNotice(data.error || "No se pudo conectar el dispositivo.");
        setConnection("offline");
        return;
      }
    } catch {
      setNotice("No se pudo solicitar la conexión al backend.");
      setConnection("offline");
      setLiveSnapshot(SAFE_STOP);
      return;
    }
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${window.location.host}/ws`);
    socketRef.current = socket;
    socket.onopen = () => {
      if (socketRef.current !== socket) return;
      lastFrameAtRef.current = Date.now();
      setConnection("online");
      addLog("Backend conectado");
    };
    socket.onmessage = (event) => {
      if (socketRef.current !== socket) return;
      try {
        const parsed = parseSnapshot(JSON.parse(event.data));
        if (!parsed) return;
        if (parsed.source === "demo") {
          socketRef.current = null;
          socket.close();
          setLiveSnapshot(SAFE_STOP);
          setConnection("offline");
          setNotice("El backend está en modo demo. Inicia el servidor con ThinkGear real.");
          return;
        }
        lastFrameAtRef.current = Date.now();
        setLiveSnapshot(parsed);

        // Inyectar muestras RAW al recorder para entrenamiento automático
        if (page === "attention" && recorderRef.current && parsed.raw_window && parsed.raw_window.length > 0) {
          const now = Date.now();
          const step = Math.max(1, Math.floor(parsed.raw_window.length / 10));
          for (let i = 0; i < parsed.raw_window.length; i += step) {
            injectSample({
              rawEeg: parsed.raw_window[i],
              poorSignalLevel: parsed.signal_quality,
              eSense: {
                attention: parsed.attention,
                meditation: parsed.meditation,
              },
            });
          }
        }
      } catch { /* Ignore malformed frames and keep the last valid state. */ }
    };
    socket.onerror = () => { if (socketRef.current === socket) setNotice("No fue posible conectar con el backend."); };
    socket.onclose = () => {
      if (socketRef.current !== socket) return;
      setConnection("offline");
      setLiveSnapshot({ ...SAFE_STOP, reason: "Conexión WebSocket cerrada" });
      setNotice("Conexión perdida. El simulador queda detenido.");
      addLog("Conexión perdida · STOP");
    };
  }, [addLog]);

  const connectDemo = useCallback(async () => {
    if (!window.confirm("ATENCIÓN: El modo demo genera señales sintéticas. No usa el NeuroSky real. Solo sirve para probar la interfaz.\n\n¿Activar demo?")) return;
    socketRef.current?.close();
    setDemoArmed(false);
    setLiveSnapshot(SAFE_STOP);
    setDemoPage(null);
    setConnection("connecting");
    setNotice("");
    try {
      const response = await fetch("/api/device/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: "mock", adapter: "mock" }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!data.ok) {
        setNotice(data.error || "No se pudo activar el modo demo.");
        setConnection("offline");
        return;
      }
    } catch {
      setNotice("No se pudo activar el modo demo.");
      setConnection("offline");
      return;
    }
    setConnection("online");
    setDemoPage(page);
    setDemoAttention(0);
    setDemoArmed(false);
    addLog("Modo demo activado (señales sintéticas)");
  }, [page, addLog]);

  const disconnectSource = async () => {
    socketRef.current?.close();
    socketRef.current = null;
    setConnection("offline");
    setDemoPage(null);
    setLiveSnapshot(SAFE_STOP);
    setDemoArmed(false);
    setDemoCommand("STOP");
    setNotice("");
    addLog("Adquisición desconectada");
    try {
      await fetch("/api/device/disconnect", { method: "POST" });
    } catch { /* Backend may be unavailable; clean up locally anyway. */ }
  };

  const changeArm = async (armed: boolean): Promise<boolean> => {
    if (mode === "demo") {
      if (armed && demoPoorSignal) { setNotice("Mejora la calidad de señal antes de armar."); return false; }
      setDemoArmed(armed);
      setDemoTime(Date.now() / 1000);
      setNotice("");
      addLog(armed ? "Control demo armado" : "Control demo detenido");
      return true;
    }
    if (connection !== "online") { setNotice("El backend no está conectado."); return false; }
    setPendingArm(true);
    try {
      const response = await fetch("/api/arm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ armed }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data: unknown = await response.json();
      const parsed = parseSnapshot(data);
      if (parsed) setLiveSnapshot(parsed);
      else throw new Error("Respuesta de control inválida");
      setNotice("");
      addLog(armed ? "Solicitud de armado enviada" : "STOP enviado al backend");
      return true;
    } catch {
      setNotice(armed ? "No se pudo armar el control." : "No se pudo enviar STOP al backend.");
      return false;
    } finally { setPendingArm(false); }
  };

  const sendBlink = (event: Exclude<BlinkEvent, null>) => {
    if (!demoArmed || demoPoorSignal || demoAttention <= 50 || demoCommand !== "FORWARD" || collision) return;
    if (blinkTimerRef.current) clearTimeout(blinkTimerRef.current);
    setDemoBlink(event);
    setDemoEventId((id) => id + 1);
    setDemoCommand(event === "SINGLE" ? "LEFT" : "RIGHT");
    setDemoTime(Date.now() / 1000);
    addLog(`Parpadeo ${event === "SINGLE" ? "simple · izquierda" : "doble · derecha"}`);
    blinkTimerRef.current = setTimeout(() => setDemoBlink(null), 450);
  };

  const handleCollision = useCallback((hit: boolean) => {
    setCollision(hit);
    if (!hit) return;
    addLog("Colisión virtual · STOP");
    if (modeRef.current === "demo") setDemoArmed(false);
    else if (modeRef.current === "live" && connectionRef.current === "online") {
      fetch("/api/arm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ armed: false }) })
        .catch(() => setNotice("Colisión virtual: no se pudo desarmar el backend."));
    }
  }, [addLog]);

  const resetCar = () => { setResetKey((value) => value + 1); addLog("Carro devuelto al inicio"); };

  const isSynthetic = mode === "demo" || liveSnapshot.synthetic === true;
  const sourceName = mode === "demo" ? "Modo demo (sintético)" : isSynthetic ? "ThinkGear (sintético)" : liveSnapshot.connected
    ? "NeuroSky · ThinkGear"
    : connection === "connecting" ? "Conectando al backend"
    : "Banda desconectada";
  const canDemo = !liveSnapshot.connected && connection !== "connecting" && (page === "simulator" || page === "attention" || page === "blink");
  const analysisVisible = page === "analysis" || page === "sessions" || page === "calibration";
  const count = !liveSnapshot.connected ? null : liveSnapshot.blink_count ?? null;

  const controls = (
    <section className="demo-card panel">
      <div className="panel-header compact"><div><div className="eyebrow">{mode === "demo" ? "BANCO DE PRUEBAS" : "FUENTE DE DATOS"}</div><h2>{mode === "demo" ? "Controles de simulación" : "Adquisición en vivo"}</h2></div><span className="demo-tag">{mode === "demo" ? "LOCAL" : "TCP → WS"}</span></div>
      {mode === "demo" ? <>
        <div className="notice synthetic-warning" role="alert"><strong>MODO DEMO — SEÑALES SINTÉTICAS</strong> No hay NeuroSky conectado. Estos datos son simulados y no representan actividad cerebral real.</div>
        <label className="slider-label" htmlFor="attention-slider"><span>Atención simulada</span><strong>{demoAttention}</strong></label><input id="attention-slider" type="range" min="0" max="100" value={demoAttention} onChange={(event) => setDemoAttention(Number(event.target.value))} /><div className="range-labels"><span>0</span><span>50 · STOP</span><span>70 · AVANZAR</span><span>100</span></div><div className="demo-toggles"><label><input type="checkbox" checked={demoPoorSignal} onChange={(event) => setDemoPoorSignal(event.target.checked)} /><span>Simular mala señal</span></label><label><input type="checkbox" checked={showObstacles} onChange={(event) => setShowObstacles(event.target.checked)} /><span>Mostrar obstáculos</span></label></div><div className="blink-buttons"><button className="button blink" disabled={!demoArmed || demoPoorSignal || demoAttention <= 50 || collision || demoCommand !== "FORWARD"} onClick={() => sendBlink("SINGLE")}>↰ Parpadeo simple</button><button className="button blink" disabled={!demoArmed || demoPoorSignal || demoAttention <= 50 || collision || demoCommand !== "FORWARD"} onClick={() => sendBlink("DOUBLE")}>↱ Parpadeo doble</button></div><p className="demo-disclaimer">La demo genera datos sintéticos y solo mueve el carro virtual.</p>
      </> : <div className="live-info">
        <div className="live-info-row"><span>WebSocket</span><strong>{connection === "online" ? "Conectado" : connection === "connecting" ? "Conectando" : "Sin conexión"}</strong></div>
        <div className="live-info-row"><span>Fuente</span><strong>{liveSnapshot.source === "thinkgear" ? "NeuroSky / ThinkGear" : "Demo backend"}</strong></div>
        <div className="live-info-row"><span>Casco</span><strong>{liveSnapshot.connected ? "Datos recientes" : "Sin datos recientes"}</strong></div>
        <div className="live-info-row"><span>Último parpadeo</span><strong>{liveSnapshot.blink_event === "SINGLE" ? "Simple" : liveSnapshot.blink_event === "DOUBLE" ? "Doble" : "—"}</strong></div>
        {connection === "offline" && <button className="button outline" onClick={connect}>Reintentar conexión</button>}
      </div>}
    </section>
  );

  const logsPanel = (
    <section className="log-card panel"><div className="panel-header compact"><div><div className="eyebrow">TRAZABILIDAD</div><h2>Registro de eventos</h2></div><span className="log-count">{logs.length} EVENTOS</span></div><ol className="event-list">{logs.map((entry) => <li key={entry.id}><time>{entry.time}</time><span>{entry.text}</span></li>)}</ol></section>);
  const backendButton = (!liveSnapshot.connected && connection !== "connecting") ? <button className="button outline" onClick={connect}>Conectar NeuroSky (ThinkGear)</button> : null;
  const sourceAction = <div className="source-actions">
    {canDemo && <button className="button outline" onClick={connectDemo}>Activar modo demo (sintético)</button>}
    <button className="source-action" onClick={() => void disconnectSource()}>Desconectar backend</button>
    {mode === "demo" && <button className="button outline" onClick={() => void disconnectSource()}>Salir de la demo</button>}
  </div>;

  return <LabShell page={page} navigate={navigate} source={sourceName} receiving={liveSnapshot.connected && mode !== "demo"} action={sourceAction}>
    {notice && <div className="notice" role="alert">{notice}<button aria-label="Cerrar aviso" onClick={() => setNotice("")}>×</button></div>}
    {(page === "dashboard" || page === "monitor") && <div className="workspace-stack">
      <MetricStrip snapshot={snapshot} source={sourceName} blinkCount={count}/>
      <Scope key={mode + sourceName} snapshot={snapshot} monitor={page === "dashboard" ? () => navigate("monitor") : undefined}/>
      {page === "dashboard" ? <div className="support-grid"><Modules navigate={navigate} ready={snapshot.connected} demo={snapshot.source === "demo"} armed={snapshot.armed}/>
        <section className="plate source-panel"><header className="plate-head"><div><h2>Fuente de adquisición</h2><p>Enlace del dispositivo</p></div><Icon name="cpu"/></header>
        <dl><div><dt>Origen</dt><dd>{sourceName}</dd></div><div><dt>Transporte</dt><dd>WebSocket local</dd></div>
        <div><dt>Canal</dt><dd>Fp1 · frontal</dd></div></dl>{backendButton ?? <button className="button outline" onClick={() => navigate("monitor")}>Ver conexión</button>}</section></div>
        : <div className="support-grid">{controls}<section className="plate source-panel"><header className="plate-head"><div><h2>Lecturas del dispositivo</h2><p>{sourceName}</p></div></header><dl><div><dt>Meditación eSense</dt><dd>{(snapshot.connected ? snapshot.meditation : null) ?? "—"} / 100</dd></div><div><dt>Último blinkStrength</dt><dd>{(snapshot.connected ? snapshot.blink_strength : null) ?? "—"}</dd></div></dl>{backendButton}</section></div>}
    </div>}
    <div hidden={page !== "attention"} className="workspace-stack">
      <TrainingGame ready={snapshot.connected && page === "attention"} sampleCount={0}
        onStart={() => {}} onContext={() => {}} onAnswer={() => {}} onFinish={() => null} onExport={() => {}} injectSample={injectSample}/>
      {page === "attention" && <Levitation snapshot={snapshot} attention={demoAttention} setAttention={setDemoAttention} demo={mode === "demo"}/>}
    </div>
    {openedBlink && <div hidden={page !== "blink"}><BlinkLab snapshot={snapshot} active={page === "blink"} subscribePackets={() => () => {}}/></div>}
    {openedAnalysis && <div hidden={!analysisVisible}><AnalysisWorkspace view={analysisVisible ? page : analysisTab}/></div>}
    {page === "simulator" && <div className="sim-layout">
      <section className="simulation-card panel">
        <div className="panel-header"><div><div className="eyebrow">ENTORNO DE PRUEBA</div><h2>Circuito virtual 2D</h2></div><span className={`status-pill ${collision ? "danger" : snapshot.armed && !snapshot.safety_stop ? "active" : "idle"}`}>{collision ? "COLISIÓN" : snapshot.armed && !snapshot.safety_stop ? "EN MOVIMIENTO" : "EN ESPERA"}</span></div>
        <div className="canvas-frame"><Simulator snapshot={snapshot} showObstacles={showObstacles} resetKey={resetKey} onCollision={handleCollision} /></div>
        <div className="simulation-footer"><span><i className="legend-dot car" /> Vehículo</span><span><i className="legend-dot obstacle" /> Obstáculo</span><span><i className="legend-dot trace" /> Recorrido</span><button className="text-button" onClick={resetCar}>↺ Reiniciar carro</button></div>
      </section>
      <section className="command-card panel"><div className="eyebrow">COMANDO ACTUAL</div><div className={`command-symbol ${snapshot.command.toLowerCase()}`}>{COMMAND_ICON[snapshot.command]}</div><div className="command-label">{COMMAND_LABEL[snapshot.command]}</div><div className="command-reason">{collision ? "Colisión virtual. Reinicia el carro para continuar." : snapshot.reason}</div><div className="command-divider" /><div className="arm-row"><span>{snapshot.armed ? "Control armado" : "Control desarmado"}</span><span className={`small-led ${snapshot.armed ? "on" : ""}`} /></div><div className="command-actions"><button className="button primary" disabled={pendingArm || snapshot.armed || (mode === "live" && connection !== "online") || collision} onClick={() => void changeArm(true)}>Armar control</button><button className="button stop" disabled={pendingArm} onClick={() => void changeArm(false)}>■ STOP</button></div></section>
      {controls}
      {logsPanel}
    </div>}
  </LabShell>;
}

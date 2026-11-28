import { useCallback, useEffect, useRef, useState } from "react";
import { ThinkGearSerialDecoder, type ThinkGearPacket } from "./thinkgearSerial";
import { TrainingRecorder, type TrainingContext } from "./trainingRecorder";
import type { Snapshot } from "./types";

type SerialPortHandle = {
  readable: ReadableStream<Uint8Array> | null;
  open(options: { baudRate: number }): Promise<void>;
  close(): Promise<void>;
};
type SerialNavigator = Navigator & { serial?: { requestPort(): Promise<SerialPortHandle> } };
export type SerialState = "offline" | "connecting" | "online";
export type SerialStats = { bytes: number; packets: number; raw: number; invalid: number; blinks: number };
const EMPTY_STATS: SerialStats = { bytes: 0, packets: 0, raw: 0, invalid: 0, blinks: 0 };
export type PacketListener = (packet: ThinkGearPacket, receivedMs: number, quality: number | null) => void;

const EMPTY: Snapshot = {
  connected: false, signal_quality: null, attention: null, meditation: null,
  blink_strength: null, blink_event: null, command: "STOP", safety_stop: true,
  reason: "Esperando datos del dispositivo", armed: false, source: "serial",
  time: 0, event_id: null, raw_window: [],
};

export function useSerialMonitor() {
  const [state, setState] = useState<SerialState>("offline");
  const [snapshot, setSnapshot] = useState<Snapshot>(EMPTY);
  const [stats, setStats] = useState<SerialStats>({ ...EMPTY_STATS });
  const [error, setError] = useState("");
  const [recordedSamples, setRecordedSamples] = useState(0);
  const readerRef = useRef<ReadableStreamDefaultReader<Uint8Array> | null>(null);
  const portRef = useRef<SerialPortHandle | null>(null);
  const generationRef = useRef(0);
  const lastPacketRef = useRef(0);
  const lastRawRef = useRef(0);
  const lastQualityRef = useRef(0);
  const lastAttentionRef = useRef(0);
  const lastMeditationRef = useRef(0);
  const samplesRef = useRef<{ value: number; receivedAt: number }[]>([]);
  const metricsRef = useRef<Snapshot>(EMPTY);
  const statsRef = useRef<SerialStats>({ ...EMPTY_STATS });
  const recorderRef = useRef<TrainingRecorder | null>(null);
  const listenersRef = useRef(new Set<PacketListener>());
  const subscribePackets = useCallback((listener: PacketListener) => {
    listenersRef.current.add(listener);
    return () => { listenersRef.current.delete(listener); };
  }, []);

  const beginTraining = useCallback(() => {
    recorderRef.current = new TrainingRecorder();
    setRecordedSamples(0);
  }, []);
  const setTrainingContext = useCallback((context: TrainingContext) => {
    if (recorderRef.current?.isActive) recorderRef.current.setContext(context);
  }, []);
  const finishTrainingCycle = useCallback((cycle: number, targets: number, response: number) => {
    recorderRef.current?.finishCycle(cycle, targets, response);
  }, []);
  const finishTraining = useCallback((outcome: "complete" | "partial", rate: number) => {
    const recorder = recorderRef.current;
    if (!recorder) return null;
    recorder.finish();
    setRecordedSamples(recorder.sampleCount);
    return recorder.sampleCount ? recorder.capture(outcome, rate) : null;
  }, []);
  const exportTraining = useCallback(() => {
    const recorder = recorderRef.current;
    if (!recorder || recorder.sampleCount === 0) return;
    const csv = recorder.toCsv();
    const blob = new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `entrenamiento-eeg-${new Date(recorder.startedAtMs).toISOString().replace(/[:.]/g, "-")}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }, []);

  const publish = useCallback(() => {
    if (!readerRef.current) return;
    const now = Date.now();
    const recentPacket = lastPacketRef.current > 0 && now - lastPacketRef.current <= 2500;
    const recentRaw = lastRawRef.current > 0 && now - lastRawRef.current <= 1000;
    setSnapshot({
      ...metricsRef.current,
      connected: recentPacket,
      signal_quality: now - lastQualityRef.current <= 2500 ? metricsRef.current.signal_quality : null,
      attention: now - lastAttentionRef.current <= 2500 ? metricsRef.current.attention : null,
      meditation: now - lastMeditationRef.current <= 2500 ? metricsRef.current.meditation : null,
      blink_strength: recentPacket ? metricsRef.current.blink_strength : null,
      command: "STOP",
      safety_stop: true,
      armed: false,
      reason: recentPacket ? "Monitoreo EEG; control desarmado" : "Sin paquetes EEG recientes",
      raw_window: recentRaw ? samplesRef.current.filter(s => now - s.receivedAt <= 1000).map(s => s.value) : [],
      time: now / 1000,
    });
    setStats({ ...statsRef.current });
    if (recorderRef.current) setRecordedSamples(recorderRef.current.sampleCount);
  }, []);

  const clearSignal = useCallback(() => {
    samplesRef.current = [];
    metricsRef.current = EMPTY;
    lastPacketRef.current = 0;
    lastRawRef.current = 0;
    lastQualityRef.current = 0;
    lastAttentionRef.current = 0;
    lastMeditationRef.current = 0;
    setSnapshot(EMPTY);
    const recorder = recorderRef.current;
    if (recorder) {
      recorder.finish();
      setRecordedSamples(recorder.sampleCount);
    }
  }, []);

  const disconnect = useCallback(async () => {
    generationRef.current += 1;
    const reader = readerRef.current;
    readerRef.current = null;
    clearSignal();
    setState("offline");
    try { await reader?.cancel(); } catch { /* reader may already be closed */ }
  }, [clearSignal]);

  const connect = useCallback(async (baudRate: number) => {
    const generation = ++generationRef.current;
    const previousReader = readerRef.current;
    readerRef.current = null;
    if (previousReader) void previousReader.cancel().catch(() => {});
    clearSignal();
    statsRef.current = { ...EMPTY_STATS };
    setStats({ ...EMPTY_STATS });
    const serial = (navigator as SerialNavigator).serial;
    if (!serial) {
      setState("offline");
      setError("Este navegador no ofrece Web Serial. Abre esta página en Chrome actualizado.");
      return;
    }
    setError("");
    setState("connecting");
    let port: SerialPortHandle | null = null;
    let opened = false;
    let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
    try {
      // requestPort must run in the click's user activation, before other awaits.
      port = await serial.requestPort();
      if (generation !== generationRef.current) return;
      await port.open({ baudRate });
      opened = true;
      if (generation !== generationRef.current) return;
      portRef.current = port;
      if (!port.readable) throw new Error("El puerto no ofrece lectura.");
      reader = port.readable.getReader();
      readerRef.current = reader;
      const decoder = new ThinkGearSerialDecoder();
      setState("online");
      let lastPublish = 0;
      while (generation === generationRef.current) {
        const { value, done } = await reader.read();
        if (done || generation !== generationRef.current) break;
        if (!value) continue;
        statsRef.current.bytes += value.length;
        const packets = decoder.feed(value);
        statsRef.current.packets += packets.length;
        statsRef.current.invalid = decoder.invalidPackets;
        for (const packet of packets) {
          const now = Date.now();
          recorderRef.current?.ingest(packet, now);
          lastPacketRef.current = now;
          if (packet.poorSignalLevel !== undefined) lastQualityRef.current = now;
          if (packet.eSense?.attention !== undefined) lastAttentionRef.current = now;
          if (packet.eSense?.meditation !== undefined) lastMeditationRef.current = now;
          if ((packet.blinkStrength ?? 0) > 0) statsRef.current.blinks += 1;
          if (packet.rawEeg !== undefined) {
            if (now - lastRawRef.current > 1000) samplesRef.current = [];
            samplesRef.current.push({ value: packet.rawEeg, receivedAt: now });
            if (samplesRef.current.length > 256) samplesRef.current.splice(0, samplesRef.current.length - 256);
            statsRef.current.raw += 1;
            lastRawRef.current = now;
          }
          metricsRef.current = {
            ...metricsRef.current,
            signal_quality: packet.poorSignalLevel ?? metricsRef.current.signal_quality,
            attention: packet.eSense?.attention ?? metricsRef.current.attention,
            meditation: packet.eSense?.meditation ?? metricsRef.current.meditation,
            blink_strength: packet.blinkStrength ?? metricsRef.current.blink_strength,
          };
          const quality = now - lastQualityRef.current <= 2500 ? metricsRef.current.signal_quality : null;
          for (const listener of listenersRef.current) listener(packet, now, quality);
        }
        if (Date.now() - lastPublish >= 100) {
          publish();
          lastPublish = Date.now();
        }
      }
      if (generation === generationRef.current) {
        setError("El puerto serie se cerró o el dispositivo dejó de transmitir.");
      }
    } catch (caught) {
      if (generation === generationRef.current) {
        const message = caught instanceof Error ? caught.message : String(caught);
        setError(message.includes("No port selected") ? "No se seleccionó ningún dispositivo." : message);
      }
    } finally {
      if (generation === generationRef.current) {
        clearSignal();
        setState("offline");
        setStats({ ...statsRef.current });
      }
      try { reader?.releaseLock(); } catch { /* already released */ }
      if (readerRef.current === reader) readerRef.current = null;
      if (opened && port) try { await port.close(); } catch { /* already closed */ }
      if (portRef.current === port) portRef.current = null;
    }
  }, [publish, clearSignal]);

  useEffect(() => {
    if (state !== "online") return;
    const timer = setInterval(publish, 250);
    return () => clearInterval(timer);
  }, [state, publish]);

  useEffect(() => () => { void disconnect(); }, [disconnect]);

  return { state, snapshot, stats, error, connect, disconnect, subscribePackets,
    recordedSamples, beginTraining, setTrainingContext, finishTrainingCycle, finishTraining, exportTraining };
}

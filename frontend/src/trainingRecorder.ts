import type { ThinkGearPacket } from "./thinkgearSerial";

export type TrainingPhase = "rest" | "focus" | "response";
export type TrainingContext = {
  phase: TrainingPhase;
  cycle: number;
  targetPresent: boolean;
};

type TrainingRow = {
  sampleIndex: number;
  elapsedMs: number;
  receivedAtIso: string;
  rawEeg: number;
  phase: TrainingPhase;
  cycle: number;
  signalQuality: number | null;
  attention: number | null;
  meditation: number | null;
  targetPresent: boolean;
  targetCount: number | null;
  responseCount: number | null;
  answerCorrect: boolean | null;
};

const COLUMNS = [
  "sample_index", "elapsed_ms", "received_at_iso", "Fp1", "phase", "cycle",
  "signal_quality", "attention", "meditation", "target_present",
  "target_count", "response_count", "answer_correct",
] as const;
const METRIC_MAX_AGE_MS = 2500;

function recent(value: number | null, updatedAtMs: number | null, receivedAtMs: number): number | null {
  if (value === null || updatedAtMs === null) return null;
  return Math.max(0, receivedAtMs - updatedAtMs) <= METRIC_MAX_AGE_MS ? value : null;
}

function validNonnegativeInteger(value: number, name: string): void {
  if (!Number.isSafeInteger(value) || value < 0) throw new RangeError(`${name} inválido`);
}

/** Buffers labeled RAW samples for the training upload and optional CSV export.
 * `elapsed_ms` and `received_at_iso` describe browser receipt, not sensor timing.
 */
export class TrainingRecorder {
  readonly startedAtMs: number;
  readonly maxSamples: number;
  private rows: TrainingRow[] = [];
  private context: TrainingContext | null = null;
  private active = true;
  private quality: number | null = null;
  private attention: number | null = null;
  private meditation: number | null = null;
  private qualityAtMs: number | null = null;
  private attentionAtMs: number | null = null;
  private meditationAtMs: number | null = null;
  private lastElapsedMs = 0;
  droppedSamples = 0;

  constructor(startedAtMs = Date.now(), maxSamples = 150_000) {
    if (!Number.isFinite(startedAtMs)) throw new RangeError("Inicio de sesión inválido");
    validNonnegativeInteger(maxSamples, "Límite de muestras");
    if (maxSamples === 0) throw new RangeError("Límite de muestras inválido");
    this.startedAtMs = startedAtMs;
    this.maxSamples = maxSamples;
  }

  get sampleCount(): number { return this.rows.length; }
  get isFull(): boolean { return this.rows.length >= this.maxSamples; }
  get isActive(): boolean { return this.active; }

  setContext(context: TrainingContext): void {
    if (!this.active) throw new Error("La sesión ya terminó");
    if (!["rest", "focus", "response"].includes(context.phase)) throw new RangeError("Fase inválida");
    validNonnegativeInteger(context.cycle, "Ciclo");
    if (context.cycle === 0) throw new RangeError("Ciclo inválido");
    this.context = { ...context };
  }

  ingest(packet: ThinkGearPacket, receivedAtMs = Date.now()): boolean {
    if (!this.active) return false;
    if (!Number.isFinite(receivedAtMs)) throw new RangeError("Tiempo de recepción inválido");
    if (packet.poorSignalLevel !== undefined) {
      this.quality = packet.poorSignalLevel;
      this.qualityAtMs = receivedAtMs;
    }
    if (packet.eSense?.attention !== undefined) {
      this.attention = packet.eSense.attention;
      this.attentionAtMs = receivedAtMs;
    }
    if (packet.eSense?.meditation !== undefined) {
      this.meditation = packet.eSense.meditation;
      this.meditationAtMs = receivedAtMs;
    }
    // Answer entry can involve movement; keep its metrics for the next block
    // but exclude its RAW samples from the training CSV.
    if (packet.rawEeg === undefined || this.context === null || this.context.phase === "response") return false;
    if (this.isFull) { this.droppedSamples += 1; return false; }
    this.lastElapsedMs = Math.max(this.lastElapsedMs, Math.round(receivedAtMs - this.startedAtMs), 0);
    const { phase, cycle, targetPresent } = this.context;
    this.rows.push({
      sampleIndex: this.rows.length,
      elapsedMs: this.lastElapsedMs,
      receivedAtIso: new Date(receivedAtMs).toISOString(),
      rawEeg: packet.rawEeg,
      phase, cycle,
      signalQuality: recent(this.quality, this.qualityAtMs, receivedAtMs),
      attention: recent(this.attention, this.attentionAtMs, receivedAtMs),
      meditation: recent(this.meditation, this.meditationAtMs, receivedAtMs),
      targetPresent, targetCount: null, responseCount: null, answerCorrect: null,
    });
    return true;
  }

  finishCycle(cycle: number, targetCount: number, responseCount: number | null): void {
    validNonnegativeInteger(cycle, "Ciclo");
    validNonnegativeInteger(targetCount, "Número de objetivos");
    if (responseCount !== null) validNonnegativeInteger(responseCount, "Respuesta");
    for (const row of this.rows) {
      if (row.cycle !== cycle || row.phase !== "focus") continue;
      row.targetCount = targetCount;
      row.responseCount = responseCount;
      row.answerCorrect = responseCount === null ? null : responseCount === targetCount;
    }
  }

  finish(): void { this.active = false; }

  capture(outcome: "complete" | "partial", rate: number) {
    return {
      version: 1, kind: "attention", outcome, sample_rate: rate, source: "recording",
      started_at: new Date(this.startedAtMs).toISOString(),
      rows: this.rows.map(r => [r.elapsedMs, r.receivedAtIso, r.rawEeg, r.phase, r.cycle, r.signalQuality,
        r.attention, r.meditation, r.targetPresent, r.targetCount, r.responseCount, r.answerCorrect]),
    };
  }

  toCsv(): string {
    const lines = [COLUMNS.join(",")];
    for (const row of this.rows) {
      lines.push([
        row.sampleIndex, row.elapsedMs, row.receivedAtIso, row.rawEeg,
        row.phase, row.cycle, row.signalQuality ?? "", row.attention ?? "",
        row.meditation ?? "", Number(row.targetPresent),
        row.targetCount ?? "", row.responseCount ?? "",
        row.answerCorrect === null ? "" : Number(row.answerCorrect),
      ].join(","));
    }
    return lines.join("\n") + "\n";
  }
}

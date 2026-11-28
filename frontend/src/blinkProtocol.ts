export const CUES = ["SINGLE_BLINK", "DOUBLE_BLINK", "NATURAL_BLINK", "REST"] as const;
export type Cue = typeof CUES[number];
export type Prediction = "SINGLE" | "DOUBLE" | "NONE" | "AMBIGUOUS" | "UNAVAILABLE";
export type Source = "demo" | "serial";
export type Pulse = { offset: number; strength: number };
export type Sample = { offset: number; value: number; quality: number | null };
export type Trial = {
  number: number; cue: Cue; source: Source; started: number; pulses: Pulse[]; samples: Sample[];
  signalOK: boolean; nativeObserved: boolean; threshold: number;
  minInterval: number; maxInterval: number;
};
export type Result = { trial: Trial; prediction: Prediction; confirmed: boolean };
export const WINDOW_MS = 3000;

export function shuffleCues(): Cue[] {
  const cues = CUES.flatMap(cue => Array<Cue>(30).fill(cue));
  for (let i = cues.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [cues[j], cues[i]] = [cues[i], cues[j]];
  }
  return cues;
}

export function classify(trial: Trial): Prediction {
  if (!trial.signalOK || !trial.nativeObserved || (trial.source === "serial" && !trial.samples.length)) return "UNAVAILABLE";
  const peaks = trial.pulses.filter(p => p.strength >= trial.threshold);
  if (!peaks.length) return "NONE";
  if (peaks.length === 1) return "SINGLE";
  if (peaks.length === 2) {
    const interval = peaks[1].offset - peaks[0].offset;
    if (interval >= trial.minInterval && interval <= trial.maxInterval) return "DOUBLE";
  }
  return "AMBIGUOUS";
}

export function isMatch(result: Result): boolean | null {
  if (!result.confirmed || result.prediction === "UNAVAILABLE") return null;
  const expected = { SINGLE_BLINK: "SINGLE", DOUBLE_BLINK: "DOUBLE", REST: "NONE", NATURAL_BLINK: "NONE" };
  // A natural blink must not generate a voluntary command.
  return expected[result.trial.cue] === result.prediction;
}

export function resultsCsv(results: Result[], sessionId: string): string {
  const header = "session_id,trial,source,started_at,window_ms,requested,confirmed,predicted_command,match,valid_signal,native_observed,min_strength,min_interval_ms,max_interval_ms,raw_count,blink_offsets_ms,blink_strengths";
  const lines = results.map(result => {
    const t = result.trial;
    return [sessionId,t.number,t.source,new Date(t.started).toISOString(),WINDOW_MS,t.cue,+result.confirmed,result.prediction,
      isMatch(result),+t.signalOK,+t.nativeObserved,t.threshold,t.minInterval,t.maxInterval,t.samples.length,
      t.pulses.map(p=>p.offset).join("|"),t.pulses.map(p=>p.strength).join("|")].join(",");
  });
  return [header,...lines].join("\r\n");
}

export function rawCsv(results: Result[], sessionId: string): string {
  const blocks = results.map(({trial:t}) => t.samples.map((sample,i) =>
    [sessionId,t.number,t.source,t.cue,i,sample.offset,sample.value,sample.quality].join(",")).join("\r\n"));
  return ["session_id,trial,source,requested,sample_index,received_offset_ms,Fp1,signal_quality", ...blocks.filter(Boolean)].join("\r\n");
}

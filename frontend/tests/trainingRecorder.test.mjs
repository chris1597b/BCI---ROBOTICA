import assert from "node:assert/strict";
import test from "node:test";
import { TrainingRecorder } from "../src/trainingRecorder.ts";

test("exports labeled raw rows with the most recent EEG metrics and cycle result", () => {
  const recorder = new TrainingRecorder(Date.parse("2026-11-26T15:00:00.000Z"));
  recorder.setContext({ phase: "rest", cycle: 1, targetPresent: false });
  recorder.ingest({ poorSignalLevel: 0, eSense: { attention: 41, meditation: 55 } }, recorder.startedAtMs);
  recorder.ingest({ rawEeg: -12 }, recorder.startedAtMs + 2);
  recorder.setContext({ phase: "focus", cycle: 1, targetPresent: true });
  recorder.ingest({ rawEeg: 27 }, recorder.startedAtMs + 4);
  recorder.setContext({ phase: "response", cycle: 1, targetPresent: false });
  recorder.ingest({ rawEeg: 9 }, recorder.startedAtMs + 6);
  recorder.finishCycle(1, 3, 3);
  recorder.finish();

  assert.equal(recorder.sampleCount, 2);
  assert.equal(recorder.isActive, false);
  assert.equal(recorder.ingest({ rawEeg: 10 }, recorder.startedAtMs + 8), false);
  assert.deepEqual(recorder.capture("partial", 512), {
    version: 1, kind: "attention", outcome: "partial", sample_rate: 512, source: "recording",
    started_at: "2026-11-26T15:00:00.000Z",
    rows: [
      [2, "2026-11-26T15:00:00.002Z", -12, "rest", 1, 0, 41, 55, false, null, null, null],
      [4, "2026-11-26T15:00:00.004Z", 27, "focus", 1, 0, 41, 55, true, 3, 3, true],
    ],
  });
  assert.deepEqual(recorder.toCsv().trimEnd().split("\n"), [
    "sample_index,elapsed_ms,received_at_iso,Fp1,phase,cycle,signal_quality,attention,meditation,target_present,target_count,response_count,answer_correct",
    "0,2,2026-11-26T15:00:00.002Z,-12,rest,1,0,41,55,0,,,",
    "1,4,2026-11-26T15:00:00.004Z,27,focus,1,0,41,55,1,3,3,1",
  ]);
});

test("caps memory without losing a correct sample index sequence", () => {
  const recorder = new TrainingRecorder(1000, 2);
  recorder.setContext({ phase: "focus", cycle: 2, targetPresent: false });
  assert.equal(recorder.ingest({ rawEeg: 1 }, 1001), true);
  assert.equal(recorder.ingest({ rawEeg: 2 }, 1002), true);
  assert.equal(recorder.ingest({ rawEeg: 3 }, 1003), false);
  assert.equal(recorder.sampleCount, 2);
  assert.equal(recorder.droppedSamples, 1);
  assert.equal(recorder.isFull, true);
});

test("leaves metrics blank when they are older than 2.5 seconds", () => {
  const recorder = new TrainingRecorder(Date.parse("2026-11-26T15:00:00.000Z"));
  recorder.setContext({ phase: "rest", cycle: 1, targetPresent: false });
  recorder.ingest({ poorSignalLevel: 0, eSense: { attention: 58, meditation: 35 } }, recorder.startedAtMs);
  recorder.ingest({ rawEeg: 1 }, recorder.startedAtMs + 2500);
  recorder.ingest({ poorSignalLevel: 26 }, recorder.startedAtMs + 2501);
  recorder.ingest({ rawEeg: 2 }, recorder.startedAtMs + 2502);
  const rows = recorder.toCsv().trimEnd().split("\n").map((line) => line.split(","));
  assert.deepEqual(rows[1].slice(6, 9), ["0", "58", "35"]);
  assert.deepEqual(rows[2].slice(6, 9), ["26", "", ""]);
});

test("response phase skips raw while refreshing metrics for the next block", () => {
  const recorder = new TrainingRecorder(1000);
  recorder.setContext({ phase: "response", cycle: 1, targetPresent: false });
  assert.equal(recorder.ingest({ rawEeg: 99, poorSignalLevel: 0, eSense: { attention: 72 } }, 1100), false);
  assert.equal(recorder.sampleCount, 0);
  recorder.setContext({ phase: "rest", cycle: 2, targetPresent: false });
  assert.equal(recorder.ingest({ rawEeg: 3 }, 1200), true);
  const row = recorder.toCsv().trimEnd().split("\n")[1].split(",");
  assert.equal(row[3], "3");
  assert.deepEqual(row.slice(6, 9), ["0", "72", ""]);
});

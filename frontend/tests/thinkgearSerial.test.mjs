import assert from "node:assert/strict";
import test from "node:test";
import { ThinkGearSerialDecoder } from "../src/thinkgearSerial.ts";

function frame(payload) {
  const checksum = (~payload.reduce((sum, byte) => sum + byte, 0)) & 0xff;
  return Uint8Array.from([0xaa, 0xaa, payload.length, ...payload, checksum]);
}

test("decodes fragmented raw EEG and metrics without confusing noise for packets", () => {
  const decoder = new ThinkGearSerialDecoder();
  const samples = frame([0x02, 0x00, 0x04, 0x3f, 0x05, 0x32, 0x80, 0x02, 0xff, 0x9c]);
  assert.deepEqual(decoder.feed(Uint8Array.from([0x51, 0x00, 0xaa])), []);
  assert.deepEqual(decoder.feed(samples.slice(1, 7)), []);
  assert.deepEqual(decoder.feed(samples.slice(7)), [{
    poorSignalLevel: 0,
    eSense: { attention: 63, meditation: 50 },
    rawEeg: -100,
  }]);
  assert.equal(decoder.validPackets, 1);
  assert.equal(decoder.invalidPackets, 0);
});

test("discards bad checksum and malformed rows, then resynchronizes", () => {
  const decoder = new ThinkGearSerialDecoder();
  const damaged = frame([0x04, 0x20]);
  damaged[damaged.length - 1] ^= 0x01;
  const malformed = frame([0x80, 0x02, 0x00]);
  const good = frame([0x55, 0x04, 0x63, 0x02, 0x1a, 0x16, 0x4d]);
  const output = decoder.feed(Uint8Array.from([...damaged, ...malformed, ...good]));
  assert.deepEqual(output, [{ poorSignalLevel: 26, blinkStrength: 77 }]);
  assert.equal(decoder.validPackets, 1);
  assert.equal(decoder.invalidPackets, 2);
});

test("decodes eight 24-bit EEG band powers", () => {
  const decoder = new ThinkGearSerialDecoder();
  const power = Array.from({ length: 8 }, (_, i) => [0, 0, i + 1]).flat();
  assert.deepEqual(decoder.feed(frame([0x83, 24, ...power])), [{
    eegPower: {
      delta: 1, theta: 2, lowAlpha: 3, highAlpha: 4,
      lowBeta: 5, highBeta: 6, lowGamma: 7, highGamma: 8,
    },
  }]);
});

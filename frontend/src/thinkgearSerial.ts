/** Incremental decoder for the ThinkGear serial packet format.
 * Protocol: https://developer.neurosky.com/docs/doku.php?id=thinkgear_communications_protocol
 */

export interface ThinkGearPacket {
  poorSignalLevel?: number;
  eSense?: { attention?: number; meditation?: number };
  rawEeg?: number;
  blinkStrength?: number;
  eegPower?: {
    delta: number;
    theta: number;
    lowAlpha: number;
    highAlpha: number;
    lowBeta: number;
    highBeta: number;
    lowGamma: number;
    highGamma: number;
  };
}

const SYNC = 0xaa;
const MAX_PAYLOAD = 169;

function decodePayload(payload: number[]): ThinkGearPacket | null {
  const packet: ThinkGearPacket = {};
  let index = 0;
  while (index < payload.length) {
    let extendedLevel = 0;
    while (index < payload.length && payload[index] === 0x55) {
      extendedLevel += 1;
      index += 1;
    }
    if (index >= payload.length) return null;
    const code = payload[index++];
    let length = 1;
    if (code >= 0x80) {
      if (index >= payload.length) return null;
      length = payload[index++];
    }
    if (index + length > payload.length) return null;
    const value = payload.slice(index, index + length);
    index += length;

    if (extendedLevel !== 0) continue;
    switch (code) {
      case 0x02:
        packet.poorSignalLevel = value[0];
        break;
      case 0x04:
        if (value[0] <= 100) {
          packet.eSense ??= {};
          packet.eSense.attention = value[0];
        }
        break;
      case 0x05:
        if (value[0] <= 100) {
          packet.eSense ??= {};
          packet.eSense.meditation = value[0];
        }
        break;
      case 0x16:
        // Some older ThinkGear streams include this row. Current NeuroSky
        // documentation says blink strength is normally computed by the SDK.
        packet.blinkStrength = value[0];
        break;
      case 0x80:
        if (length === 2) {
          const unsigned = (value[0] << 8) | value[1];
          packet.rawEeg = unsigned >= 0x8000 ? unsigned - 0x10000 : unsigned;
        }
        break;
      case 0x83:
        if (length === 24) {
          const bands: number[] = [];
          for (let offset = 0; offset < 24; offset += 3) {
            bands.push((value[offset] << 16) | (value[offset + 1] << 8) | value[offset + 2]);
          }
          packet.eegPower = {
            delta: bands[0], theta: bands[1], lowAlpha: bands[2], highAlpha: bands[3],
            lowBeta: bands[4], highBeta: bands[5], lowGamma: bands[6], highGamma: bands[7],
          };
        }
        break;
      default:
        // Future data rows are length-delimited; keep the rest of the packet.
        break;
    }
  }
  return packet;
}

export class ThinkGearSerialDecoder {
  private pending: number[] = [];
  validPackets = 0;
  invalidPackets = 0;

  reset(): void {
    this.pending = [];
    this.validPackets = 0;
    this.invalidPackets = 0;
  }

  feed(chunk: Uint8Array): ThinkGearPacket[] {
    for (const byte of chunk) this.pending.push(byte);
    const packets: ThinkGearPacket[] = [];

    while (this.pending.length >= 3) {
      const syncIndex = this.pending.findIndex(
        (byte, index) => byte === SYNC && this.pending[index + 1] === SYNC,
      );
      if (syncIndex < 0) {
        this.pending = this.pending[this.pending.length - 1] === SYNC ? [SYNC] : [];
        break;
      }
      if (syncIndex > 0) this.pending.splice(0, syncIndex);
      if (this.pending.length < 3) break;

      // A run of SYNC bytes can precede the length byte.
      if (this.pending[2] === SYNC) {
        this.pending.shift();
        continue;
      }
      const payloadLength = this.pending[2];
      if (payloadLength > MAX_PAYLOAD) {
        this.invalidPackets += 1;
        this.pending.shift();
        continue;
      }
      const packetLength = payloadLength + 4;
      if (this.pending.length < packetLength) break;

      const payload = this.pending.slice(3, 3 + payloadLength);
      const expectedChecksum = (~payload.reduce((sum, byte) => sum + byte, 0)) & 0xff;
      if (this.pending[3 + payloadLength] !== expectedChecksum) {
        this.invalidPackets += 1;
        this.pending.shift();
        continue;
      }
      this.pending.splice(0, packetLength);
      const decoded = decodePayload(payload);
      if (decoded === null) {
        this.invalidPackets += 1;
        continue;
      }
      this.validPackets += 1;
      packets.push(decoded);
    }
    return packets;
  }
}

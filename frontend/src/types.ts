export type Command = "STOP" | "FORWARD" | "LEFT" | "RIGHT";
export type BlinkEvent = "SINGLE" | "DOUBLE" | null;

export interface Snapshot {
  connected: boolean;
  signal_quality: number | null;
  attention: number | null;
  meditation: number | null;
  blink_strength: number | null;
  blink_count?: number;
  blink_event: BlinkEvent;
  command: Command;
  safety_stop: boolean;
  reason: string;
  armed: boolean;
  source: "demo" | "thinkgear" | "serial";
  synthetic?: boolean;
  time: number;
  event_id?: number | null;
  raw_window?: number[];
}

export function parseSnapshot(value: unknown): Snapshot | null {
  if (typeof value !== "object" || value === null) return null;
  const item = value as Record<string, unknown>;
  if (
    typeof item.connected !== "boolean" ||
    (item.signal_quality !== null && typeof item.signal_quality !== "number") ||
    (item.attention !== null && typeof item.attention !== "number") ||
    (item.meditation !== null && typeof item.meditation !== "number") ||
    (item.blink_strength !== null && typeof item.blink_strength !== "number") ||
    ![null, "SINGLE", "DOUBLE"].includes(item.blink_event as string | null) ||
    !["STOP", "FORWARD", "LEFT", "RIGHT"].includes(item.command as string) ||
    typeof item.safety_stop !== "boolean" ||
    typeof item.reason !== "string" ||
    typeof item.armed !== "boolean" ||
    !["demo", "thinkgear", "serial"].includes(item.source as string) ||
    typeof item.time !== "number" ||
    (item.synthetic !== undefined && typeof item.synthetic !== "boolean") ||
    (item.blink_count !== undefined && (typeof item.blink_count !== "number" || !Number.isSafeInteger(item.blink_count) || item.blink_count < 0)) ||
    (item.event_id !== undefined && item.event_id !== null && typeof item.event_id !== "number") ||
    (item.raw_window !== undefined && (!Array.isArray(item.raw_window) || !item.raw_window.every((n) => typeof n === "number")))
  ) return null;
  return item as unknown as Snapshot;
}

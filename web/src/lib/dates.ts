import type { DatePreset, DateRange } from "./types";

export const PRESETS: Array<{ value: Exclude<DatePreset, "custom">; label: string; days: number }> = [
  { value: "7d", label: "Last 7 days", days: 7 },
  { value: "30d", label: "Last 30 days", days: 30 },
  { value: "90d", label: "Last 90 days", days: 90 }
];

export function toDateInput(date: Date): string {
  return date.toISOString().slice(0, 10);
}

export function addDays(date: Date, days: number): Date {
  const copy = new Date(date.getTime());
  copy.setUTCDate(copy.getUTCDate() + days);
  return copy;
}

export function presetRange(preset: Exclude<DatePreset, "custom">, now: Date = new Date()): DateRange {
  const days = PRESETS.find((entry) => entry.value === preset)?.days ?? 7;
  const end = toDateInput(now);
  const start = toDateInput(addDays(now, -(days - 1)));
  return { start, end };
}

export function isValidDateRange(range: DateRange): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(range.start) || !/^\d{4}-\d{2}-\d{2}$/.test(range.end)) {
    return false;
  }
  return range.start <= range.end;
}

export function rangeLabel(range: DateRange): string {
  return range.start === range.end ? range.start : `${range.start} → ${range.end}`;
}

export function daysBetween(range: DateRange): number {
  const start = Date.parse(`${range.start}T00:00:00Z`);
  const end = Date.parse(`${range.end}T00:00:00Z`);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    return 0;
  }
  return Math.round((end - start) / 86_400_000) + 1;
}

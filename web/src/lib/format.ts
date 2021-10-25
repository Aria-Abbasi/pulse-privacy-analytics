const compact = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1
});
const plain = new Intl.NumberFormat("en-US");

export function formatNumber(value: number): string {
  if (!Number.isFinite(value)) {
    return "0";
  }
  return Math.abs(value) >= 10_000 ? compact.format(value) : plain.format(value);
}

export function formatPercent(value: number, digits = 1): string {
  if (!Number.isFinite(value)) {
    return "0%";
  }
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatDuration(totalSeconds: number): string {
  const seconds = Math.max(0, Math.round(Number.isFinite(totalSeconds) ? totalSeconds : 0));
  if (seconds < 60) {
    return `${seconds}s`;
  }
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  if (minutes < 60) {
    return `${minutes}m ${String(remainder).padStart(2, "0")}s`;
  }
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${String(minutes % 60).padStart(2, "0")}m`;
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  const formatted = new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium",
    timeZone: "UTC"
  }).format(date);
  return `${formatted} UTC`;
}

export function formatShare(value: number): string {
  return formatPercent(value, 1);
}

export function truncateKey(value: string, visible = 12): string {
  if (value.length <= visible) {
    return value;
  }
  return `${value.slice(0, visible)}…`;
}

export function truncateMiddle(value: string, limit = 48): string {
  if (value.length <= limit) {
    return value;
  }
  const half = Math.floor((limit - 1) / 2);
  return `${value.slice(0, half)}…${value.slice(value.length - half)}`;
}

import { formatNumber } from "@/lib/format";

interface MetricCardProps {
  label: string;
  value: number | string;
  hint?: string;
}

export function MetricCard({ label, value, hint }: MetricCardProps) {
  return (
    <article className="metric">
      <p className="metric-label">{label}</p>
      <p className="metric-value">{typeof value === "number" ? formatNumber(value) : value}</p>
      {hint ? <p className="metric-hint">{hint}</p> : null}
    </article>
  );
}

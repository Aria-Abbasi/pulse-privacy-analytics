"use client";

import type { BucketPoint } from "@/lib/types";
import { formatNumber } from "@/lib/format";

interface SparklineProps {
  points: BucketPoint[];
  metric: "pageviews" | "visitors";
  label: string;
  width?: number;
  height?: number;
}

export function Sparkline({
  points,
  metric,
  label,
  width = 640,
  height = 140
}: SparklineProps) {
  if (points.length === 0) {
    return <p className="muted">No datapoints in this range yet.</p>;
  }
  const values = points.map((point) => point[metric]);
  const maximum = Math.max(...values, 1);
  const step = points.length > 1 ? width / (points.length - 1) : 0;
  const coordinates = values.map((value, index) => {
    const x = points.length === 1 ? width / 2 : index * step;
    const y = height - 6 - (value / maximum) * (height - 16);
    return [x, y] as const;
  });
  const line = coordinates
    .map(([x, y], index) => `${index === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`)
    .join(" ");
  const area = `${line} L${width} ${height} L0 ${height} Z`;
  const total = values.reduce((sum, value) => sum + value, 0);
  const last = coordinates[coordinates.length - 1];

  return (
    <figure className="sparkline">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${label}: ${formatNumber(total)} total`}
        preserveAspectRatio="none"
      >
        <line x1="0" y1={height - 1} x2={width} y2={height - 1} className="sparkline-axis" />
        <path d={area} className="sparkline-area" />
        <path d={line} className="sparkline-line" />
        <circle cx={last[0]} cy={last[1]} r="3" className="sparkline-dot" />
      </svg>
      <figcaption>
        <span>{label}</span>
        <strong>{formatNumber(total)}</strong>
      </figcaption>
    </figure>
  );
}

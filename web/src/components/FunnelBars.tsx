"use client";

import { buildFunnelBars } from "@/lib/funnel";
import { formatNumber, formatPercent } from "@/lib/format";
import type { FunnelResult } from "@/lib/types";

interface FunnelBarsProps {
  result: FunnelResult;
}

export function FunnelBars({ result }: FunnelBarsProps) {
  const bars = buildFunnelBars(result);
  if (bars.length === 0) {
    return <p className="muted">This funnel has no steps.</p>;
  }
  if (result.entry_visitors === 0) {
    return (
      <div className="state state-empty">
        <p className="state-title">No visitors entered this funnel</p>
        <p className="state-body">
          Nothing matched the first step inside the selected range. Widen the range or check the
          step path.
        </p>
      </div>
    );
  }
  return (
    <ol className="funnel-bars">
      {bars.map((bar) => (
        <li key={`${bar.kind}-${bar.index}-${bar.label}`} className="funnel-row">
          <div className="funnel-meta">
            <span className="funnel-step">{bar.label}</span>
            <span className="funnel-kind">{bar.kind}</span>
            <span className="funnel-count">{formatNumber(bar.visitors)}</span>
          </div>
          <div className="funnel-track">
            <div
              className="funnel-fill"
              style={{ width: `${bar.widthPercent}%` }}
              aria-label={`${bar.label}: ${formatNumber(bar.visitors)} visitors`}
            />
          </div>
          <div className="funnel-stats">
            <span>{formatPercent(bar.stepConversion)} of previous</span>
            {bar.index > 0 ? (
              <span className="funnel-dropoff">
                −{formatPercent(bar.dropoff)} ({formatNumber(bar.dropped)} dropped)
              </span>
            ) : (
              <span className="muted">entry step</span>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

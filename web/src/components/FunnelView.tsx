"use client";

import { useEffect, useMemo, useState } from "react";

import { FunnelBars } from "@/components/FunnelBars";
import { RangePicker } from "@/components/RangePicker";
import { SiteSwitcher } from "@/components/SiteSwitcher";
import { EmptyState, ErrorState, LoadingBlock, SkeletonRows } from "@/components/States";
import { api } from "@/lib/client";
import { presetRange } from "@/lib/dates";
import { formatNumber, formatPercent } from "@/lib/format";
import { validateSteps } from "@/lib/funnel";
import { useAsync, useFunnel } from "@/lib/hooks";
import type { DatePreset, DateRange, FunnelKind, FunnelStepInput } from "@/lib/types";

const DEFAULT_STEPS: FunnelStepInput[] = [
  { kind: "pageview", value: "/" },
  { kind: "event", value: "signup" }
];

function stepPlaceholder(kind: FunnelKind): string {
  return kind === "pageview" ? "/pricing" : "signup";
}

export function FunnelView() {
  const sites = useAsync(() => api.listSites(), []);
  const [siteId, setSiteId] = useState("");
  const [preset, setPreset] = useState<DatePreset>("7d");
  const [range, setRange] = useState<DateRange>(() => presetRange("7d"));
  const [steps, setSteps] = useState<FunnelStepInput[]>(DEFAULT_STEPS);
  const [windowMinutes, setWindowMinutes] = useState(60);

  useEffect(() => {
    if (!siteId && sites.data && sites.data.sites.length > 0) {
      setSiteId(sites.data.sites[0].id);
    }
  }, [sites.data, siteId]);

  const validation = useMemo(() => validateSteps(steps), [steps]);
  const funnel = useFunnel(siteId || null, range, steps, windowMinutes, validation === null);

  const updateStep = (index: number, patch: Partial<FunnelStepInput>) => {
    setSteps((current) => current.map((step, at) => (at === index ? { ...step, ...patch } : step)));
  };

  const removeStep = (index: number) => {
    setSteps((current) => current.filter((_, at) => at !== index));
  };

  const addStep = () => {
    setSteps((current) =>
      current.length >= 6 ? current : [...current, { kind: "pageview", value: "" }]
    );
  };

  const applyPreset = (next: Exclude<DatePreset, "custom">) => {
    setPreset(next);
    setRange(presetRange(next));
  };

  if (sites.loading) {
    return <LoadingBlock label="Loading sites" />;
  }
  if (sites.error) {
    return <ErrorState message={sites.error} onRetry={sites.reload} />;
  }
  if (!sites.data || sites.data.sites.length === 0) {
    return (
      <EmptyState
        title="No sites yet"
        body="Create a site before building a funnel."
      />
    );
  }

  return (
    <div className="stack">
      <header className="page-head">
        <div>
          <h1>Conversion funnels</h1>
          <p className="muted">
            Sequential steps inside one visit window. Steps must occur strictly in order.
          </p>
        </div>
        <div className="page-controls">
          <SiteSwitcher sites={sites.data.sites} selected={siteId} onSelect={setSiteId} />
          <RangePicker
            preset={preset}
            range={range}
            onPreset={applyPreset}
            onCustom={(next) => {
              setPreset("custom");
              setRange(next);
            }}
          />
        </div>
      </header>

      <section className="panel">
        <header className="panel-head">
          <h2>Funnel definition</h2>
          <button
            type="button"
            className="button button-ghost"
            onClick={funnel.reload}
            disabled={validation !== null}
          >
            Recompute
          </button>
        </header>
        <ol className="step-editor">
          {steps.map((step, index) => (
            <li key={index} className="step-row">
              <span className="step-index">{index + 1}</span>
              <select
                aria-label={`Step ${index + 1} type`}
                value={step.kind}
                onChange={(event) =>
                  updateStep(index, {
                    kind: event.target.value as FunnelKind,
                    value: ""
                  })
                }
              >
                <option value="pageview">pageview</option>
                <option value="event">event</option>
              </select>
              <input
                aria-label={`Step ${index + 1} value`}
                value={step.value}
                placeholder={stepPlaceholder(step.kind)}
                onChange={(event) => updateStep(index, { value: event.target.value })}
              />
              <button
                type="button"
                className="button button-ghost"
                onClick={() => removeStep(index)}
                disabled={steps.length <= 2}
              >
                Remove
              </button>
            </li>
          ))}
        </ol>
        <div className="step-actions">
          <button
            type="button"
            className="button button-ghost"
            onClick={addStep}
            disabled={steps.length >= 6}
          >
            Add step
          </button>
          <label className="inline-field">
            <span>Conversion window</span>
            <input
              type="number"
              min={1}
              max={10080}
              value={windowMinutes}
              onChange={(event) => setWindowMinutes(Number(event.target.value) || 1)}
            />
            <span>minutes</span>
          </label>
        </div>
        {validation ? (
          <p className="field-error" role="alert">
            {validation}
          </p>
        ) : null}
      </section>

      <section className="stack">
        {funnel.error ? <ErrorState message={funnel.error} onRetry={funnel.reload} /> : null}
        {funnel.loading ? <SkeletonRows rows={4} /> : null}
        {funnel.data ? (
          <>
            <div className="metrics">
              <article className="metric">
                <p className="metric-label">Entered funnel</p>
                <p className="metric-value">{formatNumber(funnel.data.entry_visitors)}</p>
              </article>
              <article className="metric">
                <p className="metric-label">Converted</p>
                <p className="metric-value">{formatNumber(funnel.data.converted_visitors)}</p>
              </article>
              <article className="metric">
                <p className="metric-label">Conversion rate</p>
                <p className="metric-value">{formatPercent(funnel.data.conversion_rate)}</p>
              </article>
              <article className="metric">
                <p className="metric-label">Window</p>
                <p className="metric-value">{formatNumber(funnel.data.window_minutes)}m</p>
              </article>
            </div>
            <div className="panel">
              <header className="panel-head">
                <h2>Step drop-off</h2>
              </header>
              <FunnelBars result={funnel.data} />
            </div>
          </>
        ) : null}
      </section>
    </div>
  );
}

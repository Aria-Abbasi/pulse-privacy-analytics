import type { FunnelResult, FunnelStepInput } from "./types";

export interface FunnelBar {
  index: number;
  label: string;
  kind: FunnelStepInput["kind"];
  visitors: number;
  widthPercent: number;
  stepConversion: number;
  dropoff: number;
  dropped: number;
}

const EVENT_NAME = /^[A-Za-z][A-Za-z0-9_.:-]{0,63}$/;

export function validateSteps(steps: FunnelStepInput[]): string | null {
  if (steps.length < 2) {
    return "A funnel needs at least two steps.";
  }
  if (steps.length > 6) {
    return "A funnel supports at most six steps.";
  }
  for (const [index, step] of steps.entries()) {
    const value = step.value.trim();
    if (!value) {
      return `Step ${index + 1} needs a value.`;
    }
    if (step.kind === "pageview" && (!value.startsWith("/") || /\s/.test(value))) {
      return `Step ${index + 1} must be an absolute path such as /pricing.`;
    }
    if (step.kind === "event" && !EVENT_NAME.test(value)) {
      return `Step ${index + 1} must be a valid event name such as signup.`;
    }
  }
  return null;
}

export function stepLabel(step: FunnelStepInput): string {
  return step.value;
}

export function buildFunnelBars(result: FunnelResult): FunnelBar[] {
  const entry = Math.max(result.entry_visitors, 1);
  return result.steps.map((step) => ({
    index: step.index,
    label: stepLabel(step),
    kind: step.kind,
    visitors: step.visitors,
    widthPercent: Math.max(0, Math.min(100, (step.visitors / entry) * 100)),
    stepConversion: step.step_conversion,
    dropoff: step.dropoff,
    dropped: step.dropped
  }));
}

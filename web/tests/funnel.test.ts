import { describe, expect, it } from "vitest";

import { buildFunnelBars, stepLabel, validateSteps } from "@/lib/funnel";
import type { FunnelResult } from "@/lib/types";

const RESULT: FunnelResult = {
  site_id: "site_1",
  start: "2021-10-01T00:00:00Z",
  end: "2021-10-08T00:00:00Z",
  window_minutes: 60,
  entry_visitors: 100,
  converted_visitors: 10,
  conversion_rate: 0.1,
  steps: [
    {
      index: 0,
      kind: "pageview",
      value: "/pricing",
      visitors: 100,
      conversion_from_first: 1,
      step_conversion: 1,
      dropoff: 0,
      dropped: 0
    },
    {
      index: 1,
      kind: "event",
      value: "signup",
      visitors: 25,
      conversion_from_first: 0.25,
      step_conversion: 0.25,
      dropoff: 0.75,
      dropped: 75
    },
    {
      index: 2,
      kind: "pageview",
      value: "/welcome",
      visitors: 10,
      conversion_from_first: 0.1,
      step_conversion: 0.4,
      dropoff: 0.6,
      dropped: 15
    }
  ]
};

describe("buildFunnelBars", () => {
  it("scales bars against the entry cohort", () => {
    const bars = buildFunnelBars(RESULT);
    expect(bars.map((bar) => bar.widthPercent)).toEqual([100, 25, 10]);
    expect(bars.map((bar) => bar.label)).toEqual(["/pricing", "signup", "/welcome"]);
  });

  it("keeps drop-off math from the API", () => {
    const bars = buildFunnelBars(RESULT);
    expect(bars[1].dropoff).toBe(0.75);
    expect(bars[1].dropped).toBe(75);
    expect(bars[2].stepConversion).toBe(0.4);
  });

  it("survives an empty cohort without dividing by zero", () => {
    const empty: FunnelResult = {
      ...RESULT,
      entry_visitors: 0,
      converted_visitors: 0,
      steps: RESULT.steps.map((step) => ({ ...step, visitors: 0 }))
    };
    expect(buildFunnelBars(empty).every((bar) => bar.widthPercent === 0)).toBe(true);
  });

  it("labels steps by value", () => {
    expect(stepLabel({ kind: "event", value: "checkout" })).toBe("checkout");
  });
});

describe("validateSteps", () => {
  it("requires at least two steps", () => {
    expect(validateSteps([])).toMatch(/two steps/);
    expect(validateSteps([{ kind: "pageview", value: "/" }])).toMatch(/two steps/);
  });

  it("rejects malformed pageviews and events", () => {
    expect(
      validateSteps([
        { kind: "pageview", value: "pricing" },
        { kind: "event", value: "signup" }
      ])
    ).toMatch(/absolute path/);
    expect(
      validateSteps([
        { kind: "pageview", value: "/" },
        { kind: "event", value: "/pricing" }
      ])
    ).toMatch(/valid event name/);
    expect(
      validateSteps([
        { kind: "pageview", value: "/" },
        { kind: "event", value: "  " }
      ])
    ).toMatch(/needs a value/);
  });

  it("accepts a valid funnel", () => {
    expect(
      validateSteps([
        { kind: "pageview", value: "/pricing" },
        { kind: "event", value: "signup" }
      ])
    ).toBeNull();
  });
});

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FunnelBars } from "@/components/FunnelBars";
import type { FunnelResult } from "@/lib/types";

const RESULT: FunnelResult = {
  site_id: "site_1",
  start: "2021-10-01T00:00:00Z",
  end: "2021-10-08T00:00:00Z",
  window_minutes: 60,
  entry_visitors: 200,
  converted_visitors: 20,
  conversion_rate: 0.1,
  steps: [
    {
      index: 0,
      kind: "pageview",
      value: "/",
      visitors: 200,
      conversion_from_first: 1,
      step_conversion: 1,
      dropoff: 0,
      dropped: 0
    },
    {
      index: 1,
      kind: "event",
      value: "signup",
      visitors: 50,
      conversion_from_first: 0.25,
      step_conversion: 0.25,
      dropoff: 0.75,
      dropped: 150
    }
  ]
};

describe("FunnelBars", () => {
  it("renders a row per step with counts and drop-off", () => {
    const { container } = render(<FunnelBars result={RESULT} />);
    expect(screen.getByText("/")).toBeInTheDocument();
    expect(screen.getByText("signup")).toBeInTheDocument();
    expect(screen.getByText("200")).toBeInTheDocument();
    expect(screen.getByText("50")).toBeInTheDocument();
    expect(screen.getByText(/75\.0%/)).toBeInTheDocument();
    expect(screen.getByText(/150 dropped/)).toBeInTheDocument();
    const fills = container.querySelectorAll<HTMLElement>(".funnel-fill");
    expect(fills[0].style.width).toBe("100%");
    expect(fills[1].style.width).toBe("25%");
  });

  it("shows an empty state when nobody entered", () => {
    const empty: FunnelResult = {
      ...RESULT,
      entry_visitors: 0,
      steps: RESULT.steps.map((step) => ({ ...step, visitors: 0 }))
    };
    render(<FunnelBars result={empty} />);
    expect(screen.getByText(/No visitors entered this funnel/i)).toBeInTheDocument();
  });
});

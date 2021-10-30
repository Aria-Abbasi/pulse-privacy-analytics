import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Sparkline } from "@/components/Sparkline";
import type { BucketPoint } from "@/lib/types";

const POINTS: BucketPoint[] = [
  { bucket_start: "2021-10-01T00:00:00Z", pageviews: 10, visitors: 4, events: 0 },
  { bucket_start: "2021-10-02T00:00:00Z", pageviews: 20, visitors: 6, events: 1 },
  { bucket_start: "2021-10-03T00:00:00Z", pageviews: 5, visitors: 2, events: 0 }
];

describe("Sparkline", () => {
  it("draws a line and an area for the series", () => {
    const { container } = render(
      <Sparkline points={POINTS} metric="pageviews" label="Pageviews" />
    );
    const line = container.querySelector(".sparkline-line");
    const area = container.querySelector(".sparkline-area");
    expect(line?.getAttribute("d")).toMatch(/^M/);
    expect(area?.getAttribute("d")).toContain("Z");
    expect(screen.getByRole("img")).toHaveAttribute("aria-label", expect.stringContaining("35 total"));
  });

  it("renders the empty state without datapoints", () => {
    render(<Sparkline points={[]} metric="visitors" label="Visitors" />);
    expect(screen.getByText(/No datapoints/i)).toBeInTheDocument();
  });

  it("handles a single datapoint", () => {
    const { container } = render(
      <Sparkline points={[POINTS[0]]} metric="visitors" label="Visitors" />
    );
    expect(container.querySelector(".sparkline-line")?.getAttribute("d")).toMatch(/^M/);
  });
});

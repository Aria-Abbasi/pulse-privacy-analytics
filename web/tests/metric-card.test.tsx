import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MetricCard } from "@/components/MetricCard";

describe("MetricCard", () => {
  it("formats numeric values and shows the hint", () => {
    render(<MetricCard label="Visitors" value={1234} hint="unique daily hashes" />);
    expect(screen.getByText("Visitors")).toBeInTheDocument();
    expect(screen.getByText("1,234")).toBeInTheDocument();
    expect(screen.getByText("unique daily hashes")).toBeInTheDocument();
  });

  it("passes through formatted strings", () => {
    render(<MetricCard label="Bounce rate" value="42.0%" />);
    expect(screen.getByText("42.0%")).toBeInTheDocument();
  });
});

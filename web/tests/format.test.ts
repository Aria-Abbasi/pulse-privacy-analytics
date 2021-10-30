import { describe, expect, it } from "vitest";

import {
  formatDateTime,
  formatDuration,
  formatNumber,
  formatPercent,
  formatShare,
  truncateKey,
  truncateMiddle
} from "@/lib/format";

describe("formatNumber", () => {
  it("keeps small numbers readable", () => {
    expect(formatNumber(0)).toBe("0");
    expect(formatNumber(1234)).toBe("1,234");
    expect(formatNumber(9999)).toBe("9,999");
  });

  it("compacts large numbers", () => {
    expect(formatNumber(12500)).toMatch(/12\.5K/);
    expect(formatNumber(2_400_000)).toMatch(/2\.4M/);
  });

  it("guards against non-finite input", () => {
    expect(formatNumber(Number.NaN)).toBe("0");
  });
});

describe("percentages", () => {
  it("renders one decimal by default", () => {
    expect(formatPercent(0.6667)).toBe("66.7%");
    expect(formatPercent(1)).toBe("100.0%");
    expect(formatPercent(0)).toBe("0.0%");
    expect(formatShare(0.25)).toBe("25.0%");
  });
});

describe("formatDuration", () => {
  it("formats seconds, minutes and hours", () => {
    expect(formatDuration(0)).toBe("0s");
    expect(formatDuration(45)).toBe("45s");
    expect(formatDuration(125)).toBe("2m 05s");
    expect(formatDuration(3900)).toBe("1h 05m");
  });

  it("never renders negative durations", () => {
    expect(formatDuration(-10)).toBe("0s");
    expect(formatDuration(Number.NaN)).toBe("0s");
  });
});

describe("keys and timestamps", () => {
  it("truncates long keys from the middle", () => {
    expect(truncateMiddle("pk_abcdefghijklmnopqrstuvwxyz", 10)).toContain("…");
    expect(truncateMiddle("short", 10)).toBe("short");
    expect(truncateKey("pk_1234567890abcdef", 8)).toBe("pk_12345…");
    expect(truncateKey("pk_small", 12)).toBe("pk_small");
  });

  it("formats ISO timestamps in UTC", () => {
    expect(formatDateTime("2021-10-07T12:30:00Z")).toContain("2021");
    expect(formatDateTime("2021-10-07T12:30:00Z")).toContain("UTC");
    expect(formatDateTime("not-a-date")).toBe("not-a-date");
  });
});

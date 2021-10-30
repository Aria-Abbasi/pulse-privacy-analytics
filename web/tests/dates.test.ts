import { describe, expect, it } from "vitest";

import { addDays, daysBetween, isValidDateRange, presetRange, rangeLabel } from "@/lib/dates";

const NOW = new Date("2021-10-08T12:00:00Z");

describe("presetRange", () => {
  it("returns inclusive seven day windows", () => {
    expect(presetRange("7d", NOW)).toEqual({ start: "2021-10-02", end: "2021-10-08" });
  });

  it("supports thirty and ninety day presets", () => {
    expect(presetRange("30d", NOW).start).toBe("2021-09-09");
    expect(presetRange("90d", NOW).start).toBe("2021-07-11");
  });

  it("handles month boundaries", () => {
    expect(presetRange("7d", new Date("2021-11-03T00:00:00Z"))).toEqual({
      start: "2021-10-28",
      end: "2021-11-03"
    });
  });
});

describe("range helpers", () => {
  it("validates and orders ranges", () => {
    expect(isValidDateRange({ start: "2021-10-01", end: "2021-10-08" })).toBe(true);
    expect(isValidDateRange({ start: "2021-10-08", end: "2021-10-01" })).toBe(false);
    expect(isValidDateRange({ start: "10/01/2021", end: "2021-10-08" })).toBe(false);
  });

  it("counts days inclusively", () => {
    expect(daysBetween({ start: "2021-10-02", end: "2021-10-08" })).toBe(7);
    expect(daysBetween({ start: "2021-10-08", end: "2021-10-08" })).toBe(1);
  });

  it("labels ranges and offsets dates", () => {
    expect(rangeLabel({ start: "2021-10-01", end: "2021-10-08" })).toBe("2021-10-01 → 2021-10-08");
    expect(rangeLabel({ start: "2021-10-01", end: "2021-10-01" })).toBe("2021-10-01");
    expect(addDays(new Date("2021-10-31T00:00:00Z"), 1).toISOString().slice(0, 10)).toBe(
      "2021-11-01"
    );
  });
});

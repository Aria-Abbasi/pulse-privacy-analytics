"use client";

import { useState } from "react";

import { PRESETS, isValidDateRange, rangeLabel, toDateInput } from "@/lib/dates";
import type { DatePreset, DateRange } from "@/lib/types";

interface RangePickerProps {
  preset: DatePreset;
  range: DateRange;
  onPreset: (preset: Exclude<DatePreset, "custom">) => void;
  onCustom: (range: DateRange) => void;
}

export function RangePicker({ preset, range, onPreset, onCustom }: RangePickerProps) {
  const [draft, setDraft] = useState<DateRange>(range);
  const [error, setError] = useState<string | null>(null);

  const apply = () => {
    if (!isValidDateRange(draft)) {
      setError("Pick a valid range where start is before end.");
      return;
    }
    setError(null);
    onCustom(draft);
  };

  return (
    <div className="range-picker">
      <div className="range-presets" role="group" aria-label="Preset ranges">
        {PRESETS.map((entry) => (
          <button
            key={entry.value}
            type="button"
            className={preset === entry.value ? "chip chip-active" : "chip"}
            aria-pressed={preset === entry.value}
            onClick={() => onPreset(entry.value)}
          >
            {entry.label}
          </button>
        ))}
      </div>
      <div className="range-custom">
        <label>
          <span>From</span>
          <input
            type="date"
            value={draft.start}
            max={toDateInput(new Date())}
            onChange={(event) => setDraft({ ...draft, start: event.target.value })}
          />
        </label>
        <label>
          <span>To</span>
          <input
            type="date"
            value={draft.end}
            max={toDateInput(new Date())}
            onChange={(event) => setDraft({ ...draft, end: event.target.value })}
          />
        </label>
        <button type="button" className="button button-ghost" onClick={apply}>
          Apply
        </button>
      </div>
      <p className="range-summary">Showing {rangeLabel(range)}</p>
      {error ? (
        <p className="field-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

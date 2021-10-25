"use client";

import { useCallback, useEffect, useState } from "react";

import { api } from "./client";
import type { DateRange, FunnelResult, FunnelStepInput, Summary, Timeseries, TopList } from "./types";

export interface AsyncState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

export interface AsyncResult<T> extends AsyncState<T> {
  reload: () => void;
}

export function useAsync<T>(loader: () => Promise<T>, deps: unknown[]): AsyncResult<T> {
  const [state, setState] = useState<AsyncState<T>>({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let active = true;
    setState((previous) => ({ ...previous, loading: true, error: null }));
    loader()
      .then((data) => {
        if (active) {
          setState({ data, error: null, loading: false });
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setState({
            data: null,
            error: error instanceof Error ? error.message : "Unexpected error",
            loading: false
          });
        }
      });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  const reload = useCallback(() => setTick((value) => value + 1), []);
  return { ...state, reload };
}

export interface OverviewData {
  summary: Summary;
  timeseries: Timeseries;
  pages: TopList;
  referrers: TopList;
  events: TopList;
}

export function useOverview(siteId: string | null, range: DateRange): AsyncResult<OverviewData | null> {
  return useAsync<OverviewData | null>(async () => {
    if (!siteId) {
      return null;
    }
    const [summary, timeseries, pages, referrers, events] = await Promise.all([
      api.summary(siteId, range),
      api.timeseries(siteId, range, "day"),
      api.top(siteId, "pages", range, 8),
      api.top(siteId, "referrers", range, 8),
      api.top(siteId, "events", range, 8)
    ]);
    return { summary, timeseries, pages, referrers, events };
  }, [siteId, range.start, range.end]);
}

export function useFunnel(
  siteId: string | null,
  range: DateRange,
  steps: FunnelStepInput[],
  windowMinutes: number,
  enabled: boolean
): AsyncResult<FunnelResult | null> {
  return useAsync<FunnelResult | null>(async () => {
    if (!siteId || !enabled) {
      return null;
    }
    return api.funnel(siteId, range, steps, windowMinutes);
  }, [siteId, range.start, range.end, JSON.stringify(steps), windowMinutes, enabled]);
}

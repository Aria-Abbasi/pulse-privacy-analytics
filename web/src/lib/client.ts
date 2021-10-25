import type {
  DateRange,
  FunnelResult,
  FunnelStepInput,
  Site,
  SiteList,
  Summary,
  Timeseries,
  TopList
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export type QueryValue = string | number | boolean | undefined;

export function buildQuery(params?: Record<string, QueryValue>): string {
  if (!params) {
    return "";
  }
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === "") {
      continue;
    }
    search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/pulse${path}`, {
      cache: "no-store",
      ...init,
      headers: {
        accept: "application/json",
        ...(init?.body ? { "content-type": "application/json" } : {}),
        ...(init?.headers ?? {})
      }
    });
  } catch {
    throw new ApiError("The dashboard could not reach the analytics API.", 0, "network_error");
  }
  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const body = payload as { error?: { code?: string; message?: string } } | null;
    throw new ApiError(
      body?.error?.message ?? `Request failed with status ${response.status}`,
      response.status,
      body?.error?.code ?? "request_failed"
    );
  }
  return payload as T;
}

function rangeQuery(range: DateRange): Record<string, QueryValue> {
  return { start: range.start, end: range.end };
}

export const api = {
  listSites: () => request<SiteList>("/sites"),
  createSite: (input: { name: string; domain: string; allowed_origins: string[] }) =>
    request<Site>("/sites", { method: "POST", body: JSON.stringify(input) }),
  updateSite: (siteId: string, input: { name?: string; archived?: boolean }) =>
    request<Site>(`/sites/${siteId}`, { method: "PATCH", body: JSON.stringify(input) }),
  rotateKey: (siteId: string) => request<Site>(`/sites/${siteId}/rotate-key`, { method: "POST" }),
  deleteSite: (siteId: string) => request<null>(`/sites/${siteId}`, { method: "DELETE" }),
  summary: (siteId: string, range: DateRange) =>
    request<Summary>(`/sites/${siteId}/summary${buildQuery(rangeQuery(range))}`),
  timeseries: (siteId: string, range: DateRange, interval: "hour" | "day" | "week" = "day") =>
    request<Timeseries>(
      `/sites/${siteId}/timeseries${buildQuery({ ...rangeQuery(range), interval })}`
    ),
  top: (
    siteId: string,
    dimension: "pages" | "referrers" | "events" | "browsers",
    range: DateRange,
    limit = 8
  ) => request<TopList>(`/sites/${siteId}/top/${dimension}${buildQuery({ ...rangeQuery(range), limit })}`),
  funnel: (siteId: string, range: DateRange, steps: FunnelStepInput[], windowMinutes: number) =>
    request<FunnelResult>(`/sites/${siteId}/funnel${buildQuery(rangeQuery(range))}`, {
      method: "POST",
      body: JSON.stringify({ steps, window_minutes: windowMinutes })
    })
};

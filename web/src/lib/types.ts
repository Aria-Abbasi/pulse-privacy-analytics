export interface Site {
  id: string;
  name: string;
  domain: string;
  public_key: string;
  allowed_origins: string[];
  archived: boolean;
  created_at: string;
  updated_at: string;
}

export interface SiteList {
  sites: Site[];
}

export interface Summary {
  site_id: string;
  start: string;
  end: string;
  pageviews: number;
  visitors: number;
  sessions: number;
  bounces: number;
  bounce_rate: number;
  avg_session_duration_s: number;
  median_session_duration_s: number;
  events: number;
  pages_per_session: number;
}

export interface BucketPoint {
  bucket_start: string;
  pageviews: number;
  visitors: number;
  events: number;
}

export interface Timeseries {
  site_id: string;
  start: string;
  end: string;
  interval: "hour" | "day" | "week";
  buckets: BucketPoint[];
}

export interface TopRow {
  key: string;
  views: number;
  visitors: number;
  share: number;
}

export interface TopList {
  site_id: string;
  start: string;
  end: string;
  rows: TopRow[];
}

export type FunnelKind = "pageview" | "event";

export interface FunnelStepInput {
  kind: FunnelKind;
  value: string;
}

export interface FunnelStepResult extends FunnelStepInput {
  index: number;
  visitors: number;
  conversion_from_first: number;
  step_conversion: number;
  dropoff: number;
  dropped: number;
}

export interface FunnelResult {
  site_id: string;
  start: string;
  end: string;
  window_minutes: number;
  steps: FunnelStepResult[];
  entry_visitors: number;
  converted_visitors: number;
  conversion_rate: number;
}

export interface DateRange {
  start: string;
  end: string;
}

export type DatePreset = "7d" | "30d" | "90d" | "custom";

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
}

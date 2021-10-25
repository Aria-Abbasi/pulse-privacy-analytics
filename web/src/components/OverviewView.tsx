"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { MetricCard } from "@/components/MetricCard";
import { RangePicker } from "@/components/RangePicker";
import { SiteSwitcher } from "@/components/SiteSwitcher";
import { Sparkline } from "@/components/Sparkline";
import { EmptyState, ErrorState, LoadingBlock, SkeletonRows } from "@/components/States";
import { TopTable } from "@/components/TopTable";
import { api } from "@/lib/client";
import { presetRange } from "@/lib/dates";
import { formatDuration, formatNumber, formatPercent } from "@/lib/format";
import { useAsync, useOverview } from "@/lib/hooks";
import type { DatePreset, DateRange } from "@/lib/types";

export function OverviewView() {
  const sites = useAsync(() => api.listSites(), []);
  const [siteId, setSiteId] = useState("");
  const [preset, setPreset] = useState<DatePreset>("7d");
  const [range, setRange] = useState<DateRange>(() => presetRange("7d"));

  useEffect(() => {
    if (!siteId && sites.data && sites.data.sites.length > 0) {
      setSiteId(sites.data.sites[0].id);
    }
  }, [sites.data, siteId]);

  const overview = useOverview(siteId || null, range);

  const applyPreset = (next: Exclude<DatePreset, "custom">) => {
    setPreset(next);
    setRange(presetRange(next));
  };

  const applyCustom = (next: DateRange) => {
    setPreset("custom");
    setRange(next);
  };

  if (sites.loading) {
    return <LoadingBlock label="Loading sites" />;
  }
  if (sites.error) {
    return <ErrorState message={sites.error} onRetry={sites.reload} />;
  }
  if (!sites.data || sites.data.sites.length === 0) {
    return (
      <EmptyState
        title="No sites yet"
        body="Register a site to get a public key, install the tracker and start collecting privacy-friendly pageviews."
        action={
          <Link className="button" href="/sites">
            Create a site
          </Link>
        }
      />
    );
  }

  return (
    <div className="stack">
      <header className="page-head">
        <div>
          <h1>Traffic overview</h1>
          <p className="muted">
            Aggregated from daily-salted visitor hashes. No cookies, no raw IP addresses.
          </p>
        </div>
        <div className="page-controls">
          <SiteSwitcher sites={sites.data.sites} selected={siteId} onSelect={setSiteId} />
          <RangePicker
            preset={preset}
            range={range}
            onPreset={applyPreset}
            onCustom={applyCustom}
          />
        </div>
      </header>

      {overview.error ? <ErrorState message={overview.error} onRetry={overview.reload} /> : null}
      {overview.loading && !overview.data ? <SkeletonRows rows={5} /> : null}

      {overview.data ? (
        <>
          <section className="metrics" aria-label="Key metrics">
            <MetricCard
              label="Visitors"
              value={formatNumber(overview.data.summary.visitors)}
              hint="unique daily hashes"
            />
            <MetricCard
              label="Pageviews"
              value={formatNumber(overview.data.summary.pageviews)}
              hint={`${overview.data.summary.pages_per_session.toFixed(2)} per session`}
            />
            <MetricCard
              label="Sessions"
              value={formatNumber(overview.data.summary.sessions)}
              hint="30-minute inactivity gap"
            />
            <MetricCard
              label="Bounce rate"
              value={formatPercent(overview.data.summary.bounce_rate)}
              hint={`${formatNumber(overview.data.summary.bounces)} single-page sessions`}
            />
            <MetricCard
              label="Avg. session"
              value={formatDuration(overview.data.summary.avg_session_duration_s)}
              hint={`median ${formatDuration(overview.data.summary.median_session_duration_s)}`}
            />
            <MetricCard
              label="Custom events"
              value={formatNumber(overview.data.summary.events)}
              hint="named interactions"
            />
          </section>

          <section className="panels">
            <div className="panel">
              <header className="panel-head">
                <h2>Pageviews per day</h2>
              </header>
              <Sparkline
                points={overview.data.timeseries.buckets}
                metric="pageviews"
                label="Pageviews"
              />
            </div>
            <div className="panel">
              <header className="panel-head">
                <h2>Visitors per day</h2>
              </header>
              <Sparkline
                points={overview.data.timeseries.buckets}
                metric="visitors"
                label="Visitors"
              />
            </div>
          </section>

          <section className="panels panels-three">
            <TopTable
              title="Top pages"
              rows={overview.data.pages.rows}
              emptyLabel="No pageviews in this range yet."
            />
            <TopTable
              title="Referrers"
              rows={overview.data.referrers.rows}
              emptyLabel="No referrers recorded. Direct traffic appears once pageviews arrive."
            />
            <TopTable
              title="Custom events"
              rows={overview.data.events.rows}
              emptyLabel="Call window.pulse('signup') to record a custom event."
            />
          </section>
        </>
      ) : null}
    </div>
  );
}

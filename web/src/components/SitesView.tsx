"use client";

import { useMemo, useState } from "react";

import { ErrorState, LoadingBlock } from "@/components/States";
import { api } from "@/lib/client";
import { formatDateTime, truncateMiddle } from "@/lib/format";
import { useAsync } from "@/lib/hooks";
import type { Site } from "@/lib/types";

const DOMAIN_PATTERN = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const ORIGIN_PATTERN = /^https?:\/\/[a-z0-9.-]+(:\d{2,5})?$/;
const API_BASE = process.env.NEXT_PUBLIC_PULSE_API_URL ?? "http://127.0.0.1:8000";

export function SitesView() {
  const sites = useAsync(() => api.listSites(), []);
  const [name, setName] = useState("");
  const [domain, setDomain] = useState("");
  const [origins, setOrigins] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);

  const parsedOrigins = useMemo(
    () =>
      origins
        .split(/[\s,]+/)
        .map((value) => value.trim())
        .filter(Boolean),
    [origins]
  );

  const trackers = useMemo(
    () =>
      (sites.data?.sites ?? []).reduce<Record<string, string>>((accumulator, site) => {
        accumulator[site.id] =
          `<script defer src="/pulse.min.js" data-site="${site.public_key}" ` +
          `data-endpoint="${API_BASE}/collect"></script>`;
        return accumulator;
      }, {}),
    [sites.data]
  );

  const createSite = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = name.trim();
    const trimmedDomain = domain.trim().toLowerCase();
    if (!trimmedName) {
      setFormError("Give the site a name.");
      return;
    }
    if (!DOMAIN_PATTERN.test(trimmedDomain)) {
      setFormError("Use a bare hostname such as example.com.");
      return;
    }
    if (!parsedOrigins.every((origin) => ORIGIN_PATTERN.test(origin))) {
      setFormError("Allowed origins must look like https://example.com.");
      return;
    }
    setBusy("create");
    setFormError(null);
    try {
      await api.createSite({
        name: trimmedName,
        domain: trimmedDomain,
        allowed_origins: parsedOrigins
      });
      setName("");
      setDomain("");
      setOrigins("");
      sites.reload();
    } catch (error) {
      setFormError(error instanceof Error ? error.message : "Could not create the site.");
    } finally {
      setBusy(null);
    }
  };

  const rotate = async (site: Site) => {
    if (!window.confirm(`Rotate the public key for ${site.name}? The old key stops working immediately.`)) {
      return;
    }
    setBusy(site.id);
    setActionError(null);
    try {
      await api.rotateKey(site.id);
      sites.reload();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not rotate the key.");
    } finally {
      setBusy(null);
    }
  };

  const archive = async (site: Site) => {
    setBusy(site.id);
    setActionError(null);
    try {
      await api.updateSite(site.id, { archived: true });
      sites.reload();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not archive the site.");
    } finally {
      setBusy(null);
    }
  };

  const remove = async (site: Site) => {
    if (!window.confirm(`Delete ${site.name} and every event collected for it?`)) {
      return;
    }
    setBusy(site.id);
    setActionError(null);
    try {
      await api.deleteSite(site.id);
      sites.reload();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not delete the site.");
    } finally {
      setBusy(null);
    }
  };

  const copy = async (value: string, id: string) => {
    try {
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(value);
        setCopied(id);
        window.setTimeout(() => setCopied(null), 1500);
      }
    } catch {
      setCopied(null);
    }
  };

  return (
    <div className="stack">
      <header className="page-head">
        <div>
          <h1>Site management</h1>
          <p className="muted">
            Every site gets a public key. Rotate it if the key leaks; archiving hides the site
            from the dashboard without deleting history.
          </p>
        </div>
      </header>

      <section className="panel">
        <header className="panel-head">
          <h2>Register a site</h2>
        </header>
        <form className="site-form" onSubmit={createSite}>
          <label>
            <span>Name</span>
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Marketing site"
              maxLength={80}
            />
          </label>
          <label>
            <span>Domain</span>
            <input
              value={domain}
              onChange={(event) => setDomain(event.target.value)}
              placeholder="example.com"
              maxLength={255}
            />
          </label>
          <label>
            <span>Allowed origins (optional)</span>
            <input
              value={origins}
              onChange={(event) => setOrigins(event.target.value)}
              placeholder="https://example.com, https://www.example.com"
            />
          </label>
          <button type="submit" className="button" disabled={busy === "create"}>
            {busy === "create" ? "Creating…" : "Create site"}
          </button>
          {formError ? (
            <p className="field-error" role="alert">
              {formError}
            </p>
          ) : null}
        </form>
      </section>

      {actionError ? <ErrorState message={actionError} onRetry={sites.reload} /> : null}
      {sites.loading ? <LoadingBlock label="Loading sites" /> : null}
      {sites.error ? <ErrorState message={sites.error} onRetry={sites.reload} /> : null}

      {sites.data ? (
        <section className="panel">
          <header className="panel-head">
            <h2>Registered sites</h2>
            <span className="muted">{sites.data.sites.length} active</span>
          </header>
          {sites.data.sites.length === 0 ? (
            <p className="muted">No sites registered yet.</p>
          ) : (
            <ul className="site-list">
              {sites.data.sites.map((site) => (
                <li key={site.id} className="site-card">
                  <div className="site-head">
                    <div>
                      <h3>{site.name}</h3>
                      <p className="muted">{site.domain}</p>
                    </div>
                    <code className="site-key" title={site.public_key}>
                      {truncateMiddle(site.public_key, 22)}
                    </code>
                  </div>
                  <p className="site-meta">
                    Created {formatDateTime(site.created_at)}
                    {site.allowed_origins.length > 0
                      ? ` · origin lock: ${site.allowed_origins.join(", ")}`
                      : " · any origin may post"}
                  </p>
                  <pre className="snippet">{trackers[site.id]}</pre>
                  <div className="site-actions">
                    <button
                      type="button"
                      className="button button-ghost"
                      onClick={() => copy(trackers[site.id], `snippet-${site.id}`)}
                    >
                      {copied === `snippet-${site.id}` ? "Copied" : "Copy snippet"}
                    </button>
                    <button
                      type="button"
                      className="button button-ghost"
                      onClick={() => copy(site.public_key, `key-${site.id}`)}
                    >
                      {copied === `key-${site.id}` ? "Copied" : "Copy key"}
                    </button>
                    <button
                      type="button"
                      className="button button-ghost"
                      onClick={() => rotate(site)}
                      disabled={busy === site.id}
                    >
                      Rotate key
                    </button>
                    <button
                      type="button"
                      className="button button-ghost"
                      onClick={() => archive(site)}
                      disabled={busy === site.id}
                    >
                      Archive
                    </button>
                    <button
                      type="button"
                      className="button button-danger"
                      onClick={() => remove(site)}
                      disabled={busy === site.id}
                    >
                      Delete
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}
    </div>
  );
}

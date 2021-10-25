"use client";

import Link from "next/link";

import type { Site } from "@/lib/types";

interface SiteSwitcherProps {
  sites: Site[];
  selected: string;
  onSelect: (siteId: string) => void;
}

export function SiteSwitcher({ sites, selected, onSelect }: SiteSwitcherProps) {
  if (sites.length === 0) {
    return (
      <Link href="/sites" className="chip chip-active">
        Add your first site
      </Link>
    );
  }
  return (
    <label className="site-switcher">
      <span>Site</span>
      <select value={selected} onChange={(event) => onSelect(event.target.value)}>
        {sites.map((site) => (
          <option key={site.id} value={site.id}>
            {site.name} · {site.domain}
          </option>
        ))}
      </select>
    </label>
  );
}

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

const LINKS = [
  { href: "/", label: "Overview" },
  { href: "/funnel", label: "Funnels" },
  { href: "/sites", label: "Sites" }
];

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            ◍
          </span>
          <span>
            <strong>Pulse</strong>
            <small>privacy analytics</small>
          </span>
        </div>
        <nav aria-label="Primary">
          {LINKS.map((link) => {
            const active = pathname === link.href;
            return (
              <Link
                key={link.href}
                href={link.href}
                className={active ? "nav-link nav-link-active" : "nav-link"}
                aria-current={active ? "page" : undefined}
              >
                {link.label}
              </Link>
            );
          })}
        </nav>
        <span className="badge">cookieless</span>
      </header>
      <main className="content">{children}</main>
      <footer className="footer">
        <span>Pulse · daily-salted visitor hashes · no cookies, no raw IPs.</span>
        <a href="/api/pulse/health" className="footer-link">
          API health
        </a>
      </footer>
    </div>
  );
}

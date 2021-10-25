import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AppShell } from "@/components/AppShell";
import { ErrorBoundary } from "@/components/ErrorBoundary";

import "./globals.css";

export const metadata: Metadata = {
  title: "Pulse Analytics",
  description:
    "Cookieless, GDPR-first web analytics with daily-salted visitor hashes and Redis Streams ingestion."
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <ErrorBoundary>
          <AppShell>{children}</AppShell>
        </ErrorBoundary>
      </body>
    </html>
  );
}

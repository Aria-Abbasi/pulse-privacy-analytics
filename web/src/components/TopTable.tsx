"use client";

import { EmptyState } from "@/components/States";
import { formatNumber, formatShare } from "@/lib/format";
import type { TopRow } from "@/lib/types";

interface TopTableProps {
  title: string;
  rows: TopRow[];
  emptyLabel: string;
  limit?: number;
}

export function TopTable({ title, rows, emptyLabel, limit = 8 }: TopTableProps) {
  const visible = rows.slice(0, limit);
  return (
    <section className="panel" aria-labelledby={`top-${title}`}>
      <header className="panel-head">
        <h2 id={`top-${title}`}>{title}</h2>
      </header>
      {visible.length === 0 ? (
        <EmptyState title="Nothing here yet" body={emptyLabel} />
      ) : (
        <table className="top-table">
          <thead>
            <tr>
              <th scope="col">Value</th>
              <th scope="col">Views</th>
              <th scope="col">Visitors</th>
              <th scope="col">Share</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <tr key={row.key}>
                <td className="top-key" title={row.key}>
                  {row.key}
                </td>
                <td>{formatNumber(row.views)}</td>
                <td>{formatNumber(row.visitors)}</td>
                <td>
                  <div className="share">
                    <span className="share-bar" style={{ width: `${Math.min(100, row.share * 100)}%` }} />
                    <span>{formatShare(row.share)}</span>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

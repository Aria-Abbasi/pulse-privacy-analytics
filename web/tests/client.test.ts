import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, api, buildQuery } from "@/lib/client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" }
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("buildQuery", () => {
  it("skips empty values and encodes the rest", () => {
    expect(buildQuery({ a: 1, b: "", c: undefined, d: "x y" })).toBe("?a=1&d=x+y");
    expect(buildQuery({})).toBe("");
    expect(buildQuery()).toBe("");
  });
});

describe("api client", () => {
  it("requests the summary endpoint with a date range", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ pageviews: 12 }));
    vi.stubGlobal("fetch", fetchMock);
    const summary = await api.summary("site_1", { start: "2021-10-01", end: "2021-10-07" });
    expect(summary.pageviews).toBe(12);
    const call = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(call[0]).toBe("/api/pulse/sites/site_1/summary?start=2021-10-01&end=2021-10-07");
    expect(call[1].cache).toBe("no-store");
  });

  it("posts funnel definitions as JSON", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ entry_visitors: 5 }));
    vi.stubGlobal("fetch", fetchMock);
    await api.funnel(
      "site_1",
      { start: "2021-10-01", end: "2021-10-07" },
      [
        { kind: "pageview", value: "/" },
        { kind: "event", value: "signup" }
      ],
      60
    );
    const call = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(call[1].method).toBe("POST");
    expect(JSON.parse(String(call[1].body))).toEqual({
      steps: [
        { kind: "pageview", value: "/" },
        { kind: "event", value: "signup" }
      ],
      window_minutes: 60
    });
  });

  it("maps structured API errors to ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({ error: { code: "invalid_payload", message: "Range too wide" } }, 422)
      )
    );
    await expect(
      api.summary("site_1", { start: "2021-10-01", end: "2021-10-07" })
    ).rejects.toMatchObject({ status: 422, code: "invalid_payload", message: "Range too wide" });
  });

  it("reports unreachable APIs as network errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("connection refused");
      })
    );
    const failure = api.listSites();
    await expect(failure).rejects.toBeInstanceOf(ApiError);
    await expect(failure).rejects.toMatchObject({ code: "network_error", status: 0 });
  });

  it("handles empty delete responses", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
    await expect(api.deleteSite("site_1")).resolves.toBeNull();
  });
});

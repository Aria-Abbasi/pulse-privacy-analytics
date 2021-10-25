import { NextRequest, NextResponse } from "next/server";

const API_URL = (process.env.PULSE_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
const ADMIN_TOKEN = process.env.PULSE_ADMIN_TOKEN ?? "";

export const dynamic = "force-dynamic";

type RouteContext = { params: Promise<{ path: string[] }> };

async function forward(request: NextRequest, context: RouteContext): Promise<NextResponse> {
  const { path } = await context.params;
  const target = new URL(
    `${API_URL}/api/${path.map((segment) => encodeURIComponent(segment)).join("/")}`
  );
  target.search = request.nextUrl.search;

  const headers: Record<string, string> = {
    accept: "application/json",
    "x-admin-token": ADMIN_TOKEN
  };
  const init: RequestInit = { method: request.method, headers, cache: "no-store" };
  if (request.method !== "GET" && request.method !== "HEAD") {
    headers["content-type"] = "application/json";
    init.body = await request.text();
  }

  try {
    const upstream = await fetch(target, init);
    const body = await upstream.text();
    return new NextResponse(body, {
      status: upstream.status,
      headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" }
    });
  } catch {
    return NextResponse.json(
      {
        error: {
          code: "upstream_unavailable",
          message: "The Pulse API is not reachable. Is the backend running?"
        }
      },
      { status: 502 }
    );
  }
}

export async function GET(request: NextRequest, context: RouteContext): Promise<NextResponse> {
  return forward(request, context);
}

export async function POST(request: NextRequest, context: RouteContext): Promise<NextResponse> {
  return forward(request, context);
}

export async function PATCH(request: NextRequest, context: RouteContext): Promise<NextResponse> {
  return forward(request, context);
}

export async function DELETE(request: NextRequest, context: RouteContext): Promise<NextResponse> {
  return forward(request, context);
}

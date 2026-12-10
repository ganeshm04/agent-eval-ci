import { NextResponse } from "next/server";

const GATEWAY_URL = process.env.GATEWAY_URL || "http://127.0.0.1:4000";
const GATEWAY_API_KEY = process.env.GATEWAY_API_KEY || "dispatch-dev-key";

export async function forwardToGateway(
  path: string,
  init: RequestInit = {},
): Promise<NextResponse> {
  const res = await fetch(`${GATEWAY_URL}${path}`, {
    ...init,
    cache: "no-store",
    headers: {
      "content-type": "application/json",
      "x-api-key": GATEWAY_API_KEY,
      ...(init.headers || {}),
    },
  });

  const text = await res.text();
  try {
    const data = text ? JSON.parse(text) : {};
    return NextResponse.json(data, { status: res.status });
  } catch {
    return NextResponse.json({ detail: text }, { status: res.status });
  }
}

import { forwardToGateway } from "@/lib/gateway";

export async function GET() {
  return forwardToGateway("/tickets");
}

export async function POST(request: Request) {
  const body = await request.text();
  return forwardToGateway("/tickets", {
    method: "POST",
    body,
  });
}

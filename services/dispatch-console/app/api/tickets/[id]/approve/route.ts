import { forwardToGateway } from "@/lib/gateway";

export async function POST(
  request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  const body = await request.text();
  return forwardToGateway(`/tickets/${encodeURIComponent(id)}/approve`, {
    method: "POST",
    body,
  });
}

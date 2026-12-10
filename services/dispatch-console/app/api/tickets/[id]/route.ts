import { forwardToGateway } from "@/lib/gateway";

export async function GET(
  _request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  return forwardToGateway(`/tickets/${encodeURIComponent(id)}`);
}

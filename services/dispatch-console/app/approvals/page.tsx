"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

type QueueTicket = {
  ticket_id: string;
  customer_id: string;
  subject: string;
  status: string;
  cost_usd: number;
};

type TicketDetail = {
  ticket_id: string;
  status: string;
  pending_approval: {
    order_id?: string;
    amount_cents?: number;
    policy_citation?: string;
    reason?: string;
  } | null;
};

export default function ApprovalsPage() {
  const [items, setItems] = useState<Array<QueueTicket & { detail: TicketDetail | null }>>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadApprovals = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/tickets", { cache: "no-store" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to load queue");
      const waiting: QueueTicket[] = (data.tickets || []).filter(
        (t: QueueTicket) => t.status === "awaiting_approval",
      );
      const enriched = await Promise.all(
        waiting.map(async (t) => {
          const dRes = await fetch(`/api/tickets/${encodeURIComponent(t.ticket_id)}`, {
            cache: "no-store",
          });
          const detail = dRes.ok ? await dRes.json() : null;
          return { ...t, detail };
        }),
      );
      setItems(enriched);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load approvals");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadApprovals();
    }, 0);
    return () => clearTimeout(timer);
  }, [loadApprovals]);

  async function decide(ticketId: string, approved: boolean) {
    setBusyId(ticketId);
    setError(null);
    try {
      const res = await fetch(`/api/tickets/${encodeURIComponent(ticketId)}/approve`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          approved,
          reviewer: "human:console_ops",
          comment: approved ? "Approved in console inbox" : "Rejected in console inbox",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Approval failed");
      await loadApprovals();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold text-white">Approval Inbox</h1>
        <button
          onClick={() => void loadApprovals()}
          className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
        >
          Refresh
        </button>
      </div>

      {error && <p className="text-sm text-rose-400">{error}</p>}

      {loading ? (
        <p className="text-sm text-slate-400">Checking pending approvals...</p>
      ) : items.length === 0 ? (
        <p className="text-sm text-slate-400">No tickets awaiting human approval.</p>
      ) : (
        <div className="space-y-4">
          {items.map((item) => {
            const p = item.detail?.pending_approval;
            return (
              <div
                key={item.ticket_id}
                className="rounded-xl border border-amber-800/60 bg-slate-900/70 p-5 space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Link
                    href={`/tickets/${encodeURIComponent(item.ticket_id)}`}
                    className="font-mono text-indigo-400 hover:underline"
                  >
                    {item.ticket_id}
                  </Link>
                  <span className="rounded-md bg-amber-950 px-2.5 py-1 font-mono text-xs text-amber-300 border border-amber-700">
                    Rule: {p?.policy_citation || "POLICY_CHECK"}
                  </span>
                </div>
                <p className="text-sm text-white">{item.subject}</p>
                <p className="text-xs text-slate-300">
                  Order: <span className="font-mono">{p?.order_id || "-"}</span> | Amount:{" "}
                  <span className="font-mono">
                    {p?.amount_cents != null ? `$${(p.amount_cents / 100).toFixed(2)}` : "-"}
                  </span>
                </p>
                <p className="text-xs text-slate-400">{p?.reason}</p>
                <div className="flex gap-3 pt-1">
                  <button
                    disabled={busyId === item.ticket_id}
                    onClick={() => void decide(item.ticket_id, true)}
                    className="rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    Approve Refund
                  </button>
                  <button
                    disabled={busyId === item.ticket_id}
                    onClick={() => void decide(item.ticket_id, false)}
                    className="rounded-lg bg-rose-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-rose-500 disabled:opacity-50"
                  >
                    Reject
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

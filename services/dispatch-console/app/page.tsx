"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";

type TicketRow = {
  ticket_id: string;
  customer_id: string;
  subject: string;
  status: string;
  classification: string | null;
  tokens_used: number;
  cost_usd: number;
  latency_ms: number;
  prompt_version: string;
  updated_at: string;
};

function statusBadge(status: string): string {
  switch (status) {
    case "resolved":
      return "bg-emerald-950 text-emerald-300 border-emerald-700";
    case "awaiting_approval":
      return "bg-amber-950 text-amber-300 border-amber-700";
    case "escalated":
      return "bg-rose-950 text-rose-300 border-rose-700";
    default:
      return "bg-slate-800 text-slate-300 border-slate-700";
  }
}

export default function QueuePage() {
  const [tickets, setTickets] = useState<TicketRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [customerId, setCustomerId] = useState("CUST-1001");
  const [orderId, setOrderId] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");

  const loadTickets = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/tickets", { cache: "no-store" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || data.message || "Failed to load queue");
      }
      setTickets(data.tickets || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load tickets");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadTickets();
    }, 0);
    return () => clearTimeout(timer);
  }, [loadTickets]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const res = await fetch("/api/tickets", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          customer_id: customerId.trim(),
          order_id: orderId.trim() || null,
          subject: subject.trim(),
          body: body.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || data.message || "Ticket creation failed");
      }
      setSubject("");
      setBody("");
      setOrderId("");
      await loadTickets();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ticket submission failed");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="space-y-8">
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
        <h1 className="text-xl font-semibold text-white mb-4">Submit Support Ticket</h1>
        <form onSubmit={handleSubmit} className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="block text-xs text-slate-400 mb-1">Customer ID</label>
            <input
              value={customerId}
              onChange={(e) => setCustomerId(e.target.value)}
              required
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            />
          </div>
          <div>
            <label className="block text-xs text-slate-400 mb-1">Order ID (optional)</label>
            <input
              value={orderId}
              onChange={(e) => setOrderId(e.target.value)}
              placeholder="e.g. ORD-5001"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            />
          </div>
          <div className="md:col-span-2">
            <label className="block text-xs text-slate-400 mb-1">Subject</label>
            <input
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              required
              minLength={3}
              placeholder="Refund request or warranty question"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            />
          </div>
          <div className="md:col-span-2">
            <label className="block text-xs text-slate-400 mb-1">Description</label>
            <textarea
              value={body}
              onChange={(e) => setBody(e.target.value)}
              required
              minLength={3}
              rows={3}
              placeholder="Describe the customer issue..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            />
          </div>
          <div className="md:col-span-2 flex items-center gap-4">
            <button
              type="submit"
              disabled={submitting}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {submitting ? "Running agents..." : "Submit Ticket"}
            </button>
            {error && <span className="text-sm text-rose-400">{error}</span>}
          </div>
        </form>
      </section>

      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-xl font-semibold text-white">Ticket Queue</h2>
          <button
            onClick={() => void loadTickets()}
            className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
          >
            Refresh
          </button>
        </div>

        {loading ? (
          <p className="text-sm text-slate-400">Loading tickets...</p>
        ) : tickets.length === 0 ? (
          <p className="text-sm text-slate-400">No tickets yet. Submit one above.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                <tr>
                  <th className="py-2 pr-4">Ticket</th>
                  <th className="py-2 pr-4">Subject</th>
                  <th className="py-2 pr-4">Route</th>
                  <th className="py-2 pr-4">Status</th>
                  <th className="py-2 pr-4">Tokens</th>
                  <th className="py-2 pr-4">Cost ($)</th>
                  <th className="py-2">Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {tickets.map((t) => (
                  <tr key={t.ticket_id} className="hover:bg-slate-900">
                    <td className="py-3 pr-4 font-mono">
                      <Link
                        href={`/tickets/${encodeURIComponent(t.ticket_id)}`}
                        className="text-indigo-400 hover:underline"
                      >
                        {t.ticket_id}
                      </Link>
                    </td>
                    <td className="py-3 pr-4 text-slate-200">{t.subject}</td>
                    <td className="py-3 pr-4 font-mono text-xs text-slate-300">
                      {t.classification || "-"}
                    </td>
                    <td className="py-3 pr-4">
                      <span
                        className={`inline-block rounded-full border px-2.5 py-0.5 text-xs ${statusBadge(t.status)}`}
                      >
                        {t.status}
                      </span>
                    </td>
                    <td className="py-3 pr-4 font-mono text-xs">{t.tokens_used}</td>
                    <td className="py-3 pr-4 font-mono text-xs">{t.cost_usd.toFixed(6)}</td>
                    <td className="py-3 font-mono text-xs">{t.latency_ms} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

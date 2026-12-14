"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

type AuditEvent = {
  audit_id: number;
  event_type: string;
  order_id: string | null;
  amount_cents: number | null;
  policy_rule: string | null;
  actor: string;
  details: Record<string, unknown>;
  created_at: string;
};

type TicketDetail = {
  ticket_id: string;
  status: string;
  classification: string | null;
  classification_reason: string | null;
  proposed_action: Record<string, unknown> | null;
  approval_decision: string | null;
  pending_approval: Record<string, unknown> | null;
  tokens_used: number;
  budget_used: number;
  breach_reason: string | null;
  nodes_executed: string[];
  next: string[];
  final_response: string | null;
  trace_id: string | null;
  trace_url: string | null;
  audit_events?: AuditEvent[];
};

function TicketDetailContent() {
  const params = useParams<{ id: string }>();
  const ticketId = params.id;

  const [detail, setDetail] = useState<TicketDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadDetail = useCallback(async () => {
    setError(null);
    try {
      const res = await fetch(`/api/tickets/${encodeURIComponent(ticketId)}`, {
        cache: "no-store",
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Ticket not found");
      }
      setDetail(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load ticket");
    }
  }, [ticketId]);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadDetail();
    }, 0);
    return () => clearTimeout(timer);
  }, [loadDetail]);

  if (error) {
    return (
      <div className="space-y-4">
        <Link href="/" className="text-sm text-indigo-400 hover:underline">
          Back to Queue
        </Link>
        <p className="text-rose-400">{error}</p>
      </div>
    );
  }

  if (!detail) {
    return <p className="text-sm text-slate-400">Loading ticket detail...</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <Link href="/" className="text-xs text-indigo-400 hover:underline">
            Back to Queue
          </Link>
          <h1 className="text-2xl font-semibold text-white font-mono mt-1">
            {detail.ticket_id}
          </h1>
        </div>
        <button
          onClick={() => void loadDetail()}
          className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
        >
          Refresh
        </button>
      </div>

      <section className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
          <div className="text-xs text-slate-400">Status</div>
          <div className="mt-1 font-mono text-sm text-white">{detail.status}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
          <div className="text-xs text-slate-400">Route</div>
          <div className="mt-1 font-mono text-sm text-white">
            {detail.classification || "-"}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
          <div className="text-xs text-slate-400">Tokens</div>
          <div className="mt-1 font-mono text-sm text-white">{detail.tokens_used}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
          <div className="text-xs text-slate-400">Cost (USD)</div>
          <div className="mt-1 font-mono text-sm text-white">
            ${detail.budget_used.toFixed(6)}
          </div>
        </div>
      </section>

      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
        <h2 className="text-sm font-semibold text-slate-200 mb-3">
          Agent Execution Timeline
        </h2>
        <div className="flex flex-wrap gap-2">
          {detail.nodes_executed.map((node, i) => (
            <span
              key={`${node}-${i}`}
              className="rounded-md border border-indigo-700 bg-indigo-950/60 px-3 py-1 font-mono text-xs text-indigo-200"
            >
              {i + 1}. {node}
            </span>
          ))}
        </div>
        {detail.classification_reason && (
          <p className="mt-3 text-xs text-slate-400">
            Triage reason: {detail.classification_reason}
          </p>
        )}
        {detail.breach_reason && (
          <p className="mt-2 text-xs text-rose-400">
            Guardrail breach: {detail.breach_reason}
          </p>
        )}
      </section>

      {detail.final_response && (
        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
          <h2 className="text-sm font-semibold text-slate-200 mb-2">Final Response</h2>
          <p className="text-sm text-slate-200 whitespace-pre-wrap">
            {detail.final_response}
          </p>
        </section>
      )}

      {detail.proposed_action && (
        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
          <h2 className="text-sm font-semibold text-slate-200 mb-2">Proposed Action</h2>
          <pre className="overflow-x-auto text-xs text-slate-300 bg-slate-950 p-3 rounded-lg">
            {JSON.stringify(detail.proposed_action, null, 2)}
          </pre>
        </section>
      )}

      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
        <h2 className="text-sm font-semibold text-slate-200 mb-3">Audit Trail</h2>
        {!detail.audit_events || detail.audit_events.length === 0 ? (
          <p className="text-xs text-slate-400">No audit events recorded for this ticket.</p>
        ) : (
          <div className="space-y-2">
            {detail.audit_events.map((ev) => (
              <div
                key={ev.audit_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-xs"
              >
                <span className="font-mono text-indigo-300">{ev.event_type}</span>
                <span className="text-slate-300">actor: {ev.actor}</span>
                <span className="font-mono text-slate-400">
                  {ev.policy_rule || "-"}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-xs text-slate-400">OpenTelemetry Trace ID</div>
          <div className="font-mono text-xs text-slate-200 mt-1">
            {detail.trace_id || "Not recorded"}
          </div>
        </div>
        {detail.trace_url ? (
          <a
            href={detail.trace_url}
            target="_blank"
            rel="noreferrer"
            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
          >
            Open Trace in Langfuse
          </a>
        ) : (
          <span className="text-xs text-slate-500">
            Set LANGFUSE_PROJECT_ID in .env to enable deep link
          </span>
        )}
      </section>
    </div>
  );
}


export default function TicketDetailPage() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-400">Loading ticket detail...</p>}>
      <TicketDetailContent />
    </Suspense>
  );
}
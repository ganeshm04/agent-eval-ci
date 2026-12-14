"use client";

import { useCallback, useEffect, useState } from "react";

type TicketRow = {
    ticket_id: string;
    status: string;
    classification: string | null;
    tokens_used: number;
    cost_usd: number;
    latency_ms: number;
    prompt_version: string;
};

function percentile(sorted: number[], p: number): number {
    if (sorted.length === 0) return 0;
    const idx = Math.min(sorted.length - 1, Math.max(0, Math.ceil(p * sorted.length) - 1));
    return sorted[idx];
}

export default function MetricsPage() {
    const [tickets, setTickets] = useState<TicketRow[]>([]);
    const [error, setError] = useState<string | null>(null);

    const loadMetrics = useCallback(async () => {
        setError(null);
        try {
            const res = await fetch("/api/tickets", { cache: "no-store" });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "Failed to load metrics");
            setTickets(data.tickets || []);
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to load metrics");
        }
    }, []);

    useEffect(() => {
        const timer = setTimeout(() => {
            void loadMetrics();
        }, 0);
        return () => clearTimeout(timer);
    }, [loadMetrics]);

    const total = tickets.length;
    const totalCost = tickets.reduce((acc, t) => acc + (t.cost_usd || 0), 0);
    const avgCost = total > 0 ? totalCost / total : 0;
    const latencies = tickets.map((t) => t.latency_ms || 0).sort((a, b) => a - b);
    const p50 = percentile(latencies, 0.5);
    const p95 = percentile(latencies, 0.95);
    const escalatedCount = tickets.filter((t) => t.status === "escalated").length;
    const approvalWaitingCount = tickets.filter((t) => t.status === "awaiting_approval").length;
    const resolvedCount = tickets.filter((t) => t.status === "resolved").length;
    const escalationRate = total > 0 ? (escalatedCount / total) * 100 : 0;
    const resolvedRate = total > 0 ? (resolvedCount / total) * 100 : 0;

    return (
        <div className="space-y-6">
            <div className="flex items-center justify-between">
                <h1 className="text-xl font-semibold text-white">Cost & Latency Panel</h1>
                <button
                    onClick={() => void loadMetrics()}
                    className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
                >
                    Refresh
                </button>
            </div>

            {error && <p className="text-sm text-rose-400">{error}</p>}

            <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Tickets Processed</div>
                    <div className="mt-1 font-mono text-2xl text-white">{total}</div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Avg Cost / Ticket</div>
                    <div className="mt-1 font-mono text-2xl text-white">${avgCost.toFixed(6)}</div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Total Cost</div>
                    <div className="mt-1 font-mono text-2xl text-white">${totalCost.toFixed(6)}</div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">p50 / p95 Latency</div>
                    <div className="mt-1 font-mono text-2xl text-white">
                        {p50} / {p95} ms
                    </div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Escalation Rate</div>
                    <div className="mt-1 font-mono text-2xl text-rose-300">
                        {escalationRate.toFixed(1)}% ({escalatedCount})
                    </div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Resolved / Awaiting Approval</div>
                    <div className="mt-1 font-mono text-2xl text-emerald-300">
                        {resolvedRate.toFixed(1)}% / {approvalWaitingCount} waiting
                    </div>
                </div>
            </div>
        </div>
    );
}
"use client";

import React, { useMemo, useState } from "react";
import type { ShadowComparison, TraceItem } from "@/lib/types";

interface Props {
  traces: TraceItem[];
  shadowComps: ShadowComparison[];
}

type FilterMode = "all" | "cache" | "pii" | "errors";

export function TracesShadowPanel({ traces, shadowComps }: Props) {
  const [filter, setFilter] = useState<FilterMode>("all");
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return traces.filter((tr) => {
      if (filter === "cache" && !tr.cache_hit) return false;
      if (filter === "pii" && tr.pii_redacted_count === 0) return false;
      if (filter === "errors" && tr.status < 400 && !tr.guardrail_blocked) return false;
      if (q) {
        const hay = `${tr.trace_id} ${tr.provider} ${tr.model} ${tr.session_id || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [traces, filter, query]);

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <div className="card" style={{ overflowX: "auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 12 }}>
          <h3 style={{ margin: 0 }}>Live Trace Inspector (Zero Raw PII)</h3>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            {(
              [
                ["all", "All"],
                ["cache", "Cache Hits"],
                ["pii", "PII Scrubbed"],
                ["errors", "Blocked / Errors"],
              ] as [FilterMode, string][]
            ).map(([mode, label]) => (
              <button
                key={mode}
                className={filter === mode ? "btn" : "btn-sec"}
                style={{ padding: "4px 10px", fontSize: 12 }}
                onClick={() => setFilter(mode)}
              >
                {label}
              </button>
            ))}
            <input
              className="input"
              style={{ width: 180, padding: "4px 10px", fontSize: 12 }}
              placeholder="Search trace / model..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        </div>

        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
          <thead>
            <tr style={{ textAlign: "left", color: "#a1a1aa", borderBottom: "1px solid #27272a" }}>
              <th style={{ padding: 6 }}>Trace</th>
              <th>Provider / Model</th>
              <th>Status</th>
              <th>Cache</th>
              <th>PII Redacted</th>
              <th>Shadow / AB</th>
              <th>Latency</th>
              <th>Cost (INR)</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 && (
              <tr>
                <td colSpan={8} style={{ padding: 14, color: "#a1a1aa", textAlign: "center" }}>
                  No traces match current filter.
                </td>
              </tr>
            )}
            {filtered.map((tr) => (
              <tr key={tr.trace_id} style={{ borderBottom: "1px solid #27272a" }}>
                <td style={{ padding: 6 }}><code>{String(tr.trace_id).slice(0, 8)}</code></td>
                <td>{tr.provider} / {tr.model}</td>
                <td style={{ color: tr.status >= 400 ? "#f87171" : "#4ade80" }}>{tr.status}</td>
                <td style={{ color: tr.cache_hit ? "#38bdf8" : "#a1a1aa" }}>{tr.cache_hit ? "HIT" : "MISS"}</td>
                <td style={{ color: tr.pii_redacted_count > 0 ? "#facc15" : "#a1a1aa" }}>{tr.pii_redacted_count}</td>
                <td>{tr.shadow ? "SHADOW" : tr.ab_variant || "-"}</td>
                <td>{Number(tr.latency_ms).toFixed(1)} ms</td>
                <td>₹{(Number(tr.cost_micro_inr) / 1_000_000).toFixed(5)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Shadow Traffic Comparisons</h3>
        {shadowComps.length === 0 && <div style={{ color: "#a1a1aa", fontSize: 13 }}>No shadow traffic comparisons yet.</div>}
        {shadowComps.map((s) => (
          <div key={s.id} style={{ fontSize: 13, padding: "6px 0", borderBottom: "1px solid #27272a" }}>
            <strong>{s.primary_model}</strong> vs <strong>{s.shadow_model}</strong> · Similarity: {s.similarity} ·
            Latency: {s.primary_latency_ms}ms vs {s.shadow_latency_ms}ms
          </div>
        ))}
      </div>
    </div>
  );
}

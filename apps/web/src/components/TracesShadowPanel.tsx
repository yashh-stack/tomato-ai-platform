"use client";

import React from "react";
import type { ShadowComparison, TraceItem } from "@/lib/types";

interface Props {
  traces: TraceItem[];
  shadowComps: ShadowComparison[];
}

export function TracesShadowPanel({ traces, shadowComps }: Props) {
  return (
    <div style={{ display: "grid", gap: 16 }}>
      <div className="card" style={{ overflowX: "auto" }}>
        <h3 style={{ marginTop: 0 }}>Live Trace Inspector (Zero Raw PII)</h3>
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
            {traces.map((tr) => (
              <tr key={tr.trace_id} style={{ borderBottom: "1px solid #27272a" }}>
                <td style={{ padding: 6 }}><code>{String(tr.trace_id).slice(0, 8)}</code></td>
                <td>{tr.provider} / {tr.model}</td>
                <td style={{ color: tr.status >= 400 ? "#f87171" : "#4ade80" }}>{tr.status}</td>
                <td>{tr.cache_hit ? "HIT" : "MISS"}</td>
                <td>{tr.pii_redacted_count}</td>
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

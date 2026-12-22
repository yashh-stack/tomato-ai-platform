"use client";

import React from "react";
import { apiFetch } from "@/lib/api";
import type { ABMetrics, TeamItem } from "@/lib/types";

interface Props {
  teams: TeamItem[];
  abMetrics: ABMetrics | null;
  onRefresh: () => void;
}

export function TeamsPanel({ teams, abMetrics, onRefresh }: Props) {
  async function updatePolicy(teamId: string, policy: string) {
    await apiFetch(`/api/teams/${teamId}`, {
      method: "PATCH",
      body: JSON.stringify({ routing_policy: policy }),
    });
    onRefresh();
  }

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <div className="card" style={{ overflowX: "auto" }}>
        <h3 style={{ marginTop: 0 }}>Teams, Budgets & Routing Policies</h3>
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
          <thead>
            <tr style={{ textAlign: "left", color: "#a1a1aa", borderBottom: "1px solid #27272a" }}>
              <th style={{ padding: 8 }}>Name</th>
              <th>Prefix</th>
              <th>RPM</th>
              <th>Budget (INR)</th>
              <th>Routing Policy</th>
            </tr>
          </thead>
          <tbody>
            {teams.map((t) => (
              <tr key={t.id} style={{ borderBottom: "1px solid #27272a" }}>
                <td style={{ padding: 8 }}>{t.name}</td>
                <td><code>{t.key_prefix}</code></td>
                <td>{t.rpm_limit}</td>
                <td>₹{t.budget_inr}</td>
                <td>
                  <select
                    className="input"
                    style={{ width: "auto", padding: "4px 8px" }}
                    value={t.routing_policy}
                    onChange={(e) => updatePolicy(t.id, e.target.value)}
                  >
                    <option value="cheapest">cheapest</option>
                    <option value="fastest">fastest</option>
                    <option value="best">best</option>
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {abMetrics && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Online A/B Routing Metrics (z-test)</h3>
          <div style={{ fontSize: 13, color: "#d4d4d8", marginBottom: 8 }}>
            z-score: <strong>{abMetrics.z_score}</strong> · p-value: <strong>{abMetrics.p_value}</strong> ·
            Significant (α=0.05): <strong>{String(abMetrics.significant_at_05)}</strong>
          </div>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            {Object.entries(abMetrics.variants).map(([name, v]) => (
              <div key={name} className="card" style={{ minWidth: 200 }}>
                <div style={{ fontWeight: 600 }}>Variant {name}</div>
                <div style={{ fontSize: 12, color: "#a1a1aa", marginTop: 4 }}>
                  Requests: {v.count} · p95: {v.p95_latency_ms} ms · Err: {(v.error_rate * 100).toFixed(1)}% · Avg: ₹{v.avg_cost_inr}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

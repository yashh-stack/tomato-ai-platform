"use client";

import React from "react";
import type { HealthResponse, MetricsResponse } from "@/lib/types";

interface Props {
  health: HealthResponse | null;
  metrics: MetricsResponse | null;
}

export function OverviewPanel({ health, metrics }: Props) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 14 }}>
      <div className="card">
        <div style={{ color: "#a1a1aa", fontSize: 12 }}>Total Requests</div>
        <div style={{ fontSize: 28, fontWeight: 700 }}>{metrics?.total_requests ?? 0}</div>
      </div>
      <div className="card">
        <div style={{ color: "#a1a1aa", fontSize: 12 }}>Latency p50 / p95</div>
        <div style={{ fontSize: 24, fontWeight: 700 }}>
          {metrics?.p50_ms ?? 0} ms / {metrics?.p95_ms ?? 0} ms
        </div>
      </div>
      <div className="card">
        <div style={{ color: "#a1a1aa", fontSize: 12 }}>Cache Hit Rate</div>
        <div style={{ fontSize: 28, fontWeight: 700 }}>
          {((metrics?.cache_hit_rate ?? 0) * 100).toFixed(1)}%
        </div>
      </div>
      <div className="card">
        <div style={{ color: "#a1a1aa", fontSize: 12 }}>Spend / Saved (INR)</div>
        <div style={{ fontSize: 22, fontWeight: 700 }}>
          ₹{metrics?.total_cost_inr ?? 0} / ₹{metrics?.total_saved_inr ?? 0}
        </div>
      </div>

      <div className="card" style={{ gridColumn: "1 / -1" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
          <h3 style={{ margin: 0 }}>Provider Circuit Breakers & Infra Health</h3>
          {health?.deep && (
            <div style={{ display: "flex", gap: 8, fontSize: 12 }}>
              <span style={{ color: health.deep.postgres ? "#4ade80" : "#f87171" }}>
                Postgres: {health.deep.postgres ? "CONNECTED" : "OFFLINE"}
              </span>
              <span style={{ color: health.deep.redis ? "#4ade80" : "#f87171" }}>
                Redis: {health.deep.redis ? "CONNECTED" : "OFFLINE"}
              </span>
            </div>
          )}
        </div>
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
          {health?.providers && Object.keys(health.providers).length > 0 ? (
            Object.values(health.providers).map((cb) => (
              <div key={cb.provider} className="card" style={{ minWidth: 190 }}>
                <div style={{ fontWeight: 600, textTransform: "capitalize" }}>{cb.provider}</div>
                <div
                  style={{
                    fontSize: 13,
                    marginTop: 4,
                    color: cb.state === "CLOSED" ? "#4ade80" : cb.state === "HALF_OPEN" ? "#facc15" : "#f87171",
                  }}
                >
                  {cb.state} (failures: {cb.recent_failures})
                </div>
              </div>
            ))
          ) : (
            <div style={{ color: "#a1a1aa", fontSize: 13 }}>Gateway offline or no providers registered.</div>
          )}
        </div>
      </div>
    </div>
  );
}

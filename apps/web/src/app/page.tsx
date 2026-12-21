"use client";

import React, { useEffect, useState } from "react";

const GW = process.env.NEXT_PUBLIC_GATEWAY_URL || "http://localhost:8000";

type Tab = "overview" | "teams" | "prompts" | "traces" | "agent";

export default function ControlPlanePage() {
  const [tab, setTab] = useState<Tab>("overview");
  const [health, setHealth] = useState<any>(null);
  const [metrics, setMetrics] = useState<any>(null);
  const [teams, setTeams] = useState<any[]>([]);
  const [prompts, setPrompts] = useState<any[]>([]);
  const [evalRuns, setEvalRuns] = useState<any[]>([]);
  const [traces, setTraces] = useState<any[]>([]);
  const [shadowComps, setShadowComps] = useState<any[]>([]);
  const [abMetrics, setAbMetrics] = useState<any>(null);

  const [mintedKey, setMintedKey] = useState<string>("");
  const [agentMsg, setAgentMsg] = useState<string>("My order ORD-9001 arrived cold and late. Please check eligibility and refund.");
  const [agentReply, setAgentReply] = useState<any>(null);
  const [agentLoading, setAgentLoading] = useState(false);

  async function refreshAll() {
    try {
      const [h, m, t, p, er, tr, sh, ab] = await Promise.all([
        fetch(`${GW}/api/health`).then((r) => r.json()),
        fetch(`${GW}/api/metrics`).then((r) => r.json()),
        fetch(`${GW}/api/teams`).then((r) => r.json()),
        fetch(`${GW}/api/prompts`).then((r) => r.json()),
        fetch(`${GW}/api/evals/runs`).then((r) => r.json()),
        fetch(`${GW}/api/traces?limit=40`).then((r) => r.json()),
        fetch(`${GW}/api/shadow/compare`).then((r) => r.json()),
        fetch(`${GW}/api/ab/metrics`).then((r) => r.json()),
      ]);
      setHealth(h);
      setMetrics(m);
      setTeams(t.teams || []);
      setPrompts(p.prompts || []);
      setEvalRuns(er.runs || []);
      setTraces(tr.traces || []);
      setShadowComps(sh.comparisons || []);
      setAbMetrics(ab);
    } catch {
      // Gateway offline in static preview
    }
  }

  useEffect(() => {
    refreshAll();
  }, []);

  async function mintDemoTeam() {
    const res = await fetch(`${GW}/api/eval/team`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "ui-demo-team", rpm: 60, budget_inr: 50.0, routing_policy: "cheapest" }),
    });
    const data = await res.json();
    if (data.api_key) {
      setMintedKey(data.api_key);
      refreshAll();
    }
  }

  async function runRefundAgent() {
    if (!mintedKey) {
      alert("Mint a Demo API Key first in Teams tab (or above).");
      return;
    }
    setAgentLoading(true);
    try {
      const res = await fetch(`${GW}/api/agent/refund`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${mintedKey}`,
        },
        body: JSON.stringify({ message: agentMsg }),
      });
      setAgentReply(await res.json());
      refreshAll();
    } finally {
      setAgentLoading(false);
    }
  }

  return (
    <main style={{ maxWidth: 1200, margin: "0 auto", padding: "24px 20px" }}>
      <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 24 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 24, fontWeight: 700 }}>Tomato AI Platform</h1>
          <p style={{ margin: "4px 0 0", color: "#a1a1aa", fontSize: 13 }}>
            Distributed LLM Gateway · Semantic Cache · EN/HI Guardrails · Evals · Refund Agent
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn-sec" onClick={refreshAll}>Refresh</button>
          <button className="btn" onClick={mintDemoTeam}>+ Mint Demo Key</button>
        </div>
      </header>

      {mintedKey && (
        <div className="card" style={{ marginBottom: 16, borderColor: "#ef4444" }}>
          <strong style={{ fontSize: 13, color: "#fca5a5" }}>Show-Once API Key: </strong>
          <code style={{ fontSize: 13, color: "#f4f4f5" }}>{mintedKey}</code>
        </div>
      )}

      <nav style={{ display: "flex", gap: 8, marginBottom: 20, flexWrap: "wrap" }}>
        {(["overview", "teams", "prompts", "traces", "agent"] as Tab[]).map((t) => (
          <button
            key={t}
            className={tab === t ? "btn" : "btn-sec"}
            onClick={() => setTab(t)}
            style={{ textTransform: "capitalize" }}
          >
            {t === "agent" ? "Refund Agent" : t}
          </button>
        ))}
      </nav>

      {tab === "overview" && (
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
            <h3 style={{ marginTop: 0 }}>Provider Circuit Breakers</h3>
            <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
              {health?.providers &&
                Object.values(health.providers).map((cb: any) => (
                  <div key={cb.provider} className="card" style={{ minWidth: 180 }}>
                    <div style={{ fontWeight: 600 }}>{cb.provider}</div>
                    <div style={{ fontSize: 13, color: cb.state === "CLOSED" ? "#4ade80" : "#f87171" }}>
                      {cb.state} (failures: {cb.recent_failures})
                    </div>
                  </div>
                ))}
            </div>
          </div>
        </div>
      )}

      {tab === "teams" && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Teams, Budgets & A/B Metrics</h3>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
            <thead>
              <tr style={{ textAlign: "left", color: "#a1a1aa", borderBottom: "1px solid #27272a" }}>
                <th style={{ padding: 8 }}>Name</th>
                <th>Prefix</th>
                <th>RPM</th>
                <th>Budget (INR)</th>
                <th>Policy</th>
              </tr>
            </thead>
            <tbody>
              {teams.map((t) => (
                <tr key={t.id} style={{ borderBottom: "1px solid #27272a" }}>
                  <td style={{ padding: 8 }}>{t.name}</td>
                  <td><code>{t.key_prefix}</code></td>
                  <td>{t.rpm_limit}</td>
                  <td>₹{t.budget_inr}</td>
                  <td>{t.routing_policy}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {abMetrics && (
            <div style={{ marginTop: 16, fontSize: 13, color: "#d4d4d8" }}>
              <strong>A/B z-test:</strong> z={abMetrics.z_score}, p={abMetrics.p_value} (significant: {String(abMetrics.significant_at_05)})
            </div>
          )}
        </div>
      )}

      {tab === "prompts" && (
        <div style={{ display: "grid", gap: 16 }}>
          <div className="card">
            <h3 style={{ marginTop: 0 }}>Prompt Registry</h3>
            {prompts.map((p) => (
              <div key={p.id} style={{ padding: "8px 0", borderBottom: "1px solid #27272a", fontSize: 13 }}>
                <strong>{p.name} v{p.version}</strong> [{p.status}] — <code>{p.template}</code>
              </div>
            ))}
          </div>
          <div className="card">
            <h3 style={{ marginTop: 0 }}>Eval Comparison Matrix</h3>
            {evalRuns.map((r) => (
              <div key={r.id} style={{ padding: "8px 0", borderBottom: "1px solid #27272a", fontSize: 13 }}>
                <strong>{r.name}</strong> ({r.model}) · Acc: {(r.accuracy * 100).toFixed(1)}% · Faithfulness: {r.faithfulness} · Refusals: {r.refusal_count} · p95: {r.p95_ms}ms
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === "traces" && (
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
                  <th>Latency</th>
                  <th>Cost (INR)</th>
                </tr>
              </thead>
              <tbody>
                {traces.map((tr) => (
                  <tr key={tr.trace_id} style={{ borderBottom: "1px solid #27272a" }}>
                    <td style={{ padding: 6 }}><code>{String(tr.trace_id).slice(0, 8)}</code></td>
                    <td>{tr.provider} / {tr.model}</td>
                    <td>{tr.status}</td>
                    <td>{tr.cache_hit ? "HIT" : "MISS"}</td>
                    <td>{tr.pii_redacted_count}</td>
                    <td>{Number(tr.latency_ms).toFixed(1)} ms</td>
                    <td>₹{(Number(tr.cost_micro_inr) / 1_000_000).toFixed(5)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="card">
            <h3 style={{ marginTop: 0 }}>Shadow Traffic Comparisons</h3>
            {shadowComps.map((s) => (
              <div key={s.id} style={{ fontSize: 13, padding: "6px 0", borderBottom: "1px solid #27272a" }}>
                {s.primary_model} vs {s.shadow_model} · Similarity: {s.similarity} · Latency: {s.primary_latency_ms}ms vs {s.shadow_latency_ms}ms
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === "agent" && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Tomato Refund-Resolution Agent</h3>
          <textarea
            className="input"
            rows={3}
            value={agentMsg}
            onChange={(e) => setAgentMsg(e.target.value)}
            style={{ marginBottom: 12 }}
          />
          <button className="btn" onClick={runRefundAgent} disabled={agentLoading}>
            {agentLoading ? "Running Agent..." : "Run Refund Agent"}
          </button>
          {agentReply && (
            <pre style={{ marginTop: 16, background: "#09090b", padding: 12, borderRadius: 8, overflowX: "auto", fontSize: 12 }}>
              {JSON.stringify(agentReply, null, 2)}
            </pre>
          )}
        </div>
      )}
    </main>
  );
}

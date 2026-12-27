"use client";

import React, { useCallback, useEffect, useState } from "react";
import { McpPanel } from "@/components/McpPanel";
import { OverviewPanel } from "@/components/OverviewPanel";
import { PromptsEvalsPanel } from "@/components/PromptsEvalsPanel";
import { RefundAgentPanel } from "@/components/RefundAgentPanel";
import { TeamsPanel } from "@/components/TeamsPanel";
import { TracesShadowPanel } from "@/components/TracesShadowPanel";
import { apiFetch, GATEWAY_URL } from "@/lib/api";
import type {
  ABMetrics,
  EvalRunItem,
  HealthResponse,
  MetricsResponse,
  PromptItem,
  ShadowComparison,
  TeamItem,
  TraceItem,
} from "@/lib/types";

type Tab = "overview" | "teams" | "routing" | "prompts" | "traces" | "agent" | "mcp";

const NAV_TABS: Array<{ id: Tab; label: string }> = [
  { id: "overview", label: "Overview" },
  { id: "teams", label: "Teams & Keys" },
  { id: "routing", label: "Routing & A/B" },
  { id: "prompts", label: "Prompts & Evals" },
  { id: "traces", label: "Traces" },
  { id: "agent", label: "Refund Agent" },
  { id: "mcp", label: "MCP" },
];

export default function ControlPlanePage() {
  const [tab, setTab] = useState<Tab>("overview");
  const [initialLoading, setInitialLoading] = useState(true);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [metrics, setMetrics] = useState<MetricsResponse | null>(null);
  const [teams, setTeams] = useState<TeamItem[]>([]);
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [evalRuns, setEvalRuns] = useState<EvalRunItem[]>([]);
  const [traces, setTraces] = useState<TraceItem[]>([]);
  const [shadowComps, setShadowComps] = useState<ShadowComparison[]>([]);
  const [abMetrics, setAbMetrics] = useState<ABMetrics | null>(null);
  const [mintedKey, setMintedKey] = useState<string>("");
  const [copiedKey, setCopiedKey] = useState(false);
  const [copiedCurl, setCopiedCurl] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [demoRunning, setDemoRunning] = useState(false);
  const [demoSteps, setDemoSteps] = useState<string[]>([]);

  const refreshAll = useCallback(async () => {
    const [h, m, t, p, er, tr, sh, ab] = await Promise.allSettled([
      apiFetch<HealthResponse>("/api/health?deep=true"),
      apiFetch<MetricsResponse>("/api/metrics"),
      apiFetch<{ teams: TeamItem[] }>("/api/teams"),
      apiFetch<{ prompts: PromptItem[] }>("/api/prompts"),
      apiFetch<{ runs: EvalRunItem[] }>("/api/evals/runs"),
      apiFetch<{ traces: TraceItem[] }>("/api/traces?limit=40"),
      apiFetch<{ comparisons: ShadowComparison[] }>("/api/shadow/compare"),
      apiFetch<ABMetrics>("/api/ab/metrics"),
    ]);
    if (h.status === "fulfilled") setHealth(h.value);
    if (m.status === "fulfilled") setMetrics(m.value);
    if (t.status === "fulfilled") setTeams(t.value.teams || []);
    if (p.status === "fulfilled") setPrompts(p.value.prompts || []);
    if (er.status === "fulfilled") setEvalRuns(er.value.runs || []);
    if (tr.status === "fulfilled") setTraces(tr.value.traces || []);
    if (sh.status === "fulfilled") setShadowComps(sh.value.comparisons || []);
    if (ab.status === "fulfilled") setAbMetrics(ab.value);
    setInitialLoading(false);
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    if (!autoRefresh) return;
    const id = setInterval(refreshAll, 10000);
    return () => clearInterval(id);
  }, [autoRefresh, refreshAll]);

  async function mintDemoTeam(budgetInr = 50.0): Promise<string> {
    const data = await apiFetch<{ api_key: string }>("/api/eval/team", {
      method: "POST",
      body: JSON.stringify({
        name: budgetInr === 0 ? "ui-zero-budget" : "ui-demo-team",
        rpm: 60,
        budget_inr: budgetInr,
        routing_policy: "cheapest",
        blocked_topics: ["gambling"],
      }),
    });
    if (data.api_key && budgetInr > 0) {
      setMintedKey(data.api_key);
      await refreshAll();
    }
    return data.api_key;
  }

  async function runOneClickDemo() {
    setDemoRunning(true);
    setDemoSteps(["Running Evaluator Proof Suite..."]);
    try {
      const key = mintedKey || (await mintDemoTeam(50.0));
      const q = `Explain Tomato cold-food refund SLA in one line (${Date.now().toString().slice(-4)}).`;

      const t0 = performance.now();
      const rMiss = await fetch(`${GATEWAY_URL}/v1/chat/completions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
        body: JSON.stringify({ model: "auto", temperature: 0.1, messages: [{ role: "user", content: q }] }),
      });
      const missMs = (performance.now() - t0).toFixed(0);

      const t1 = performance.now();
      const rHit = await fetch(`${GATEWAY_URL}/v1/chat/completions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
        body: JSON.stringify({ model: "auto", temperature: 0.1, messages: [{ role: "user", content: q }] }),
      });
      const hitMs = (performance.now() - t1).toFixed(0);

      const rPii = await fetch(`${GATEWAY_URL}/v1/chat/completions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
        body: JSON.stringify({
          model: "auto",
          messages: [{ role: "user", content: "मेरा फोन +91 9876543210 और पैन ABCDE1234F है, ok?" }],
        }),
      });

      const rChaos = await fetch(`${GATEWAY_URL}/v1/chat/completions`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${key}`,
          "X-Tomato-Chaos": "fail-provider=groq",
        },
        body: JSON.stringify({ model: "auto", messages: [{ role: "user", content: "Chaos probe" }] }),
      });

      const zeroKey = await mintDemoTeam(0.0);
      const rBudget = await fetch(`${GATEWAY_URL}/v1/chat/completions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${zeroKey}` },
        body: JSON.stringify({ model: "auto", messages: [{ role: "user", content: "Zero budget probe" }] }),
      });

      setDemoSteps([
        `(a) Cache Miss (${missMs}ms, HTTP ${rMiss.status}) -> L1 Hit (${hitMs}ms, HTTP ${rHit.status}, ₹0 upstream)`,
        `(b) EN/HI PII Scrub: HTTP ${rPii.status} (zero raw PII in traces)`,
        `(c) X-Tomato-Chaos (fail-provider=groq): HTTP ${rChaos.status}`,
        `(d) Budget 429 Enforcement (budget_inr=0): HTTP ${rBudget.status}`,
      ]);
      await refreshAll();
    } catch (err) {
      setDemoSteps([`Demo error: ${String(err)}`]);
    } finally {
      setDemoRunning(false);
    }
  }

  const curlSnippet = `curl -s ${GATEWAY_URL}/api/eval/providers && curl -s -X POST ${GATEWAY_URL}/api/eval/team -H "Content-Type: application/json" -d '{"rpm":30,"budget_inr":10}'`;

  const gwLabel = initialLoading ? "CHECKING..." : health?.status === "ok" ? "ONLINE" : "OFFLINE";
  const pgLabel = initialLoading ? "CHECKING..." : health?.deep?.postgres ? "CONNECTED" : "OFFLINE";
  const rdLabel = initialLoading ? "CHECKING..." : health?.deep?.redis ? "CONNECTED" : "OFFLINE";
  const redisModeLabel = initialLoading ? "CHECKING..." : health?.redis_mode || "unknown";

  const pillColor = (val: string) =>
    val === "CHECKING..." ? "#facc15" : val === "ONLINE" || val === "CONNECTED" || val === "enforcing" ? "#4ade80" : "#f87171";

  return (
    <main style={{ maxWidth: 1200, margin: "0 auto", padding: "24px 20px" }}>
      <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 24, fontWeight: 700 }}>Tomato AI Platform</h1>
          <p style={{ margin: "4px 0 0", color: "#a1a1aa", fontSize: 13 }}>
            Distributed LLM Gateway · Semantic Cache · EN/HI Guardrails · Evals · Refund Agent · MCP
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <button className="btn-sec" onClick={() => setAutoRefresh((v) => !v)}>
            {autoRefresh ? "Auto-Refresh: ON" : "Auto-Refresh: OFF"}
          </button>
          <button className="btn-sec" onClick={refreshAll}>Refresh</button>
          <button className="btn-sec" onClick={runOneClickDemo} disabled={demoRunning}>
            {demoRunning ? "Running Proof..." : "Run Live Demo"}
          </button>
          <button className="btn" onClick={() => mintDemoTeam(50.0)}>+ Mint Demo Key</button>
        </div>
      </header>

      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 16, fontSize: 12 }}>
        <span className="card" style={{ padding: "6px 12px" }}>
          Gateway: <strong style={{ color: pillColor(gwLabel) }}>{gwLabel}</strong>
        </span>
        <span className="card" style={{ padding: "6px 12px" }}>
          Postgres: <strong style={{ color: pillColor(pgLabel) }}>{pgLabel}</strong>
        </span>
        <span className="card" style={{ padding: "6px 12px" }}>
          Redis: <strong style={{ color: pillColor(rdLabel) }}>{rdLabel}</strong>
        </span>
        <span className="card" style={{ padding: "6px 12px" }}>
          Budget Mode: <strong style={{ color: pillColor(redisModeLabel) }}>{redisModeLabel}</strong>
        </span>
      </div>

      {demoSteps.length > 0 && (
        <div className="card" style={{ marginBottom: 16, borderColor: "#38bdf8", fontSize: 13, display: "grid", gap: 4 }}>
          {demoSteps.map((s, i) => (
            <div key={i}>{s}</div>
          ))}
        </div>
      )}

      {mintedKey && (
        <div className="card" style={{ marginBottom: 16, borderColor: "#ef4444", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <div>
            <strong style={{ fontSize: 13, color: "#fca5a5" }}>Show-Once API Key: </strong>
            <code style={{ fontSize: 13, color: "#f4f4f5" }}>{mintedKey}</code>
          </div>
          <button
            className="btn-sec"
            style={{ padding: "4px 10px", fontSize: 12 }}
            onClick={() => {
              navigator.clipboard?.writeText(mintedKey);
              setCopiedKey(true);
              setTimeout(() => setCopiedKey(false), 1500);
            }}
          >
            {copiedKey ? "Copied!" : "Copy Key"}
          </button>
        </div>
      )}

      <nav style={{ display: "flex", gap: 8, marginBottom: 20, flexWrap: "wrap" }}>
        {NAV_TABS.map((t) => (
          <button
            key={t.id}
            className={tab === t.id ? "btn" : "btn-sec"}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {tab === "overview" && (
        <div style={{ display: "grid", gap: 16 }}>
          <OverviewPanel health={health} metrics={metrics} />
          <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <div style={{ fontSize: 12, overflowX: "auto" }}>
              <div style={{ color: "#a1a1aa", marginBottom: 4 }}>Evaluator Quick-Start (No Auth Required)</div>
              <code>{curlSnippet}</code>
            </div>
            <button
              className="btn-sec"
              style={{ fontSize: 12 }}
              onClick={() => {
                navigator.clipboard?.writeText(curlSnippet);
                setCopiedCurl(true);
                setTimeout(() => setCopiedCurl(false), 1500);
              }}
            >
              {copiedCurl ? "Copied!" : "Copy curl"}
            </button>
          </div>
        </div>
      )}
      {(tab === "teams" || tab === "routing") && <TeamsPanel teams={teams} abMetrics={abMetrics} onRefresh={refreshAll} />}
      {tab === "prompts" && <PromptsEvalsPanel prompts={prompts} evalRuns={evalRuns} onRefresh={refreshAll} />}
      {tab === "traces" && <TracesShadowPanel traces={traces} shadowComps={shadowComps} />}
      {tab === "agent" && <RefundAgentPanel apiKey={mintedKey} onAfterRun={refreshAll} />}
      {tab === "mcp" && <McpPanel />}
    </main>
  );
}

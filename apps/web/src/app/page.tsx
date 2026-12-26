"use client";

import React, { useCallback, useEffect, useState } from "react";
import { OverviewPanel } from "@/components/OverviewPanel";
import { PromptsEvalsPanel } from "@/components/PromptsEvalsPanel";
import { RefundAgentPanel } from "@/components/RefundAgentPanel";
import { TeamsPanel } from "@/components/TeamsPanel";
import { TracesShadowPanel } from "@/components/TracesShadowPanel";
import { apiFetch } from "@/lib/api";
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

type Tab = "overview" | "teams" | "prompts" | "traces" | "agent";

export default function ControlPlanePage() {
  const [tab, setTab] = useState<Tab>("overview");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [metrics, setMetrics] = useState<MetricsResponse | null>(null);
  const [teams, setTeams] = useState<TeamItem[]>([]);
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [evalRuns, setEvalRuns] = useState<EvalRunItem[]>([]);
  const [traces, setTraces] = useState<TraceItem[]>([]);
  const [shadowComps, setShadowComps] = useState<ShadowComparison[]>([]);
  const [abMetrics, setAbMetrics] = useState<ABMetrics | null>(null);
  const [mintedKey, setMintedKey] = useState<string>("");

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
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  async function mintDemoTeam() {
    const data = await apiFetch<{ api_key: string }>("/api/eval/team", {
      method: "POST",
      body: JSON.stringify({ name: "ui-demo-team", rpm: 60, budget_inr: 50.0, routing_policy: "cheapest" }),
    });
    if (data.api_key) {
      setMintedKey(data.api_key);
      await refreshAll();
    }
  }

  return (
    <main style={{ maxWidth: 1200, margin: "0 auto", padding: "24px 20px" }}>
      <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 24, flexWrap: "wrap", gap: 12 }}>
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

      {tab === "overview" && <OverviewPanel health={health} metrics={metrics} />}
      {tab === "teams" && <TeamsPanel teams={teams} abMetrics={abMetrics} onRefresh={refreshAll} />}
      {tab === "prompts" && <PromptsEvalsPanel prompts={prompts} evalRuns={evalRuns} onRefresh={refreshAll} />}
      {tab === "traces" && <TracesShadowPanel traces={traces} shadowComps={shadowComps} />}
      {tab === "agent" && <RefundAgentPanel apiKey={mintedKey} onAfterRun={refreshAll} />}
    </main>
  );
}

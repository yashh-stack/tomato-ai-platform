"use client";

import React, { useState } from "react";
import { apiFetch } from "@/lib/api";
import type { EvalRunItem, PromptItem } from "@/lib/types";

interface Props {
  prompts: PromptItem[];
  evalRuns: EvalRunItem[];
  onRefresh: () => void;
}

export function PromptsEvalsPanel({ prompts, evalRuns, onRefresh }: Props) {
  const [name, setName] = useState("refund_resolution");
  const [template, setTemplate] = useState("Resolve {{issue}} for order {{order_id}} politely.");
  const [busy, setBusy] = useState(false);

  async function createPrompt(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await apiFetch("/api/prompts", {
        method: "POST",
        body: JSON.stringify({ name, template, status: "draft" }),
      });
      onRefresh();
    } finally {
      setBusy(false);
    }
  }

  async function promote(pName: string, version: number) {
    await apiFetch(`/api/prompts/${encodeURIComponent(pName)}/${version}/promote`, { method: "POST" });
    onRefresh();
  }

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <form className="card" onSubmit={createPrompt} style={{ display: "grid", gap: 10 }}>
        <h3 style={{ margin: 0 }}>Create Prompt Version</h3>
        <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Prompt name" />
        <textarea className="input" rows={2} value={template} onChange={(e) => setTemplate(e.target.value)} />
        <div>
          <button className="btn" type="submit" disabled={busy}>
            {busy ? "Saving..." : "+ Save Draft Version"}
          </button>
        </div>
      </form>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Prompt Registry</h3>
        {prompts.length === 0 && <div style={{ color: "#a1a1aa", fontSize: 13 }}>No prompts created yet.</div>}
        {prompts.map((p) => (
          <div
            key={p.id}
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              padding: "8px 0",
              borderBottom: "1px solid #27272a",
              fontSize: 13,
              gap: 12,
            }}
          >
            <div>
              <strong>{p.name} v{p.version}</strong>{" "}
              <span style={{ color: p.status === "active" ? "#4ade80" : "#a1a1aa" }}>[{p.status}]</span>
              <div style={{ color: "#d4d4d8", marginTop: 2 }}><code>{p.template}</code></div>
            </div>
            {p.status !== "active" && (
              <button className="btn-sec" onClick={() => promote(p.name, p.version)}>
                Promote
              </button>
            )}
          </div>
        ))}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Eval Comparison Matrix</h3>
        {evalRuns.length === 0 && <div style={{ color: "#a1a1aa", fontSize: 13 }}>No eval runs recorded yet.</div>}
        {evalRuns.map((r) => (
          <div key={r.id} style={{ padding: "8px 0", borderBottom: "1px solid #27272a", fontSize: 13 }}>
            <strong>{r.name}</strong> ({r.prompt_name} v{r.prompt_version} · {r.model}) · Acc:{" "}
            <strong>{(r.accuracy * 100).toFixed(1)}%</strong> · Faithfulness: {r.faithfulness} · Refusals:{" "}
            {r.refusal_count}/{r.total_items} · p95: {r.p95_ms} ms
          </div>
        ))}
      </div>
    </div>
  );
}

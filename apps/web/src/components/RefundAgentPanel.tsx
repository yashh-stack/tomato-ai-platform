"use client";

import React, { useState } from "react";
import { GATEWAY_URL } from "@/lib/api";
import type { AgentResponse } from "@/lib/types";

interface Props {
  apiKey: string;
  onAfterRun: () => void;
}

export function RefundAgentPanel({ apiKey, onAfterRun }: Props) {
  const [message, setMessage] = useState("My order ORD-9001 arrived cold and late. Please check eligibility and issue refund.");
  const [reply, setReply] = useState<AgentResponse | null>(null);
  const [error, setError] = useState<string>("");
  const [loading, setLoading] = useState(false);

  async function runAgent() {
    if (!apiKey) {
      setError("Click '+ Mint Demo Key' in the header first.");
      return;
    }
    setError("");
    setLoading(true);
    try {
      const res = await fetch(`${GATEWAY_URL}/api/agent/refund`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({ message }),
      });
      if (!res.ok) {
        setError(await res.text());
        return;
      }
      setReply((await res.json()) as AgentResponse);
      onAfterRun();
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="card" style={{ display: "grid", gap: 12 }}>
      <h3 style={{ margin: 0 }}>Tomato Refund-Resolution Agent Playground</h3>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button
          className="btn-sec"
          onClick={() => setMessage("My order ORD-9001 arrived cold and late. Please check eligibility and issue refund.")}
        >
          Sample: ORD-9001 (Cold + Late)
        </button>
        <button
          className="btn-sec"
          onClick={() => setMessage("Order ORD-9002 is missing Masala Fries. Check policy and refund.")}
        >
          Sample: ORD-9002 (Missing Item)
        </button>
      </div>
      <textarea className="input" rows={3} value={message} onChange={(e) => setMessage(e.target.value)} />
      <div>
        <button className="btn" onClick={runAgent} disabled={loading}>
          {loading ? "Running Agent..." : "Run Refund Agent"}
        </button>
      </div>
      {error && <div style={{ color: "#f87171", fontSize: 13 }}>{error}</div>}
      {reply && (
        <div style={{ display: "grid", gap: 10 }}>
          <div className="card" style={{ background: "#09090b" }}>
            <div style={{ fontSize: 12, color: "#a1a1aa" }}>Agent Response (Session: {reply.session_id})</div>
            <div style={{ marginTop: 6 }}>{reply.answer}</div>
          </div>
          <pre style={{ margin: 0, background: "#09090b", padding: 12, borderRadius: 8, overflowX: "auto", fontSize: 12 }}>
            {JSON.stringify({ tool_calls: reply.tool_calls, trace_ids: reply.trace_ids }, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
}

"use client";

import React, { useState } from "react";
import { GATEWAY_URL } from "@/lib/api";

export function McpPanel() {
  const [selectedTool, setSelectedTool] = useState("get_provider_health");
  const [output, setOutput] = useState<string>("");
  const [busy, setBusy] = useState(false);

  const tools = [
    { id: "get_provider_health", label: "get_provider_health()" },
    { id: "top_spending_teams", label: "top_spending_teams(window='24h')" },
    { id: "get_cache_stats", label: "get_cache_stats()" },
    { id: "search_redacted_traces", label: "search_redacted_traces(limit=10)" },
  ];

  async function invokeTool() {
    setBusy(true);
    try {
      const args =
        selectedTool === "top_spending_teams"
          ? { window: "24h" }
          : selectedTool === "search_redacted_traces"
          ? { limit: 10 }
          : {};
      const res = await fetch(`${GATEWAY_URL}/mcp`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          jsonrpc: "2.0",
          id: Date.now(),
          method: "tools/call",
          params: { name: selectedTool, arguments: args },
        }),
      });
      const data = await res.json();
      setOutput(JSON.stringify(data, null, 2));
    } catch (err) {
      setOutput(String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <div className="card" style={{ display: "grid", gap: 12 }}>
        <h3 style={{ margin: 0 }}>FastMCP Read-Only Intelligence Endpoint (<code>POST /mcp</code>)</h3>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <select
            className="input"
            style={{ width: "auto", minWidth: 260 }}
            value={selectedTool}
            onChange={(e) => setSelectedTool(e.target.value)}
          >
            {tools.map((t) => (
              <option key={t.id} value={t.id}>{t.label}</option>
            ))}
          </select>
          <button className="btn" onClick={invokeTool} disabled={busy}>
            {busy ? "Calling MCP..." : "Invoke MCP Tool"}
          </button>
        </div>
        {output && (
          <pre style={{ margin: 0, background: "#09090b", padding: 12, borderRadius: 8, overflowX: "auto", fontSize: 12 }}>
            {output}
          </pre>
        )}
      </div>
    </div>
  );
}

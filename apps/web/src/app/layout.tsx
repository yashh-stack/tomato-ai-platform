import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Tomato AI Platform · Control Plane",
  description: "Distributed LLM Gateway, Semantic Cache, Guardrails, Evals & Refund Agent",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark">
      <body className="bg-zinc-950 text-zinc-100 antialiased min-h-screen">{children}</body>
    </html>
  );
}

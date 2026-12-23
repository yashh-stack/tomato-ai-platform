export const GATEWAY_URL =
  process.env.NEXT_PUBLIC_GATEWAY_URL ||
  (process.env.NODE_ENV === "development" ? "http://localhost:8000" : "");

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  if (!GATEWAY_URL) {
    throw new Error("NEXT_PUBLIC_GATEWAY_URL is not configured for production.");
  }
  const res = await fetch(`${GATEWAY_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status}: ${text}`);
  }
  return (await res.json()) as T;
}

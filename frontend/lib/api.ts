// Talking to the backend: one POST per message, answered with a Server-Sent Events stream.

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8080";

export type ChatEventHandler = (event: string, data: any) => void;

export async function streamChat(
  body: { session_id: string; message: string; mode: "chat" | "voice"; faults: string[] },
  onEvent: ChatEventHandler,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`${API_URL}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) throw new Error(`Server error ${response.status}`);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  // SSE messages are separated by a blank line: "event: x\ndata: {...}\n\n"
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary: number;
    while ((boundary = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      let event = "message";
      const dataLines: string[] = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (dataLines.length) onEvent(event, JSON.parse(dataLines.join("\n")));
    }
  }
}

export async function fetchSession(sessionId: string) {
  const response = await fetch(`${API_URL}/api/session/${sessionId}`);
  if (!response.ok) throw new Error(`Server error ${response.status}`);
  return response.json() as Promise<{
    history: { role: "user" | "assistant"; content: string; mode: "chat" | "voice" | null }[];
    verified: { admin_name: string; company_name: string; plan: string } | null;
  }>;
}

export function newSessionId(): string {
  return "web-" + crypto.randomUUID();
}

// localStorage can be unavailable (private mode, some embeds): never let that break the app.
export function loadSessionId(): string {
  try {
    const saved = window.localStorage.getItem("payledger-session");
    if (saved) return saved;
    const created = newSessionId();
    window.localStorage.setItem("payledger-session", created);
    return created;
  } catch {
    return newSessionId();
  }
}

export function saveSessionId(id: string) {
  try {
    window.localStorage.setItem("payledger-session", id);
  } catch {
    /* ignore */
  }
}

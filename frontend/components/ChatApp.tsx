"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { DemoPanel } from "@/components/DemoPanel";
import { ObservabilityDrawer } from "@/components/ObservabilityDrawer";
import { StepList } from "@/components/StepList";
import { fetchSession, loadSessionId, newSessionId, saveSessionId, streamChat } from "@/lib/api";
import type { Customer, Step, Trace, Turn } from "@/lib/types";

export function ChatApp() {
  const [sessionId, setSessionId] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [faults, setFaults] = useState<string[]>([]);
  const [customer, setCustomer] = useState<Customer | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  // Load (or create) the session and its earlier conversation.
  useEffect(() => {
    const id = loadSessionId();
    setSessionId(id);
    fetchSession(id)
      .then(({ history, verified }) => {
        const restored: Turn[] = [];
        for (const m of history) {
          if (m.role === "user") {
            restored.push({ id: crypto.randomUUID(), user: m.content, assistant: "", mode: m.mode ?? "chat",
                            steps: [], notices: [], traces: [], status: "done" });
          } else if (restored.length) {
            restored[restored.length - 1].assistant = m.content;
          }
        }
        setTurns(restored);
        if (verified) setCustomer({ ...verified, role: "" });
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns]);

  const updateTurn = useCallback((id: string, change: (t: Turn) => Turn) => {
    setTurns((prev) => prev.map((t) => (t.id === id ? change(t) : t)));
  }, []);

  const send = useCallback(async (text: string, mode: "chat" | "voice" = "chat") => {
    const message = text.trim();
    if (!message || busy || !sessionId) return;
    const turnId = crypto.randomUUID();
    setTurns((prev) => [...prev, { id: turnId, user: message, assistant: "", mode, steps: [], notices: [],
                                    traces: [], status: "streaming" }]);
    setInput("");
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat({ session_id: sessionId, message, mode, faults }, (event, data) => {
        if (event === "token") {
          updateTurn(turnId, (t) => ({ ...t, assistant: t.assistant + data.text }));
        } else if (event === "step") {
          updateTurn(turnId, (t) => {
            const step = data as Step;
            const exists = t.steps.some((s) => s.id === step.id);
            return { ...t, steps: exists ? t.steps.map((s) => (s.id === step.id ? step : s)) : [...t.steps, step] };
          });
        } else if (event === "trace") {
          updateTurn(turnId, (t) => ({ ...t, traces: [...t.traces, data as Trace] }));
        } else if (event === "fallback") {
          updateTurn(turnId, (t) => ({ ...t, notices: [...t.notices,
            `${data.from} failed (${data.reason}), switched to the backup model`] }));
        } else if (event === "notice") {
          updateTurn(turnId, (t) => ({ ...t, notices: [...t.notices, data.message] }));
        } else if (event === "error") {
          updateTurn(turnId, (t) => ({ ...t, assistant: t.assistant || data.message, status: "error" }));
        } else if (event === "done") {
          updateTurn(turnId, (t) => ({ ...t, status: t.status === "error" ? "error" : "done", turnMs: data.turn_ms }));
          setCustomer(data.customer ?? null);
        }
      }, controller.signal);
    } catch (error) {
      if (controller.signal.aborted) {
        updateTurn(turnId, (t) => ({ ...t, status: "interrupted" }));
      } else {
        updateTurn(turnId, (t) => ({ ...t, status: "error",
          assistant: t.assistant || "Can't reach the support service right now. Please try again in a moment." }));
      }
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  }, [busy, sessionId, faults, updateTurn]);

  const stop = () => abortRef.current?.abort();

  const newConversation = () => {
    stop();
    const id = newSessionId();
    saveSessionId(id);
    setSessionId(id);
    setTurns([]);
    setCustomer(null);
  };

  const toggleFault = (id: string) =>
    setFaults((prev) => (prev.includes(id) ? prev.filter((f) => f !== id) : [...prev, id]));

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">PL</span>
          <div>
            <strong>PayLedger Support</strong>
            <span className="muted small"> AI assistant · demo</span>
          </div>
        </div>
        <div className="topbar-right">
          {customer && (
            <span className="customer">
              ✓ {customer.admin_name}, {customer.company_name} <span className="badge">{customer.plan}</span>
            </span>
          )}
          <button className="secondary" onClick={newConversation}>New conversation</button>
          <button className="secondary" onClick={() => setDrawerOpen((o) => !o)}>
            {drawerOpen ? "Hide" : "Show"} observability
          </button>
        </div>
      </header>

      <div className="layout">
        <DemoPanel onUse={(text) => send(text)} disabled={busy} />

        <main className="chat">
          <div className="messages">
            {!turns.length && (
              <div className="empty">
                <h1>How can we help with your payroll today?</h1>
                <p className="muted">Ask about plans, billing, paychecks, or your contract. Pick a demo customer on the left to try account actions.</p>
              </div>
            )}
            {turns.map((t) => (
              <div key={t.id} className="turn">
                <div className="bubble user">{t.user}{t.mode === "voice" && <span className="mode">🎙</span>}</div>
                <div className={`bubble assistant ${t.status}`}>
                  <StepList steps={t.steps} />
                  {t.notices.map((n, i) => <p key={i} className="notice">⚠ {n}</p>)}
                  {t.assistant ? <p className="answer">{t.assistant}</p>
                    : t.status === "streaming" && <p className="typing">Thinking…</p>}
                  {t.status === "interrupted" && <p className="muted small">Stopped.</p>}
                </div>
              </div>
            ))}
            <div ref={bottomRef} />
          </div>

          <form className="composer" onSubmit={(e) => { e.preventDefault(); send(input); }}>
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Type your question…"
              aria-label="Message"
              maxLength={2000}
            />
            {busy ? (
              <button type="button" className="danger" onClick={stop}>Stop</button>
            ) : (
              <button type="submit" disabled={!input.trim()}>Send</button>
            )}
          </form>
        </main>

        <ObservabilityDrawer open={drawerOpen} onClose={() => setDrawerOpen(false)} turns={turns}
                             faults={faults} onToggleFault={toggleFault} />
      </div>
    </div>
  );
}

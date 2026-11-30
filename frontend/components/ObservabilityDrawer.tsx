"use client";

import type { LlmTrace, ToolTrace, Turn, VoiceTrace } from "@/lib/types";

const FAULTS = [
  { id: "llm_timeout", label: "Primary LLM times out" },
  { id: "llm_rate_limit", label: "Primary LLM rate-limited (429)" },
  { id: "tool_fail:any", label: "Tools fail" },
];

function money(value: number) {
  return value === 0 ? "$0" : value < 0.01 ? `$${value.toFixed(5)}` : `$${value.toFixed(3)}`;
}

function TurnSummary({ turn, index }: { turn: Turn; index: number }) {
  const llm = turn.traces.filter((t): t is LlmTrace => t.type === "llm");
  const tools = turn.traces.filter((t): t is ToolTrace => t.type === "tool");
  const tokensIn = llm.reduce((sum, t) => sum + t.input_tokens, 0);
  const tokensOut = llm.reduce((sum, t) => sum + t.output_tokens, 0);
  const cost = llm.reduce((sum, t) => sum + t.cost_usd, 0);
  const firstToken = llm.find((t) => t.first_token_ms !== null)?.first_token_ms;

  return (
    <section className="trace-turn">
      <header>
        <strong>Turn {index + 1}</strong>
        <span className="muted"> · {turn.mode}</span>
        <div className="metrics">
          <span>{turn.turnMs ? `${(turn.turnMs / 1000).toFixed(1)} s total` : turn.status}</span>
          {firstToken != null && <span>{firstToken} ms first token</span>}
          {turn.voiceMs != null && <span>🎙 {(turn.voiceMs / 1000).toFixed(1)} s voice response</span>}
          <span>{tokensIn.toLocaleString()} in / {tokensOut.toLocaleString()} out tokens</span>
          <span>{money(cost)}</span>
        </div>
        <p className="trace-q">“{turn.user}”</p>
      </header>

      {turn.notices.map((n, i) => <p key={i} className="notice">⚠ {n}</p>)}

      {turn.traces.map((t, i) =>
        t.type === "voice" ? (
          <div key={i} className="trace-item">
            <span className="tag tag-voice">VOICE</span> {(t as VoiceTrace).stage}
            {t.model && <span className="muted"> · {t.model}</span>}
            <span className="right">{t.latency_ms} ms</span>
          </div>
        ) : t.type === "llm" ? (
          <details key={i} className="trace-item">
            <summary>
              <span className="tag tag-llm">LLM</span> {t.provider} · {t.model}
              {t.fallback_used && <span className="tag tag-warn">fallback</span>}
              <span className="right">{t.latency_ms} ms</span>
            </summary>
            <dl>
              <dt>First token</dt><dd>{t.first_token_ms ?? "–"} ms</dd>
              <dt>Tokens</dt><dd>{t.input_tokens} in / {t.output_tokens} out{t.tokens_estimated ? " (estimated)" : ""}</dd>
              <dt>Cost</dt><dd>{money(t.cost_usd)}{t.free_tier ? ` (free tier; list price ${money(t.list_price_cost_usd)})` : ""}</dd>
            </dl>
            <p className="muted small">Prompt trace (last messages sent):</p>
            <pre>{JSON.stringify(t.prompt, null, 2)}</pre>
          </details>
        ) : (
          <details key={i} className="trace-item">
            <summary>
              <span className={`tag ${t.status === "error" ? "tag-err" : "tag-tool"}`}>TOOL</span> {t.tool}
              <span className="right">{t.latency_ms} ms</span>
            </summary>
            <p className="muted small">Arguments</p>
            <pre>{JSON.stringify(t.args, null, 2)}</pre>
            <p className="muted small">Result</p>
            <pre>{JSON.stringify(t.result, null, 2)}</pre>
          </details>
        ),
      )}
      {!turn.traces.length && <p className="muted small">No traces (loaded from history).</p>}
    </section>
  );
}

export function ObservabilityDrawer({
  open, onClose, turns, faults, onToggleFault,
}: {
  open: boolean;
  onClose: () => void;
  turns: Turn[];
  faults: string[];
  onToggleFault: (id: string) => void;
}) {
  const live = turns.filter((t) => t.traces.length);
  const totalCost = live.flatMap((t) => t.traces).reduce((s, t) => s + (t.type === "llm" ? t.cost_usd : 0), 0);

  return (
    <aside className={`drawer ${open ? "open" : ""}`} aria-hidden={!open}>
      <div className="drawer-head">
        <h2>Observability</h2>
        <button className="icon" onClick={onClose} aria-label="Close drawer">✕</button>
      </div>
      <p className="muted small">
        Prompt traces, latency, tokens, and estimated cost for each turn. Session cost so far: {money(totalCost)}
      </p>

      <div className="faults">
        <h3>Resilience test</h3>
        <p className="muted small">Simulate failures to see the fallbacks work.</p>
        {FAULTS.map((f) => (
          <label key={f.id} className="toggle">
            <input type="checkbox" checked={faults.includes(f.id)} onChange={() => onToggleFault(f.id)} />
            {f.label}
          </label>
        ))}
      </div>

      {[...turns].reverse().map((turn) => (
        <TurnSummary key={turn.id} turn={turn} index={turns.indexOf(turn)} />
      ))}
      {!turns.length && <p className="muted">Send a message to see traces here.</p>}
    </aside>
  );
}

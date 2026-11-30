import type { Step } from "@/lib/types";

const ICON = { running: "◌", done: "✓", error: "!" } as const;

export function StepList({ steps }: { steps: Step[] }) {
  if (!steps.length) return null;
  return (
    <ul className="steps">
      {steps.map((step) => (
        <li key={step.id} className={`step step-${step.status}`}>
          <span className={`step-icon ${step.status === "running" ? "spin" : ""}`}>{ICON[step.status]}</span>
          <span>{step.label}</span>
          {step.latency_ms !== undefined && <span className="step-ms">{step.latency_ms} ms</span>}
        </li>
      ))}
    </ul>
  );
}

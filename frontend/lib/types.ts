export type StepStatus = "running" | "done" | "error";

export type Step = {
  id: string;
  tool: string;
  label: string;
  status: StepStatus;
  latency_ms?: number;
};

export type LlmTrace = {
  type: "llm";
  provider: string;
  model: string;
  latency_ms: number;
  first_token_ms: number | null;
  input_tokens: number;
  output_tokens: number;
  tokens_estimated: boolean;
  fallback_used: boolean;
  cost_usd: number;
  list_price_cost_usd: number;
  free_tier: boolean;
  prompt: unknown[];
};

export type ToolTrace = {
  type: "tool";
  tool: string;
  args: Record<string, unknown>;
  latency_ms: number;
  status: StepStatus;
  result: unknown;
};

export type VoiceTrace = {
  type: "voice";
  stage: string;
  latency_ms: number;
  model?: string;
};

export type Trace = LlmTrace | ToolTrace | VoiceTrace;

export type Customer = { admin_name: string; company_name: string; plan: string; role: string };

export type Turn = {
  id: string;
  user: string;
  assistant: string;
  mode: "chat" | "voice";
  steps: Step[];
  notices: string[];
  traces: Trace[];
  status: "streaming" | "done" | "error" | "interrupted";
  turnMs?: number;
  voiceMs?: number; // end of the customer's speech -> agent starts speaking
};

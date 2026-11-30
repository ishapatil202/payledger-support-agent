"use client";

import { useEffect, useRef } from "react";

import type { VoiceSession, VoiceState } from "@/lib/voice";

const LABEL: Record<VoiceState, string> = {
  off: "Voice off",
  listening: "Listening… speak any time",
  transcribing: "Transcribing…",
  thinking: "Working on it… (talk to interrupt)",
  speaking: "Speaking… (talk to interrupt)",
};

function Waveform({ session, state }: { session: VoiceSession | null; state: VoiceState }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    let frame = 0;
    const draw = () => {
      const canvas = canvasRef.current;
      const ctx = canvas?.getContext("2d");
      const levels = session?.levels();
      if (canvas && ctx) {
        const { width, height } = canvas;
        ctx.clearRect(0, 0, width, height);
        const bars = 40;
        const barWidth = width / bars;
        ctx.fillStyle = state === "speaking" ? "#17803d" : "#2f5bea";
        for (let i = 0; i < bars; i++) {
          const value = levels ? levels[Math.floor((i / bars) * levels.length * 0.6)] / 255 : 0;
          const barHeight = Math.max(3, value * height);
          ctx.fillRect(i * barWidth + 1, (height - barHeight) / 2, barWidth - 2, barHeight);
        }
      }
      frame = requestAnimationFrame(draw);
    };
    draw();
    return () => cancelAnimationFrame(frame);
  }, [session, state]);

  return <canvas ref={canvasRef} width={320} height={48} className="waveform" aria-label="Audio level" />;
}

export function VoicePanel({ session, state, interim, error, onStop }: {
  session: VoiceSession | null;
  state: VoiceState;
  interim: string;
  error: string;
  onStop: () => void;
}) {
  return (
    <div className={`voice-panel voice-${state}`}>
      <Waveform session={session} state={state} />
      <div className="voice-text">
        <strong>{LABEL[state]}</strong>
        {interim && <span className="interim">“{interim}”</span>}
        {error && <span className="voice-error">{error}</span>}
      </div>
      <button type="button" className="secondary" onClick={onStop}>End voice</button>
    </div>
  );
}

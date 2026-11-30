// Voice engine: microphone -> speech detection -> transcription,
// and agent text -> sentence-by-sentence speech, with barge-in (interruption).

import { API_URL } from "@/lib/api";

export type VoiceState = "off" | "listening" | "transcribing" | "thinking" | "speaking";

type Callbacks = {
  onState: (state: VoiceState) => void;
  onUtterance: (text: string, meta: { sttMs: number; speechEndedAt: number }) => void;
  onInterim: (text: string) => void;
  onInterrupt: () => void;
  onFirstAudio: (atMs: number) => void;
  onError: (message: string) => void;
};

// Speech detection settings (simple energy-based voice activity detection).
const SPEECH_LEVEL = 0.02;          // loudness that counts as speech while listening
const BARGE_IN_LEVEL = 0.05;        // higher while the agent speaks, so its own voice doesn't trigger it
const SPEECH_START_MS = 150;        // must stay above the level this long to count as speech
const SILENCE_END_MS = 900;         // this much silence ends the utterance
const BARGE_IN_MS = 400;            // talking this long over the agent interrupts it
const BARGE_IN_GRACE_MS = 700;      // ignore interruptions right after the agent starts speaking
const ECHO_FACTOR = 3;              // a real interruption must be this much louder than the speaker echo
const MAX_WAIT_MS = 15000;          // restart the recording if nobody speaks for this long
const MIN_SPEECH_MS = 350;          // shorter sounds (a click, a cough) are ignored

export class VoiceSession {
  state: VoiceState = "off";
  private cb: Callbacks;
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private micAnalyser: AnalyserNode | null = null;
  private player: HTMLAudioElement | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private recordStartedAt = 0;
  private aboveSince = 0;
  private belowSince = 0;
  private speaking = false;
  private speechStartedAt = 0;
  private speakingSince = 0;
  private echoLevel = 0;           // running average of how loud the agent's own voice is in the mic
  private loopId = 0;
  private textBuffer = "";
  private queue: Promise<string | null>[] = [];
  private playing = false;
  private responseDone = false;
  private firstAudioReported = false;
  private recognition: any = null;

  constructor(callbacks: Callbacks) {
    this.cb = callbacks;
  }

  // ---------- start / stop ----------

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    this.ctx = new AudioContext();
    this.micAnalyser = this.ctx.createAnalyser();
    this.micAnalyser.fftSize = 1024;
    this.ctx.createMediaStreamSource(this.stream).connect(this.micAnalyser);

    // The agent's voice plays straight through an audio element (most reliable across devices).
    this.player = new Audio();
    this.player.onended = () => this.playNext();

    this.startInterimRecognition();
    this.listen();
    this.loop();
  }

  stop() {
    cancelAnimationFrame(this.loopId);
    this.stopPlayback();
    try { this.recorder?.stop(); } catch { /* ignore */ }
    this.recorder = null;
    try { this.recognition?.stop(); } catch { /* ignore */ }
    this.recognition = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.ctx?.close();
    this.stream = null;
    this.ctx = null;
    this.setState("off");
  }

  // Levels for the waveform: the microphone, or a gentle animated wave while the agent speaks.
  levels(): Uint8Array | null {
    if (this.state === "speaking") {
      const t = performance.now() / 180;
      return Uint8Array.from({ length: 64 }, (_, i) => 70 + 60 * Math.abs(Math.sin(t + i / 4)));
    }
    if (!this.micAnalyser) return null;
    const data = new Uint8Array(this.micAnalyser.frequencyBinCount);
    this.micAnalyser.getByteFrequencyData(data);
    return data;
  }

  // ---------- listening ----------

  private setState(state: VoiceState) {
    this.state = state;
    this.cb.onState(state);
  }

  private listen() {
    this.setState("listening");
    this.startRecorder();
  }

  private startRecorder() {
    if (!this.stream) return;
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].find((m) => MediaRecorder.isTypeSupported(m));
    this.recorder = new MediaRecorder(this.stream, mime ? { mimeType: mime } : undefined);
    const chunks: Blob[] = [];   // each recording keeps its own chunks
    this.chunks = chunks;
    this.recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    this.recorder.start(250);
    this.recordStartedAt = performance.now();
    this.speaking = false;
  }

  private level(): number {
    if (!this.micAnalyser) return 0;
    const data = new Float32Array(this.micAnalyser.fftSize);
    this.micAnalyser.getFloatTimeDomainData(data);
    let sum = 0;
    for (const v of data) sum += v * v;
    return Math.sqrt(sum / data.length);
  }

  private loop = () => {
    const now = performance.now();
    const level = this.level();
    const agentBusy = this.state === "speaking" || this.state === "thinking";
    let threshold = agentBusy ? BARGE_IN_LEVEL : SPEECH_LEVEL;
    if (this.state === "speaking") {
      // Learn how loud the agent's own voice sounds in the microphone (speaker echo),
      // and only treat clearly louder sound as the customer talking over it.
      if (level < Math.max(threshold, this.echoLevel * ECHO_FACTOR)) {
        this.echoLevel = this.echoLevel * 0.95 + level * 0.05;
      }
      threshold = Math.max(threshold, this.echoLevel * ECHO_FACTOR);
      if (now - this.speakingSince < BARGE_IN_GRACE_MS) threshold = Infinity;
    }

    if (level > threshold) {
      this.belowSince = 0;
      if (!this.aboveSince) this.aboveSince = now;
      // Barge-in: the customer talks over the agent -> stop it and listen.
      if (agentBusy && now - this.aboveSince > BARGE_IN_MS) {
        this.interrupt();
      } else if (this.state === "listening" && !this.speaking && now - this.aboveSince > SPEECH_START_MS) {
        this.speaking = true;
        this.speechStartedAt = this.aboveSince;
      }
    } else {
      this.aboveSince = 0;
      if (!this.belowSince) this.belowSince = now;
      if (this.state === "listening" && this.speaking && now - this.belowSince > SILENCE_END_MS) {
        if (this.belowSince - this.speechStartedAt < MIN_SPEECH_MS) {
          this.speaking = false;   // too short to be a question: keep listening
        } else {
          this.finishUtterance();
        }
      } else if (this.state === "listening" && !this.speaking && now - this.recordStartedAt > MAX_WAIT_MS) {
        try { this.recorder?.stop(); } catch { /* ignore */ }
        this.startRecorder(); // drop long silence
      }
    }
    this.loopId = requestAnimationFrame(this.loop);
  };

  private finishUtterance() {
    const recorder = this.recorder;
    if (!recorder) return;
    const speechEndedAt = performance.now();
    const chunks = this.chunks;
    this.setState("transcribing");
    recorder.onstop = async () => {
      const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
      const ext = (recorder.mimeType || "").includes("mp4") ? "m4a" : "webm";
      try {
        const form = new FormData();
        form.append("audio", blob, `speech.${ext}`);
        const started = performance.now();
        const response = await fetch(`${API_URL}/api/transcribe`, { method: "POST", body: form });
        if (!response.ok) throw new Error(`Transcription error ${response.status}`);
        const { text } = await response.json();
        const sttMs = Math.round(performance.now() - started);
        this.cb.onInterim("");
        if (text && text.replace(/[^a-z0-9]/gi, "").length > 1) {
          this.beginResponse();
          this.cb.onUtterance(text, { sttMs, speechEndedAt });
        } else {
          this.listen();
        }
      } catch (error) {
        this.cb.onError(error instanceof Error ? error.message : "Transcription failed");
        this.listen();
      }
    };
    recorder.stop();
    this.recorder = null;
  }

  // Live words while the customer talks (Chrome only; display only, OpenAI gives the final text).
  private startInterimRecognition() {
    const Recognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!Recognition) return;
    try {
      const r = new Recognition();
      r.continuous = true;
      r.interimResults = true;
      r.lang = "en-US";
      r.onresult = (event: any) => {
        if (this.state !== "listening") return;
        let text = "";
        for (let i = event.resultIndex; i < event.results.length; i++) text += event.results[i][0].transcript;
        this.cb.onInterim(text);
      };
      r.onend = () => { if (this.recognition === r && this.state !== "off") { try { r.start(); } catch { /* ignore */ } } };
      r.start();
      this.recognition = r;
    } catch {
      this.recognition = null;
    }
  }

  // ---------- speaking ----------

  private beginResponse() {
    this.setState("thinking");
    this.textBuffer = "";
    this.queue = [];
    this.responseDone = false;
    this.firstAudioReported = false;
    this.startRecorder(); // keep listening for barge-in and the next question
  }

  // Called with each streamed piece of the agent's answer.
  feedText(piece: string) {
    if (this.state === "off" || this.state === "listening") {
      console.info("[voice] text ignored, state =", this.state);
      return;
    }
    this.textBuffer += piece;
    // A sentence ends at . ! or ? followed by a space. Requiring the space keeps
    // amounts like "$94.00" together while the text is still streaming in.
    const pattern = /[\s\S]*?[.!?](?=\s)/g;
    let match: RegExpExecArray | null;
    let consumed = 0;
    while ((match = pattern.exec(this.textBuffer))) {
      this.enqueue(match[0].trim());
      consumed = pattern.lastIndex;
    }
    this.textBuffer = this.textBuffer.slice(consumed);
  }

  endResponse() {
    if (this.state === "off" || this.state === "listening") return;
    if (this.textBuffer.trim()) this.enqueue(this.textBuffer.trim());
    this.textBuffer = "";
    this.responseDone = true;
    if (!this.playing && !this.queue.length) this.backToListening();
  }

  private enqueue(sentence: string) {
    if (!sentence) return;
    console.info("[voice] requesting speech:", sentence);
    // Start fetching audio right away; play strictly in order.
    this.queue.push(
      fetch(`${API_URL}/api/tts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: sentence.slice(0, 1000) }),
      })
        .then((r) => {
          console.info("[voice] speech response:", r.status, r.headers.get("content-type"));
          if (!r.ok) throw new Error(`Speech error ${r.status}`);
          return r.blob();
        })
        .then((b) => {
          console.info("[voice] audio received:", b.size, "bytes,", b.type);
          return URL.createObjectURL(b);
        })
        .catch((error) => {
          this.cb.onError(`Couldn't play the spoken answer (${error.message}). The text answer is above.`);
          return null;
        }),
    );
    if (!this.playing) this.playNext();
  }

  private async playNext(): Promise<void> {
    const next = this.queue.shift();
    if (!next) {
      this.playing = false;
      if (this.responseDone) this.backToListening();
      return;
    }
    this.playing = true;
    const url = await next;
    if (this.state === "off" || this.state === "listening" || !this.player) {
      console.info("[voice] playback skipped, state =", this.state);
      return;
    }
    if (!url) return this.playNext();
    if (this.state !== "speaking") {
      this.speakingSince = performance.now();
      this.echoLevel = 0;
    }
    this.setState("speaking");
    this.player.src = url;
    try {
      await this.player.play();
      console.info("[voice] playing");
      if (!this.firstAudioReported) {
        this.firstAudioReported = true;
        this.cb.onFirstAudio(performance.now());
      }
    } catch (error) {
      const name = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
      console.warn("[voice] playback failed:", name);
      this.cb.onError(`The browser could not play the spoken answer (${name}).`);
      this.playNext();
    }
  }

  private stopPlayback() {
    this.queue = [];
    this.playing = false;
    this.textBuffer = "";
    if (this.player) {
      this.player.pause();
      this.player.removeAttribute("src");
    }
  }

  private backToListening() {
    if (this.state === "off") return;
    this.setState("listening");
    this.speaking = false;
    this.aboveSince = 0;
    // Start a fresh recording so the next question doesn't include the agent's answer.
    try { this.recorder?.stop(); } catch { /* ignore */ }
    this.startRecorder();
  }

  // The customer started talking while the agent was busy.
  interrupt() {
    console.info("[voice] interrupted by customer speech");
    this.stopPlayback();
    this.cb.onInterrupt();
    this.setState("listening");
    this.speaking = true;          // they are already talking
    this.speechStartedAt = performance.now() - BARGE_IN_MS;
    this.belowSince = 0;
    if (!this.recorder) this.startRecorder();
  }
}

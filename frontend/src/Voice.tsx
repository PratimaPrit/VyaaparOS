import { useRef, useState, useEffect } from "react";
import { Mic, Square } from "lucide-react";
import { merchant, token } from "./api";
export type Turn = { who: "you" | "assistant"; text: string };
type Props = {
  live: boolean;
  lang: string;
  /** Raw transcript fragments; append them as-is (they carry their own spacing). */
  onText: (s: string) => void;
  onTurns?: (turns: Turn[]) => void;
  onError: (s: string) => void;
};
type Player = {
  rate: (hz: number) => void;
  play: (pcm: ArrayBuffer) => void;
  busy: () => boolean;
  flush: () => void;
  close: () => void;
};
// Mic audio is held back this long after the reply finishes, so its tail and room echo aren't sent back.
const ECHO_TAIL_MS = 500;
// Plays Gemini Live's 16-bit mono PCM reply chunks back to back without gaps.
function createPlayer(onIdle: () => void): Player {
  let hz = 24000,
    ctx: AudioContext | null = null,
    at = 0,
    closed = false;
  const playing = new Set<AudioBufferSourceNode>();
  const context = () => {
    if (!ctx) {
      ctx = new AudioContext({ sampleRate: hz });
      at = 0;
    }
    return ctx;
  };
  const flush = () => {
    playing.forEach((s) => s.stop());
    playing.clear();
    at = 0;
  };
  const reset = () => {
    flush();
    if (ctx) void ctx.close();
    ctx = null;
  };
  context();
  return {
    rate(next) {
      if (closed || next === hz) return;
      reset();
      hz = next;
    },
    play(data) {
      const pcm = new Int16Array(data, 0, data.byteLength >> 1);
      if (closed || !pcm.length) return;
      const c = context();
      if (c.state === "suspended") void c.resume();
      const buffer = c.createBuffer(1, pcm.length, hz);
      const channel = buffer.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 32768;
      const source = c.createBufferSource();
      source.buffer = buffer;
      source.connect(c.destination);
      source.onended = () => {
        playing.delete(source);
        if (!playing.size) onIdle();
      };
      at = Math.max(at, c.currentTime + 0.05);
      source.start(at);
      at += buffer.duration;
      playing.add(source);
    },
    busy: () => playing.size > 0,
    flush,
    close() {
      closed = true;
      reset();
    },
  };
}
// End the assistant's turn if the player and the audio stream have both been quiet this long,
// in case turn_complete never arrives; otherwise the mic would stay muted.
const REPLY_IDLE_MS = 2500;
type Session = { stopped: boolean; stop: () => void; dispose: () => void };
export function Voice({ live, lang, onText, onTurns, onError }: Props) {
  const [active, setActive] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  // The current session; callbacks of an older one check this and stay silent.
  const current = useRef<Session | null>(null);
  useEffect(() => () => current.current?.dispose(), []);
  async function start() {
    const previous = current.current;
    if (previous && !previous.stopped) {
      previous.stop();
      return;
    }
    previous?.dispose();
    const cleanups: (() => void)[] = [];
    const session: Session = {
      stopped: false,
      stop() {
        session.dispose();
        finish();
      },
      dispose() {
        session.stopped = true;
        cleanups.splice(0).forEach((f) => f());
      },
    };
    current.current = session;
    const mine = () => current.current === session;
    const finish = () => {
      if (!mine()) return;
      session.stopped = true;
      setActive(false);
      setSpeaking(false);
    };
    // Set after every await: a tap or a newer session may have ended this one meanwhile.
    const gone = () => session.stopped || !mine();
    setActive(true);
    setSpeaking(false);
    try {
      if (live) {
        // Turn-taking: the mic is muted while the assistant speaks (plus a short echo tail),
        // so Gemini never hears its own reply through the speakers and answers itself.
        let assistantTurn = false,
          quietUntil = 0,
          lastSound = 0,
          // A spoken fragment after a finished reply (or the first one) starts a new part of the request.
          newRequest = true;
        const listen = () => {
          quietUntil = performance.now() + ECHO_TAIL_MS;
          if (mine()) setSpeaking(false);
        };
        // Created inside the click so the browser allows the spoken reply to play.
        const player = createPlayer(() => {
          lastSound = performance.now();
          if (!assistantTurn) listen();
        });
        cleanups.push(player.close);
        const turns: Turn[] = [];
        const say = (who: Turn["who"], text: string) => {
          const last = turns[turns.length - 1];
          if (last?.who === who) last.text += text;
          else turns.push({ who, text });
          onTurns?.(
            turns.map((t) => ({ who: t.who, text: t.text.replace(/\s+/g, " ").trim() })),
          );
        };
        // Only reply audio arms the gate: transcript fragments can trail after turn_complete.
        const replying = () => {
          lastSound = performance.now();
          if (assistantTurn) return;
          assistantTurn = true;
          setSpeaking(true);
        };
        const replyDone = () => {
          if (!assistantTurn) return;
          assistantTurn = false;
          newRequest = true;
          if (!player.busy()) listen();
        };
        const watchdog = setInterval(() => {
          if (
            assistantTurn &&
            !player.busy() &&
            performance.now() - lastSound >= REPLY_IDLE_MS
          )
            replyDone();
        }, 500);
        cleanups.push(() => clearInterval(watchdog));
        onTurns?.([]);
        const auth = await token();
        // Admins name their merchant here; the server ignores it for owners and staff.
        const shop = merchant() || undefined;
        if (gone()) return;
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true },
        });
        const ctx = new AudioContext({ sampleRate: 16000 });
        const closeMic = () => {
          stream.getTracks().forEach((t) => t.stop());
          if (ctx.state !== "closed") void ctx.close();
        };
        cleanups.push(closeMic);
        if (gone()) {
          closeMic();
          return;
        }
        const ws = new WebSocket(
          (location.protocol === "https:" ? "wss://" : "ws://") +
            location.host +
            "/api/voice",
        );
        ws.binaryType = "arraybuffer";
        cleanups.push(() => ws.close());
        // Stop keeps the socket open so the server can deliver the last words; a new session closes it.
        session.stop = () => {
          closeMic();
          player.close();
          clearInterval(watchdog);
          if (ws.readyState === 1) ws.send("end");
          else ws.close();
          finish();
        };
        ws.onopen = () => ws.send(JSON.stringify({ token: auth, merchant: shop }));
        ws.onclose = () => {
          closeMic();
          player.close();
          clearInterval(watchdog);
          finish();
        };
        ws.onerror = () => {
          if (!gone()) onError("Could not open the voice session.");
        };
        ws.onmessage = async (e) => {
          if (!mine()) return;
          if (typeof e.data !== "string") {
            if (session.stopped) return;
            replying();
            player.play(e.data);
            return;
          }
          const msg = JSON.parse(e.data);
          if (msg.text) {
            onText((newRequest ? " " : "") + msg.text);
            newRequest = false;
            say("you", msg.text);
          }
          if (msg.rate) player.rate(msg.rate);
          if (msg.reply) say("assistant", msg.reply);
          if (msg.interrupted) {
            player.flush();
            replyDone();
          }
          if (msg.turn_complete) replyDone();
          if (msg.error) onError(msg.error);
          if (msg.ready && !session.stopped) {
            try {
              await ctx.audioWorklet.addModule("/voice-pcm.js");
              if (gone()) return;
              const node = new AudioWorkletNode(ctx, "voice-pcm");
              ctx.createMediaStreamSource(stream).connect(node);
              node.port.onmessage = (m) => {
                if (
                  ws.readyState === 1 &&
                  !session.stopped &&
                  !assistantTurn &&
                  !player.busy() &&
                  performance.now() >= quietUntil
                )
                  ws.send(m.data);
              };
              await ctx.resume();
            } catch {
              if (gone()) return;
              session.dispose();
              finish();
              onError("Microphone capture failed. Enter your request below.");
            }
          }
        };
      } else {
        const browser = window as any;
        const Recognizer =
          browser.SpeechRecognition || browser.webkitSpeechRecognition;
        if (!Recognizer)
          throw Error(
            "Voice recognition is unavailable in this browser. Enter your request below.",
          );
        const rec = new Recognizer();
        rec.lang = lang;
        rec.interimResults = false;
        rec.continuous = true;
        rec.onresult = (e: any) => {
          if (!mine()) return;
          for (let i = e.resultIndex; i < e.results.length; i++)
            if (e.results[i].isFinal) onText(" " + e.results[i][0].transcript);
        };
        rec.onerror = (e: any) => {
          if (gone()) return;
          onError(
            e.error === "not-allowed"
              ? "Microphone access was denied. Allow access or type your request."
              : "Voice capture ended (" +
                  e.error +
                  "). You can also type your request.",
          );
        };
        rec.onend = finish;
        session.stop = () => {
          rec.stop();
          finish();
        };
        cleanups.push(() => rec.abort());
        rec.start();
      }
    } catch (e) {
      if (!mine()) return;
      session.dispose();
      finish();
      onError((e as Error).message);
    }
  }
  return (
    <button
      className={"voice-button " + (active ? "active" : "")}
      onClick={start}
      type="button"
    >
      {active ? <Square size={15} /> : <Mic size={16} />}{" "}
      {!active
        ? "Speak request"
        : speaking
          ? "Assistant speaking… (tap to stop)"
          : "Listening… (tap to stop)"}
    </button>
  );
}

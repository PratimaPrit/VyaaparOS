import { useRef, useState, useEffect } from "react";
import { Mic, Square } from "lucide-react";
import { token } from "./api";
type Props = {
  live: boolean;
  lang: string;
  onText: (s: string) => void;
  onError: (s: string) => void;
};
export function Voice({ live, lang, onText, onError }: Props) {
  const [active, setActive] = useState(false);
  const stop = useRef<() => void>(() => {});
  const dispose = useRef<() => void>(() => {});
  useEffect(() => () => dispose.current(), []);
  async function start() {
    if (active) {
      stop.current();
      return;
    }
    setActive(true);
    try {
      if (live) {
        const auth = await token();
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: true,
        });
        const ctx = new AudioContext({ sampleRate: 16000 });
        const ws = new WebSocket(
          (location.protocol === "https:" ? "wss://" : "ws://") +
            location.host +
            "/api/voice",
        );
        const closeMic = () => {
          stream.getTracks().forEach((t) => t.stop());
          if (ctx.state !== "closed") void ctx.close();
        };
        dispose.current = () => {
          closeMic();
          ws.close();
        };
        stop.current = () => {
          closeMic();
          if (ws.readyState === 1) ws.send("end");
          setActive(false);
        };
        ws.onopen = () => ws.send(JSON.stringify({ token: auth }));
        ws.onclose = () => {
          closeMic();
          setActive(false);
        };
        ws.onerror = () => onError("Could not open the voice session.");
        ws.onmessage = async (e) => {
          const msg = JSON.parse(e.data);
          if (msg.text) onText(msg.text);
          if (msg.error) onError(msg.error);
          if (msg.ready) {
            try {
              await ctx.audioWorklet.addModule("/voice-pcm.js");
              const node = new AudioWorkletNode(ctx, "voice-pcm");
              ctx.createMediaStreamSource(stream).connect(node);
              node.port.onmessage = (m) => {
                if (ws.readyState === 1) ws.send(m.data);
              };
              await ctx.resume();
            } catch {
              dispose.current();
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
          for (let i = e.resultIndex; i < e.results.length; i++)
            if (e.results[i].isFinal) onText(e.results[i][0].transcript);
        };
        rec.onerror = (e: any) =>
          onError(
            e.error === "not-allowed"
              ? "Microphone access was denied. Allow access or type your request."
              : "Voice capture ended (" +
                  e.error +
                  "). You can also type your request.",
          );
        rec.onend = () => setActive(false);
        stop.current = () => rec.stop();
        dispose.current = () => rec.abort();
        rec.start();
      }
    } catch (e) {
      setActive(false);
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
      {active ? "Stop listening" : "Speak request"}
    </button>
  );
}

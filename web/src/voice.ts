import { useCallback, useEffect, useRef, useState } from "react";

type Recognition = {
  lang: string; interimResults: boolean; start(): void; stop(): void; abort(): void;
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null; onend: (() => void) | null;
};
const w = window as unknown as { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition };
const Engine = w.SpeechRecognition ?? w.webkitSpeechRecognition;

/** Speech in: en-IN recognition writes Hinglish in Latin letters, which is what Genie reads. */
export function useListening(onText: (text: string, final: boolean) => void, onProblem: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const engine = useRef<Recognition>(undefined);
  const handlers = useRef({ onText, onProblem });
  handlers.current = { onText, onProblem };

  useEffect(() => () => engine.current?.abort(), []);
  const toggle = useCallback(() => {
    if (!Engine) return;
    if (listening) return engine.current?.stop();
    const r = (engine.current = new Engine());
    r.lang = "en-IN";
    r.interimResults = true;
    r.onresult = (e) => {
      const heard = Array.from(e.results);
      handlers.current.onText(heard.map((x) => x[0].transcript).join(""), heard[heard.length - 1].isFinal);
    };
    r.onerror = (e) => {
      if (e.error === "not-allowed") handlers.current.onProblem("Allow the microphone in your browser to speak your order.");
      else if (e.error === "no-speech") handlers.current.onProblem("I didn't hear anything. Tap the microphone and try again.");
      else if (e.error !== "aborted") handlers.current.onProblem("Voice isn't working right now. You can type instead.");
    };
    r.onend = () => setListening(false);
    window.speechSynthesis?.cancel();
    try { r.start(); setListening(true); } catch { setListening(false); }
  }, [listening]);
  return { supported: !!Engine, listening, toggle };
}

export const canSpeak = "speechSynthesis" in window;

export function speak(text: string) {
  if (!text || !canSpeak) return;
  speechSynthesis.cancel();
  const spoken = text.replaceAll("₹", "rupees ").replace(/\((yes|haan) \/ (no|nahi)\)/, "").replaceAll("•", "").replace(/https?:\/\/\S+/g, "");
  const u = new SpeechSynthesisUtterance(spoken);
  u.lang = "en-IN";
  speechSynthesis.speak(u);
}

class AudioCapture extends AudioWorkletProcessor {
  process(inputs) {
    const a = inputs[0]?.[0];
    if (a) {
      const b = Int16Array.from(a, (n) =>
        Math.round(Math.min(1, Math.max(-1, n)) * 32767),
      );
      this.port.postMessage(b.buffer, [b.buffer]);
    }
    return true;
  }
}
registerProcessor("voice-pcm", AudioCapture);

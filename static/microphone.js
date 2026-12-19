// Integrate fractional input samples to produce 320 mono samples per 20 ms.
// This also works for devices running at 44.1 kHz instead of 48 kHz.
class Microphone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.left = this.ratio;
    this.sum = 0;
    this.offset = 0;
    this.frame = new Int16Array(320);
  }
  process(inputs) {
    const audio = inputs[0]?.[0];
    if (!audio) return true;
    for (const sample of audio) {
      let fraction = 1;
      while (fraction > 1e-8) {
        const used = Math.min(fraction, this.left);
        this.sum += sample * used;
        fraction -= used;
        this.left -= used;
        if (this.left < 1e-8) {
          this.frame[this.offset++] = Math.round(Math.max(-1, Math.min(1, this.sum/this.ratio))*32767);
          this.sum = 0;
          this.left = this.ratio;
          if (this.offset === this.frame.length) {
            this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
            this.frame = new Int16Array(320);
            this.offset = 0;
          }
        }
      }
    }
    return true; // Output remains silent: never play the local microphone back.
  }
}
registerProcessor('capture-16k', Microphone);

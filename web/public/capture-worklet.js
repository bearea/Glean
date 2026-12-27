class GleanCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.enabled = true;
    // Batch render quanta before crossing to the main thread. Transport
    // packetization still happens independently at 150 ms.
    this.capacity = Math.max(128, Math.round(sampleRate * 0.02));
    this.pending = new Float32Array(this.capacity);
    this.used = 0;
    this.port.onmessage = (event) => {
      this.flush();
      this.enabled = event.data.type === 'resume';
      // This acknowledgement follows all previously posted PCM on the same port.
      this.port.postMessage({ type: 'drained', id: event.data.id });
    };
  }
  flush() {
    if (!this.used) return;
    const mono = this.used === this.capacity ? this.pending : this.pending.slice(0, this.used);
    this.port.postMessage(mono.buffer, [mono.buffer]);
    this.pending = new Float32Array(this.capacity);
    this.used = 0;
  }
  process(inputs) {
    const channels = inputs[0];
    if (this.enabled && channels?.length) {
      let offset = 0;
      while (offset < channels[0].length) {
        const count = Math.min(channels[0].length - offset, this.capacity - this.used);
        for (const channel of channels)
          for (let i = 0; i < count; i++)
            this.pending[this.used + i] += channel[offset + i] / channels.length;
        this.used += count;
        offset += count;
        if (this.used === this.capacity) this.flush();
      }
    }
    return true;
  }
}
registerProcessor('glean-capture', GleanCapture);

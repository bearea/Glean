/** Fixed-duration RMS/peak windows, oldest on the left; silence remains zero. */
export class WaveEnvelope {
  private square = 0;
  private peak = 0;
  private used = 0;
  readonly history: number[];
  constructor(
    private rate: number,
    private count = 60,
    private hz = 15,
  ) {
    this.history = Array(count).fill(0);
  }
  push(block: Float32Array): boolean {
    let changed = false;
    const size = Math.max(1, Math.round(this.rate / this.hz));
    for (const sample of block) {
      this.square += sample * sample;
      this.peak = Math.max(this.peak, Math.abs(sample));
      if (++this.used === size) {
        const value = Math.min(1, (Math.sqrt(this.square / this.used) * 0.8 + this.peak * 0.2) * 4);
        this.history.push(value);
        if (this.history.length > this.count) this.history.shift();
        this.square = 0;
        this.peak = 0;
        this.used = 0;
        changed = true;
      }
    }
    return changed;
  }
}

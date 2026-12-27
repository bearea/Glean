/** Keep a single latest display snapshot. Final results bypass frame scheduling. */
export class LatestFrame<T> {
  pending: T | undefined;
  private frame: number | undefined;
  constructor(
    private commit: (value: T) => void,
    private schedule: (run: () => void) => number = (run) => requestAnimationFrame(run),
    private unschedule: (id: number) => void = (id) => cancelAnimationFrame(id),
  ) {}
  push(value: T, immediate = false) {
    this.pending = value;
    if (immediate) {
      this.flush();
      return;
    }
    if (this.frame === undefined)
      this.frame = this.schedule(() => {
        this.frame = undefined;
        this.flush();
      });
  }
  flush() {
    if (this.frame !== undefined) this.unschedule(this.frame);
    this.frame = undefined;
    const value = this.pending;
    this.pending = undefined;
    if (value !== undefined) this.commit(value);
  }
  cancel() {
    if (this.frame !== undefined) this.unschedule(this.frame);
    this.frame = undefined;
    this.pending = undefined;
  }
}

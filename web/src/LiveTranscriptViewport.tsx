import { Component, createRef } from 'react';
import type { ReactNode } from 'react';
import { LIVE_TURN_ROWS } from './liveTranscriptTurns';
type Anchor = {
  key: string;
  offset: number;
  sample: string;
  sampleOffset: number;
  top: number;
  owner: HTMLElement;
  page: boolean;
};
type CaretDocument = Document & {
  caretPositionFromPoint?: (x: number, y: number) => { offsetNode: Node; offset: number } | null;
  caretRangeFromPoint?: (x: number, y: number) => Range | null;
};
/** Character anchoring is bounded to one visual turn, never all historical rows. */
function glyph(paragraph: HTMLElement, offset: number) {
  const walker = document.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
  let remaining = offset;
  while (walker.nextNode()) {
    const node = walker.currentNode as Text;
    if (remaining < node.length || (remaining === node.length && !node.nextSibling)) {
      if (!node.length) continue;
      const at = Math.min(remaining, node.length - 1),
        range = document.createRange();
      range.setStart(node, at);
      range.setEnd(node, at + 1);
      return range.getBoundingClientRect().top;
    }
    remaining -= node.length;
  }
  return null;
}
function capture(layout: HTMLElement): Anchor | null {
  const body = layout.parentElement;
  if (!body) return null;
  let owner: HTMLElement | null = body;
  while (owner && !/auto|scroll|overlay/.test(getComputedStyle(owner).overflowY))
    owner = owner.parentElement;
  const page = !owner;
  owner ||= document.scrollingElement as HTMLElement;
  const rect = body.getBoundingClientRect(),
    toolbar = document.querySelector('.ios-detail-toolbar')?.getBoundingClientRect();
  const top = Math.max(
      0,
      rect.top,
      owner === document.scrollingElement
        ? toolbar?.bottom || 0
        : owner.getBoundingClientRect().top,
    ),
    x = Math.max(1, rect.left + parseFloat(getComputedStyle(body).paddingLeft) + 12);
  const doc = document as CaretDocument;
  for (const delta of [16, 40, 72]) {
    const y = top + delta;
    if (y >= Math.min(innerHeight, rect.bottom)) continue;
    const hit = document.elementFromPoint(x, y),
      paragraph = hit?.closest<HTMLElement>('.utterance-text'),
      turn = paragraph?.closest<HTMLElement>('[data-live-turn]');
    if (!paragraph || !turn || !layout.contains(turn)) continue;
    const text = paragraph.textContent || '';
    if (text.length > 4096) continue;
    const caret = doc.caretPositionFromPoint?.(x, y),
      range = !caret ? doc.caretRangeFromPoint?.(x, y) : null;
    const node = caret?.offsetNode || range?.startContainer,
      local = caret?.offset ?? range?.startOffset;
    if (!node || local === undefined || !paragraph.contains(node)) continue;
    const prefix = document.createRange();
    prefix.selectNodeContents(paragraph);
    prefix.setEnd(node, local);
    const offset = prefix.toString().length;
    const sampleStart = Math.max(0, offset - 12),
      sample = text.slice(sampleStart, offset + 12),
      at = glyph(paragraph, offset);
    if (at !== null)
      return {
        key: turn.dataset.liveTurn!,
        offset,
        sample,
        sampleOffset: offset - sampleStart,
        top: at,
        owner,
        page,
      };
  }
  return null;
}
function restore(layout: HTMLElement, anchor: Anchor) {
  if (!anchor.owner.isConnected) return;
  const first = layout.querySelector<HTMLElement>(
    '[data-live-turn="' + CSS.escape(anchor.key) + '"]',
  );
  if (!first) return;
  let paragraph = first.querySelector<HTMLElement>('.utterance-text');
  if (!paragraph) return;
  let offset = Math.min(anchor.offset, Math.max(0, (paragraph.textContent || '').length - 1));
  // A speaker correction can split the old block. Search only its bounded
  // successor window, preferring the occurrence nearest the old character.
  if (anchor.sample) {
    let turn: Element | null = first,
      base = 0,
      best = Infinity;
    for (let i = 0; turn && i < LIVE_TURN_ROWS * 6; i++, turn = turn.nextElementSibling) {
      if (!turn.hasAttribute('data-live-turn')) break;
      const candidate = turn.querySelector<HTMLElement>('.utterance-text'),
        text = candidate?.textContent || '';
      if (text.length > 4096) break;
      for (
        let found = text.indexOf(anchor.sample);
        found >= 0;
        found = text.indexOf(anchor.sample, found + 1)
      ) {
        const at = found + anchor.sampleOffset,
          distance = Math.abs(base + at - anchor.offset);
        if (distance < best && candidate) {
          best = distance;
          paragraph = candidate;
          offset = at;
        }
      }
      base += text.length;
      if (best === 0 || base > anchor.offset + anchor.sample.length) break;
    }
  }
  const top = glyph(paragraph, offset);
  if (top === null) return;
  const delta = top - anchor.top;
  if (Math.abs(delta) > 1) {
    if (anchor.page) window.scrollBy({ top: delta, behavior: 'instant' });
    else anchor.owner.scrollTop += delta;
  }
}
type Props = {
  enabled: boolean;
  following: boolean;
  scope: string;
  content: unknown;
  correction: { current: (() => void) | null };
  children: ReactNode;
};
export default class LiveTranscriptViewport extends Component<Props> {
  private layout = createRef<HTMLDivElement>();
  getSnapshotBeforeUpdate(previous: Props): Anchor | null {
    if (
      !this.props.enabled ||
      this.props.following ||
      previous.content === this.props.content ||
      previous.scope !== this.props.scope ||
      !this.layout.current
    )
      return null;
    try {
      return capture(this.layout.current);
    } catch {
      return null;
    }
  }
  componentDidUpdate(_previous: Props, _state: unknown, anchor: Anchor | null) {
    const layout = this.layout.current;
    this.props.correction.current =
      anchor && layout
        ? () => {
            try {
              restore(layout, anchor);
            } catch {
              /* Geometry never escapes into recording lifecycle. */
            }
          }
        : null;
  }
  render() {
    return (
      <div data-live-layout ref={this.layout}>
        {this.props.children}
      </div>
    );
  }
}

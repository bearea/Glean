import test from 'node:test';
import assert from 'node:assert/strict';
import { generationView, acceptIntelligence, generationPollDelay } from '../src/generationState.ts';
import type { AIProduct, Intelligence, SourceRevision } from '../src/generationState.ts';
const source: SourceRevision = {
  asr_version: 1,
  mapping_revision: 2,
  assignment_revision: 1,
  context_metadata_revision: 0,
  edited_text_revision: 0,
};
const product = (overrides: Partial<AIProduct> = {}): AIProduct => ({
  state: 'current',
  update_required: false,
  stale_reasons: [],
  has_published: true,
  current_source: source,
  published: { revision: 2, source, quality_issue: null },
  job: {
    state: 'ready',
    operation_id: 'fixed-job',
    captured_source: source,
    started_at: 1,
    finished_at: 2,
    error: null,
    published_revision: 2,
  },
  ...overrides,
});
const snapshot = (minutes = product(), title = product()): Intelligence => ({
  title: '合成',
  summary: '旧摘要可读',
  summary_status: 'ready',
  minutes_version: 2,
  ai_state_revision: 10,
  ai_products: { minutes_map: minutes, title_summary: title },
});
test('published ready remains readable while persistent generation is running', () => {
  const p = product();
  p.job = { ...p.job, state: 'generating', finished_at: null };
  const data = snapshot(p);
  assert.equal(generationView(data, 'summary').running, true);
  assert.equal(generationView(data, 'summary').hasPublished, true);
  assert.equal(generationPollDelay(data), 1000);
});
test('minutes current and independent short summary stale are separate products', () => {
  const data = snapshot(product(), product({ state: 'stale', update_required: true }));
  assert.equal(generationView(data, 'summary').required, false);
  assert.equal(generationView(data, 'title').required, true);
});
test('new annotation during generation remains stale after published older captured source', () => {
  const p = product({
    state: 'stale',
    update_required: true,
    current_source: { ...source, mapping_revision: 3 },
    stale_reasons: ['mapping_revision_changed'],
  });
  assert.equal(generationView(snapshot(p), 'summary').changedDuringRun, true);
  assert.equal(generationView(snapshot(p), 'summary').running, false);
  assert.equal(generationView(snapshot(p), 'summary').required, true);
});
test('lower or absent state revision cannot overwrite an authoritative newer snapshot', () => {
  const current = snapshot();
  assert.equal(acceptIntelligence(current, { ...current, ai_state_revision: 9 }), false);
  assert.equal(acceptIntelligence(current, { ...current, ai_state_revision: undefined }), false);
  assert.equal(acceptIntelligence(current, { ...current, ai_state_revision: 10 }), true);
  assert.equal(acceptIntelligence(current, { ...current, ai_state_revision: 11 }), true);
});

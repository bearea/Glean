import test from 'node:test';
import assert from 'node:assert/strict';
import {
  availableZones,
  deviceZone,
  libraryDay,
  setLibraryZone,
  libraryZone,
} from '../src/libraryTime';
import { parseZonedInput, zonedInput } from '../src/recordingTime';
import { dateBucket } from '../src/api';

test('a library owns the calendar independently of interface language or device', () => {
  assert.ok(availableZones().includes(deviceZone()));
  assert.ok(availableZones().includes('UTC'));
  setLibraryZone('America/New_York');
  try {
    const late = Date.parse('2025-03-10T04:15:00Z');
    const early = Date.parse('2025-03-09T05:01:00Z');
    assert.equal(libraryDay(late, -1), '2025-03-09');
    assert.equal(libraryDay(early), '2025-03-09');
    assert.equal(dateBucket(early / 1000, late), '近3天');
    const beforeFallBack = Date.parse('2025-11-03T04:45:00Z');
    assert.equal(libraryDay(beforeFallBack, -1), '2025-11-01');
    assert.equal(libraryDay(beforeFallBack), '2025-11-02');
    setLibraryZone('Asia/Kathmandu');
    assert.equal(zonedInput(Date.parse('2025-03-01T18:15:00Z') / 1000), '2025-03-02T00:00');
    assert.equal(parseZonedInput('2025-03-02T00:00'), Date.parse('2025-03-01T18:15:00Z') / 1000);
  } finally {
    setLibraryZone();
  }
  assert.equal(libraryZone, 'Asia/Shanghai');
});

test('a missing local minute is rejected and a repeated one preserves its original instant', () => {
  const zone = 'America/New_York';
  assert.equal(parseZonedInput('2025-03-09T02:15', zone), null);
  const earlier = Date.parse('2025-11-02T05:30:00Z') / 1000;
  const later = earlier + 3600 + 7.25;
  assert.equal(zonedInput(earlier, zone), zonedInput(later, zone));
  assert.equal(parseZonedInput('2025-11-02T01:30', zone), earlier);
  assert.equal(parseZonedInput('2025-11-02T01:30', zone, later), later);
  assert.equal(parseZonedInput('2025-11-02T02:30', zone, later), earlier + 7200);
});

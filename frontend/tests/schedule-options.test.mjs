import assert from 'node:assert/strict';
import { test } from 'node:test';
import { MEDIA_DAYS_AHEAD, dayOptions, timeOptions } from '../src/lib/schedule-options.ts';

const values = (options) => options.map((o) => o.value);

test('today only offers slots at least five minutes away', () => {
  const now = new Date(2026, 10, 6, 10, 7);
  assert.equal(timeOptions('2026-11-06', now)[0].value, '10:15');
  assert.equal(timeOptions('2026-11-06', new Date(2026, 10, 6, 10, 11))[0].value, '10:30');
});

test('a later day offers the whole day', () => {
  const options = timeOptions('2026-11-07', new Date(2026, 10, 6, 10, 7));
  assert.equal(options.length, 96);
  assert.deepEqual(values(options).slice(0, 2), ['00:00', '00:15']);
  assert.equal(options.at(-1).value, '23:45');
});

test('days start with Today and Tomorrow and cross month ends', () => {
  const days = dayOptions(new Date(2026, 10, 30, 10, 0));
  assert.deepEqual(days.slice(0, 2).map((d) => [d.value, d.label]), [['2026-11-30', 'Today'], ['2026-12-01', 'Tomorrow']]);
  assert.equal(days[2].value, '2026-12-02');
});

test('campaigns with a file stop at the media limit', () => {
  const now = new Date(2026, 10, 6, 10, 0);
  const days = dayOptions(now, MEDIA_DAYS_AHEAD);
  assert.equal(days.length, MEDIA_DAYS_AHEAD + 1);
  assert.equal(days.at(-1).value, '2026-12-04');
  assert.equal(dayOptions(now).length, 91);
});

test('Today disappears once it has no slots left', () => {
  const days = dayOptions(new Date(2026, 10, 6, 23, 50));
  assert.equal(days[0].value, '2026-11-07');
  assert.equal(days[0].label, 'Tomorrow');
});

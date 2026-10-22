import assert from 'node:assert/strict';
import { test } from 'node:test';
import { totals, week } from '../src/lib/overview-stats.ts';

test('totals nest read inside delivered inside sent', () => {
  const rows = [
    { status: 'COMPLETED', run_after: '', total: 10, counts: { READ: 3, DELIVERED: 2, SENT: 1, FAILED: 4 } },
    { status: 'COMPLETED', run_after: '', total: 5, counts: { READ: 1, PENDING: 4 } },
  ];
  assert.deepEqual(totals(rows), { sent: 7, delivered: 6, read: 4, failed: 4 });
});

test('week buckets sent by day and future queued as scheduled', () => {
  const now = new Date(2026, 9, 22, 12); // Thursday
  const rows = [
    { status: 'COMPLETED', run_after: new Date(2026, 9, 19, 9).toISOString(), total: 9, counts: { READ: 5, FAILED: 1, PENDING: 3 } },
    { status: 'QUEUED', run_after: new Date(2026, 9, 23, 18).toISOString(), total: 40, counts: { PENDING: 40 } },
    { status: 'COMPLETED', run_after: new Date(2026, 9, 10).toISOString(), total: 7, counts: { READ: 7 } },
  ];
  const days = week(rows, now);
  assert.equal(days[1].sent, 6);
  assert.equal(days[5].scheduled, 40);
  assert.equal(days[4].today, true);
  assert.equal(days.reduce((n, d) => n + d.sent + d.scheduled, 0), 46);
});

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { scrubEvent, stripUrlParams } from '../src/lib/analytics.ts';

test('URLs lose their query and hash; other values are unchanged', () => {
  assert.equal(stripUrlParams('https://app.test/dashboard/contacts?q=919876543210'), 'https://app.test/dashboard/contacts');
  assert.equal(stripUrlParams('https://app.test/dashboard/settings#devices'), 'https://app.test/dashboard/settings');
  assert.equal(stripUrlParams('https://app.test/features'), 'https://app.test/features');
  const when = new Date(0);
  for (const value of ['Ready?', '/features', 7, true, null, undefined, when]) assert.equal(stripUrlParams(value), value);
});

test('every URL in an event is scrubbed, at any depth, and campaign tags are kept', () => {
  const private_ = 'https://app.test/dashboard/contacts?q=919876543210';
  const clean = 'https://app.test/dashboard/contacts';
  const event = {
    uuid: 'u1',
    event: '$pageview',
    properties: { token: 't', $current_url: private_, $referrer: private_, utm_source: 'launch', nested: [{ url: private_ }] },
    $set: { $current_url: private_ },
    $set_once: { $initial_current_url: private_ },
  };
  assert.deepEqual(scrubEvent(event), {
    uuid: 'u1',
    event: '$pageview',
    properties: { token: 't', $current_url: clean, $referrer: clean, utm_source: 'launch', nested: [{ url: clean }] },
    $set: { $current_url: clean },
    $set_once: { $initial_current_url: clean },
  });
  assert.equal(scrubEvent(null), null);
});

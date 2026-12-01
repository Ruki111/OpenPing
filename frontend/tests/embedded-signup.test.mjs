import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isFacebookOrigin, parseSignupMessage, startEmbeddedSignup } from '../src/lib/embedded-signup.ts';

const CONFIG = { app_id: '1001', config_id: '2002', graph_version: 'v21.0' };
const FB_ORIGIN = 'https://www.facebook.com';
const finish = JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'FINISH', data: { waba_id: '444', phone_number_id: '555', business_id: '9' } });

test('only https facebook.com hosts are trusted', () => {
  for (const origin of ['https://www.facebook.com', 'https://web.facebook.com', 'https://facebook.com']) assert.ok(isFacebookOrigin(origin), origin);
  for (const origin of ['https://evilfacebook.com', 'http://www.facebook.com', 'https://facebook.com.evil.io', 'null', '', 'https://www.facebook.co']) {
    assert.equal(isFacebookOrigin(origin), false, origin);
  }
});

test('parses Meta messages and ignores everything else', () => {
  assert.deepEqual(parseSignupMessage(FB_ORIGIN, finish), { kind: 'finish', waba_id: '444', phone_number_id: '555' });
  assert.equal(parseSignupMessage('https://evilfacebook.com', finish), null);
  assert.equal(parseSignupMessage(FB_ORIGIN, 'not json'), null);
  assert.equal(parseSignupMessage(FB_ORIGIN, { type: 'WA_EMBEDDED_SIGNUP' }), null); // objects are not Meta's format
  assert.equal(parseSignupMessage(FB_ORIGIN, JSON.stringify({ type: 'OTHER' })), null);
  assert.equal(parseSignupMessage(FB_ORIGIN, 'null'), null);
  const cancel = JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'CANCEL', data: { current_step: 'PHONE_NUMBER_SETUP' } });
  assert.deepEqual(parseSignupMessage(FB_ORIGIN, cancel), { kind: 'cancel', step: 'PHONE_NUMBER_SETUP' });
  const error = JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'ERROR', data: { error_message: 'Boom' } });
  assert.deepEqual(parseSignupMessage(FB_ORIGIN, error), { kind: 'error', message: 'Boom' });
  const coexistence = JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING', data: { waba_id: '1', phone_number_id: '2' } });
  assert.equal(parseSignupMessage(FB_ORIGIN, coexistence).kind, 'error');
  // IDs that are not numbers never reach the API.
  const injected = JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'FINISH', data: { waba_id: '444/../x', phone_number_id: '555' } });
  assert.equal(parseSignupMessage(FB_ORIGIN, injected).kind, 'error');
});

function harness() {
  const target = new EventTarget();
  const post = (data, origin = FB_ORIGIN) => target.dispatchEvent(Object.assign(new Event('message'), { data, origin }));
  const fb = { options: null, callback: null, login(callback, options) { this.callback = callback; this.options = options; } };
  return { target, post, fb };
}

test('resolves with the code and IDs, in either order, with Meta v4 login options', async () => {
  const a = harness();
  const first = startEmbeddedSignup(a.fb, CONFIG, a.target);
  assert.deepEqual(a.fb.options, { config_id: '2002', response_type: 'code', override_default_response_type: true, extras: { setup: {} } });
  a.post(finish);
  a.fb.callback({ authResponse: { code: 'the-code' } });
  assert.deepEqual(await first, { code: 'the-code', waba_id: '444', phone_number_id: '555' });

  const b = harness();
  const second = startEmbeddedSignup(b.fb, CONFIG, b.target);
  b.fb.callback({ authResponse: { code: 'the-code' } });
  b.post(finish);
  assert.deepEqual(await second, { code: 'the-code', waba_id: '444', phone_number_id: '555' });
});

test('a message from another origin cannot supply the IDs', async () => {
  const { fb, post, target } = harness();
  const result = startEmbeddedSignup(fb, CONFIG, target);
  post(JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'FINISH', data: { waba_id: '666', phone_number_id: '777' } }), 'https://evil.example');
  post(finish);
  fb.callback({ authResponse: { code: 'c' } });
  assert.equal((await result).waba_id, '444');
});

test('cancel, error and a closed pop-up reject', async () => {
  let h = harness();
  let result = startEmbeddedSignup(h.fb, CONFIG, h.target);
  h.post(JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'CANCEL', data: {} }));
  await assert.rejects(result, /closed/);

  h = harness();
  result = startEmbeddedSignup(h.fb, CONFIG, h.target);
  h.post(JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event: 'ERROR', data: { error_message: 'Number in use' } }));
  await assert.rejects(result, /Number in use/);

  h = harness();
  result = startEmbeddedSignup(h.fb, CONFIG, h.target);
  h.fb.callback({ authResponse: null });
  await assert.rejects(result, /not finished/);
});

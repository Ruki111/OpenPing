import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseInline, previewModel, samplePreviews, visibleButtons } from '../src/lib/template-preview.ts';

const t = (text) => ({ kind: 'text', text });
const v = (token, extra = {}) => ({ kind: 'var', token, ...extra });

test('WhatsApp formatting: bold, italic, strike, code, monospace and nesting', () => {
  assert.deepEqual(parseInline('*sale* _now_ ~old~'), [
    { kind: 'bold', children: [t('sale')] }, t(' '),
    { kind: 'italic', children: [t('now')] }, t(' '),
    { kind: 'strike', children: [t('old')] },
  ]);
  assert.deepEqual(parseInline('*_both_*'), [{ kind: 'bold', children: [{ kind: 'italic', children: [t('both')] }] }]);
  assert.deepEqual(parseInline('```a *b*```'), [{ kind: 'mono', children: [t('a *b*')] }]);
  assert.deepEqual(parseInline('`x_y_z`'), [{ kind: 'code', children: [t('x_y_z')] }]);
});

test('markers that WhatsApp leaves alone stay as typed', () => {
  for (const text of ['2*3*4', '* not bold*', '*not bold *', '**', 'a * b', 'snake_case_name', '*open\nclose*', '```', 'unclosed *bold']) {
    assert.deepEqual(parseInline(text), [t(text)], text);
  }
});

test('variables are atomic: the _ in {{first_name}} never closes an italic', () => {
  assert.deepEqual(parseInline('_hi {{first_name}}_'), [{ kind: 'italic', children: [t('hi '), v('first_name')] }]);
  assert.deepEqual(parseInline('*{{1}}*'), [{ kind: 'bold', children: [v('1')] }]);
  assert.deepEqual(parseInline('{{ 1 }} and {{bad-token}}'), [v('1'), t(' and {{bad-token}}')]);
});

test('values fill variables; blanks stay as chips; labels mark per-contact fields', () => {
  assert.deepEqual(parseInline('Hi {{1}}, {{2}} {{3}}', { 1: 'Sid', 2: '  ', 3: { label: 'Contact name' } }), [
    t('Hi '), v('1', { text: 'Sid' }), t(', '), v('2'), t(' '), v('3', { label: 'Contact name' }),
  ]);
});

test('empty or missing components never throw', () => {
  for (const c of [null, undefined, {}, { body: null, header: null, buttons: null }]) {
    const m = previewModel(c);
    assert.equal(m.type, 'STANDARD');
    assert.equal(m.bodyEmpty, true);
    assert.deepEqual(m.buttons, []);
    assert.equal(m.header, null);
  }
});

test('standard template: header, body, footer and buttons in stored order', () => {
  const m = previewModel({
    type: 'STANDARD',
    header: { format: 'TEXT', text: 'Invoice {{1}}' },
    body: { text: 'Due today', examples: [] },
    footer: { text: ' Billing team ' },
    buttons: [{ type: 'URL', text: 'Pay now', url: 'https://x' }, { type: 'QUICK_REPLY', text: 'Contact us' }],
  }, { values: { header: { 1: '#42' } } });
  assert.deepEqual(m.header, { kind: 'text', inline: [t('Invoice '), v('1', { text: '#42' })], empty: false });
  assert.equal(m.footer, 'Billing team');
  assert.deepEqual(m.buttons.map((b) => [b.kind, b.label]), [['link', 'Pay now'], ['reply', 'Contact us']]);
});

test('button labels: copy code is fixed, blanks get a fallback (or a placeholder in the builder)', () => {
  const buttons = [{ type: 'COPY_CODE', example: 'SAVE' }, { type: 'PHONE_NUMBER', text: ' ' }, { type: 'WHATEVER' }];
  assert.deepEqual(previewModel({ buttons }).buttons, [
    { kind: 'copy', label: 'Copy offer code', empty: false },
    { kind: 'phone', label: 'Call', empty: false },
    { kind: 'reply', label: 'Button', empty: false },
  ]);
  assert.deepEqual(previewModel({ buttons: [{ type: 'URL', text: '' }] }, { draft: true }).buttons, [{ kind: 'link', label: 'Button text', empty: true }]);
});

test('more than three buttons collapse to two and "See all options"', () => {
  const b = (label) => ({ kind: 'reply', label, empty: false });
  assert.equal(visibleButtons([b(1), b(2), b(3)]).length, 3);
  assert.deepEqual(visibleButtons([b(1), b(2), b(3), b(4)]).map((x) => x.label), [1, 2, 'See all options']);
});

test('media headers use a viewable sample or sent URL, never an upload handle', () => {
  assert.deepEqual(previewModel({ header: { format: 'IMAGE', example: '4::aW1hZ2U=' } }).header, { kind: 'media', format: 'IMAGE', url: undefined, name: undefined });
  samplePreviews.set('4::picked', 'blob:picked');
  assert.equal(previewModel({ header: { format: 'IMAGE', example: '4::picked' } }).header.url, 'blob:picked');
  assert.equal(previewModel({ header: { format: 'IMAGE', example: 'https://cdn/x.jpg' } }).header.url, 'https://cdn/x.jpg');
  assert.equal(previewModel({ header: { format: 'IMAGE', example: 'https://cdn/x.jpg' } }, { values: { media: { url: ' https://me/y.png ' } } }).header.url, 'https://me/y.png');
  assert.equal(previewModel({ header: { format: 'IMAGE' } }, { values: { media: { url: 'javascript:alert(1)' } } }).header.url, undefined);
  assert.equal(previewModel({ header: { format: 'IMAGE', example: 'https://cdn/x.jpg' } }, { values: { media: { url: 'blob:http://app/1' } } }).header.url, 'blob:http://app/1');
  assert.equal(previewModel({ header: { format: 'DOCUMENT' } }, { values: { media: { name: 'bill.pdf' } } }).header.name, 'bill.pdf');
  assert.equal(previewModel({ header: { format: 'HOLOGRAM' } }).header, null);
  assert.equal(previewModel({ header: { format: 'TEXT', text: '' } }).header.empty, true);
});

test('authentication: Meta wording, sample code, expiry and the OTP button', () => {
  const m = previewModel({ type: 'AUTHENTICATION', authentication: { otp_type: 'ONE_TAP', autofill_text: '', add_security_recommendation: true, code_expiration_minutes: 1 } });
  assert.deepEqual(m.body[0], { kind: 'bold', children: [v('1', { text: '123456' })] });
  assert.match(m.body[1].text, /do not share this code/);
  assert.equal(m.footer, 'This code expires in 1 minute.');
  assert.deepEqual(m.buttons, [{ kind: 'copy', label: 'Autofill', empty: false }]);
  assert.equal(previewModel({ type: 'AUTHENTICATION' }).buttons[0].label, 'Copy code');
  assert.equal(previewModel({ type: 'AUTHENTICATION', authentication: { code_expiration_minutes: 10 } }).footer, 'This code expires in 10 minutes.');
});

test('fixed-button types, product headers and notes', () => {
  assert.deepEqual(previewModel({ type: 'CATALOG' }).buttons, [{ kind: 'catalog', label: 'View catalog', empty: false }]);
  assert.deepEqual(previewModel({ type: 'SPM' }).header, { kind: 'media', format: 'PRODUCT' });
  assert.equal(previewModel({ type: 'MPM', header: { format: 'TEXT', text: 'Picks' } }).header.kind, 'text');
  assert.ok(previewModel({ type: 'MPM' }).note);
  assert.equal(previewModel({ type: 'CALL_PERMISSION_REQUEST' }).callPermission, true);
});

test('carousel cards and limited-time offers', () => {
  const m = previewModel({
    type: 'CAROUSEL',
    body: { text: 'Pick one', examples: [] },
    carousel: [
      { header: { format: 'IMAGE', example: null }, body: { text: 'Card *one*', examples: [] }, buttons: [{ type: 'QUICK_REPLY', text: 'Buy' }] },
      { header: { format: 'PRODUCT' }, body: null, buttons: [] },
    ],
  });
  assert.equal(m.cards.length, 2);
  assert.deepEqual(m.cards[0].body, [t('Card '), { kind: 'bold', children: [t('one')] }]);
  assert.equal(m.cards[1].product, true);
  assert.equal(m.cards[1].body, null);
  assert.deepEqual(previewModel({ type: 'STANDARD', carousel: [{}] }).cards, []);

  assert.deepEqual(previewModel({ type: 'LIMITED_TIME_OFFER', limited_time_offer: { text: '', has_expiration: false } }).offer, { text: 'Expiring offer!', empty: true, expires: false });
});

test('templates synced with parts we do not model say so', () => {
  assert.equal(previewModel({ unsupported: [{ type: 'X' }] }).partial, true);
  assert.equal(previewModel({ unsupported: [] }).partial, false);
});

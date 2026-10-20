import assert from 'node:assert/strict';
import { test } from 'node:test';
import { connectInboxLive, inboxSocketUrl } from '../src/lib/inbox-live.ts';

function browser(t) {
  const window = Object.assign(new EventTarget(), { location: { href: 'https://openping.test/dashboard/inbox' } });
  const document = Object.assign(new EventTarget(), { hidden: false });
  const navigator = { onLine: true };
  class Socket {
    static instances = [];
    sent = [];
    closed = false;
    constructor(url) { this.url = url; Socket.instances.push(this); }
    send(data) { this.sent.push(data); }
    close() { this.closed = true; this.onclose?.({ code: 1000 }); }
    message(data) { this.onmessage?.({ data: JSON.stringify(data) }); }
  }
  const restore = [];
  t.after(() => { t.stopInbox?.(); restore.forEach((reset) => reset()); });
  for (const [key, value] of Object.entries({ window, document, navigator, WebSocket: Socket })) {
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, value });
    restore.push(() => descriptor ? Object.defineProperty(globalThis, key, descriptor) : delete globalThis[key]);
  }
  t.mock.timers.enable({ apis: ['setTimeout'] });
  return { window, document, navigator, Socket };
}

test('socket URLs retain API prefixes and use encrypted sockets for HTTPS', () => {
  assert.equal(inboxSocketUrl('/api', 'https://openping.test/inbox'), 'wss://openping.test/api/inbox/live');
  assert.equal(inboxSocketUrl('https://api.test/', 'https://openping.test'), 'wss://api.test/inbox/live');
  assert.equal(inboxSocketUrl('/api', 'http://localhost:3000'), 'ws://localhost:3000/api/inbox/live');
});

test('ready, scoped invalidations, resync and heartbeat drive live reconciliation', (t) => {
  const { Socket } = browser(t);
  let changes = 0;
  const states = [];
  const stop = connectInboxLive('/api', () => changes++, (state) => states.push(state));
  t.stopInbox = stop;
  const socket = Socket.instances[0];
  socket.message({ type: 'ready' });
  socket.message({ type: 'inbox.changed' });
  socket.message({ type: 'resync' });
  socket.message({ type: 'ping' });
  assert.equal(changes, 3);
  assert.equal(states.at(-1), 'live');
  assert.deepEqual(socket.sent, ['{"type":"pong"}']);
});

test('disconnect reconnects and ready catches up; cleanup prevents new connections', (t) => {
  const { Socket } = browser(t);
  let changes = 0;
  const states = [];
  const stop = connectInboxLive('/api', () => changes++, (state) => states.push(state));
  Socket.instances[0].message({ type: 'ready' });
  Socket.instances[0].close();
  assert.equal(states.at(-1), 'reconnecting');
  t.mock.timers.tick(1500);
  assert.equal(Socket.instances.length, 2);
  Socket.instances[1].message({ type: 'ready' });
  assert.equal(changes, 2);
  stop();
  t.mock.timers.tick(60000);
  assert.equal(Socket.instances.length, 2);
  assert.equal(Socket.instances[1].closed, true);
});

test('hidden/offline tabs disconnect and reconcile when visible/online again', (t) => {
  const { Socket, document, window, navigator } = browser(t);
  const states = [];
  const stop = connectInboxLive('/api', () => {}, (state) => states.push(state));
  t.stopInbox = stop;
  document.hidden = true;
  document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(Socket.instances[0].closed, true);
  assert.equal(states.at(-1), 'offline');
  t.mock.timers.tick(60000);
  assert.equal(Socket.instances.length, 1);
  document.hidden = false;
  navigator.onLine = false;
  document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(Socket.instances.length, 1);
  navigator.onLine = true;
  window.dispatchEvent(new Event('online'));
  assert.equal(Socket.instances.length, 2);
});

test('silent broken connections time out and reconnect', (t) => {
  const { Socket } = browser(t);
  const stop = connectInboxLive('/api', () => {}, () => {});
  t.stopInbox = stop;
  Socket.instances[0].message({ type: 'ready' });
  t.mock.timers.tick(45000);
  assert.equal(Socket.instances[0].closed, true);
  t.mock.timers.tick(1500);
  assert.equal(Socket.instances.length, 2);
});

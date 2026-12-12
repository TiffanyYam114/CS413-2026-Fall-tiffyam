// Headless Chrome/Edge check using Node's built-in WebSocket, without packages.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {setTimeout as sleep} from 'node:timers/promises';
import {StorageAdapter} from '../web/storage-adapter.mjs';

const base = process.env.STUDIO_TEST_URL;
const browser = spawn(process.env.STUDIO_BROWSER, [
  '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=0', `--user-data-dir=${process.env.STUDIO_BROWSER_PROFILE}`, 'about:blank',
], {stdio: 'ignore', windowsHide: true});
let socket;
const pending = new Map();
let nextId = 0;
const exceptions = [];

async function until(callback, message, timeout = 15000) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try { const value = await callback(); if (value) return value; }
    catch (error) { lastError = error; }
    await sleep(60);
  }
  throw new Error(`${message}${lastError ? ': ' + lastError.message : ''}`);
}

function call(method, params = {}) {
  const id = ++nextId;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timed out: ${method}`)); }, 15000);
    pending.set(id, {resolve, reject, timer});
    socket.send(JSON.stringify({id, method, params}));
  });
}

async function evaluate(expression) {
  const result = await call('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
  if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
  return result.result.value;
}

const value = id => evaluate(`document.getElementById(${JSON.stringify(id)}).value`);
const text = id => evaluate(`document.getElementById(${JSON.stringify(id)}).textContent`);
async function fill(id, input) {
  await evaluate(`(() => { const el = document.getElementById(${JSON.stringify(id)}); el.value = ${JSON.stringify(input)}; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); })()`);
}
const click = id => evaluate(`document.getElementById(${JSON.stringify(id)}).click()`);
const submit = id => evaluate(`document.getElementById(${JSON.stringify(id)}).requestSubmit()`);
const waitText = (id, part) => until(async () => (await text(id)).includes(part), `Expected ${id} to contain ${part}`);
const ready = () => waitText('notice', 'Workspace ready');

try {
  const port = await until(async () => {
    const file = await readFile(join(process.env.STUDIO_BROWSER_PROFILE, 'DevToolsActivePort'), 'utf8');
    return file.split('\n')[0];
  }, 'Browser did not start');
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket = new WebSocket(targets.find(item => item.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, {once: true}); socket.addEventListener('error', reject, {once: true}); });
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.method === 'Runtime.exceptionThrown') exceptions.push(message.params.exceptionDetails);
    if (message.method === 'Page.javascriptDialogOpening') void call('Page.handleJavaScriptDialog', {accept: true});
    const item = pending.get(message.id);
    if (item) {
      clearTimeout(item.timer); pending.delete(message.id);
      if (message.error) item.reject(new Error(message.error.message)); else item.resolve(message.result);
    }
  });
  await call('Page.enable'); await call('Runtime.enable');
  await call('Emulation.setDeviceMetricsOverride', {width: 1360, height: 1600, deviceScaleFactor: 1, mobile: false});

  await call('Network.enable');
  await call('Page.navigate', {url: base + '/register'});
  await waitText('account-status', 'Sign in to access');
  await fill('register-username', 'browseruser');
  await fill('register-password', 'test-only browser river lanterns');
  await submit('register-form'); await waitText('auth-notice', 'Try signing in');
  assert.equal(await value('register-password'), '');
  async function login(password = 'test-only browser river lanterns') {
    await fill('login-username', 'browseruser'); await fill('login-password', password);
    await submit('login-form'); await waitText('auth-notice', 'Signed in.'); await ready();
    assert.equal(await value('login-password'), '');
  }
  await login();
  await fill('program-name', 'Browser program'); await fill('program-source', '40 + 2');
  await submit('program-form'); await waitText('notice', 'Program saved.');
  await call('Page.reload'); await ready();
  const programId = await evaluate("Array.from(document.getElementById('program-list').options).find(item => item.text === 'Browser program').value");
  await fill('program-list', programId); await click('program-open'); await waitText('notice', 'Program loaded');
  assert.equal(await value('program-source'), '40 + 2');

  // A real server 401, without navigation, must preserve all three drafts.
  await fill('collection-name', 'Browser checks'); await submit('collection-form'); await waitText('notice', 'Collection saved.');
  await fill('case-name', 'unfinished case'); await fill('case-source', 'unfinished case source');
  await fill('collection-description', 'unfinished collection description');
  await fill('program-source', '41 + 1');
  await call('Network.clearBrowserCookies');
  await submit('program-form'); await waitText('account-status', 'Sign in to access');
  assert.equal(await value('program-source'), '41 + 1');
  assert.equal(await value('case-source'), 'unfinished case source');
  assert.equal(await value('collection-description'), 'unfinished collection description');
  await login();
  assert.equal(await value('program-source'), '41 + 1');
  assert.equal(await value('case-source'), 'unfinished case source');
  assert.equal(await value('collection-description'), 'unfinished collection description');
  await submit('program-form'); await waitText('notice', 'Program saved.');

  // Stale revision from a second real request in the same browser context.
  await evaluate(`(async () => {
    const {AuthAdapter} = await import('/studio/auth-adapter.mjs');
    const {StorageAdapter} = await import('/studio/storage-adapter.mjs');
    const auth = new AuthAdapter(); const storage = new StorageAdapter(undefined, '/api/v1', auth);
    const saved = await storage.getProgram(${JSON.stringify(programId)});
    await storage.saveProgram(saved.record.id, {name: saved.record.name, source:'42'}, saved.etag);
  })()`);
  await fill('program-source', 'unfinished program source'); await submit('program-form');
  // The second adapter refreshed the shared session's CSRF context. The UI
  // reports 403 and waits for an explicit retry with a refreshed token.
  await waitText('notice', 'Request verification failed');
  await submit('program-form');
  await until(() => evaluate("!document.getElementById('program-conflict').hidden"), 'Missing conflict');
  assert.equal(await value('program-source'), 'unfinished program source');
  await click('program-reload'); await waitText('notice', 'Program loaded');
  assert.equal(await value('program-source'), '42');

  for (const [name, source, kind, expected] of [
    ['value case', '40 + 2', 'value', '42'],
    ['syntax case', '(', 'syntax', ''],
    ['type case', '1 + true', 'type', ''],
  ]) {
    await click('case-new'); await fill('case-name', name); await fill('case-source', source);
    await fill('case-kind', kind); await fill('case-value', expected);
    await submit('case-form'); await waitText('notice', 'Case saved.');
  }
  await click('run-collection'); await waitText('run-status', '3 passed, 0 failed');
  assert.equal(await evaluate("document.querySelectorAll('#results-body .passed').length"), 3);
  assert.match(await evaluate("document.querySelector('#results-body pre').textContent"), /Case ID:.*\n\n40 \+ 2/);
  await fill('case-source', 'draft retained after run');
  await click('logout'); await waitText('account-status', 'Sign in to access');
  assert.equal(await value('case-source'), 'draft retained after run');
  await login();
  assert.equal(await value('case-source'), 'draft retained after run');
  await fill('current-password', 'test-only browser river lanterns');
  await fill('new-password', 'test-only browser silver sunrise');
  await submit('password-form'); await waitText('auth-notice', 'Password changed.');
  assert.equal(await value('current-password'), ''); assert.equal(await value('new-password'), '');
  await click('logout'); await waitText('account-status', 'Sign in to access');
  await login('test-only browser silver sunrise');
  await call('Emulation.setDeviceMetricsOverride', {width:390, height:844, deviceScaleFactor:1, mobile:true});
  assert.equal(await evaluate('document.documentElement.scrollWidth <= window.innerWidth'), true);
  assert.equal(await evaluate('localStorage.length + sessionStorage.length'), 0);
  assert.equal(await evaluate("document.cookie.includes('lambda_session')"), false);
  assert.equal(exceptions.length, 0, JSON.stringify(exceptions));
  console.log('Browser PASS: registration, login, save/reload, real 401 with three retained drafts, reauthentication, stale conflict, real value/syntax/type results, logout, password change, mobile layout.');
} finally {
  if (socket?.readyState === WebSocket.OPEN) {
    try { socket.send(JSON.stringify({id: ++nextId, method: 'Browser.close'})); } catch {}
    socket.close();
  }
  for (const item of pending.values()) clearTimeout(item.timer);
  await Promise.race([new Promise(resolve => browser.once('exit', resolve)), sleep(1500)]);
  if (browser.exitCode === null) browser.kill();
}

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
  await call('Page.navigate', {url: base}); await ready();

  await fill('program-name', 'Browser program'); await fill('program-source', '40 + 2');
  await submit('program-form'); await waitText('notice', 'Program saved.');
  await call('Page.reload'); await ready();
  const programId = await evaluate("Array.from(document.getElementById('program-list').options).find(item => item.text === 'Browser program').value");
  await fill('program-list', programId); await click('program-open'); await waitText('notice', 'Program loaded');
  assert.equal(await value('program-source'), '40 + 2');

  const storage = new StorageAdapter((url, options) => fetch(new URL(url, base), options));
  const saved = await storage.getProgram(programId);
  await storage.saveProgram(programId, {name: 'Browser program', source: '41 + 1'}, saved.etag);
  await fill('program-source', 'my unfinished source'); await waitText('program-state', 'Unsaved edits');
  await submit('program-form');
  await until(() => evaluate("!document.getElementById('program-conflict').hidden"), 'Conflict was not shown');
  assert.equal(await value('program-source'), 'my unfinished source');
  await click('program-reload'); await waitText('notice', 'Program loaded');
  assert.equal(await value('program-source'), '41 + 1');

  await fill('collection-name', 'Browser checks'); await submit('collection-form'); await waitText('notice', 'Collection saved.');
  await fill('case-name', 'value case'); await fill('case-source', '40 + 2'); await fill('case-value', '42');
  await submit('case-form'); await waitText('notice', 'Case saved.');
  await click('case-new');
  await fill('case-name', 'syntax case'); await fill('case-source', '('); await fill('case-kind', 'syntax');
  await submit('case-form'); await waitText('notice', 'Case saved.');
  await click('case-new');
  await fill('case-name', 'intentional mismatch'); await fill('case-source', '1');
  await fill('case-kind', 'value'); await fill('case-value', '999');
  await submit('case-form'); await waitText('notice', 'Case saved.');
  await click('case-new');
  await fill('case-name', 'continues after mismatch'); await fill('case-source', '2'); await fill('case-value', '2');
  await submit('case-form'); await waitText('notice', 'Case saved.');
  await click('collection-reload'); await waitText('notice', 'Collection loaded');
  assert.equal(await evaluate("document.getElementById('case-list').options.length"), 5);
  const firstCaseId = await evaluate("document.getElementById('case-list').options[1].value");
  await fill('case-list', firstCaseId); await click('case-open');
  await click('run-collection');
  await fill('case-source', '999'); await fill('case-value', '999');
  await waitText('run-status', '3 passed, 1 failed');
  assert.equal(await evaluate("document.querySelectorAll('#results-body .passed').length"), 3);
  assert.equal(await evaluate("document.querySelectorAll('#results-body .failed').length"), 1);
  assert.equal(await evaluate("document.querySelector('#results-body tr:last-child .passed').textContent"), 'PASS');
  assert.equal(await value('case-source'), '999');
  await waitText('case-state', 'Unsaved case edits');
  assert.match(await evaluate("document.querySelector('#results-body pre').textContent"), /40 \+ 2/);
  assert.equal(await evaluate("document.querySelector('#results-body tr td:nth-child(2)').textContent"), '"42"');
  if (process.env.STUDIO_SCREENSHOT) {
    const screenshot = await call('Page.captureScreenshot', {format: 'png', captureBeyondViewport: true});
    await writeFile(process.env.STUDIO_SCREENSHOT, Buffer.from(screenshot.data, 'base64'));
  }

  // A narrow viewport must retain all controls without page-level overflow.
  await call('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
  assert.equal(await evaluate('document.documentElement.scrollWidth <= window.innerWidth'), true);
  await call('Emulation.setDeviceMetricsOverride', {width: 1360, height: 1600, deviceScaleFactor: 1, mobile: false});

  await click('collection-reload'); await waitText('notice', 'Collection loaded');
  await fill('case-list', firstCaseId); await click('case-open');
  await fill('case-source', '41 + 1'); await submit('case-form'); await waitText('notice', 'Case saved.');
  assert.equal(await value('case-list'), firstCaseId);
  await click('case-delete'); await waitText('notice', 'Case deleted.');
  assert.equal(await evaluate("document.getElementById('case-list').options.length"), 4);
  assert.equal(exceptions.length, 0, JSON.stringify(exceptions));
  console.log('Browser check passed: save/reload, unsaved edits, stale conflict/reload, case CRUD, real LAMBDA3 success/error results.');
} finally {
  if (socket?.readyState === WebSocket.OPEN) {
    try { socket.send(JSON.stringify({id: ++nextId, method: 'Browser.close'})); } catch {}
    socket.close();
  }
  for (const item of pending.values()) clearTimeout(item.timer);
  await Promise.race([new Promise(resolve => browser.once('exit', resolve)), sleep(1500)]);
  if (browser.exitCode === null) browser.kill();
}

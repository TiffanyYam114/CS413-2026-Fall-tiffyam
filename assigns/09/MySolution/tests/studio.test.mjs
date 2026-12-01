import test from 'node:test';
import assert from 'node:assert/strict';
import {StorageAdapter} from '../web/storage-adapter.mjs';
import {ExecutionClient, matches, runCollection} from '../web/execution-client.mjs';
import {EditorState} from '../web/editor-state.mjs';
import {ClientError, requestJSON} from '../web/transport.mjs';

const response = (data, status = 200, etag = '"1"') => new Response(JSON.stringify(data), {status, headers: {'Content-Type': 'application/json', ETag: etag}});
const record = {id: 'p1', name: 'Saved', source: '40 + 2', description: '', revision: 1};

test('storage adapter follows cursors without changing page size', async () => {
  const calls = [];
  const adapter = new StorageAdapter(async url => {
    calls.push(url);
    return response(calls.length === 1 ? {items: [{id: 'a'}], next_cursor: 'pageA'} : {items: [{id: 'b'}], next_cursor: null});
  });
  assert.deepEqual(await adapter.listPrograms(), [{id: 'a'}, {id: 'b'}]);
  assert.deepEqual(calls, ['/api/v1/programs?limit=100', '/api/v1/programs?cursor=pageA']);
});

test('adapter sends exact conditional tags and isolates REST details', async () => {
  const calls = [];
  const adapter = new StorageAdapter(async (url, options) => {
    calls.push({url, ...options});
    return options.method === 'DELETE' ? new Response(null, {status: 204}) : response({program: record});
  });
  const result = await adapter.saveProgram('p1', {name: 'Saved', source: '1'}, '"7"');
  assert.equal(result.etag, '"1"');
  assert.equal(calls[0].headers['If-Match'], '"7"');
  assert.equal(calls[0].method, 'PUT');
  assert.deepEqual(JSON.parse(calls[0].body), {name: 'Saved', source: '1'});
  await adapter.deleteProgram('p1', '"8"');
  assert.equal(calls[1].body, undefined);
  assert.equal(calls[1].headers['If-Match'], '"8"');
});

test('adapter exposes API conflicts without retrying or changing the tag', async () => {
  let calls = 0;
  const adapter = new StorageAdapter(async () => {
    calls++;
    return response({error: {code: 'revision_conflict', message: 'Reload.', current_revision: 3}}, 409, '"3"');
  });
  await assert.rejects(adapter.saveProgram('p1', {name: 'x', source: '1'}, '"1"'), error => {
    assert.equal(error.status, 409); assert.equal(error.code, 'revision_conflict'); assert.equal(error.currentRevision, 3);
    return true;
  });
  assert.equal(calls, 1);
});

test('transport reports network failures, invalid JSON, HTTP errors, and timeouts', async () => {
  await assert.rejects(requestJSON(async () => { throw new TypeError('offline'); }, '/'), {code: 'network_error'});
  await assert.rejects(requestJSON(async () => new Response('<html>error</html>'), '/'), {code: 'invalid_response'});
  await assert.rejects(requestJSON(async () => response({error: {code: 'service_unavailable', message: 'Start service.'}}, 502), '/'), {code: 'service_unavailable'});
  const never = (url, {signal}) => new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(new Error('aborted'))));
  await assert.rejects(requestJSON(never, '/', {}, 5), {code: 'transport_timeout'});
});

test('adapter rejects incomplete records and malformed lists', async () => {
  await assert.rejects(new StorageAdapter(async () => response({})).getProgram('p1'), {code: 'invalid_response'});
  await assert.rejects(new StorageAdapter(async () => response({items: {}})).listPrograms(), {code: 'invalid_response'});
});

test('execution client maps real syntax and type-check categories', async () => {
  for (const [code, category, expected] of [[-32010, 'syntax', 'syntax'], [-32011, 'typecheck', 'type']]) {
    const client = new ExecutionClient(async (url, options) => {
      const payload = JSON.parse(options.body);
      assert.equal(url, '/rpc'); assert.equal(payload.method, 'lambda.interpret');
      return response({jsonrpc: '2.0', id: payload.id, error: {code, message: 'Language error', data: {category}}});
    });
    assert.deepEqual(await client.interpret('bad'), {kind: 'error', category: expected});
  }
});

test('timeouts and internal RPC errors cannot pass as expected language errors', async () => {
  for (const [code, category] of [[-32012, 'timeout'], [-32603, 'internal'], [-32603, 'syntax']]) {
    const client = new ExecutionClient(async (url, options) => response({jsonrpc: '2.0', id: JSON.parse(options.body).id, error: {code, message: 'Failed', data: {category}}}));
    await assert.rejects(client.interpret('x'), ClientError);
  }
});

test('execution client rejects wrong IDs and unformatted results', async () => {
  const wrongId = new ExecutionClient(async () => response({jsonrpc: '2.0', id: 999, result: {value: '42'}}));
  await assert.rejects(wrongId.interpret('1'), {code: 'invalid_response'});
  const wrongValue = new ExecutionClient(async (url, options) => response({jsonrpc: '2.0', id: JSON.parse(options.body).id, result: {value: 42}}));
  await assert.rejects(wrongValue.interpret('1'), {code: 'invalid_response'});
});

test('value comparison is exact and failures never match error expectations', () => {
  assert.equal(matches({kind: 'value', value: '42'}, {kind: 'value', value: '42'}), true);
  assert.equal(matches({kind: 'value', value: '42'}, {kind: 'value', value: '42 '}), false);
  assert.equal(matches({kind: 'error', category: 'syntax'}, {kind: 'failure', message: 'offline'}), false);
  assert.equal(matches({kind: 'error', category: 'type'}, {kind: 'error', category: 'syntax'}), false);
});

test('collection run keeps original IDs, sources, and expectations while edits occur', async () => {
  const collection = {id: 'c1', name: 'Original collection', revision: 4, cases: [
    {id: 'a', name: 'first', source: '1', expected: {kind: 'value', value: '1'}},
    {id: 'b', name: 'second', source: '2', expected: {kind: 'value', value: '2'}},
  ]};
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  const calls = [];
  const execution = {async interpret(source) { calls.push(source); if (calls.length === 1) await wait; return {kind: 'value', value: source}; }};
  const pending = runCollection(collection, execution);
  collection.name = 'Renamed'; collection.revision = 5;
  collection.cases[0].id = 'changed'; collection.cases[1].source = '99';
  collection.cases[1].expected.value = '99';
  release();
  const results = await pending;
  assert.deepEqual(calls, ['1', '2']);
  assert.deepEqual(results.map(item => item.caseId), ['a', 'b']);
  assert.ok(results.every(item => item.passed && item.revision === 4 && item.collectionName === 'Original collection'));
  assert.equal(results[1].expected.value, '2');
});

test('one execution failure does not stop later cases', async () => {
  const collection = {id: 'c', name: 'Checks', revision: 1, cases: ['a', 'b'].map(id => ({id, name: id, source: id, expected: {kind: 'value', value: id}}))};
  const results = await runCollection(collection, {async interpret(source) {
    if (source === 'a') throw new Error('offline'); return {kind: 'value', value: source};
  }});
  assert.deepEqual(results.map(item => item.passed), [false, true]);
});

test('editor tracks unsaved edits and retains them until an explicit reload', () => {
  const editor = new EditorState('program');
  editor.load({record, etag: '"1"'});
  assert.equal(editor.dirty, false);
  editor.draft.source = 'mine'; editor.conflict = true;
  assert.equal(editor.dirty, true); assert.equal(editor.etag, '"1"');
  editor.load({record: {...record, source: 'server', revision: 2}, etag: '"2"'});
  assert.equal(editor.dirty, false); assert.equal(editor.conflict, false); assert.equal(editor.draft.source, 'server');
});

test('saving metadata preserves an unfinished case; saving a case preserves metadata edits', () => {
  const editor = new EditorState('collection');
  const collection = {id: 'c', name: 'Checks', description: '', revision: 1, cases: []};
  editor.load({record: collection, etag: '"1"'});
  editor.caseDraft.source = 'unfinished';
  editor.acceptMetadata({record: {...collection, revision: 2}, etag: '"2"'});
  assert.equal(editor.caseDraft.source, 'unfinished'); assert.equal(editor.caseDirty, true);
  editor.draft.name = 'unsaved title';
  editor.acceptCases({record: {...collection, revision: 3}, etag: '"3"'});
  assert.equal(editor.draft.name, 'unsaved title'); assert.equal(editor.metadataDirty, true);
});

const studioURL = process.env.STUDIO_TEST_URL;
const live = studioURL ? test : test.skip;
const liveFetch = (url, options) => fetch(new URL(url, studioURL), options);

live('live studio serves HTML and JavaScript assets', async () => {
  const page = await liveFetch('/');
  assert.equal(page.status, 200);
  assert.match(await page.text(), /Temporary storage/);
  for (const file of ['app.mjs', 'storage-adapter.mjs', 'execution-client.mjs', 'editor-state.mjs', 'styles.css']) {
    const asset = await liveFetch('/web/' + file);
    assert.equal(asset.status, 200);
    if (file.endsWith('.mjs')) assert.match(asset.headers.get('Content-Type'), /javascript/);
  }
});

live('live save/reload and stale-save recovery preserve the newer server copy', async () => {
  const firstClient = new StorageAdapter(liveFetch);
  const secondClient = new StorageAdapter(liveFetch);
  const saved = await firstClient.saveProgram(null, {name: 'Integration program', source: '40 + 2'});
  const editor = new EditorState('program'); editor.load(saved);
  assert.equal((await secondClient.getProgram(saved.record.id)).record.source, '40 + 2');
  assert.ok((await secondClient.listPrograms()).some(item => item.id === saved.record.id));
  await secondClient.saveProgram(saved.record.id, {name: 'Integration program', source: '41 + 1'}, saved.etag);
  editor.draft.source = 'my unsaved edit';
  await assert.rejects(firstClient.saveProgram(saved.record.id, editor.draft, editor.etag), {code: 'revision_conflict'});
  assert.equal(editor.draft.source, 'my unsaved edit');
  editor.load(await firstClient.getProgram(saved.record.id));
  assert.equal(editor.draft.source, '41 + 1');
  await firstClient.deleteProgram(saved.record.id, editor.etag);
});

live('live collection CRUD and execution use the real LAMBDA3 service', async () => {
  const storage = new StorageAdapter(liveFetch);
  let saved = await storage.saveCollection(null, {name: 'Integration checks'});
  for (const [name, source, expected] of [
    ['success', '40 + 2', {kind: 'value', value: '42'}],
    ['syntax', '(', {kind: 'error', category: 'syntax'}],
    ['type', '1 + true', {kind: 'error', category: 'type'}],
    ['intentional failure', '1', {kind: 'value', value: '999'}],
    ['continues after failure', '2', {kind: 'value', value: '2'}],
  ]) saved = await storage.addCase(saved.record.id, {name, source, expected}, saved.etag);
  const reloaded = await new StorageAdapter(liveFetch).getCollection(saved.record.id);
  const results = await runCollection(reloaded.record, new ExecutionClient(liveFetch));
  assert.deepEqual(results.map(item => item.passed), [true, true, true, false, true]);
  assert.deepEqual(results.map(item => item.caseId), reloaded.record.cases.map(item => item.id));
  assert.deepEqual(results.map(item => item.source), ['40 + 2', '(', '1 + true', '1', '2']);
  const firstCase = saved.record.cases[0];
  saved = await storage.updateCase(saved.record.id, firstCase.id, {name: 'edited', source: '42', expected: {kind: 'value', value: '42'}}, saved.etag);
  assert.equal(saved.record.cases[0].id, firstCase.id);
  saved = await storage.deleteCase(saved.record.id, firstCase.id, saved.etag);
  assert.equal(saved.record.cases.length, 4);
  await storage.deleteCollection(saved.record.id, saved.etag);
});

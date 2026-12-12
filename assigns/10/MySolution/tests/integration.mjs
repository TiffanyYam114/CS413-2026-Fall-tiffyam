import assert from 'node:assert/strict';
import {AuthAdapter} from '../web/auth-adapter.mjs';
import {StorageAdapter} from '../web/storage-adapter.mjs';
import {ExecutionClient, runCollection} from '../web/execution-client.mjs';
import {EditorState} from '../web/editor-state.mjs';

const base = process.env.STUDIO_TEST_URL;
// Test-only cookie jar: Node has no browser cookie handling. Production uses
// credentials:same-origin and never reads or constructs Cookie headers.
function client() {
  const cookies = new Map();
  const fetcher = async (url, options = {}) => {
    const headers = {...options.headers, Origin: base,
      Cookie: [...cookies].map(([k,v]) => `${k}=${v}`).join('; ')};
    const response = await fetch(new URL(url, base), {...options, headers});
    for (const cookie of response.headers.getSetCookie()) {
      const [key, value] = cookie.split(';')[0].split('=');
      if (value) cookies.set(key, value); else cookies.delete(key);
    }
    return response;
  };
  const auth = new AuthAdapter(fetcher);
  return {auth, fetcher, storage: new StorageAdapter(fetcher, '/api/v1', auth)};
}
const {auth, fetcher, storage} = client();
const password = 'test-only river violet lanterns';
await auth.register('integration', password);
await assert.rejects(auth.login('integration', 'incorrect credential'), {status: 401});
await auth.login('integration', password);
const saved = await storage.saveProgram(null, {name: 'Integration program', source: '40 + 2'});
const editor = new EditorState('program'); editor.load(saved);
assert.equal((await storage.getProgram(saved.record.id)).record.source, '40 + 2');
await storage.saveProgram(saved.record.id, {name: 'Integration program', source: '41 + 1'}, saved.etag);
editor.draft.source = 'unsaved source';
await assert.rejects(storage.saveProgram(saved.record.id, editor.draft, editor.etag), {code: 'revision_conflict'});
assert.equal(editor.draft.source, 'unsaved source');
await auth.logout();
await assert.rejects(storage.getProgram(saved.record.id), {status: 401});
assert.equal(editor.draft.source, 'unsaved source');
await auth.login('integration', password);
editor.load(await storage.getProgram(saved.record.id));
let collection = await storage.saveCollection(null, {name: 'Real LAMBDA3 checks'});
for (const [name, source, expected] of [
  ['value', '40 + 2', {kind: 'value', value: '42'}],
  ['syntax', '(', {kind: 'error', category: 'syntax'}],
  ['type', '1 + true', {kind: 'error', category: 'type'}],
]) collection = await storage.addCase(collection.record.id, {name, source, expected}, collection.etag);
const results = await runCollection(collection.record, new ExecutionClient(fetcher));
assert.deepEqual(results.map(r => r.passed), [true, true, true]);
assert.deepEqual(results.map(r => r.caseId), collection.record.cases.map(c => c.id));
console.log('Real HTTP / Argon2id / SQLite / LAMBDA3:', results.map(r => `${r.name} PASS`).join(', '));
const other = client();
await other.auth.register('otheruser', password); await other.auth.login('otheruser', password);
assert.deepEqual(await other.storage.listPrograms(), []);
await assert.rejects(other.storage.getCollection(collection.record.id), {status: 404});
const first = collection.record.cases[0];
collection = await storage.updateCase(collection.record.id, first.id,
  {name: 'edited', source: '42', expected: {kind: 'value', value: '42'}}, collection.etag);
assert.equal(results[0].source, '40 + 2');
collection = await storage.deleteCase(collection.record.id, first.id, collection.etag);
await auth.changePassword(password, 'test-only silver forest sunrise');
await storage.deleteCollection(collection.record.id, collection.etag);
await storage.deleteProgram(editor.record.id, editor.etag);
console.log('Stale revisions, account isolation, reauthentication, password change, and CRUD: PASS');

import test from 'node:test';
import assert from 'node:assert/strict';
import {AuthAdapter} from '../web/auth-adapter.mjs';
import {StorageAdapter} from '../web/storage-adapter.mjs';

const reply = (data, status = 200) => new Response(JSON.stringify(data), {status});
test('auth bootstraps unsafe calls, rotates tokens, and uses browser cookies', async () => {
  const calls = [];
  const auth = new AuthAdapter(async (url, options) => {
    calls.push({url, ...options});
    if (url.endsWith('/csrf')) return reply({csrf_token:'anonymous', expires_in:900});
    if (url.endsWith('/login')) return reply({account:{id:'a',username:'alice'}, csrf_token:'bound', expires_in:900});
    return reply({});
  });
  await auth.login('alice','test-only password');
  await auth.request('/api/v1/programs', {method:'POST', headers:{'If-Match':'"3"'}});
  assert.equal(calls[1].headers['X-CSRF-Token'], 'anonymous');
  assert.equal(calls[2].headers['X-CSRF-Token'], 'bound');
  assert.equal(calls[2].headers['If-Match'], '"3"');
  assert.ok(calls.every(call => call.credentials === 'same-origin' && !call.headers?.Cookie));
});
test('401 resets auth and notifies once without replaying a write', async () => {
  let count = 0, notified = 0;
  const auth = new AuthAdapter(async () => { count++; return reply({error:{message:'Sign in.'}},401); }, () => notified++);
  auth.account = {id:'a'}; auth.token = 'bound'; auth.tokenUntil = Infinity;
  const storage = new StorageAdapter(undefined, '/api/v1', auth);
  await assert.rejects(storage.saveProgram(null, {name:'draft',source:'1'}), {status:401});
  assert.equal(auth.account,null); assert.equal(auth.token,null);
  assert.equal(count,1); assert.equal(notified,1);
});
test('403 is shown without retry; next explicit attempt refreshes CSRF', async () => {
  const calls = [];
  const auth = new AuthAdapter(async url => {
    calls.push(url);
    return url.endsWith('/csrf') ? reply({csrf_token:'fresh',expires_in:900}) : reply({error:{message:'CSRF failed.'}},403);
  });
  auth.token='old'; auth.tokenUntil=Infinity;
  await assert.rejects(auth.request('/write',{method:'DELETE'}),{status:403});
  assert.deepEqual(calls,['/write']);
  await assert.rejects(auth.request('/write',{method:'DELETE'}),{status:403});
  assert.deepEqual(calls,['/write','/api/v1/auth/csrf','/write']);
});
test('rate limits and network failures preserve signed-in status and never replay', async () => {
  for (const status of [429,503]) {
    let calls=0;
    const auth = new AuthAdapter(async () => { calls++; return reply({error:{message:'Try later.'}},status); });
    auth.account={id:'a'}; auth.token='bound'; auth.tokenUntil=Infinity;
    await assert.rejects(auth.request('/write',{method:'PUT'}),{status});
    assert.equal(auth.account.id,'a'); assert.equal(calls,1);
  }
});
test('expired CSRF refreshes before a mutation while safe reads need no token', async () => {
  const calls=[];
  const auth=new AuthAdapter(async url => { calls.push(url); return reply({csrf_token:'fresh',expires_in:900}); });
  await auth.request('/read');
  auth.token='expired'; auth.tokenUntil=0;
  await auth.request('/write',{method:'POST'});
  assert.deepEqual(calls,['/read','/api/v1/auth/csrf','/write']);
});

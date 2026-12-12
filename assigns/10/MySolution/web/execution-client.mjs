import {ClientError, requestJSON} from './transport.mjs';

export class ExecutionClient {
  constructor(fetcher = globalThis.fetch.bind(globalThis)) {
    this.fetcher = fetcher;
    this.nextId = 0;
  }

  async interpret(source) {
    const id = ++this.nextId;
    const {data} = await requestJSON(this.fetcher, '/rpc', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({jsonrpc: '2.0', method: 'lambda.interpret', params: {source}, id}),
    });
    if (data?.jsonrpc !== '2.0' || data.id !== id || ('result' in data) === ('error' in data)) {
      throw new ClientError('LAMBDA3 returned an invalid response.', {code: 'invalid_response'});
    }
    if (data.error) {
      const category = data.error.data?.category;
      if (data.error.code === -32010 && category === 'syntax') return {kind: 'error', category: 'syntax'};
      if (data.error.code === -32011 && category === 'typecheck') return {kind: 'error', category: 'type'};
      throw new ClientError(data.error.message || 'LAMBDA3 could not run this case.', {code: category || 'execution_error'});
    }
    if (typeof data.result?.value !== 'string') throw new ClientError('LAMBDA3 did not return a formatted value.', {code: 'invalid_response'});
    return {kind: 'value', value: data.result.value};
  }
}

export function matches(expected, actual) {
  if (expected.kind !== actual.kind) return false;
  return expected.kind === 'value' ? expected.value === actual.value : expected.category === actual.category;
}

export async function runCollection(collection, execution, onResult = () => {}) {
  // Capture everything before awaiting. Edits during a run cannot change results.
  const snapshot = structuredClone(collection);
  const results = [];
  for (const testCase of snapshot.cases) {
    let actual;
    try { actual = await execution.interpret(testCase.source); }
    catch (error) { actual = {kind: 'failure', message: error.message || 'Execution failed.'}; }
    const result = {
      collectionId: snapshot.id, collectionName: snapshot.name, revision: snapshot.revision,
      caseId: testCase.id, name: testCase.name, source: testCase.source,
      expected: testCase.expected, actual, passed: matches(testCase.expected, actual),
    };
    results.push(result);
    onResult(result);
  }
  return results;
}

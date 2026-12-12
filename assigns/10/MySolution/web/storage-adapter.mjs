// All REST URLs, body encoding, pagination, and conditional headers live here.
import {ClientError, requestJSON} from './transport.mjs';

export class StorageAdapter {
  constructor(fetcher = globalThis.fetch.bind(globalThis), base = '/api/v1', auth = null) {
    this.fetcher = fetcher;
    this.base = base;
    this.auth = auth;
  }

  async request(path, method = 'GET', body, etag) {
    const headers = {};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (etag !== undefined) headers['If-Match'] = etag;
    const send = this.auth ? this.auth.request.bind(this.auth) : (url, options) => requestJSON(this.fetcher, url, options);
    return send(this.base + path, {
      method, headers, ...(body === undefined ? {} : {body: JSON.stringify(body)}),
    });
  }

  async list(kind) {
    const items = [];
    let cursor = null;
    do {
      const query = cursor === null ? '?limit=100' : `?cursor=${encodeURIComponent(cursor)}`;
      const {data} = await this.request(`/${kind}${query}`);
      if (!Array.isArray(data?.items) || !(data.next_cursor === null || typeof data.next_cursor === 'string')) {
        throw new ClientError('The service returned an invalid list.', {code: 'invalid_response'});
      }
      items.push(...data.items);
      cursor = data.next_cursor;
    } while (cursor !== null);
    return items;
  }

  async record(kind, path, method, body, etag) {
    const {data, response} = await this.request(path, method, body, etag);
    const record = data?.[kind === 'programs' ? 'program' : 'collection'];
    const tag = response.headers.get('ETag');
    if (!record || !tag) throw new ClientError('The service returned an incomplete record.', {code: 'invalid_response'});
    return {record, etag: tag};
  }

  listPrograms() { return this.list('programs'); }
  listCollections() { return this.list('collections'); }
  getProgram(id) { return this.record('programs', `/programs/${encodeURIComponent(id)}`, 'GET'); }
  getCollection(id) { return this.record('collections', `/collections/${encodeURIComponent(id)}`, 'GET'); }
  saveProgram(id, body, etag) {
    return this.record('programs', id ? `/programs/${encodeURIComponent(id)}` : '/programs', id ? 'PUT' : 'POST', body, id ? etag : undefined);
  }
  saveCollection(id, body, etag) {
    return this.record('collections', id ? `/collections/${encodeURIComponent(id)}` : '/collections', id ? 'PUT' : 'POST', body, id ? etag : undefined);
  }
  deleteProgram(id, etag) { return this.request(`/programs/${encodeURIComponent(id)}`, 'DELETE', undefined, etag); }
  deleteCollection(id, etag) { return this.request(`/collections/${encodeURIComponent(id)}`, 'DELETE', undefined, etag); }
  addCase(id, body, etag) {
    return this.record('collections', `/collections/${encodeURIComponent(id)}/cases`, 'POST', body, etag);
  }
  updateCase(id, caseId, body, etag) {
    return this.record('collections', `/collections/${encodeURIComponent(id)}/cases/${encodeURIComponent(caseId)}`, 'PUT', body, etag);
  }
  deleteCase(id, caseId, etag) {
    return this.record('collections', `/collections/${encodeURIComponent(id)}/cases/${encodeURIComponent(caseId)}`, 'DELETE', undefined, etag);
  }
}

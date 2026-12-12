import {requestJSON} from './transport.mjs';

// Cookies are managed only by the browser. Tokens and account status live in
// memory; no passwords, session IDs, or drafts go into application storage.
export class AuthAdapter {
  constructor(fetcher = globalThis.fetch.bind(globalThis), onChange = () => {}) {
    this.fetcher = fetcher;
    this.onChange = onChange;
    this.account = null;
    this.token = null;
    this.tokenUntil = 0;
  }
  async bootstrap() {
    const {data} = await requestJSON(this.fetcher, '/api/v1/auth/csrf', {credentials: 'same-origin'});
    this.token = data.csrf_token;
    this.tokenUntil = Date.now() + Math.max(0, data.expires_in - 5) * 1000;
  }
  async request(url, options = {}) {
    try {
      const unsafe = !['GET', 'HEAD'].includes(options.method || 'GET');
      if (unsafe && (!this.token || Date.now() >= this.tokenUntil)) await this.bootstrap();
      return await requestJSON(this.fetcher, url, {
        ...options, credentials: 'same-origin',
        headers: {...options.headers, ...(unsafe ? {'X-CSRF-Token': this.token} : {})},
      });
    } catch (error) {
      if (error.status === 401) {
        this.account = null; this.token = null; this.onChange();
      }
      if (error.status === 403) { this.token = null; this.tokenUntil = 0; }
      // Never replay mutations: an error may require user review.
      throw error;
    }
  }
  async current() {
    try { this.account = (await this.request('/api/v1/auth/me')).data.account; }
    catch (error) { if (error.status !== 401) throw error; }
    this.onChange();
  }
  async submit(route, body, method = 'POST') {
    const {data} = await this.request('/api/v1/auth/' + route, {
      method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
    });
    if (data.account) {
      this.account = data.account; this.token = data.csrf_token;
      this.tokenUntil = Date.now() + Math.max(0, data.expires_in - 5) * 1000;
      this.onChange();
    }
    return data;
  }
  register(username, password) { return this.submit('register', {username, password}); }
  login(username, password) { return this.submit('login', {username, password}); }
  changePassword(current_password, new_password) {
    return this.submit('password', {current_password, new_password}, 'PUT');
  }
  async logout() {
    await this.request('/api/v1/auth/logout', {method: 'POST'});
    this.account = null; this.token = null; this.onChange();
  }
}

// Shared JSON transport. Callers never retry writes automatically.
export class ClientError extends Error {
  constructor(message, {status = 0, code = 'network_error', currentRevision = null} = {}) {
    super(message);
    this.name = 'ClientError';
    Object.assign(this, {status, code, currentRevision});
  }
}

export async function requestJSON(fetcher, url, options = {}, timeout = 10000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetcher(url, {...options, signal: controller.signal, cache: 'no-store'});
    if (response.status === 204 && response.ok) return {data: null, response};
    let data;
    try { data = await response.json(); }
    catch { throw new ClientError('The service returned an invalid JSON response.', {status: response.status, code: 'invalid_response'}); }
    if (!response.ok) {
      throw new ClientError(data?.error?.message || `Request failed (HTTP ${response.status}).`, {
        status: response.status, code: data?.error?.code || 'http_error',
        currentRevision: data?.error?.current_revision ?? null,
      });
    }
    return {data, response};
  } catch (error) {
    if (error instanceof ClientError) throw error;
    if (controller.signal.aborted) throw new ClientError('The request timed out. Reload before retrying a save.', {code: 'transport_timeout'});
    throw new ClientError('Cannot reach the studio server. Check that it is running. Reload before retrying a save.');
  } finally { clearTimeout(timer); }
}

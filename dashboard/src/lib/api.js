import { getApiUrl } from '../config';

const DEFAULT_TIMEOUT_MS = 30000;

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || `Request failed (${status})`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export async function apiFetch(path, options = {}) {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, signal, ...fetchOptions } = options;
  const controller = new AbortController();
  let timeoutId = null;
  let abortListener;
  if (signal) {
    abortListener = () => controller.abort(signal.reason);
    if (signal.aborted) controller.abort(signal.reason);
    else signal.addEventListener('abort', abortListener, { once: true });
  }
  if (timeoutMs > 0) timeoutId = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(getApiUrl(path), { ...fetchOptions, signal: controller.signal });
  } finally {
    if (timeoutId !== null) window.clearTimeout(timeoutId);
    if (signal && abortListener) signal.removeEventListener('abort', abortListener);
  }
}

export async function apiJson(path, options = {}) {
  const response = await apiFetch(path, options);
  const text = await response.text();
  let payload = null;
  try { payload = text ? JSON.parse(text) : null; } catch { /* server returned non-JSON text */ }
  if (!response.ok) {
    const detail = typeof payload?.detail === 'string'
      ? payload.detail
      : payload?.detail?.message || payload?.message || text || `Request failed (${response.status})`;
    throw new ApiError(response.status, detail);
  }
  return payload;
}

export async function apiText(path, options = {}) {
  const response = await apiFetch(path, options);
  const text = await response.text();
  if (!response.ok) {
    let detail = text;
    try {
      const payload = text ? JSON.parse(text) : null;
      detail = typeof payload?.detail === 'string'
        ? payload.detail
        : payload?.detail?.message || payload?.message || text;
    } catch { /* server returned non-JSON text */ }
    throw new ApiError(response.status, detail || `Request failed (${response.status})`);
  }
  return text;
}



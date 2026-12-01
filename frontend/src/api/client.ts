export const API = (import.meta.env.VITE_API_URL || '').trim().replace(/\/$/, '');

export async function req<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API + path, { ...options, credentials: 'include' });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new Error('Could not reach the backend. Check that the backend and its tunnel are running.');
  }
  const body = await response.json().catch(() => undefined);
  if (!response.ok) {
    if (response.status === 401 && path !== '/api/session') {
      window.dispatchEvent(new Event('studio-login'));
    }
    const detail = typeof body?.detail === 'string' ? body.detail : JSON.stringify(body?.detail);
    const error = new Error(detail || `Backend request failed (HTTP ${response.status}).`) as Error & { status: number };
    error.status = response.status;
    throw error;
  }
  if (body === undefined) {
    throw new Error('The backend returned a non-JSON API response. Check the configured backend URL.');
  }
  return body;
}

export const post = (path: string, body: unknown) =>
  req(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });


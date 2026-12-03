const key = 'civiclens.admin.session';
let config, refresh;
let failedLogins = 0, retryAfter = 0;
function session() {
  try {
    return JSON.parse(sessionStorage.getItem(key));
  } catch {
    return null;
  }
}
function clearSession() {
  sessionStorage.removeItem(key);
}
async function read(response) {
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (response.ok) return body;
  let message =
    body.detail ||
    body.msg ||
    body.error_description ||
    body.message ||
    'Request failed. Please try again.';
  if (Array.isArray(message)) message = message.map((e) => e.msg).join('. ');
  throw Object.assign(new Error(message), { status: response.status });
}
async function authConfig() {
  if (!config) config = await read(await fetch('/api/admin/auth-config', { cache: 'no-store' }));
  return config;
}
async function grant(type, body) {
  const { url, key: anon } = await authConfig();
  const result = await read(
    await fetch(`${url}/auth/v1/token?grant_type=${type}`, {
      method: 'POST',
      headers: { apikey: anon, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  );
  return { access: result.access_token, refresh: result.refresh_token };
}
async function signIn(email, password) {
  if (retryAfter > Date.now()) {
    throw new Error(`Too many sign-in attempts. Try again in ${Math.ceil((retryAfter - Date.now()) / 1000)} seconds.`);
  }
  try {
    const result = await grant('password', { email, password });
    sessionStorage.setItem(key, JSON.stringify(result));
    failedLogins = 0;
  } catch (error) {
    if ([400,401,403].includes(error.status) && ++failedLogins >= 5) {
      retryAfter = Date.now() + 60_000;
      failedLogins = 0;
      throw new Error('Too many failed sign-in attempts. Try again in one minute.');
    }
    throw error;
  }
}
async function signOut() {
  const token = session()?.access;
  clearSession();
  if (token) {
    const { url, key: anon } = await authConfig();
    await read(
      await fetch(`${url}/auth/v1/logout?scope=local`, {
        method: 'POST',
        headers: { apikey: anon, Authorization: `Bearer ${token}` },
      }),
    );
  }
}
async function api(path, method = 'GET', body, retry = true) {
  const original = session();
  if (!original) throw Object.assign(new Error('Admin sign-in required.'), { status: 401 });
  const response = await fetch(`/api/admin/${path}`, {
    method,
    cache: 'no-store',
    headers: {
      Authorization: `Bearer ${original.access}`,
      ...(body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body instanceof FormData ? body : JSON.stringify(body),
  });
  if (response.status === 401 && retry && original.refresh) {
    if (!refresh)
      refresh = grant('refresh_token', { refresh_token: original.refresh })
        .then((result) => {
          if (session()?.refresh === original.refresh)
            sessionStorage.setItem(key, JSON.stringify(result));
        })
        .catch((error) => {
          if ([400, 401, 403].includes(error.status) && session()?.refresh === original.refresh)
            clearSession();
          throw error;
        })
        .finally(() => {
          refresh = null;
        });
    await refresh;
    return api(path, method, body, false);
  }
  return read(response);
}
export { api, session, signIn, signOut, clearSession };

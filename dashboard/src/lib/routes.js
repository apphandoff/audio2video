export function parsePathname(pathname, knownRoutes) {
  const parts = pathname.split('/').filter(Boolean);
  const rawName = parts[0] || 'dashboard';
  let slug = '';
  try { slug = parts[1] ? decodeURIComponent(parts[1]) : ''; } catch { slug = ''; }
  const name = rawName === 'individual' && slug ? 'session'
    : rawName === 'new-project' ? 'individual' : rawName;
  return knownRoutes.has(name) ? { name, slug } : { name: 'unknown', slug: '' };
}

export function routePath(name, slug = '') {
  const route = name === 'session' ? 'individual' : name;
  return slug ? `/${route}/${encodeURIComponent(String(slug))}` : `/${route}`;
}

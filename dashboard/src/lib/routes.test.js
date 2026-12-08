import assert from 'node:assert/strict';
import test from 'node:test';
import { parsePathname, routePath } from './routes.js';

const routes = new Set(['dashboard', 'individual', 'session', 'youtube', 'settings']);
test('manual session navigation and refresh open the same detail page', () => {
  const path = routePath('session', 'FOZE8868');
  assert.equal(path, '/individual/FOZE8868');
  assert.deepEqual(parsePathname(path, routes), { name: 'session', slug: 'FOZE8868' });
  assert.deepEqual(parsePathname('/session/FOZE8868', routes), { name: 'session', slug: 'FOZE8868' });
  assert.deepEqual(parsePathname('/individual', routes), { name: 'individual', slug: '' });
  assert.deepEqual(parsePathname('/new-project', routes), { name: 'individual', slug: '' });
  assert.equal(parsePathname('/not-a-page', routes).name, 'unknown');
});

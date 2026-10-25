import assert from 'node:assert/strict';
import { test } from 'node:test';
import { avatarHue, can, initials, isPublicPage, safeNext } from './session.ts';

test('session helpers: public pages, safe redirects, avatars and permissions', () => {
  assert.ok(isPublicPage('/') && isPublicPage('/login') && !isPublicPage('/research'));
  assert.equal(safeNext('/research?symbols=AAPL'), '/research?symbols=AAPL');
  for (const bad of ['https://evil.example', '//evil.example', '/login', '/api/v1/x', '', null]) assert.equal(safeNext(bad), '/');
  assert.equal(initials('Ada Lovelace'), 'AL');
  assert.equal(initials('bob'), 'BO');
  assert.equal(initials('mary-jane watson'), 'MW');
  assert.equal(avatarHue('ada'), avatarHue('ada'));
  assert.ok(can({ permissions: ['users.manage'] } as never, 'users.manage') && !can(null, 'users.manage'));
});

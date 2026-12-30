// Load the generated browser bundle through a minimal DSH module loader and SSR its shell.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const code = fs.readFileSync(path.join(root, 'client.js'), 'utf8');
let definition;
const window = {
  __ModuleLoader__: { load(value) { definition = value; } },
  addEventListener() {},
  removeEventListener() {},
};
const fn = new Function('window', 'document', 'navigator', 'require', code + '\nreturn undefined;');
fn(window, { createElement() {}, body: { appendChild() {} } }, {}, undefined);
assert.equal(definition?.id, 'dsh-plugin-bid-doc');
const api = definition.factory((name) => {
  if (name === 'react') return React;
  throw new Error(`unexpected browser module: ${name}`);
});
assert.equal(typeof api.apply, 'function');
assert.ok(api.inject.includes('slots'));

const registrations = [];
api.apply({
  slots: {
    inject(name, factory) { return factory(); },
    register(options, component) {
      registrations.push({ options, component });
      return { dispose() {} };
    },
  },
});

const sidebar = registrations.find((entry) => entry.options.name === 'sidebar.panellist');
const main = registrations.find((entry) => entry.options.name === 'main');
assert.equal(sidebar?.options.id, 'bid-doc');
assert.equal(sidebar?.options.label, '投标技术文件');
assert.equal(main?.options.key, 'bid-doc');
assert.equal(typeof sidebar.component, 'function');
assert.equal(typeof main.component, 'function');

const shell = renderToStaticMarkup(React.createElement(main.component));
assert.ok(shell.includes('bd-app'), 'workbench root should render');
assert.ok(shell.includes('正在启动投标技术文件工作台'), 'initial loading state should be visible');
assert.ok(shell.includes('bd-boot'), 'workbench loading structure should exist');
assert.equal(api.__test.formatBytes(1536), '1.5 千字节');
assert.equal(api.__test.formatTime(''), '—');
const modelDirectory = [
  { id: 'api', name: 'DeepSeek API', models: [{ id: 'pro', name: 'DeepSeek-V4-Pro' }] },
  { id: 'ollama', name: 'ollama', models: [] },
  { id: 'account', name: 'DeepSeek Account', models: [
    { id: 'flash', name: 'DeepSeek-V4.1-Flash', badge: { text: { zh: '1214', en: '1214' }, tone: 'info' } },
  ] },
];
const routes = api.__test.modelRoutes(modelDirectory);
assert.deepEqual(routes.map((route) => route.key), ['account::flash', 'api::pro'], 'same model ids and empty providers must not collide');
assert.equal(routes[0].providerName, 'DeepSeek 账号', 'the built-in account provider label must match the native Chinese picker');
assert.deepEqual(routes.map(api.__test.modelRouteLabel), ['DeepSeek-V4.1-Flash · 1214', 'DeepSeek-V4-Pro']);
assert.equal(api.__test.shortModel({ model_provider: 'api', model_id: 'pro' }, modelDirectory), 'DeepSeek-V4-Pro');
assert.equal(api.__test.shortModel({ model_provider: 'account', model_id: 'flash' }, modelDirectory), 'DeepSeek-V4.1-Flash · 1214');
assert.equal(api.__test.shortModel({ model_provider: 'gone', model_id: 'old' }, modelDirectory), '所选模型当前不可用');
console.log(`UI TEST PASS: ${registrations.length} slot registrations, shell ${shell.length} chars`);

// Host-side contract tests: authenticated routing, model bridge, and cancellation.
import assert from 'node:assert/strict';
import http from 'node:http';
import { once } from 'node:events';
import { createHostRuntime } from '../index.js';

const received = { complete: [], fail: [], patches: [], uploads: [] };
const queue = [
  {
    id: 7,
    claim_token: 'claim-seven',
    provider: 'mock-provider',
    model: 'mock-model',
    system_prompt: '你是投标专员',
    messages: [{ role: 'user', content: [{ type: 'text', text: '写一节' }] }],
    max_tokens: 2048,
    temperature: 0.2,
  },
  {
    id: 8,
    claim_token: 'claim-eight',
    provider: 'mock-provider',
    model: 'mock-model',
    system_prompt: '你是投标专员',
    messages: [{ role: 'user', content: [{ type: 'text', text: '再写一节' }] }],
    max_tokens: 1024,
    temperature: 0.1,
    reasoning_effort: 'high',
  },
  {
    id: 9,
    claim_token: 'claim-nine',
    provider: 'mock-provider',
    model: 'mock-model',
    system_prompt: '你是投标专员',
    messages: [{ role: 'user', content: [{ type: 'text', text: '尝试不支持的思考强度' }] }],
    max_tokens: 1024,
    temperature: 0.1,
    reasoning_effort: 'medium',
  },
];

const engine = http.createServer(async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const bodyText = Buffer.concat(chunks).toString('utf8');
  if (req.url === '/api/health') {
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ ok: true, data: { version: 'test', database: 'ready', dataRoot: 'mock-root' } }));
    return;
  }
  if (req.headers['x-bid-doc-internal'] !== 'test-secret') {
    res.statusCode = 403;
    res.end('forbidden');
    return;
  }
  if (req.url === '/internal/model-calls/next') {
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify(queue.shift() || null));
    return;
  }
  if (req.url.endsWith('/complete') && req.method === 'POST') {
    received.complete.push({ url: req.url, body: JSON.parse(bodyText) });
    res.setHeader('Content-Type', 'application/json');
    res.end('{"ok":true,"data":true}');
    return;
  }
  if (req.url.endsWith('/fail') && req.method === 'POST') {
    received.fail.push({ url: req.url, body: JSON.parse(bodyText) });
    res.setHeader('Content-Type', 'application/json');
    res.end('{"ok":true,"data":true}');
    return;
  }
  if (req.url === '/api/facts/9' && req.method === 'PATCH') {
    received.patches.push({ url: req.url, body: JSON.parse(bodyText) });
    res.setHeader('Content-Type', 'application/json');
    res.end('{"ok":true,"data":{"updated":true}}');
    return;
  }
  if (req.url === '/api/projects/1/sources' && req.method === 'POST') {
    received.uploads.push({ contentType: req.headers['content-type'] || '', body: bodyText });
    res.setHeader('Content-Type', 'application/json');
    res.end('{"ok":true,"data":[{"id":11,"filename":"采购文件.txt"}]}');
    return;
  }
  if (req.url.startsWith('/api/projects')) {
    assert.equal(req.headers['x-bid-doc-internal'], 'test-secret');
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ ok: true, data: [{ id: 1 }] }));
    return;
  }
  if (req.url === '/api/exports/3/download' && req.method === 'GET') {
    res.setHeader('Content-Type', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document');
    res.setHeader('Content-Disposition', 'attachment; filename="draft.docx"');
    res.end(Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x66, 0x6f, 0x6f]));
    return;
  }
  res.statusCode = 404;
  res.end('not found');
});
engine.listen(0, '127.0.0.1');
await once(engine, 'listening');
const enginePort = engine.address().port;

const calls = [];
const llm = {
  async listProviders() {
    return [
      { id: 'mock-provider', name: 'DeepSeek Account' },
      { id: 'mock-api', name: 'DeepSeek API' },
      { id: 'mock-local', name: 'ollama' },
    ];
  },
  async listModels(provider) {
    if (provider === 'mock-provider') {
      return [
        { id: 'mock-model', name: 'Mock 1', description: '主写作模型', badge: { text: { zh: '1214', en: '1214' }, tone: 'info' } },
        { id: 'mock-pro', name: 'Mock Pro' },
      ];
    }
    if (provider === 'mock-api') {
      return [{ id: 'mock-model', name: 'Mock 1 接口版' }];
    }
    if (provider === 'mock-local') throw new Error('offline');
    throw new Error(`unexpected provider ${provider}`);
  },
  async resolveModel(provider, model) {
    assert.equal(provider, 'mock-provider');
    assert.equal(model, 'mock-model');
    return {
      id: 'mock-model',
      name: 'Mock 1',
      reasoning: { efforts: [{ id: 'high' }, { id: 'low' }, { id: 'off' }], defaultEffort: 'high' },
    };
  },
  stream(options) {
    calls.push(options);
    const second = options.messages[0].content[0].text === '再写一节';
    return (async function* stream() {
      if (second) throw new Error('upstream exploded');
      yield { type: 'text-delta', index: 0, text: '第一段。' };
      yield { type: 'reasoning-delta', index: 0, text: 'ignored' };
      yield { type: 'text-delta', index: 0, text: '第二段。' };
      yield { type: 'usage', usage: { inputTokens: 11, outputTokens: 5 } };
      yield { type: 'finish', reason: { kind: 'stop' } };
    })();
  },
};

const auth = { code: undefined };
const ctx = {
  connection: { requestRejection: () => auth.code },
  llm,
};
const runtime = createHostRuntime(ctx, {
  config: {
    engineRoot: 'mock-engine', configPath: 'mock-config', python: 'python',
    port: enginePort, host: '127.0.0.1', token: 'test-secret', dataRoot: 'mock-root',
  },
});

const gateway = http.createServer((req, res) => runtime.handler(req, res));
gateway.listen(0, '127.0.0.1');
await once(gateway, 'listening');
const base = `http://127.0.0.1:${gateway.address().port}/bid-doc/api`;

function waitFor(predicate, timeoutMs = 5000) {
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const timer = setInterval(() => {
      if (predicate()) { clearInterval(timer); resolve(); }
      else if (Date.now() - started > timeoutMs) { clearInterval(timer); reject(new Error('timed out')); }
    }, 20);
  });
}

try {
  assert.equal((await fetch(`${base}/projects`)).status, 200, 'the first request must start the engine lazily');
  assert.equal(runtime.state().ready, true);
  await waitFor(() => received.complete.length === 1 && received.fail.length === 2);

  assert.equal(calls.length, 2);
  assert.equal(calls[0].provider, 'mock-provider');
  assert.equal(calls[0].model, 'mock-model');
  assert.equal(calls[0].system, '你是投标专员');
  assert.equal(calls[0].maxTokens, 2048);
  assert.equal(calls[0].temperature, 0.2);
  assert.equal(calls[0].reasoningEffort, 'low', 'long-form writing must lower reasoning when the route supports it');
  assert.equal(calls[1].reasoningEffort, 'high', 'explicit high reasoning must reach the host stream when supported');
  assert.ok(calls[0].signal instanceof AbortSignal);
  const completed = received.complete[0];
  assert.equal(completed.url, '/internal/model-calls/7/complete');
  assert.equal(completed.body.text, '第一段。第二段。');
  assert.equal(completed.body.finishReason, 'stop');
  assert.equal(completed.body.claimToken, 'claim-seven');
  assert.equal(received.fail[0].body.claimToken, 'claim-eight');
  assert.deepEqual(completed.body.usage, { inputTokens: 11, outputTokens: 5 });
  assert.equal(received.fail[0].url, '/internal/model-calls/8/fail');
  assert.match(received.fail[0].body.error, /upstream exploded/);
  assert.equal(received.fail[1].url, '/internal/model-calls/9/fail');
  assert.match(received.fail[1].body.error, /不支持.*中.*思考强度/);

  const runtimeResponse = await fetch(`${base}/runtime`).then((response) => response.json());
  assert.equal(runtimeResponse.data.ready, true);
  assert.equal(runtimeResponse.data.owned, false);

  const models = await fetch(`${base}/models`).then((response) => response.json());
  assert.deepEqual(models.data, [
    { id: 'mock-provider', name: 'DeepSeek Account', models: [
      { id: 'mock-model', name: 'Mock 1', description: '主写作模型', badge: { text: { zh: '1214', en: '1214' }, tone: 'info' } },
      { id: 'mock-pro', name: 'Mock Pro', description: '', badge: null },
    ] },
    { id: 'mock-api', name: 'DeepSeek API', models: [
      { id: 'mock-model', name: 'Mock 1 接口版', description: '', badge: null },
    ] },
    { id: 'mock-local', name: 'ollama', models: [] },
  ]);

  const projects = await fetch(`${base}/projects`).then((response) => response.json());
  assert.deepEqual(projects.data, [{ id: 1 }]);
  const patched = await fetch(`${base}/facts/9`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ value: '人工校正值' }),
  });
  assert.equal(patched.status, 200, 'fact PATCH must pass the host allowlist and body through');
  assert.deepEqual(received.patches, [{ url: '/api/facts/9', body: { value: '人工校正值' } }]);

  // The DSH desktop shell only carries the official authenticated `/api`
  // channel.  Exercise the exact Fetch handler used by connection.fetch.
  const direct = async (url, init) => runtime.fetchHandler(new Request(`http://bid.local${url}`, init));
  const directRuntime = await direct('/api/bid-doc.runtime');
  assert.equal(directRuntime.status, 200);
  assert.equal((await directRuntime.json()).data.ready, true, 'runtime endpoint must answer on the official channel');
  const directModels = await direct('/api/bid-doc.models');
  assert.deepEqual((await directModels.json()).data, models.data);
  const directRpc = await direct('/api/bid-doc.rpc', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ method: 'GET', path: '/projects' }),
  });
  assert.deepEqual((await directRpc.json()).data, [{ id: 1 }]);
  const directPatch = await direct('/api/bid-doc.rpc', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ method: 'PATCH', path: '/facts/9', body: { value: '第二次校正' } }),
  });
  assert.equal(directPatch.status, 200);
  assert.deepEqual(received.patches.at(-1), { url: '/api/facts/9', body: { value: '第二次校正' } });
  for (const badPath of ['/internal/model-calls/next', '/../etc/passwd', '//evil.example/x', '/projects/../../etc']) {
    const blocked = await direct('/api/bid-doc.rpc', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ method: 'GET', path: badPath }),
    });
    assert.equal(blocked.status, 400, `RPC path must stay on the whitelist: ${badPath}`);
  }
  const uploaded = await direct('/api/bid-doc.upload?project=1', {
    method: 'POST', headers: { 'Content-Type': 'multipart/form-data; boundary=bd' },
    body: '--bd\r\nContent-Disposition: form-data; name="kind"\r\n\r\nauto\r\n--bd--\r\n',
  });
  assert.equal(uploaded.status, 200);
  assert.equal((await uploaded.json()).data[0].filename, '采购文件.txt');
  assert.match(received.uploads[0].contentType, /^multipart\/form-data; boundary=bd/);
  assert.match(received.uploads[0].body, /name="kind"/);
  const downloaded = await direct('/api/bid-doc.download?export=3');
  assert.equal(downloaded.status, 200);
  assert.match(downloaded.headers.get('content-disposition') || '', /draft\.docx/);
  assert.deepEqual([...new Uint8Array(await downloaded.arrayBuffer())], [0x50, 0x4b, 0x03, 0x04, 0x66, 0x6f, 0x6f]);
  const missingRuntime = await direct('/api/bid-doc.upload');
  assert.equal(missingRuntime.status, 404);

  auth.code = 403;
  assert.equal((await fetch(`${base}/projects`)).status, 403);
  auth.code = undefined;
  assert.equal((await fetch(`${base}/projects`)).status, 200);

  const unknown = await fetch(`${base}/../../../etc/passwd`);
  assert.ok([401, 403, 404].includes(unknown.status));

  await runtime.start(true);
  await waitFor(() => runtime.state().ready === true);
  assert.equal(runtime.state().lastError, '', 'a faithful existing engine must be reusable');
  console.log('HOST TEST PASS: auth, proxy, fact PATCH, model stream, usage, failure, restart, official-channel RPC, multipart upload, download');
} finally {
  runtime.stop();
  gateway.close();
  engine.close();
}

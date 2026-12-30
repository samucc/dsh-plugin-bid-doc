/**
 * Host half of the bid-document workbench.
 *
 * The browser plugin only renders the workbench.  This module owns the local
 * trust boundary: it authenticates every browser request through DSH, starts
 * the private Python engine when needed, proxies its API, and bridges queued
 * model calls to the user's already-configured DSH providers.  Provider
 * credentials and database credentials never reach the browser or the engine.
 */
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const inject = ['connection', 'llm'];

const PREFIX = '/bid-doc/api';
const DEFAULT_TOKEN = 'dev-bid-doc-local-token';
const DEFAULT_ENGINE_PORT = 8791;
const ALLOWED_API = /^\/(projects|sources|requirements|facts|outline|sections|jobs|events|exports|candidates|check-runs|signoffs|assets|templates|media|commitments|rulepack)(\/|$)/;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function json(res, status, value) {
  if (res.headersSent) return;
  const body = Buffer.from(JSON.stringify(value), 'utf8');
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Content-Length', String(body.length));
  res.setHeader('Cache-Control', 'no-store');
  res.end(body);
}

function jsonResponse(status, value) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    },
  });
}

function readConfig() {
  const pluginRoot = path.dirname(fileURLToPath(import.meta.url));
  const engineRoot = path.resolve(process.env.BIDDOC_ENGINE_ROOT || path.join(pluginRoot, 'engine'));
  const configPath = path.resolve(process.env.BIDDOC_CONFIG || path.join(engineRoot, 'config.local.json'));
  let raw = {};
  try {
    raw = JSON.parse(fs.readFileSync(configPath, 'utf8').replace(/^\uFEFF/, ''));
  } catch {
    // Defaults let the workbench report a useful startup error in the UI.
  }
  return {
    engineRoot,
    configPath,
    python: process.env.BIDDOC_PYTHON || raw.python || 'python',
    port: Number(process.env.BIDDOC_PORT || raw.enginePort || DEFAULT_ENGINE_PORT),
    host: '127.0.0.1',
    token: process.env.BIDDOC_INTERNAL_TOKEN || raw.internalToken || DEFAULT_TOKEN,
    dataRoot: raw.dataRoot || process.env.BIDDOC_DATA_ROOT || '',
  };
}

export function createHostRuntime(ctx, options = {}) {
  const config = options.config || readConfig();
  const llm = options.llm || ctx.llm;
  const spawnImpl = options.spawn || spawn;
  const fetchImpl = options.fetch || fetch;
  const baseUrl = `http://${config.host}:${config.port}`;

  let child = null;
  let owned = false;
  let ready = false;
  let lastHealth = null;
  let starting = null;
  let stopped = false;
  let lastError = '';
  let stderrTail = '';
  let bridgePromise = null;
  let bridgeGeneration = 0;
  let activeController = null;
  let pollDelayMs = 850;

  async function probe() {
    try {
      const response = await fetchImpl(`${baseUrl}/api/health`, {
        signal: AbortSignal.timeout(3500),
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) return null;
      const payload = await response.json();
      if (!payload?.ok || payload?.data?.database !== 'ready') return null;
      lastHealth = payload.data;
      return payload.data;
    } catch {
      return null;
    }
  }

  function disposeChild() {
    if (child && child.exitCode === null && !child.killed) {
      try { child.kill(); } catch { /* best-effort teardown */ }
    }
    child = null;
    owned = false;
  }

  async function waitForHealth(limitMs = 30000) {
    const deadline = Date.now() + limitMs;
    while (!stopped && Date.now() < deadline) {
      const health = await probe();
      if (health) return health;
      if (child && child.exitCode !== null) return null;
      await sleep(450);
    }
    return null;
  }

  async function start(force = false) {
    if (starting) return starting;
    if (ready && !force) return true;
    if (force) {
      stopBridge();
      disposeChild();
      ready = false;
    }
    stopped = false;
    starting = (async () => {
      lastError = '';
      stderrTail = '';
      const existing = await probe();
      if (existing) {
        ready = true;
        owned = false;
        beginBridge();
        return true;
      }
      if (!fs.existsSync(path.join(config.engineRoot, 'run.py'))) {
        lastError = `找不到标书内核：${config.engineRoot}\\run.py`;
        return false;
      }
      try {
        child = spawnImpl(config.python, [path.join(config.engineRoot, 'run.py')], {
          cwd: config.engineRoot,
          env: {
            ...process.env,
            PYTHONUNBUFFERED: '1',
            PYTHONIOENCODING: 'utf-8',
            BIDDOC_HOST: config.host,
            BIDDOC_PORT: String(config.port),
            BIDDOC_INTERNAL_TOKEN: config.token,
            BIDDOC_CONFIG: config.configPath,
          },
          windowsHide: true,
          stdio: ['ignore', 'ignore', 'pipe'],
        });
        owned = true;
        child.stderr?.on('data', (chunk) => {
          stderrTail = (stderrTail + String(chunk)).slice(-5000);
        });
        child.on('error', (error) => {
          lastError = `无法启动 Python 标书内核：${error.message}`;
        });
        child.on('exit', (code) => {
          if (owned && !stopped) {
            ready = false;
            const tail = stderrTail.trim().split(/\r?\n/).slice(-3).join(' ').slice(0, 700);
            lastError = `标书内核已退出（代码 ${code ?? '未知'}）${tail ? `：${tail}` : ''}`;
          }
        });
      } catch (error) {
        lastError = `无法启动标书内核：${error.message}`;
        return false;
      }
      const health = await waitForHealth();
      if (!health) {
        if (!lastError) lastError = '标书内核未在 30 秒内通过健康检查，请检查 MySQL 与 Python 环境。';
        return false;
      }
      ready = true;
      beginBridge();
      return true;
    })();
    try {
      return await starting;
    } finally {
      starting = null;
    }
  }

  function stopBridge() {
    stopped = true;
    bridgeGeneration += 1;
    try { activeController?.abort(); } catch { /* no active stream */ }
    activeController = null;
    bridgePromise = null;
  }

  async function engineCall(route, init = {}) {
    const response = await fetchImpl(`${baseUrl}${route}`, {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        'X-Bid-Doc-Internal': config.token,
        ...(init.headers || {}),
      },
      signal: AbortSignal.timeout(init.timeoutMs || 20000),
    });
    return response;
  }

  async function claim() {
    const response = await engineCall('/internal/model-calls/next', { timeoutMs: 15000 });
    if (response.status === 204) return null;
    if (!response.ok) throw new Error(`领取模型任务失败（HTTP ${response.status}）`);
    const payload = await response.json();
    return payload?.id ? payload : null;
  }

  async function complete(callId, text, finishReason, usage, claimToken) {
    const response = await engineCall(`/internal/model-calls/${callId}/complete`, {
      method: 'POST',
      body: JSON.stringify({ text, finishReason, usage: usage || {}, claimToken }),
      timeoutMs: 30000,
    });
    if (!response.ok) throw new Error(`提交模型结果失败（HTTP ${response.status}）`);
  }

  async function fail(callId, message, claimToken) {
    try {
      await engineCall(`/internal/model-calls/${callId}/fail`, {
        method: 'POST',
        body: JSON.stringify({ error: String(message || 'Host 模型调用失败').slice(0, 1800), claimToken }),
        timeoutMs: 15000,
      });
    } catch {
      // A dead engine will expire the lease; keep the poll loop alive.
    }
  }

  async function chooseReasoningEffort(call, signal) {
    // Long-form writing is output-bound, not a reasoning benchmark. Prefer a
    // lower effort when the selected route exposes one, so hidden reasoning
    // cannot consume the token budget reserved for the visible chapter.
    const requested = String(call.reasoning_effort || 'auto').trim().toLowerCase();
    if (!['auto', 'off', 'low', 'medium', 'high'].includes(requested)) {
      throw new Error('写作模型配置中的思考强度无效，请重新选择“自动/关闭/低/中/高”');
    }
    let supported = null;
    if (llm && typeof llm.resolveModel === 'function') {
      try {
        const metadata = await llm.resolveModel(call.provider, call.model, signal);
        supported = new Set(
          (metadata?.reasoning?.efforts || []).map((effort) => String(effort?.id || '')),
        );
      } catch {
        // The stream call remains authoritative for routing and auth errors.
      }
    }
    if (requested === 'auto') {
      if (supported?.has('low')) return 'low';
      if (supported?.has('off')) return 'off';
      return undefined;
    }
    if (supported && !supported.has(requested)) {
      const names = { off: '关闭', low: '低', medium: '中', high: '高' };
      throw new Error(`所选模型不支持“${names[requested] || requested}”思考强度，请到“写作模型”改为自动或该模型支持的档位`);
    }
    return requested;
  }

  async function handleModelCall(call) {
    const controller = new AbortController();
    activeController = controller;
    const timeout = setTimeout(() => controller.abort(), 9 * 60 * 1000);
    timeout.unref?.();
    let text = '';
    let finishReason = 'stop';
    let usage = {};
    try {
      if (!llm || typeof llm.stream !== 'function') throw new Error('DSH 模型服务不可用');
      const reasoningEffort = await chooseReasoningEffort(call, controller.signal);
      const stream = llm.stream({
        provider: call.provider,
        model: call.model,
        messages: Array.isArray(call.messages) ? call.messages : [],
        system: call.system_prompt || undefined,
        maxTokens: Number(call.max_tokens) || 16000,
        temperature: call.temperature == null ? undefined : Number(call.temperature),
        ...(reasoningEffort ? { reasoningEffort } : {}),
        signal: controller.signal,
      });
      for await (const chunk of stream) {
        if (chunk?.type === 'text-delta' && typeof chunk.text === 'string') text += chunk.text;
        else if (chunk?.type === 'usage' && chunk.usage) usage = chunk.usage;
        else if (chunk?.type === 'finish' && chunk.reason?.kind) finishReason = String(chunk.reason.kind);
      }
      if (stopped) return;
      if (!text.trim()) throw new Error('模型未返回可用正文，请检查所选模型与上下文长度');
      await complete(call.id, text, finishReason, usage, call.claim_token);
    } catch (error) {
      if (!stopped) await fail(call.id, error?.message || String(error), call.claim_token);
    } finally {
      clearTimeout(timeout);
      if (activeController === controller) activeController = null;
    }
  }

  function beginBridge() {
    if (bridgePromise || stopped || !ready) return;
    const generation = ++bridgeGeneration;
    bridgePromise = (async () => {
      while (ready && !stopped && generation === bridgeGeneration) {
        try {
          const call = await claim();
          if (generation !== bridgeGeneration) break;
          if (call) await handleModelCall(call);
          else await sleep(pollDelayMs);
        } catch (error) {
          // Only surface transport failures while the engine is still meant to run.
          if (ready && !stopped) {
            lastError = `模型桥暂时不可用：${error?.message || error}`;
            await sleep(1500);
          }
        }
      }
      if (generation === bridgeGeneration) bridgePromise = null;
    })();
  }

  async function proxy(req, res, pathname, search) {
    const rel = pathname.slice(PREFIX.length);
    if (rel === '/models' && req.method === 'GET') {
      try {
        json(res, 200, { ok: true, data: await modelsPayload() });
      } catch (error) {
        json(res, 503, { ok: false, error: `无法读取 DSH 模型配置：${error?.message || error}` });
      }
      return;
    }
    if (rel === '/runtime' && req.method === 'GET') {
      json(res, 200, {
        ok: true,
        data: {
          ready, starting: Boolean(starting), owned, lastError,
          engineRoot: config.engineRoot, configPath: config.configPath,
          dataRoot: config.dataRoot, port: config.port,
          maxUploadBytes: Number(lastHealth?.maxUploadBytes) || 0,
          maxUploadMB: Number(lastHealth?.maxUploadMB) || 0,
        },
      });
      return;
    }
    if (rel === '/runtime/retry' && req.method === 'POST') {
      await start(true);
      json(res, ready ? 200 : 503, {
        ok: ready, data: { ready, lastError },
        ...(ready ? {} : { error: lastError || '标书内核启动失败' }),
      });
      return;
    }
    if (!ALLOWED_API.test(rel)) {
      json(res, 404, { ok: false, error: '接口不存在' });
      return;
    }
    if (!ready && !starting) await start();
    if (!ready) {
      json(res, 503, { ok: false, error: lastError || '标书内核尚未就绪，请稍后重试' });
      return;
    }
    const headers = {
      Accept: String(req.headers.accept || 'application/json'),
      'X-Bid-Doc-Internal': config.token,
    };
    if (req.headers['content-type']) headers['Content-Type'] = req.headers['content-type'];
    if (req.headers['content-length']) headers['Content-Length'] = req.headers['content-length'];
    if (req.headers.range) headers.Range = req.headers.range;
    if (req.headers['if-none-match']) headers['If-None-Match'] = req.headers['if-none-match'];
    if (req.headers['last-event-id']) headers['Last-Event-ID'] = req.headers['last-event-id'];
    const upstream = http.request({
      hostname: config.host,
      port: config.port,
      path: `/api${rel}${search || ''}`,
      method: req.method,
      headers,
      timeout: 5 * 60 * 1000,
    }, (upstreamRes) => {
      res.statusCode = upstreamRes.statusCode || 502;
      for (const name of ['content-type', 'content-length', 'content-disposition', 'etag', 'last-modified', 'cache-control', 'accept-ranges', 'content-range', 'x-accel-buffering']) {
        if (upstreamRes.headers[name]) res.setHeader(name, upstreamRes.headers[name]);
      }
      res.setHeader('Cache-Control', 'no-store');
      upstreamRes.pipe(res);
    });
    upstream.on('timeout', () => upstream.destroy(new Error('engine request timed out')));
    upstream.on('error', (error) => {
      if (!res.headersSent) json(res, 502, { ok: false, error: `标书内核请求失败：${error.message}` });
      else res.destroy(error);
    });
    req.on('aborted', () => upstream.destroy());
    req.pipe(upstream);
  }

  async function modelsPayload() {
    if (!llm || typeof llm.listProviders !== 'function') throw new Error('DSH 模型服务不可用');
    const listed = await llm.listProviders();
    const rows = await Promise.all((Array.isArray(listed) ? listed : []).map(async (provider) => {
      let models = [];
      try { models = await llm.listModels(provider.id); } catch { /* provider may be offline */ }
      return {
        id: provider.id,
        name: provider.name || provider.id,
        models: (Array.isArray(models) ? models : []).map((model) => ({
          id: model.id,
          name: model.name || model.id,
          description: model.description || '',
          // Keep the host's presentation metadata so the plugin can show the
          // real model name and optional badge instead of invented numbering.
          badge: model.badge ? {
            text: model.badge.text,
            tone: model.badge.tone || 'neutral',
          } : null,
        })),
      };
    }));
    return rows;
  }

  function upstreamResponse(upstream) {
    const headers = new Headers();
    for (const name of ['content-type', 'content-length', 'content-disposition', 'etag', 'last-modified', 'accept-ranges', 'content-range']) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }
    headers.set('Cache-Control', 'no-store');
    return new Response(upstream.body, { status: upstream.status, headers });
  }

  function engineUnavailable() {
    return jsonResponse(503, { ok: false, error: lastError || '标书内核尚未就绪，请稍后重试' });
  }

  async function ensureStarted() {
    if (!ready && !starting) await start();
    return ready;
  }

  async function proxyFetch(request, rel) {
    if (!(await ensureStarted())) return engineUnavailable();
    const upstream = await engineCall(`/api${rel}`, {
      method: request.method,
      headers: request.headers.get('content-type') ? { 'Content-Type': request.headers.get('content-type') } : {},
      body: request.body,
      duplex: 'half',
      timeoutMs: 5 * 60 * 1000,
    });
    return upstreamResponse(upstream);
  }

  async function handleFetch(request) {
    try {
      const url = new URL(request.url, 'http://127.0.0.1');
      if (url.pathname === '/api/bid-doc.runtime' && request.method === 'GET') {
        return jsonResponse(200, {
          ok: true,
          data: {
            ready, starting: Boolean(starting), owned, lastError,
            engineRoot: config.engineRoot, configPath: config.configPath,
            dataRoot: config.dataRoot, port: config.port,
            maxUploadBytes: Number(lastHealth?.maxUploadBytes) || 0,
            maxUploadMB: Number(lastHealth?.maxUploadMB) || 0,
          },
        });
      }
      if (url.pathname === '/api/bid-doc.runtime-retry' && request.method === 'POST') {
        await start(true);
        return jsonResponse(ready ? 200 : 503, {
          ok: ready, data: { ready, lastError },
          ...(ready ? {} : { error: lastError || '标书内核启动失败' }),
        });
      }
      if (url.pathname === '/api/bid-doc.models' && request.method === 'GET') {
        try {
          return jsonResponse(200, { ok: true, data: await modelsPayload() });
        } catch (error) {
          return jsonResponse(503, { ok: false, error: `无法读取 DSH 模型配置：${error?.message || error}` });
        }
      }
      if (url.pathname === '/api/bid-doc.rpc' && request.method === 'POST') {
        let body;
        try { body = await request.json(); } catch { return jsonResponse(400, { ok: false, error: '请求内容不是有效 JSON' }); }
        const method = String(body?.method || 'GET').toUpperCase();
        const target = String(body?.path || '');
        if (!['GET', 'POST', 'PATCH', 'DELETE', 'PUT'].includes(method)) {
          return jsonResponse(400, { ok: false, error: '不支持的请求方法' });
        }
        const pathOnly = target.split('?')[0];
        if (!target.startsWith('/') || target.startsWith('//') || target.includes('..') || target.includes('\\') || !ALLOWED_API.test(pathOnly)) {
          return jsonResponse(400, { ok: false, error: '接口路径不在允许范围内' });
        }
        if (!(await ensureStarted())) return engineUnavailable();
        // 重写会撤销签认和已采纳正文，先核对当前项目仍有可用模型。
        const rewrite = pathOnly.match(/^\/projects\/(\d+)\/reset-for-rewrite$/);
        if (method === 'POST' && rewrite && body?.body?.regenerate !== false) {
          const detail = await engineCall('/api/projects/' + rewrite[1]);
          if (!detail.ok) return upstreamResponse(detail);
          const project = (await detail.json()).data;
          const providers = await modelsPayload();
          const selected = providers.find((item) => item.id === project.model_provider);
          if (!selected?.models.some((item) => item.id === project.model_id)) {
            return jsonResponse(409, { ok: false, error: '写作模型不可用，请重新选择模型后再重写。' });
          }
        }
        const hasBody = !['GET', 'HEAD'].includes(method) && body?.body !== undefined;
        const upstream = await engineCall(`/api${target}`, {
          method,
          headers: hasBody ? { 'Content-Type': 'application/json' } : {},
          body: hasBody ? JSON.stringify(body.body) : undefined,
          timeoutMs: 2 * 60 * 1000,
        });
        return upstreamResponse(upstream);
      }
      if (url.pathname === '/api/bid-doc.upload' && request.method === 'POST') {
        const projectId = String(url.searchParams.get('project') || '');
        if (!/^\d+$/.test(projectId)) return jsonResponse(400, { ok: false, error: '缺少有效项目编号' });
        const target = String(url.searchParams.get('target') || 'sources');
        if (!['sources', 'assets', 'templates', 'media', 'evidence/parse'].includes(target)) {
          return jsonResponse(400, { ok: false, error: '不支持的上传类型' });
        }
        return proxyFetch(request, `/projects/${projectId}/${target}`);
      }
      if (url.pathname === '/api/bid-doc.download' && request.method === 'GET') {
        const mediaId = String(url.searchParams.get('media') || '');
        if (mediaId) {
          if (!/^\d+$/.test(mediaId)) return jsonResponse(400, { ok: false, error: '缺少有效影像编号' });
          return proxyFetch(request, `/media/${mediaId}/file${url.searchParams.get('download') === '1' ? '?download=1' : ''}`);
        }
        const assetId = String(url.searchParams.get('asset') || '');
        if (assetId) {
          if (!/^\d+$/.test(assetId)) return jsonResponse(400, { ok: false, error: '缺少有效企业素材编号' });
          return proxyFetch(request, `/assets/${assetId}/file${url.searchParams.get('download') === '1' ? '?download=1' : ''}`);
        }
        const templateId = String(url.searchParams.get('template') || '');
        if (templateId) {
          if (!/^\d+$/.test(templateId)) return jsonResponse(400, { ok: false, error: '缺少有效参考模板编号' });
          return proxyFetch(request, `/templates/${templateId}/file${url.searchParams.get('download') === '1' ? '?download=1' : ''}`);
        }
        const templateBlockImage = String(url.searchParams.get('templateBlockImage') || '');
        if (templateBlockImage) {
          const imageRef = templateBlockImage.match(/^(\d+):(\d+):(\d+)$/);
          if (!imageRef) return jsonResponse(400, { ok: false, error: '缺少有效模板配图位置' });
          return proxyFetch(request, `/templates/${imageRef[1]}/block-image/${imageRef[2]}/${imageRef[3]}`);
        }
        const exportId = String(url.searchParams.get('export') || '');
        if (!/^\d+$/.test(exportId)) return jsonResponse(400, { ok: false, error: '缺少有效导出编号' });
        const kind = String(url.searchParams.get('kind') || 'docx');
        if (kind === 'render') {
          return proxyFetch(request, `/exports/${exportId}/render.pdf`);
        }
        if (kind !== 'docx') return jsonResponse(400, { ok: false, error: '不支持的下载类型' });
        return proxyFetch(request, `/exports/${exportId}/download`);
      }
      return jsonResponse(404, { ok: false, error: '接口不存在' });
    } catch (error) {
      return jsonResponse(502, { ok: false, error: `标书工作台请求失败：${error?.message || error}` });
    }
  }

  async function handler(req, res) {
    const rejection = Reflect.get(ctx, 'connection')?.requestRejection(req);
    if (rejection !== undefined) {
      res.statusCode = rejection;
      res.end();
      return;
    }
    try {
      const url = new URL(req.url || '/', 'http://127.0.0.1');
      if (!url.pathname.startsWith(PREFIX)) {
        json(res, 404, { ok: false, error: '接口不存在' });
        return;
      }
      await proxy(req, res, url.pathname, url.search);
    } catch (error) {
      json(res, 500, { ok: false, error: error?.message || '标书工作台请求失败' });
    }
  }

  return {
    config, handler, fetchHandler: handleFetch, start, probe,
    stop() {
      stopBridge();
      disposeChild();
      ready = false;
    },
    state() { return { ready, owned, starting: Boolean(starting), lastError }; },
  };
}

export function apply(ctx) {
  const runtime = createHostRuntime(ctx);
  // These routes live on Connection's authenticated `/api` channel.  The
  // official channel exists in both the served browser UI and the desktop
  // application; custom `webServer` prefixes are not reachable from the
  // desktop shell, which is why the workbench previously showed "Unexpected
  // end of JSON input" there.
  const routes = [
    ['/api/bid-doc.runtime', ['GET'], 'buffered'],
    ['/api/bid-doc.runtime-retry', ['POST'], 'buffered'],
    ['/api/bid-doc.models', ['GET'], 'buffered'],
    ['/api/bid-doc.rpc', ['POST'], 'buffered'],
    ['/api/bid-doc.upload', ['POST'], 'streaming'],
    ['/api/bid-doc.download', ['GET'], 'buffered'],
  ];
  for (const [route, methods, requestBody] of routes) {
    ctx.effect(() => ctx.connection.fetch.register({
      path: route,
      methods,
      requestBody,
      fetch: (request) => runtime.fetchHandler(request),
    }), `bid-doc: authenticated ${route}`);
  }
  ctx.effect(() => {
    runtime.start();
    return () => runtime.stop();
  }, 'bid-doc: Python engine and DSH model bridge');
}

/**
 * Real-browser-code integration check.
 *
 * Starts an isolated MySQL-backed Python engine, mounts the actual React
 * workbench in JSDOM, uploads real procurement files through the UI, confirms
 * the fact baseline, builds/confirms the outline, generates a whole draft
 * through the host model gateway, adopts a human edit and exports both scopes
 * of DOCX.  No assertion relies on a screenshot or on the developer's
 * `bid_doc` database.
 */
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';
import React from 'react';
import { createHostRuntime } from '../index.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const pluginRoot = path.resolve(here, '..');
const engineRoot = path.resolve(process.env.BIDDOC_UI_ENGINE_ROOT || path.join(pluginRoot, '..', '..', '..', '投标系统', 'engine'));
const fixtures = path.join(here, 'fixtures');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const dbName = `bid_doc_ui_test_${process.pid}`;
const dataRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'bid-doc-ui-'));
const token = 'ui-test-internal-token';

async function freePort() {
  return await new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

function dropDatabase() {
  const script = [
    'import os, pymysql',
    'conn=pymysql.connect(host=os.environ.get("BIDDOC_DB_HOST","127.0.0.1"),port=int(os.environ.get("BIDDOC_DB_PORT","3306")),user=os.environ.get("BIDDOC_DB_USER","root"),password=os.environ.get("BIDDOC_DB_PASSWORD",""),autocommit=True)',
    'cur=conn.cursor()',
    `cur.execute("DROP DATABASE IF EXISTS \`${dbName}\`")`,
    'conn.close()',
  ].join('\n');
  spawnSync('python', ['-c', script], { cwd: engineRoot, stdio: 'ignore' });
}

async function waitHttp(url, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last = '';
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok) return;
      last = `HTTP ${response.status}`;
    } catch (error) { last = error.message; }
    await sleep(250);
  }
  throw new Error(`${label} did not become ready: ${last}`);
}

function fakeLlm() {
  let calls = 0;
  const seen = [];
  let holdNext = false;
  let heldResolve = null;
  let releaseHeld = null;
  let heldReached = Promise.resolve();
  let heldRelease = Promise.resolve();
  const emptyOnCalls = new Set();
  return {
    get calls() { return calls; },
    emptyResponseOnCall(callNumber) {
      assert.ok(Number.isInteger(callNumber) && callNumber > calls, 'empty-response call must be a future call');
      emptyOnCalls.add(callNumber);
    },
    holdNextStream() {
      holdNext = true;
      heldReached = new Promise((resolve) => { heldResolve = resolve; });
      heldRelease = new Promise((resolve) => { releaseHeld = resolve; });
      return { reached: heldReached, release: () => releaseHeld?.() };
    },
    get prompts() {
      return seen.map((messages) => messages.map((item) => {
        if (typeof item.content === 'string') return item.content;
        if (Array.isArray(item.content)) {
          return item.content.map((part) => String(part.text || part.content || '')).join('\n');
        }
        return String(item.text || '');
      }).join('\n'));
    },
    async listProviders() {
      return [
        { id: 'ui-api', name: 'DeepSeek API' },
        { id: 'ui-fake', name: 'DeepSeek Account' },
        { id: 'ui-local', name: 'ollama' },
      ];
    },
    async listModels(provider) {
      if (provider === 'ui-fake') {
        return [{ id: 'writer', name: 'DeepSeek-V4.1-Flash', provider: 'ui-fake', supportsTools: false, badge: { text: { zh: '1214', en: '1214' }, tone: 'info' } }];
      }
      if (provider === 'ui-api') return [{ id: 'pro', name: 'DeepSeek-V4-Pro', provider: 'ui-api' }];
      if (provider === 'ui-local') return [{ id: 'qwen3-vl:30b', name: 'qwen3-vl:30b', provider: 'ui-local' }];
      throw new Error(`unexpected provider ${provider}`);
    },
    async *stream(options) {
      calls += 1;
      seen.push(JSON.parse(JSON.stringify(options.messages || [])));
      assert.equal(options.provider, 'ui-fake');
      assert.equal(options.model, 'writer');
      assert.ok(options.messages?.length, 'the model received a task card');
      if (holdNext) {
        holdNext = false;
        heldResolve?.();
        await heldRelease;
      }
      if (emptyOnCalls.delete(calls)) {
        // Same failure mode as the production model gateway: a successful
        // stream lifecycle with a stop reason but no usable body text.
        yield { type: 'finish', reason: { kind: 'stop' } };
        return;
      }
      const text = [
        '响应：完全满足。我方依据技术规范书建立备份与恢复机制，按每日增量、每周全量的频次执行，并保存不少于 30 天的副本。',
        '恢复演练每季度组织一次并形成报告；故障通知后 30 分钟内响应，4 小时内恢复服务。',
        '上述承诺由项目负责人组织落实并留存过程记录，具体执行人员与工具在合同签订后按采购人要求报备。[来源：技术规范书.docx 2.1]',
        '### 实施措施',
        '- 建立备份任务清单，逐项核对执行结果并保存日志。',
        '- 每季度开展恢复演练，记录发现的问题和整改责任人。',
        '- 对缺失的企业证明素材标注“待补充”，不编造资质、案例或人员信息。',
      ].join('\n\n');
      yield { type: 'text-delta', index: 0, text };
      yield { type: 'usage', usage: { inputTokens: 120, outputTokens: 180 } };
      yield { type: 'finish', reason: { kind: 'stop' } };
    },
  };
}

function click(el, label = 'element') {
  assert.ok(el, `missing clickable ${label}`);
  el.dispatchEvent(new el.ownerDocument.defaultView.MouseEvent('click', { bubbles: true, cancelable: true }));
}

function norm(value) { return String(value || '').replace(/\s+/g, ' ').trim(); }
function findButton(doc, text, exact = true) {
  return Array.from(doc.querySelectorAll('button')).find((button) => exact ? norm(button.textContent) === text : norm(button.textContent).includes(text));
}
function findButtonContaining(doc, text) { return findButton(doc, text, false); }
function findNavTab(doc, text) {
  return Array.from(doc.querySelectorAll('.bd-nav-item')).find((button) => norm(button.textContent).includes(text));
}
function setInputValue(window, input, value) {
  const proto = input instanceof window.HTMLTextAreaElement
    ? window.HTMLTextAreaElement.prototype
    : input instanceof window.HTMLSelectElement
      ? window.HTMLSelectElement.prototype
      : window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(input, value);
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
  if (input instanceof window.HTMLSelectElement) input.dispatchEvent(new window.Event('change', { bubbles: true }));
}
async function waitFor(fn, label, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const result = await fn();
      if (result) return result;
    } catch (error) { lastError = error; }
    await sleep(80);
  }
  throw new Error(`Timed out waiting for ${label}${lastError ? `: ${lastError.message}` : ''}`);
}

let engine;
let runtime;
let gateway;
let dom;
let root;
let engineLog = '';
let downloads = [];
try {
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const enginePort = await freePort();
  const engineBase = `http://127.0.0.1:${enginePort}`;
  dropDatabase();
  engine = spawn('python', ['run.py'], {
    cwd: engineRoot,
    env: {
      ...process.env,
      PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8',
      BIDDOC_PORT: String(enginePort), BIDDOC_DB_NAME: dbName,
      BIDDOC_DATA_ROOT: dataRoot, BIDDOC_INTERNAL_TOKEN: token,
    },
    stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
  });
  engine.stdout.on('data', (chunk) => { engineLog += String(chunk); });
  engine.stderr.on('data', (chunk) => { engineLog += String(chunk); });
  await waitHttp(`${engineBase}/api/health`, 30000, 'test engine');
  const llm = fakeLlm();
  runtime = createHostRuntime({ llm }, {
    config: { engineRoot, configPath: path.join(engineRoot, 'config.local.json'), python: 'python', port: enginePort, host: '127.0.0.1', token, dataRoot },
  });
  assert.equal(await runtime.start(), true, 'host runtime should attach to the running engine');
  // Mirror the DSH Desktop transport: official `/api/bid-doc.*` requests are
  // handed to the same Fetch handler registered with `connection.fetch`.
  // Legacy `/bid-doc/api/*` calls remain available only for test setup/readback.
  gateway = http.createServer((req, res) => {
    if (!String(req.url || '').startsWith('/api/bid-doc.')) {
      runtime.handler(req, res);
      return;
    }
    const chunks = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', async () => {
      try {
        const headers = new Headers();
        for (const [name, value] of Object.entries(req.headers)) {
          if (['host', 'connection', 'content-length', 'transfer-encoding'].includes(name)) continue;
          if (value !== undefined) headers.set(name, Array.isArray(value) ? value.join(', ') : value);
        }
        const body = ['GET', 'HEAD'].includes(req.method) ? undefined : Buffer.concat(chunks);
        const request = new Request(base + req.url, { method: req.method, headers, body, duplex: body ? 'half' : undefined });
        const response = await runtime.fetchHandler(request);
        res.statusCode = response.status;
        response.headers.forEach((value, name) => { if (name.toLowerCase() !== 'set-cookie') res.setHeader(name, value); });
        res.end(Buffer.from(await response.arrayBuffer()));
      } catch (error) {
        res.statusCode = 500;
        res.end(JSON.stringify({ ok: false, error: error.message }));
      }
    });
  });
  await new Promise((resolve) => gateway.listen(port, '127.0.0.1', resolve));

  // Create the project through the same authenticated host API the UI uses.
  const createdResponse = await fetch(`${base}/bid-doc/api/projects`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: '某公司运维服务项目', tenderNo: 'UI-TEST-001', packageName: '包 1', ownerName: '某投标单位', provider: 'ui-fake', model: 'writer' }),
  });
  assert.equal(createdResponse.status, 201);
  const project = (await createdResponse.json()).data;
  assert.ok(project.id > 0);

  const html = '<!doctype html><html><head><meta charset="utf-8"></head><body><div id="root"></div></body></html>';
  dom = new JSDOM(html, { url: base, runScripts: 'outside-only', pretendToBeVisual: true });
  const { window } = dom;
  // Let Node's fetch consume form bodies created inside the JSDOM realm.
  for (const key of ['FormData', 'Blob', 'File', 'Headers', 'HeadersInit', 'AbortController', 'AbortSignal']) {
    if (globalThis[key] !== undefined) window[key] = globalThis[key];
  }
  window.fetch = async (input, init) => {
    const target = typeof input === 'string' && input.startsWith('/') ? base + input : input;
    if (String(input).endsWith('/api/bid-doc.rpc') && typeof init?.body === 'string') {
      try {
        const rpc = JSON.parse(init.body);
        window.__m24RpcLog = window.__m24RpcLog || [];
        window.__m24RpcLog.push({ method: String(rpc.method || 'GET').toUpperCase(), path: String(rpc.path || '') });
        window.__m26RpcLog = window.__m26RpcLog || [];
        window.__m26RpcLog.push({ method: String(rpc.method || 'GET').toUpperCase(), path: String(rpc.path || '') });
      } catch { /* not an RPC body */ }
    }
    const response = await fetch(target, init);
    if (!response.ok) {
      const summary = await response.clone().text().catch(() => '');
      console.error(`UI FETCH ${response.status} ${target} ${summary.slice(0, 800)}`);
    }
    return response;
  };
  window.URL.createObjectURL = (blob) => {
    downloads.push(blob);
    return `blob:ui-test-${downloads.length}`;
  };
  window.URL.revokeObjectURL = () => {};
  window.HTMLAnchorElement.prototype.click = function clickDownloadAnchor() {
    window.__lastDownloadFilename = this.download;
  };
  window.confirm = () => true;
  globalThis.window = window;
  globalThis.document = window.document;
  Object.defineProperty(globalThis, 'navigator', { value: window.navigator, configurable: true });
  globalThis.HTMLElement = window.HTMLElement;
  globalThis.Node = window.Node;
  globalThis.Event = window.Event;
  globalThis.getComputedStyle = window.getComputedStyle;

  let moduleDef;
  window.__ModuleLoader__ = { load(definition) { moduleDef = definition; } };
  window.eval(fs.readFileSync(path.join(pluginRoot, 'client.js'), 'utf8'));
  assert.ok(moduleDef?.factory, 'client bundle should register a module');
  const client = moduleDef.factory((name) => {
    if (name === 'react') return React;
    throw new Error(`unexpected client requirement: ${name}`);
  });
  let App;
  client.apply({ slots: { inject: (_name, callback) => callback(), register: (options, component) => { if (options.name === 'main') App = component; } } });
  assert.ok(App, 'main workbench component should be registered');

  const { createRoot } = await import('react-dom/client');
  root = createRoot(window.document.getElementById('root'));
  root.render(React.createElement(App));

  // Project list and open.
  await waitFor(() => window.document.querySelector('.bd-project-card'), 'project card');
  assert.ok(norm(window.document.body.textContent).includes('某公司运维服务项目'));
  assert.equal(norm(window.document.querySelector('.bd-project-model')?.textContent), 'DeepSeek-V4.1-Flash · 1214', 'project card should show the real selected model name and host badge');

  // Model selection mirrors the host directory: provider groups in the host's
  // order, real model names, optional badge text, and stable provider/model values.
  click(findButton(window.document, '＋ 新建投标项目'), 'new project action');
  const modelSelect = await waitFor(() => window.document.querySelector('.bd-modal select.bd-input'), 'grouped model selector');
  const groups = Array.from(modelSelect.querySelectorAll('optgroup'));
  assert.deepEqual(groups.map((group) => group.label), ['DeepSeek 账号', 'DeepSeek API', 'ollama']);
  assert.deepEqual(
    Array.from(groups[0].querySelectorAll('option')).map((option) => norm(option.textContent)),
    ['DeepSeek-V4.1-Flash · 1214'],
  );
  assert.deepEqual(Array.from(groups[1].querySelectorAll('option')).map((option) => norm(option.textContent)), ['DeepSeek-V4-Pro']);
  assert.deepEqual(Array.from(groups[2].querySelectorAll('option')).map((option) => norm(option.textContent)), ['qwen3-vl:30b']);
  assert.ok(Array.from(modelSelect.options).every((option) => !option.textContent.includes('可用写作模型')), 'numbered alias labels must be gone');
  assert.equal(modelSelect.value, 'ui-fake::writer', 'default selection should use the first host route');
  modelSelect.value = 'ui-api::pro';
  modelSelect.dispatchEvent(new window.Event('change', { bubbles: true }));
  await waitFor(() => modelSelect.selectedOptions[0]?.textContent === 'DeepSeek-V4-Pro', 'selected model reflects host display name');
  click(findButton(window.document, '取消'), 'close new project modal');
  await waitFor(() => !window.document.querySelector('.bd-modal'), 'modal closed');
  console.log('UI 0/6 grouped model directory and real-name display OK');

  click(window.document.querySelector('.bd-project-card'), 'project card');
  await waitFor(() => window.document.querySelector('.bd-nav'), 'project workspace');
  assert.ok(norm(window.document.querySelector('.bd-rail-project').textContent).includes('某公司运维服务项目'));
  assert.ok(norm(window.document.querySelector('.bd-model-pill')?.textContent).includes('DeepSeek-V4.1-Flash · 1214'), 'workspace header should show the real selected model');
  console.log('UI 1/6 project list -> workspace OK');

  // Upload both real files through the hidden file input.
  click(findNavTab(window.document, '资料与底册'), 'sources tab');
  await waitFor(() => window.document.querySelector('.bd-dropzone input[type=file]'), 'file input');
  const fileInput = window.document.querySelector('.bd-dropzone input[type=file]');
  const spec = new File([fs.readFileSync(path.join(fixtures, '技术规范书.docx'))], '技术规范书.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
  const notice = new File([fs.readFileSync(path.join(fixtures, '采购公告.txt'))], '采购公告.txt', { type: 'text/plain' });
  const procurement = new File([fs.readFileSync(path.join(fixtures, '采购文件.txt'))], '采购文件.txt', { type: 'text/plain' });
  Object.defineProperty(fileInput, 'files', { value: [spec, notice, procurement], configurable: true });
  fileInput.dispatchEvent(new window.Event('change', { bubbles: true }));
  await waitFor(() => Array.from(window.document.querySelectorAll('.bd-source-row')).length === 3 &&
    Array.from(window.document.querySelectorAll('.bd-source-row')).every((node) => norm(node.textContent).includes('已解析')), 'three parsed sources', 40000);
  await waitFor(() => window.document.querySelectorAll('.bd-req').length > 0, 'requirements ledger');
  const reqCount = window.document.querySelectorAll('.bd-req').length;
  assert.ok(reqCount >= 3, `expected extracted technical clauses, got ${reqCount}`);
  console.log(`UI 2/6 upload + clause ledger OK (${reqCount} requirements)`);

  // Confirm the traceable fact baseline before outline building.
  const confirmBaseline = await waitFor(() => {
    const button = findButton(window.document, '确认底册并固定版本');
    return button && !button.disabled ? button : null;
  }, 'enabled baseline confirmation');
  click(confirmBaseline, 'confirm baseline');
  await waitFor(() => findButtonContaining(window.document, '重新打开底册'), 'locked baseline');

  // Build and confirm the outline.
  click(findNavTab(window.document, '计划与目录'), 'outline tab');
  await waitFor(() => findButton(window.document, '按底册生成目录'), 'build outline action');
  click(findButton(window.document, '按底册生成目录'), 'build outline');
  const confirmOutline = await waitFor(() => {
    const outlineItems = window.document.querySelectorAll('.bd-outline-leaf').length;
    const button = findButton(window.document, '确认并固定目录');
    return outlineItems >= 2 && button && !button.disabled ? { button, leafCount: outlineItems } : null;
  }, 'loaded outline draft with enabled confirmation', 30000);
  const leafCount = confirmOutline.leafCount;
  assert.ok(leafCount >= 2, `expected at least two answer sections, got ${leafCount}`);
  click(confirmOutline.button, 'confirm outline');
  await waitFor(() => window.document.querySelector('.bd-nav-active') && norm(window.document.querySelector('.bd-nav-active').textContent).includes('计划与目录') && findButtonContaining(window.document, '进入写作'), 'locked outline');
  console.log(`UI 3/6 outline build + human confirmation OK (${leafCount} sections)`);

  // Open writing, generate the whole draft, wait for Worker + fake LLM, then save a human edit.
  click(findButtonContaining(window.document, '进入写作'), 'enter writing');
  await waitFor(() => window.document.querySelector('.bd-tree-leaf.bd-tree-clickable'), 'writing section list');
  const firstSection = window.document.querySelector('.bd-tree-leaf.bd-tree-clickable');
  click(firstSection, 'first section');
  await waitFor(() => window.document.querySelector('.bd-tree-leaf.bd-tree-active'), 'active section item');
  // Let the new M20 roster effect settle and reattach the keydown listener.
  await waitFor(() => {
    const panel = window.document.getElementById('bd-writing-roster');
    return panel && norm(panel.textContent).includes('无需另选名单') ? panel : null;
  }, 'M20 roster panel settled for empty evidence', 15000);
  for (let attempt = 0; attempt < 10; attempt += 1) {
    window.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    await sleep(120);
    const active = window.document.querySelector('.bd-tree-leaf.bd-tree-active');
    if (active && active !== firstSection) break;
  }
  await waitFor(() => {
    const active = window.document.querySelector('.bd-tree-leaf.bd-tree-active');
    return active && active !== firstSection;
  }, 'ArrowDown selects next section', 5000);
  for (let attempt = 0; attempt < 10; attempt += 1) {
    window.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
    await sleep(120);
    if (window.document.querySelector('.bd-tree-leaf.bd-tree-active') === firstSection) break;
  }
  await waitFor(() => window.document.querySelector('.bd-tree-leaf.bd-tree-active') === firstSection, 'ArrowUp returns to first section', 5000);
  const generateWhole = await waitFor(() => {
    const button = findButton(window.document, '生成整篇草案');
    return button && !button.disabled ? button : null;
  }, 'generate whole draft action');
  click(generateWhole, 'generate whole draft');
  const wholeJob = await waitFor(async () => {
    const rows = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    const latest = rows && rows[0];
    return latest && latest.kind === 'generate_all' && !['queued', 'running'].includes(latest.status) ? latest : null;
  }, 'whole draft job finish', 90000);
  assert.equal(wholeJob.status, 'succeeded', JSON.stringify(wholeJob));
  await waitFor(() => window.document.querySelector('.bd-cand-chip') && window.document.querySelector('.bd-draft-rich'), 'rich candidate r1', 45000);
  assert.equal(llm.calls, leafCount, 'whole draft should generate one candidate per answer section');
  const richDraft = window.document.querySelector('.bd-draft-rich');
  assert.ok(richDraft.querySelector('h4') && norm(richDraft.querySelector('h4').textContent).includes('实施措施'), 'writing preview should render headings as rich HTML');
  assert.ok(richDraft.querySelectorAll('li').length >= 3, 'writing preview should render Markdown bullets as a list');
  click(findButton(window.document, '编辑原文'), 'switch to raw Markdown editor');
  await waitFor(() => window.document.querySelector('.bd-editor-textarea'), 'raw editor textarea');
  const ta = window.document.querySelector('.bd-editor-textarea');
  const original = ta.value;
  const edited = original + '\n\n人工核对：本节数值与来源已复核，提交前仍须按采购文件逐项校验。';
  setInputValue(window, ta, edited);
  await waitFor(() => findButton(window.document, '采纳修改并另存新版本'), 'adoption of edited draft');
  click(findButton(window.document, '采纳修改并另存新版本'), 'adopt edited candidate');
  await waitFor(() => norm(window.document.querySelector('.bd-editor-tags')?.textContent).includes('当前采纳第 2 稿'), 'accepted version 2', 20000);
  assert.ok(norm(window.document.body.textContent).includes('有未采纳修改') === false);
  console.log('UI 4/6 generate -> edit -> adopt as r2 OK');

  // Export both the adopted-only draft and the complete (un-signed) draft.
  click(findNavTab(window.document, '预览与交付'), 'delivery tab');
  const fullDraftButton = await waitFor(() => {
    const button = findButton(window.document, '完整草案（未签认）');
    return button && !button.disabled ? button : null;
  }, 'enabled complete draft export action');
  click(fullDraftButton, 'export complete draft');
  await waitFor(() => window.document.querySelector('.bd-export-row'), 'export row', 25000);
  const fullRow = window.document.querySelector('.bd-export-row');
  assert.ok(norm(fullRow.textContent).includes('完整草案·未签认'));
  assert.ok(norm(fullRow.textContent).includes(`${leafCount} 节`));
  const downloadButton = window.document.querySelector('.bd-export-row .bd-download-btn');
  assert.ok(downloadButton, 'export row should expose a download button');
  click(downloadButton, 'download complete draft');
  const completeBlob = await waitFor(() => downloads[0], 'browser download blob');
  assert.match(window.__lastDownloadFilename || '', /技术响应文件_草案_未签认_.*\.docx$/, 'complete draft download should carry a DOCX filename');
  const bytes = Buffer.from(await completeBlob.arrayBuffer());
  assert.equal(bytes.subarray(0, 2).toString('latin1'), 'PK', 'exported file should be a DOCX zip');
  assert.ok(bytes.length > 12000, 'complete DOCX should contain all sections and scope ledgers');

  const acceptedExportButton = await waitFor(() => {
    const button = findButton(window.document, '已采纳草案');
    return button && !button.disabled ? button : null;
  }, 'enabled accepted draft export action');
  click(acceptedExportButton, 'export accepted draft');
  await waitFor(() => window.document.querySelectorAll('.bd-export-row').length === 2, 'two export rows', 25000);
  const acceptedRow = Array.from(window.document.querySelectorAll('.bd-export-row')).find((row) => norm(row.textContent).includes('已采纳草案'));
  assert.ok(acceptedRow && norm(acceptedRow.textContent).includes('1 节'), 'accepted-only export should contain exactly one adopted section');
  click(acceptedRow.querySelector('.bd-download-btn'), 'download accepted draft');
  const acceptedBlob = await waitFor(() => downloads[1], 'accepted browser download blob');
  assert.match(window.__lastDownloadFilename || '', /技术响应文件_草案_.*\.docx$/);
  assert.ok(!(window.__lastDownloadFilename || '').includes('未签认'), 'accepted draft filename must not claim to be the unsigned complete draft');
  const acceptedBytes = Buffer.from(await acceptedBlob.arrayBuffer());
  assert.equal(acceptedBytes.subarray(0, 2).toString('latin1'), 'PK');
  console.log(`UI 5/6 draft export scopes + download OK (${bytes.length} bytes)`);

  // Verify the data persisted through the real engine, not only React state.
  const outline = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data;
  const target = outline.items.find((item) => Number(item.level) === 2 && Number(item.accepted_version) === 2);
  assert.ok(target, 'outline should retain accepted version 2');
  assert.ok(target.accepted_content.includes('人工核对：本节数值与来源已复核'));
  const candidateData = (await (await fetch(`${base}/bid-doc/api/sections/${target.id}/candidates`)).json()).data;
  assert.ok(candidateData.candidates.some((item) => item.source === 'human' && Number(item.version) === 2 && item.status === 'adopted'));
  console.log('UI 6/6 persisted human revision + accepted version OK');

  // Bulk adoption is an explicit action and keeps already-adopted sections.
  click(findNavTab(window.document, '写作与采纳'), 'writing tab for bulk adopt');
  const bulkButton = await waitFor(() => {
    const button = findButton(window.document, '批量采纳候选');
    return button && !button.disabled ? button : null;
  }, 'bulk adoption button');
  click(bulkButton, 'bulk adopt latest candidates');
  const adoptedOutline = await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data;
    const parentIds = new Set((data.items || []).map((item) => item.parent_id).filter((id) => id != null));
    const leaves = (data.items || []).filter((item) => Number(item.level) >= 2 && !parentIds.has(item.id));
    return leaves.length > 1 && leaves.every((item) => Number(item.accepted_version) > 0) ? leaves : null;
  }, 'all eligible leaves accepted by bulk action', 30000);
  assert.ok(adoptedOutline.every((item) => Number(item.accepted_version) >= 1), 'every leaf should have an accepted version');
  const stillHuman = adoptedOutline.find((item) => item.id === target.id);
  assert.equal(Number(stillHuman.accepted_version), 2, 'bulk adoption must not overwrite an existing accepted section');
  assert.ok(stillHuman.accepted_content.includes('人工核对'), 'existing human-edited content must remain intact');
  console.log('UI E2E PASS: upload -> ledger -> outline confirm -> generate -> edit/adopt -> export/download');

  // M10: enterprise material list supports real pagination/search, viewing
  // the original text, and reclassifying an asset without deleting it.
  const seededAssets = [];
  for (let index = 0; index < 5; index += 1) {
    const form = new FormData();
    form.append('title', `验收素材-${index + 1}`);
    form.append('kind', index % 2 ? 'case' : 'qualification');
    form.append('scope', index % 2 ? 'global' : 'project');
    form.append('summary', `界面验收记录 ${index + 1}`);
    form.append('file', new Blob([`验收素材正文标记-${index + 1}\n第二行用于查看原件。`], { type: 'text/plain' }),
      `验收素材-${index + 1}.txt`);
    const response = await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`, { method: 'POST', body: form });
    assert.ok(response.ok, `seed asset ${index + 1} should upload`);
    const body = await response.json();
    seededAssets.push(body.data);
  }
  click(findNavTab(window.document, '素材与证据'), 'materials tab for M10 verification');
  await waitFor(() => {
    const items = window.document.querySelectorAll('.bd-material-item');
    const pager = window.document.querySelector('.bd-pager');
    return items.length === 5 && pager && norm(pager.textContent).includes('共 5 条 · 第 1 / 1 页');
  }, 'enterprise asset default page size with five rows', 30000);
  // M15: every material/evidence pager exposes one shared page-size control.
  const assetPageSize = window.document.querySelector('.bd-page-size-select');
  assert.ok(assetPageSize, 'asset pager should expose page-size select');
  assert.deepEqual(Array.from(assetPageSize.options).map((option) => option.value),
    ['10', '20', '50', '100', '200'], 'asset page-size choices must be 10/20/50/100/200');
  setInputValue(window, assetPageSize, '10');
  await waitFor(() => {
    const items = window.document.querySelectorAll('.bd-material-item');
    const pager = window.document.querySelector('.bd-pager');
    const select = document.querySelector('.bd-page-size-select');
    return items.length === 5 && pager && norm(pager.textContent).includes('第 1 / 1 页') &&
      select && select.value === '10';
  }, 'enterprise asset list should accept page size 10', 10000);
  console.log('UI M15 PASS: asset pager exposes 10/20/50/100/200 choices and keeps selection');
  const assetSearch = window.document.querySelector('.bd-search');
  assert.ok(assetSearch, 'asset library should expose keyword search');
  setInputValue(window, assetSearch, '验收素材-3');
  await waitFor(() => {
    const items = Array.from(window.document.querySelectorAll('.bd-material-item'));
    const pager = window.document.querySelector('.bd-pager');
    return items.length === 1 && norm(items[0].textContent).includes('验收素材-3') &&
      pager && norm(pager.textContent).includes('共 1 条 · 第 1 / 1 页');
  }, 'enterprise asset keyword search', 10000);
  const assetCard = window.document.querySelector('.bd-material-item');
  const assetButtons = Array.from(assetCard.querySelectorAll('button'));
  click(assetButtons.find((button) => norm(button.textContent) === '查看文件'), 'open asset viewer');
  await waitFor(() => {
    const viewer = window.document.querySelector('.bd-viewer');
    return viewer && norm(viewer.textContent).includes('验收素材正文标记-3') && norm(viewer.textContent).includes('第二行用于查看原件');
  }, 'asset viewer should show extracted original text', 15000);
  click(Array.from(window.document.querySelectorAll('.bd-viewer button')).find((button) => norm(button.textContent) === '关闭'), 'close asset viewer');
  await waitFor(() => !window.document.querySelector('.bd-viewer'), 'asset viewer closed');
  click(Array.from(assetCard.querySelectorAll('button')).find((button) => norm(button.textContent) === '编辑分类'), 'edit asset classification');
  const assetEditor = await waitFor(() => window.document.querySelector('.bd-asset-edit'), 'asset classification editor');
  setInputValue(window, assetEditor.querySelector('select'), 'personnel');
  click(Array.from(assetEditor.querySelectorAll('button')).find((button) => norm(button.textContent) === '保存分类'), 'save asset classification');
  await waitFor(async () => {
    const response = await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`);
    const data = (await response.json()).data;
    const saved = data.items.find((asset) => asset.id === seededAssets[2].id);
    const card = window.document.querySelector('.bd-material-item');
    return saved && saved.kind === 'personnel' && card && norm(card.textContent).includes('人员 / 团队') && !window.document.querySelector('.bd-asset-edit');
  }, 'asset reclassification persisted and refreshed', 15000);
  console.log('UI M10 PASS: asset pagination + keyword search + view text + reclassify without deletion');

  // M11: a real DOCX is displayed as rich text blocks (not one flat text
  // wall); tables/emphasized text/images survive, and the viewer paginates.
  const richForm = new FormData();
  richForm.append('title', '富文本原文验收');
  richForm.append('kind', 'qualification');
  richForm.append('scope', 'project');
  richForm.append('file', new Blob([fs.readFileSync(path.join(fixtures, 'rich-viewer.docx'))],
    { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }), '富文本原文验收.docx');
  const richResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`, { method: 'POST', body: richForm });
  assert.ok(richResponse.ok, 'rich docx asset should upload');
  const richAsset = (await richResponse.json()).data;
  assert.ok(richAsset.id, 'rich docx asset id should be returned');
  const materialRefresh = Array.from(window.document.querySelectorAll('.bd-head-actions button'))
    .find((button) => norm(button.textContent) === '刷新');
  click(materialRefresh, 'refresh materials after seeding rich asset');
  await waitFor(async () => {
    const response = await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`);
    const data = (await response.json()).data;
    return data.items.length === 6;
  }, 'rich asset stored', 15000);
  await sleep(500);
  setInputValue(window, window.document.querySelector('.bd-search'), '富文本原文验收');
  const richCard = await waitFor(() => {
    const items = Array.from(window.document.querySelectorAll('.bd-material-item'));
    return items.length === 1 && norm(items[0].textContent).includes('富文本原文验收') ? items[0] : null;
  }, 'rich asset filtered in library', 15000);
  click(Array.from(richCard.querySelectorAll('button')).find((button) => norm(button.textContent) === '查看文件'), 'open rich document viewer');
  await waitFor(() => {
    const viewer = window.document.querySelector('.bd-doc-viewer');
    if (!viewer) return false;
    const pager = viewer.querySelector('.bd-pager');
    return viewer.querySelector('.bd-rich-content table') &&
      viewer.querySelector('.bd-rich-content img') &&
      viewer.querySelector('.bd-rich-content strong') &&
      norm(viewer.textContent).includes('第一章 企业资质与项目经验') &&
      norm(viewer.textContent).includes('内嵌图片 1 张') &&
      pager && norm(pager.textContent).includes('共 9 个原文块 · 第 1 / 2 页');
  }, 'rich docx preview shows formatted text, table, image and first page', 20000);
  const richViewer = window.document.querySelector('.bd-doc-viewer');
  click(Array.from(richViewer.querySelectorAll('.bd-pager button')).find((button) => norm(button.textContent) === '下一页'), 'rich viewer next page');
  await waitFor(() => {
    const viewer = window.document.querySelector('.bd-doc-viewer');
    return viewer && norm(viewer.querySelector('.bd-pager').textContent).includes('第 2 / 2 页') &&
      norm(viewer.textContent).includes('第 7 个原文块') &&
      norm(viewer.textContent).includes('第2段服务保障说明');
  }, 'rich viewer second page', 15000);
  click(Array.from(window.document.querySelectorAll('.bd-doc-viewer button')).find((button) => norm(button.textContent) === '关闭'), 'close rich viewer');
  await waitFor(() => !window.document.querySelector('.bd-doc-viewer'), 'rich viewer closed');
  console.log('UI M11 PASS: rich original document viewer preserves table/image/bold and paginates');

  // M11: multi-select on the material library can delete selected records in
  // one user action, while selection state is visible and auditable.
  const searchAgain = window.document.querySelector('.bd-search');
  setInputValue(window, searchAgain, '');
  await waitFor(() => window.document.querySelectorAll('.bd-material-item').length === 6,
    'library first page after clearing filter', 15000);
  const selectable = Array.from(window.document.querySelectorAll('.bd-material-item input[type=checkbox]'));
  assert.equal(selectable.length, 6, 'first page should show all six selectable assets');
  click(selectable[0], 'select first asset');
  click(selectable[1], 'select second asset');
  const bulkDelete = await waitFor(() => findButton(window.document, '删除选中（2）'),
    'bulk-delete button for two selected assets', 10000);
  click(bulkDelete, 'bulk delete two selected assets');
  const remainingAssets = await waitFor(async () => {
    const response = await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`);
    const data = (await response.json()).data;
    return data.items.length === 4 ? data.items : null;
  }, 'bulk delete persisted and list refreshed', 20000);
  assert.equal(remainingAssets.length, 4, 'two of six assets should have been deleted');
  await waitFor(() => window.document.querySelectorAll('.bd-material-item').length === 4,
    'material library reflects batch deletion', 15000);
  console.log('UI M11 PASS: material multi-select + batch deletion persisted through API');

  // M11: an uploaded proof file is kept as a rich source for a structured
  // evidence record and can be read back (tables/images/bold) from the ledger.
  const evidenceForm = new FormData();
  evidenceForm.append('kind', 'personnel');
  evidenceForm.append('file', new Blob([fs.readFileSync(path.join(fixtures, 'rich-viewer.docx'))],
    { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }), '人员证明.docx');
  const evidenceParseResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/evidence/parse`, { method: 'POST', body: evidenceForm });
  assert.ok(evidenceParseResponse.ok, 'evidence parser should return a rich draft');
  const evidenceDraft = (await evidenceParseResponse.json()).data;
  assert.ok(evidenceDraft.richHtml.includes('<table') && evidenceDraft.richHtml.includes('<img') && evidenceDraft.richHtml.includes('<strong'),
    'structured evidence draft should preserve formatted text, tables and images');
  const evidenceSave = await fetch(`${base}/bid-doc/api/projects/${project.id}/evidence`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      kind: 'personnel', recordKey: '张三|UI-M11-RICH',
      payload: { name: '张三', certName: '项目管理师', certNo: 'UI-M11-RICH', level: '高级', major: '项目管理', issuer: '测试机构' },
      richHtml: evidenceDraft.richHtml, richName: evidenceDraft.richName, richSha: evidenceDraft.richSha,
    }),
  });
  assert.ok(evidenceSave.ok, 'structured evidence with rich source should save');
  const structuredSection = window.document.querySelector('#bd-structured-evidence');
  assert.ok(structuredSection, 'structured evidence section should exist');
  click(Array.from(structuredSection.querySelectorAll('button')).find((button) => norm(button.textContent) === '刷新'),
    'refresh structured evidence ledger');
  const viewSource = await waitFor(() => Array.from(window.document.querySelectorAll('#bd-structured-evidence button'))
    .find((button) => norm(button.textContent) === '查看原始材料'), 'view structured evidence original source', 15000);
  click(viewSource, 'open structured evidence source viewer');
  const evidenceViewer = await waitFor(() => window.document.querySelector('.bd-modal-back[aria-label="结构化证据原始材料"]'),
    'structured evidence source modal', 15000);
  await waitFor(() => {
    const body = evidenceViewer.querySelector('.bd-rich-content');
    return body && body.querySelector('table') && body.querySelector('img') && body.querySelector('strong');
  }, 'structured evidence rich viewer shows table, image, strong', 15000);
  click(evidenceViewer.querySelector('button[title="关闭"]'), 'close structured evidence source modal');
  await waitFor(() => !window.document.querySelector('.bd-modal-back[aria-label="结构化证据原始材料"]'),
    'structured evidence source modal closes', 10000);
  console.log('UI M11 PASS: structured evidence keeps and displays original rich document with table/image/bold');

  // M13: a never-configured review policy is not rendered as a blank box.
  // The UI explains why it is empty and offers a clearly labelled editable
  // skeleton; machine-readable keys stay in the JSON, never as bare labels.
  click(findNavTab(window.document, '检查与问题'), 'M13 check tab');
  await waitFor(() => window.document.querySelector('.bd-check-layout'), 'M13 check layout', 30000);
  const policyEditor = await waitFor(() => window.document.querySelector('.bd-policy-editor'), 'policy editor', 15000);
  assert.ok(norm(policyEditor.textContent).includes('此项目还没有保存过评审策略'),
    'an unconfigured policy must explain why it is empty');
  assert.ok(norm(window.document.querySelector('.bd-check-aside').textContent).includes('尚未保存 · 使用默认模板或编辑配置'),
    'unconfigured policy summary should be explicit');
  const policyTextarea = policyEditor.querySelector('textarea');
  const policySkeleton = JSON.parse(policyTextarea.value);
  assert.ok(policySkeleton.G5 && policySkeleton.G14 && policySkeleton.G17 && policySkeleton.G34,
    'reference skeleton should expose the configurable rule groups');
  assert.ok(policyTextarea.value.includes('"required"') && policyTextarea.value.includes('"minMatchRatio"'),
    'skeleton should stay as clearly editable machine-readable JSON');

  // The check tab used to show only static-looking issues. Fill the reviewer,
  // select an issue, register one acknowledgement and then bulk-confirm all
  // remaining non-blocking issues. This runs against the isolated test DB.
  const checkBefore = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/checks`)).json()).data.run;
  const openAckBefore = (checkBefore.issues || []).filter((issue) => issue.severity !== 'blocker' && issue.status !== 'acknowledged');
  assert.ok(openAckBefore.length > 0, 'fixture should leave non-blocking confirmations for the reviewer');
  const reviewerInput = window.document.querySelector('.bd-review-tools input.bd-input');
  setInputValue(window, reviewerInput, '界面复核人');
  const firstAckCard = await waitFor(() => {
    const card = Array.from(window.document.querySelectorAll('.bd-issue-card'))
      .find((item) => item.querySelector('input[type=checkbox]'));
    return card || null;
  }, 'first clickable manual confirmation card', 15000);
  click(firstAckCard.querySelector('input[type=checkbox]'), 'select one manual confirmation');
  const selectedAckButton = await waitFor(() => {
    const button = findButtonContaining(window.document, '确认所选（1）');
    return button && !button.disabled ? button : null;
  }, 'selected acknowledgement button enabled', 10000);
  const ackOne = await waitFor(() => {
    const button = Array.from(firstAckCard.querySelectorAll('button')).find((item) => norm(item.textContent) === '登记人工确认');
    return button && !button.disabled ? button : null;
  }, 'single manual acknowledgement enabled', 10000);
  click(ackOne, 'acknowledge one manual confirmation');
  await waitFor(async () => {
    const checks = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/checks`)).json()).data;
    const open = (checks.run.issues || []).filter((issue) => issue.severity !== 'blocker' && issue.status !== 'acknowledged');
    return open.length < openAckBefore.length;
  }, 'single manual acknowledgement persisted', 20000);
  assert.ok(norm(selectedAckButton.textContent).includes('确认所选（0）'),
    'single acknowledgement clears that row from selection');
  const ackAllButton = await waitFor(() => {
    const button = Array.from(window.document.querySelectorAll('button'))
      .find((item) => /^全部确认（\d+）$/.test(norm(item.textContent)));
    return button && !button.disabled ? button : null;
  }, 'bulk manual acknowledgement enabled', 15000);
  click(ackAllButton, 'acknowledge all remaining non-blocking issues');
  await waitFor(() => norm(window.document.body.textContent).includes('当前版本没有阻断项，可进行人工复核并记录签认'),
    'review ready after all confirmations', 30000);
  const attestBox = await waitFor(() => window.document.querySelector('.bd-attest-row input[type=checkbox]'),
    'signoff attestation checkbox', 15000);
  click(attestBox, 'attest current version');
  const signButton = await waitFor(() => {
    const button = findButton(window.document, '记录当前版本签认');
    return button && !button.disabled ? button : null;
  }, 'signoff button enabled after review', 15000);
  click(signButton, 'record current version signoff');
  await waitFor(() => {
    const link = findButtonContaining(window.document, '去生成签认候选稿');
    return link && !link.disabled;
  }, 'signed export available after signoff', 30000);
  console.log('UI M13 PASS: empty policy explained + row and bulk manual confirmations persist + signoff');

  // M13: signed export is a background job. Switch away immediately and
  // verify that the SQL worker finishes the same job without the page open.
  const beforeSignedExports = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/exports`)).json()).data;
  const beforeSignedJobs = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
  const maxJobBefore = Math.max(0, ...beforeSignedJobs.map((item) => Number(item.id)));
  click(findButtonContaining(window.document, '去生成签认候选稿'), 'go to signed delivery');
  const signedAction = await waitFor(() => {
    const button = findButton(window.document, '生成签认候选稿');
    return button && !button.disabled ? button : null;
  }, 'enabled signed export action', 30000);
  click(signedAction, 'submit signed export background job');
  const signedJob = await waitFor(async () => {
    const jobs = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    return jobs.find((item) => item.kind === 'export_document' && Number(item.id) > maxJobBefore) || null;
  }, 'signed export job queued', 15000);
  click(findNavTab(window.document, '项目总览'), 'switch away while signed export continues');
  await waitFor(() => norm(window.document.querySelector('.bd-nav-active')?.textContent).includes('项目总览'),
    'overview active during background export', 15000);
  const finishedSignedJob = await waitFor(async () => {
    const jobs = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    const job = jobs.find((item) => Number(item.id) === Number(signedJob.id));
    return job && !['queued', 'running'].includes(job.status) ? job : null;
  }, 'signed export completes after leaving delivery page', 120000);
  assert.equal(finishedSignedJob.status, 'succeeded', JSON.stringify(finishedSignedJob));
  click(findNavTab(window.document, '预览与交付'), 'return to delivery after background signed export');
  await waitFor(async () => {
    const rows = Array.from(window.document.querySelectorAll('.bd-export-row'));
    return rows.length === beforeSignedExports.length + 1 &&
      rows.some((row) => norm(row.textContent).includes('签认候选稿·非电子签章'));
  }, 'signed export row appears on return', 30000);
  const exportsAfterSigned = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/exports`)).json()).data;
  const signedRow = exportsAfterSigned.find((item) => item.mode === 'signed');
  assert.ok(signedRow && signedRow.render && signedRow.render.status === 'completed',
    'signed export should auto-render and retain its completed render record');
  console.log('UI M13 PASS: signed export job completed after navigating away, auto-render persisted');

  // M13: manual render is also queued; the selected draft row updates after
  // the worker finishes even though the user is looking at another tab.
  const draftItemForRender = await waitFor(() => {
    const item = Array.from(window.document.querySelectorAll('.bd-export-item'))
      .find((node) => norm(node.querySelector('.bd-export-row')?.textContent).includes('完整草案·未签认') &&
        Array.from(node.querySelectorAll('button')).some((button) => norm(button.textContent) === '渲染并回读' && !button.disabled));
    return item || null;
  }, 'draft row waiting for manual render', 15000);
  click(Array.from(draftItemForRender.querySelectorAll('button')).find((button) => norm(button.textContent) === '渲染并回读'),
    'submit manual background render');
  const renderJob = await waitFor(async () => {
    const jobs = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    return jobs.find((item) => item.kind === 'render_document' && Number(item.id) > maxJobBefore) || null;
  }, 'manual render job queued', 15000);
  click(findNavTab(window.document, '检查与问题'), 'switch away while render continues');
  await waitFor(() => norm(window.document.querySelector('.bd-nav-active')?.textContent).includes('检查与问题'),
    'check tab active during background render', 15000);
  const finishedRenderJob = await waitFor(async () => {
    const jobs = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    const job = jobs.find((item) => Number(item.id) === Number(renderJob.id));
    return job && !['queued', 'running'].includes(job.status) ? job : null;
  }, 'manual render completes after leaving delivery page', 120000);
  assert.equal(finishedRenderJob.status, 'succeeded', JSON.stringify(finishedRenderJob));
  click(findNavTab(window.document, '预览与交付'), 'return to delivery after background render');
  await waitFor(() => Array.from(window.document.querySelectorAll('.bd-export-item'))
    .some((item) => norm(item.querySelector('.bd-export-row')?.textContent).includes('完整草案·未签认') &&
      norm(item.textContent).includes('便携文档回读通过')),
    'rendered draft row shows completed readback on return', 30000);
  console.log('UI M13 PASS: manual render job completed after navigating away and UI refreshed');

  // The right-hand delivery checklist is an actual checklist, persisted per
  // project in localStorage rather than static decoration.
  const deliveryChecklist = await waitFor(() => window.document.querySelector('.bd-checklist-static'),
    'editable delivery checklist', 15000);
  const checklistBoxes = Array.from(deliveryChecklist.querySelectorAll('input[type=checkbox]'));
  assert.equal(checklistBoxes.length, 6, 'delivery checklist should expose six manual checks');
  assert.equal(checklistBoxes[0].checked, false, 'checklist starts unchecked for this project');
  click(checklistBoxes[0], 'tick first delivery checklist item');
  await waitFor(() => window.document.querySelector('.bd-checklist-static input[type=checkbox]')?.checked === true,
    'delivery checklist checkbox toggles', 10000);
  assert.ok(JSON.parse(window.localStorage.getItem('bd-delivery-checklist-' + project.id) || '[]').includes(0),
    'delivery checklist state should be saved per project');
  click(window.document.querySelector('.bd-checklist-static input[type=checkbox]'), 'restore first checklist item');
  await waitFor(() => window.document.querySelector('.bd-checklist-static input[type=checkbox]')?.checked === false,
    'delivery checklist checkbox clears', 10000);
  console.log('UI M13 PASS: delivery manual checklist is clickable and persisted per project');

  // M15: new patent evidence type, structured batch rekind/delete, and whole-file
  // media deletion. Everything here runs in the isolated test database.
  const m15Evidence = [];
  for (const [name, key] of [['M15甲', 'M15甲|UI-M15-A'], ['M15乙', 'M15乙|UI-M15-B']]) {
    const response = await fetch(`${base}/bid-doc/api/projects/${project.id}/evidence`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'personnel', recordKey: key,
        payload: { name, certName: 'M15 分类验收证明', certNo: 'M15-' + name, level: '高级', major: '验收测试', issuer: '自动测试' } }),
    });
    assert.ok(response.ok, 'M15 structured fixture should be created');
  }
  const beforeMediaCount = ((await (await fetch(`${base}/bid-doc/api/projects/${project.id}/media`)).json()).data.items || []).length;
  const mediaForm = new FormData();
  mediaForm.append('file', new Blob([fs.readFileSync(path.join(fixtures, 'media-two-images.docx'))],
    { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }), 'M15多图专利证据.docx');
  mediaForm.append('title', 'M15 多图专利证据');
  mediaForm.append('kind', 'patent');
  mediaForm.append('caption', '用于验证专利分类及整份原件删除');
  mediaForm.append('groupByChapter', '1');
  mediaForm.append('background', '0');
  const mediaUpload = await fetch(`${base}/bid-doc/api/projects/${project.id}/media`, { method: 'POST', body: mediaForm });
  assert.ok(mediaUpload.ok, 'M15 two-image media fixture should upload');
  const mediaUploaded = (await mediaUpload.json()).data;
  const uploadedMediaRows = Array.isArray(mediaUploaded.created) ? mediaUploaded.created : [];
  assert.equal(uploadedMediaRows.length, 2, 'two embedded Word images should become two media records');
  assert.ok(uploadedMediaRows.every((row) => row.kind === 'patent'), 'uploaded images should keep the patent type');

  click(findNavTab(window.document, '素材与证据'), 'return to materials for M15 checks');
  const structuredSectionM15 = await waitFor(() => {
    const section = window.document.querySelector('#bd-structured-evidence');
    return section && section.querySelectorAll('.bd-material-item input[type=checkbox]').length >= 3 ? section : null;
  }, 'M15 structured ledger with seeded personnel', 30000);
  const structuredKindOptions = Array.from(window.document.querySelector('#bd-struct-kind').options).map((option) => [option.value, norm(option.textContent)]);
  assert.ok(structuredKindOptions.some(([value, label]) => value === 'patent' && label === '专利'), 'structured form should offer 专利');
  const pageSizeSelects = await waitFor(() => {
    const selects = Array.from(window.document.querySelectorAll('.bd-page-size-select'));
    // The shared Pager is hidden for an empty list (for example a project with
    // no templates yet); this fixture has assets, media and structured rows.
    return selects.length >= 3 ? selects : null;
  }, 'page-size controls on non-empty asset, media and structured lists', 20000);
  assert.ok(pageSizeSelects.every((select) => Array.from(select.options).map((option) => option.value).join(',') === '10,20,50,100,200'),
    'all material/evidence lists should share the 10/20/50/100/200 page-size choices');
  console.log('UI M15 PASS: patent kinds and configurable page sizes rendered on material/evidence lists');

  const evidenceIdSet = new Set(((await (await fetch(`${base}/bid-doc/api/projects/${project.id}/evidence`)).json()).data.items || [])
    .filter((item) => ['M15甲|UI-M15-A', 'M15乙|UI-M15-B'].includes(item.recordKey)).map((item) => Number(item.id)));
  assert.equal(evidenceIdSet.size, 2, 'two M15 evidence fixtures should be listed');
  const m15Boxes = Array.from(structuredSectionM15.querySelectorAll('.bd-material-item input[type=checkbox][title="选中该结构化记录"]'))
    .filter((box) => box.getAttribute('aria-label').includes('M15'));
  assert.equal(m15Boxes.length, 2, 'structured ledger should expose M15 row checkboxes');
  m15Boxes.forEach((box) => click(box, 'select M15 structured evidence'));
  const rekindSelect = await waitFor(() => window.document.querySelector('select[aria-label="批量修改证据分类"]'),
    'batch evidence kind selector', 10000);
  setInputValue(window, rekindSelect, 'patent');
  const rekindButton = await waitFor(() => {
    const button = Array.from(window.document.querySelectorAll('#bd-structured-evidence button'))
      .find((item) => norm(item.textContent) === '改为专利');
    return button && !button.disabled ? button : null;
  }, 'batch change evidence kind action', 10000);
  click(rekindButton, 'batch change selected evidence to patent');
  await waitFor(async () => {
    const items = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/evidence`)).json()).data.items || [];
    return Array.from(evidenceIdSet).every((id) => items.some((item) => Number(item.id) === id && item.kind === 'patent'));
  }, 'batch evidence kind persisted', 20000);
  await waitFor(() => Array.from(structuredSectionM15.querySelectorAll('.bd-material-item'))
    .filter((item) => item.getAttribute('aria-label') === null && /M15[甲乙]/.test(norm(item.textContent))).length >= 2,
    'structured ledger re-renders records after batch rekind', 10000);
  console.log('UI M15 PASS: selected structured evidence rows can be batch reclassified to patent');

  const m15BoxesAfterRekind = await waitFor(() => {
    const boxes = Array.from(structuredSectionM15.querySelectorAll('.bd-material-item input[type=checkbox][title="选中该结构化记录"]'))
      .filter((box) => /^选中结构化记录 M15[甲乙]$/.test(box.getAttribute('aria-label')));
    return boxes.length === 2 ? boxes : null;
  }, 'reclassified M15 rows reselectable', 10000);
  m15BoxesAfterRekind.forEach((box) => click(box, 'select reclassified M15 evidence for deletion'));
  const deleteEvidenceButton = await waitFor(() => {
    const button = Array.from(structuredSectionM15.querySelectorAll('button'))
      .find((item) => norm(item.textContent) === '删除选中（2）');
    return button && !button.disabled ? button : null;
  }, 'batch delete evidence action', 10000);
  click(deleteEvidenceButton, 'batch delete selected structured evidence');
  await waitFor(async () => {
    const items = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/evidence`)).json()).data.items || [];
    return !Array.from(evidenceIdSet).some((id) => items.some((item) => Number(item.id) === id));
  }, 'batch deleted structured records removed', 20000);
  console.log('UI M15 PASS: selected structured evidence rows can be batch deleted');

  const mediaCard = await waitFor(() => window.document.querySelector('.bd-media-card'), 'M15 media card', 15000);
  const mediaKindOptions = Array.from(mediaCard.querySelector('#bd-media-kind').options).map((option) => option.value);
  assert.ok(mediaKindOptions.includes('patent'), 'media form should offer patent type');
  let m15MediaGroup = null;
  await waitFor(() => {
    m15MediaGroup = Array.from(mediaCard.querySelectorAll('.bd-media-group'))
      .find((group) => norm(group.querySelector('strong')?.textContent).includes('M15多图专利证据'));
    return m15MediaGroup ? true : false;
  }, 'M15 two-image media group rendered', 15000);
  const deleteGroupButton = Array.from(m15MediaGroup.querySelectorAll('button'))
    .find((button) => norm(button.textContent) === '删除本原文件（2 张）');
  assert.ok(deleteGroupButton, 'media group should expose whole-file deletion action');
  click(deleteGroupButton, 'delete whole media source file');
  await waitFor(async () => {
    const items = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/media`)).json()).data.items || [];
    return items.length === beforeMediaCount && !items.some((item) => String(item.title || '').includes('M15 多图专利证据'));
  }, 'whole media source group deleted from API', 20000);
  await waitFor(() => !Array.from(mediaCard.querySelectorAll('.bd-media-group strong'))
    .some((node) => norm(node.textContent).includes('M15多图专利证据')), 'deleted media group removed from UI', 15000);
  console.log('UI M15 PASS: patent media upload and whole-original-file deletion reflected in UI and API');

  // M16: the editable prompt is the instruction actually sent to the model,
  // missing references are actionable, unused material can be appended, and a
  // full reject/rewrite starts a fresh review round without destroying exports.
  click(findNavTab(window.document, '写作与采纳'), 'writing tab for M16 prompt checks');
  const promptAudit = await waitFor(() => {
    const card = window.document.querySelector('.bd-audit-card');
    const textarea = window.document.querySelector('.bd-prompt-textarea');
    return card && textarea && norm(card.textContent).includes('素材与证据引用检查') ? { card, textarea } : null;
  }, 'M16 prompt audit and editor', 30000);
  assert.ok(norm(window.document.body.textContent).includes('本章写作提示词'), 'each selected section should expose its writing prompt');
  assert.ok(promptAudit.textarea.value.length > 20, 'default section prompt should be visible');

  const savedPromptAuditBefore = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/prompt-audit`)).json()).data;
  const declared = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data.items;
  const declaredParentIds = new Set(declared.map((item) => item.parent_id).filter((id) => id != null));
  const leavesNow = declared.filter((item) => Number(item.level) >= 2 && !declaredParentIds.has(item.id));
  assert.ok(leavesNow.length >= 2 && leavesNow.every((item) => Number(item.accepted_version) > 0), 'M16 reset fixture should begin with all sections adopted');
  const promptTarget = leavesNow[0];
  const missingMaterialName = 'M16不存在的专项资质材料';
  const customPrompt = [
    '【M16界面验收】只依据本项目技术规范书写出可执行响应，不写空泛说明。',
    '必须引用既有素材：@素材[验收素材-1]',
    `必须引用尚缺材料：@素材[${missingMaterialName}]`,
  ].join('\n');
  setInputValue(window, promptAudit.textarea, customPrompt);
  const saveCustomPrompt = await waitFor(() => {
    const button = findButton(window.document, '保存为自定义提示词');
    return button && !button.disabled ? button : null;
  }, 'save custom section prompt action', 10000);
  click(saveCustomPrompt, 'save custom section prompt');
  await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/sections/${promptTarget.id}/prompt`)).json()).data;
    return data.custom === true && data.promptText === customPrompt;
  }, 'custom prompt persisted', 15000);
  await waitFor(() => {
    const body = window.document.querySelector('.bd-audit-body');
    const textarea = window.document.querySelector('.bd-prompt-textarea');
    return norm(window.document.querySelector('.bd-prompt-badges')?.textContent).includes('自定义 · 已保存') &&
      textarea && textarea.value === customPrompt && body && norm(body.textContent).includes(missingMaterialName) &&
      norm(body.textContent).includes('引用了不存在的材料') &&
      Array.from(body.querySelectorAll('button')).some((button) => norm(button.textContent) === '去上传 / 补传材料 →');
  }, 'saved prompt audit shows missing material and upload action', 20000);
  const uploadAction = Array.from(window.document.querySelector('.bd-audit-body').querySelectorAll('button'))
    .find((button) => norm(button.textContent) === '去上传 / 补传材料 →');
  click(uploadAction, 'go upload missing referenced material');
  await waitFor(() => norm(window.document.querySelector('.bd-nav-active')?.textContent).includes('素材与证据'),
    'M16 missing-material action opens materials tab', 10000);
  click(findNavTab(window.document, '写作与采纳'), 'return to writing prompt after upload check');
  await waitFor(() => window.document.querySelector('.bd-prompt-textarea')?.value === customPrompt, 'saved custom prompt reloaded', 25000);
  console.log('UI M16 PASS: section prompt is editable, persisted, and missing explicit references are actionable');

  // Append a real but previously unused material through the audit UI, save it,
  // and confirm both persistence and a lower unused count.
  const auditAfterFirstSave = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/prompt-audit`)).json()).data;
  const unusedBeforeAppend = Number(auditAfterFirstSave.summary.unused || 0);
  assert.ok(unusedBeforeAppend > 0, 'fixture should have unused active material before appending');
  const unusedAsset = (auditAfterFirstSave.unused || []).find((item) => item.category === 'asset');
  assert.ok(unusedAsset && unusedAsset.name, 'audit should expose an unused active asset');
  const appendedMaterialName = unusedAsset.name;
  const unusedRow = await waitFor(() => Array.from(window.document.querySelectorAll('.bd-audit-item'))
    .find((row) => norm(row.textContent).includes(appendedMaterialName) &&
      Array.from(row.querySelectorAll('button')).some((button) => norm(button.textContent) === '加入当前章节提示词' && !button.disabled)),
  'unused asset row with append action', 20000);
  click(Array.from(unusedRow.querySelectorAll('button')).find((button) => norm(button.textContent) === '加入当前章节提示词'),
    'append unused material reference to prompt');
  await waitFor(() => window.document.querySelector('.bd-prompt-textarea')?.value.includes(`@素材[${appendedMaterialName}]`),
    'appended reference shown in prompt editor', 10000);
  const saveAppendedPrompt = await waitFor(() => {
    const button = findButton(window.document, '保存本章提示词');
    return button && !button.disabled ? button : null;
  }, 'save appended prompt', 10000);
  click(saveAppendedPrompt, 'save prompt with appended unused material');
  const savedAppendedPrompt = await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/sections/${promptTarget.id}/prompt`)).json()).data;
    return data.custom === true && data.promptText.includes(`@素材[${appendedMaterialName}]`) ? data.promptText : null;
  }, 'appended prompt persisted', 15000);
  assert.ok(savedAppendedPrompt.includes(missingMaterialName), 'saved prompt should keep the missing reference for action');
  const auditAfterAppend = await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/prompt-audit`)).json()).data;
    return Number(data.summary.unused || 0) < unusedBeforeAppend && Number(data.summary.missingRefs || 0) >= 1 ? data : null;
  }, 'audit reports reduced unused references after append', 20000);
  assert.ok(Array.isArray(auditAfterAppend.unused), 'audit should list unused materials');
  console.log(`UI M16 PASS: appending an unused material persists and lowers unused count (${unusedBeforeAppend} -> ${auditAfterAppend.summary.unused})`);

  // M20: the writing roster is mandatory when active structured records
  // exist. Select a real record, name the reviewer and confirm in the UI.
  const rosterPanel = await waitFor(() => {
    const panel = window.document.getElementById('bd-writing-roster');
    return panel && panel.querySelector('.bd-roster-items input[type=checkbox]') ? panel : null;
  }, 'M20 writing roster panel with structured records', 20000);
  const rosterCheck = rosterPanel.querySelector('.bd-roster-items input[type=checkbox]');
  if (!rosterCheck.checked) click(rosterCheck, 'select structured evidence for the writing roster');
  const rosterActor = rosterPanel.querySelector('input[placeholder*="确认人"]');
  setInputValue(window, rosterActor, '名单确认人');
  const rosterConfirm = await waitFor(() => {
    const button = findButton(rosterPanel, '确认写作名单');
    return button && !button.disabled ? button : null;
  }, 'M20 confirm roster button enabled', 10000);
  click(rosterConfirm, 'confirm M20 writing roster');
  await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/writing-roster`)).json()).data;
    return data && data.confirmed && Object.values(data.selection || {}).reduce((n, ids) => n + ids.length, 0) > 0;
  }, 'M20 writing roster persisted as confirmed', 20000);
  console.log('UI M20 PASS: writing roster selects real evidence and confirms through the workbench');

  const activeSignoffsBefore = ((await (await fetch(`${base}/bid-doc/api/projects/${project.id}/signoffs`)).json()).data.items || [])
    .filter((item) => !item.revokedAt);
  assert.ok(activeSignoffsBefore.length > 0, 'fixture should have an active signoff before reset');
  const exportsBeforeReset = ((await (await fetch(`${base}/bid-doc/api/projects/${project.id}/exports`)).json()).data || [])
    .filter((item) => !item.isHistorical);
  assert.ok(exportsBeforeReset.length > 0, 'fixture should have a current-round export before reset');
  const oldExportId = exportsBeforeReset[0].id;
  const maxJobBeforeReset = Math.max(...((await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data || []).map((job) => Number(job.id)));
  const callsBeforeReset = llm.calls;
  const resetButton = await waitFor(() => {
    const button = findButton(window.document, '全部否决 / 重写');
    return button && !button.disabled ? button : null;
  }, 'reset all adopted candidates action', 15000);
  click(resetButton, 'open full reject/rewrite dialog');
  let resetModal = await waitFor(() => {
    const modal = window.document.querySelector('.bd-modal');
    return modal && norm(modal.textContent).includes('全部否决并重新开始本轮') ? modal : null;
  }, 'full reset dialog', 10000);
  let resetCheckbox = resetModal.querySelector('.bd-reset-check input[type=checkbox]');
  assert.ok(resetCheckbox && resetCheckbox.checked === true, 'reset dialog should default to regenerate all');
  click(resetCheckbox, 'switch first reset to reject only');
  const rejectOnly = await waitFor(() => {
    const button = findButton(resetModal, '仅否决全部当前轮');
    return button && !button.disabled ? button : null;
  }, 'reject-only confirmation action', 10000);
  click(rejectOnly, 'reject every candidate in current round without regeneration');
  await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data;
    return data.items.filter((item) => !declaredParentIds.has(item.id)).every((item) => Number(item.accepted_version) === 0 && !item.accepted_content);
  }, 'all accepted versions cleared by reject-only reset', 20000);
  const jobsAfterResetOnly = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data || [];
  assert.ok(!jobsAfterResetOnly.some((job) => Number(job.id) > maxJobBeforeReset && job.kind === 'generate_all'),
    'reject-only reset must not automatically queue generation');
  assert.equal(llm.calls, callsBeforeReset, 'reject-only reset must not call the model');
  const signoffsAfterReset = ((await (await fetch(`${base}/bid-doc/api/projects/${project.id}/signoffs`)).json()).data.items || []);
  assert.ok(activeSignoffsBefore.every((old) => signoffsAfterReset.some((item) => item.id === old.id && item.revokedAt)),
    'all active signoffs should be revoked by reset');
  const exportsAfterReset = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/exports`)).json()).data || [];
  assert.ok(exportsAfterReset.some((item) => item.id === oldExportId), 'old export record must survive reset');
  assert.ok(exportsAfterReset.filter((item) => item.id === oldExportId).every((item) => item.isHistorical === true),
    'old export should now be marked historical');
  const preservedExport = exportsAfterReset.find((item) => item.id === oldExportId);
  const preservedResponse = await fetch(`${base}/bid-doc/api/exports/${oldExportId}/download`);
  assert.ok(preservedResponse.ok, `old export should remain downloadable: HTTP ${preservedResponse.status}`);
  const preservedBytes = Buffer.from(await preservedResponse.arrayBuffer());
  assert.equal(preservedBytes.subarray(0, 2).toString('latin1'), 'PK', 'preserved old export should still be a DOCX');
  assert.ok(preservedExport && preservedExport.filename, 'historical export should retain its filename');
  // M17: rejecting every adoption deliberately unlocks the directory and sends
  // the project back to outline_candidate.  Editing/confirmation is required
  // before the writing workspace becomes active again.
  await waitFor(() => window.document.querySelector('.bd-empty') &&
    norm(window.document.querySelector('.bd-empty').textContent).includes('请先确认底册与目录') &&
    findButtonContaining(window.document, '去计划与目录'), 'writing page asks for outline re-confirmation after reject-only reset', 20000);
  click(findNavTab(window.document, '计划与目录'), 'open unlocked plan after rejecting all adopted sections');
  const reconfirm = await waitFor(() => {
    const button = findButton(window.document, '确认并固定目录');
    return button && !button.disabled ? button : null;
  }, 'outline becomes editable and confirmable after reject-only reset', 20000);
  click(reconfirm, 're-confirm outline after reject-only reset');
  await waitFor(() => norm(window.document.querySelector('.bd-nav-active')?.textContent).includes('计划与目录') &&
    findButtonContaining(window.document, '进入写作'), 'reconfirmed outline unlocked for next round', 20000);
  click(findNavTab(window.document, '写作与采纳'), 'return to writing after reconfirming outline');
  await waitFor(() => window.document.querySelectorAll('.bd-tree-leaf.bd-tree-clickable').length >= leavesNow.length &&
    Array.from(window.document.querySelectorAll('.bd-tree-leaf.bd-tree-clickable')).every((item) => !norm(item.textContent).includes('已采纳第')), 
    'writing UI shows all sections unaccepted after reject-only reset', 20000);
  console.log('UI M16 PASS: reject-only reset clears all accepted versions, revokes signoff, and preserves historical export files');

  const resetButtonAgain = await waitFor(() => {
    const button = findButton(window.document, '全部否决 / 重写');
    return button && !button.disabled ? button : null;
  }, 'reset action available for full regenerate', 15000);
  click(resetButtonAgain, 'open full reset dialog with regeneration');
  resetModal = await waitFor(() => {
    const modal = window.document.querySelector('.bd-modal');
    return modal && norm(modal.textContent).includes('全部否决并重新开始本轮') ? modal : null;
  }, 'full reset regenerate dialog', 10000);
  resetCheckbox = resetModal.querySelector('.bd-reset-check input[type=checkbox]');
  assert.ok(resetCheckbox && resetCheckbox.checked === false, 'reset dialog remembers unchecked state after first reject-only reset');
  click(resetCheckbox, 'enable regenerate all in reset dialog');
  const resetInstruction = '【M16全局重写】严格按本项目技术规范书与模板重写，不沿用上一轮正文。';
  const resetTextarea = await waitFor(() => resetModal.querySelector('textarea'), 'global rewrite instruction editor', 10000);
  setInputValue(window, resetTextarea, resetInstruction);
  const regenerateAllButton = await waitFor(() => {
    const button = findButton(resetModal, '否决全部并立即重写');
    return button && !button.disabled ? button : null;
  }, 'confirm full reset and regenerate action', 10000);
  click(regenerateAllButton, 'reject all current candidates and immediately regenerate all sections');
  const resetJob = await waitFor(async () => {
    const jobs = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data || [];
    return jobs.find((job) => Number(job.id) > maxJobBeforeReset && job.kind === 'generate_all') || null;
  }, 'full reset regenerate job queued', 20000);
  click(findNavTab(window.document, '素材与证据'), 'leave writing page while full reset regeneration runs');
  await waitFor(() => norm(window.document.querySelector('.bd-nav-active')?.textContent).includes('素材与证据'),
    'materials tab active during background full regeneration', 15000);
  const finishedResetJob = await waitFor(async () => {
    const jobs = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data || [];
    const job = jobs.find((item) => Number(item.id) === Number(resetJob.id));
    return job && !['queued', 'running'].includes(job.status) ? job : null;
  }, 'full reset regeneration finishes in background', 90000);
  assert.equal(finishedResetJob.status, 'succeeded', JSON.stringify(finishedResetJob));
  assert.equal(llm.calls, callsBeforeReset + leavesNow.length, 'full reset must regenerate every leaf exactly once');
  const resetPrompts = llm.prompts.slice(-leavesNow.length);
  assert.ok(resetPrompts.some((text) => text.includes('【M16界面验收】') && text.includes(`@素材[${appendedMaterialName}]`)),
    'rewritten candidate should receive the saved custom section prompt with appended reference');
  assert.ok(resetPrompts.every((text) => text.includes('【M16全局重写】')), 'every rewritten section should receive the global rewrite instruction');
  const postResetOutline = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data.items;
  const postResetLeaves = postResetOutline.filter((item) => !declaredParentIds.has(item.id));
  assert.ok(postResetLeaves.every((item) => Number(item.accepted_version) === 0 && !item.accepted_content),
    'regenerated candidates must wait for fresh human adoption');
  const promptAfterReset = (await (await fetch(`${base}/bid-doc/api/sections/${promptTarget.id}/prompt`)).json()).data;
  assert.ok(promptAfterReset.custom === true && promptAfterReset.promptText.includes(`@素材[${appendedMaterialName}]`),
    'full reset should preserve saved prompt configuration');

  click(findNavTab(window.document, '写作与采纳'), 'return to writing after full reset regeneration');
  const postResetAdoptAll = await waitFor(() => {
    const button = findButton(window.document, '批量采纳候选');
    return button && !button.disabled ? button : null;
  }, 'bulk adoption available after fresh regeneration', 30000);
  click(postResetAdoptAll, 'bulk adopt all freshly regenerated candidates');
  const adoptedAfterReset = await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data;
    const rows = data.items.filter((item) => !declaredParentIds.has(item.id));
    return rows.length === leavesNow.length && rows.every((item) => Number(item.accepted_version) > 0 && item.accepted_content) ? rows : null;
  }, 'all regenerated candidates adopted into the new round', 30000);
  const rewrittenTarget = adoptedAfterReset.find((item) => item.id === promptTarget.id);
  assert.ok(rewrittenTarget && Number(rewrittenTarget.accepted_version) > 0 && rewrittenTarget.accepted_version !== promptTarget.accepted_version,
    'regenerated target should be a fresh version rather than the old human edition');
  assert.ok(!rewrittenTarget.accepted_content.includes('人工核对：本节数值与来源已复核'),
    'rewritten content must not silently retain the old human-edited body');

  click(findNavTab(window.document, '预览与交付'), 'delivery tab after full rewrite round');
  await waitFor(() => {
    const row = window.document.querySelector('.bd-export-row');
    const body = norm(window.document.body.textContent);
    return row && body.includes('历史留存') && row.textContent.includes('历史留存');
  }, 'old current-round export is visibly marked historical after reset', 30000);
  const exportsAfterReadopt = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/exports`)).json()).data || [];
  assert.ok(exportsAfterReadopt.some((item) => item.id === oldExportId && item.isHistorical === true),
    'old export remains historical even after adopting the new round');
  assert.ok(!exportsAfterReadopt.some((item) => item.id !== oldExportId && item.isHistorical === false),
    'rewriting and adopting alone must not silently create a new current-round export');
  console.log('UI M16 PASS: regenerate-all uses saved prompt + global instruction, new round requires fresh adoption, old export stays historical');

  // M18: shared tree folding controls, click-to-open outline links (closed by
  // default), adopted/linked markers, reopen-prior-to-fixing and drag-to-reorder.
  const m18Outline = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data.items;
  const m18LinkTarget = m18Outline.find((item) => Number(item.level) === 2 && item.is_leaf === true);
  assert.ok(m18LinkTarget, 'M18 fixture should contain a level-2 leaf for a template link');
  const m18TemplateName = 'M18目录关联模板.docx';
  const m18TemplateForm = new FormData();
  m18TemplateForm.append('role', 'reference');
  m18TemplateForm.append('file', new Blob([fs.readFileSync(path.join(fixtures, '技术规范书.docx'))],
    { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }), m18TemplateName);
  const m18TemplateResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/templates`, { method: 'POST', body: m18TemplateForm });
  assert.ok(m18TemplateResponse.ok, `M18 template upload should work: HTTP ${m18TemplateResponse.status}`);
  const m18Template = (await m18TemplateResponse.json()).data;
  const m18LinkResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/outline/links`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ outlineId: m18LinkTarget.id, resourceKind: 'template', resourceId: m18Template.id }),
  });
  assert.ok(m18LinkResponse.ok, `M18 outline link should be created: HTTP ${m18LinkResponse.status}`);
  click(findNavTab(window.document, '计划与目录'), 'M18 open plan page for folding and link controls');
  await waitFor(() => {
    const labels = ['全部展开', '全部收起', '折叠二级', '折叠三级'];
    return labels.every((label) => {
      const button = findButton(window.document, label);
      return button && !button.disabled;
    }) && window.document.querySelectorAll('.bd-outline-leaf').length > 0;
  }, 'M18 four outline fold modes and leaf rows', 30000);
  const planLeafCount = () => window.document.querySelectorAll('.bd-outline-list .bd-outline-leaf').length;
  const expandedLeafCount = planLeafCount();
  assert.ok(norm(window.document.body.textContent).includes('已关联模板 1'), 'plan outline should mark a linked template');
  assert.equal(window.document.querySelectorAll('.bd-outline-link-box').length, 0, 'link dropdowns should be collapsed by default');
  assert.ok(window.document.querySelectorAll('.bd-outline-link-collapsed .bd-outline-link-toggle').length > 0,
    'each level-2/3 node should expose a compact click-to-open link control');
  const linkedLeaf = Array.from(window.document.querySelectorAll('.bd-outline-leaf')).find((leaf) => {
    const marks = leaf.querySelector('.bd-link-marks');
    return marks && norm(marks.textContent).includes('已关联模板 1');
  });
  assert.ok(linkedLeaf, 'linked level-2 leaf should be present');
  const linkedToggle = linkedLeaf.querySelector('.bd-outline-link-collapsed .bd-outline-link-toggle');
  assert.ok(linkedToggle, 'linked leaf should have a closed link-toggle button');
  click(linkedToggle, 'expand linked template dropdown on demand');
  await waitFor(() => {
    const box = window.document.querySelector('.bd-outline-link-box');
    return box && norm(box.textContent).includes(m18TemplateName);
  }, 'link dropdown opens and shows the linked template', 10000);

  click(findButton(window.document, '全部收起'), 'M18 collapse all outline roots');
  await waitFor(() => planLeafCount() === 0, 'M18 all roots folded and leaves hidden', 10000);
  click(findButton(window.document, '全部展开'), 'M18 expand all outline roots');
  await waitFor(() => planLeafCount() === expandedLeafCount, 'M18 all leaves restored after expand', 10000);
  console.log('UI M18 PASS: all expand/collapse, template badge, and opt-in link dropdown');

  const reopenM18 = await waitFor(() => {
    const button = findButton(window.document, '退回固定前编辑');
    return button && !button.disabled ? button : null;
  }, 'M18 reopen-before-fixed control on locked plan', 10000);
  click(reopenM18, 'reopen locked outline before fixation');
  const reopenedM18 = await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data;
    return data.stage === 'outline_candidate' && data.items.every((item) => Number(item.accepted_version) === 0) ? data : null;
  }, 'M18 reopened outline clears adoption and returns to editable candidate stage', 20000);
  await waitFor(() => {
    const handles = window.document.querySelectorAll('.bd-outline-leaf .bd-drag-handle[draggable="true"]');
    return handles.length > 0 && !findButton(window.document, '退回固定前编辑');
  }, 'M18 editable directory exposes drag handles', 20000);

  // The base UI fixture is shallow (roots + level-2 leaves). After reopen, add
  // children to exercise the two deeper fold modes against real hierarchy.
  const m18ChildResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/outline/items`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ parentId: m18LinkTarget.id, title: 'M18三级折叠测试' }),
  });
  assert.ok(m18ChildResponse.ok, `M18 add level-3 child should work: HTTP ${m18ChildResponse.status}`);
  const m18Child = (await m18ChildResponse.json()).data;
  const m18GrandchildResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/outline/items`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ parentId: m18Child.id, title: 'M18四级折叠测试' }),
  });
  assert.ok(m18GrandchildResponse.ok, `M18 add level-4 grandchild should work: HTTP ${m18GrandchildResponse.status}`);
  click(findNavTab(window.document, '资料与底册'), 'M18 leave plan to reload newly added nested leaves');
  await waitFor(() => norm(window.document.body.textContent).includes('上传采购资料'), 'M18 navigated away', 15000);
  click(findNavTab(window.document, '计划与目录'), 'M18 return to editable plan with deeper hierarchy');
  await waitFor(() => {
    const labels = ['全部展开', '全部收起', '折叠二级', '折叠三级'];
    return labels.every((label) => {
      const button = findButton(window.document, label);
      return button && !button.disabled;
    }) && window.document.querySelectorAll('.bd-outline-leaf').length === expandedLeafCount;
  }, 'M18 deeply nested outline reloaded with all leaves visible', 20000);
  const m18DeepLeafCount = planLeafCount();
  click(findButton(window.document, '折叠二级'), 'M18 fold children under level-2 branches');
  await waitFor(() => planLeafCount() < m18DeepLeafCount, 'M18 level-2 fold hides deeper leaves', 10000);
  click(findButton(window.document, '全部展开'), 'M18 expand deeper hierarchy again');
  await waitFor(() => planLeafCount() === m18DeepLeafCount, 'M18 deeper leaves restored', 10000);
  click(findButton(window.document, '折叠三级'), 'M18 fold children under level-3 branches');
  await waitFor(() => planLeafCount() < m18DeepLeafCount, 'M18 level-3 fold hides level-4 leaves', 10000);
  click(findButton(window.document, '全部展开'), 'M18 restore everything before drag test');
  await waitFor(() => planLeafCount() === m18DeepLeafCount, 'M18 restored before drag', 10000);
  const m18FreshItems = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data.items;
  const m18Leaves = m18FreshItems.filter((item) => item.is_leaf);
  const m18ByParent = new Map();
  for (const leaf of m18Leaves) {
    if (!m18ByParent.has(leaf.parent_id)) m18ByParent.set(leaf.parent_id, []);
    m18ByParent.get(leaf.parent_id).push(leaf);
  }
  const m18Siblings = Array.from(m18ByParent.values()).map((list) => list.sort((a, b) => Number(a.order_index) - Number(b.order_index))).find((list) => list.length >= 2);
  assert.ok(m18Siblings, 'M18 fixture should offer at least two sibling leaf sections to reorder');
  const m18Source = m18Siblings[m18Siblings.length - 1];
  const m18Target = m18Siblings[0];
  const m18LeafRow = (code) => Array.from(window.document.querySelectorAll('.bd-outline-leaf')).find((row) => norm(row.querySelector('.bd-outline-code')?.textContent || '') === code);
  const m18SourceRow = m18LeafRow(m18Source.code);
  const m18TargetRow = m18LeafRow(m18Target.code);
  assert.ok(m18SourceRow?.querySelector('.bd-drag-handle') && m18TargetRow?.querySelector('.bd-outline-title-row'),
    'M18 drag source/target rows should be rendered');
  const m18Transfer = { effectAllowed: '', dropEffect: '', setData() {}, getData() { return String(m18Source.id); } };
  const m18Event = (type, y = 0) => {
    const event = new window.Event(type, { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'dataTransfer', { value: m18Transfer });
    Object.defineProperty(event, 'clientY', { value: y });
    return event;
  };
  m18SourceRow.querySelector('.bd-drag-handle').dispatchEvent(m18Event('dragstart'));
  const m18DropRow = m18TargetRow.querySelector('.bd-outline-title-row');
  const originalRect = m18DropRow.getBoundingClientRect.bind(m18DropRow);
  m18DropRow.getBoundingClientRect = () => ({ top: 0, left: 0, right: 400, bottom: 20, width: 400, height: 20, x: 0, y: 0, toJSON() { return {}; } });
  m18DropRow.dispatchEvent(m18Event('dragover', 1));
  m18DropRow.dispatchEvent(m18Event('drop', 1));
  m18DropRow.getBoundingClientRect = originalRect;
  const m18Reordered = await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data.items;
    const same = data.filter((item) => item.parent_id === m18Source.parent_id).sort((a, b) => Number(a.order_index) - Number(b.order_index));
    return same.findIndex((item) => item.id === m18Source.id) < same.findIndex((item) => item.id === m18Target.id) ? same : null;
  }, 'M18 drag-before sibling persisted and renumbered', 20000);
  assert.ok(m18Reordered.every((item, index) => item.code || index === 0), 'M18 reordered siblings should have current codes');
  console.log('UI M18 PASS: reopen handles appear and dragging a leaf before its sibling persists through the real API');

  // M19: explicit format template + prior-bid guide are editable in plan, and
  // the compact add/delete/move controls are genuine working buttons (no
  // window.prompt dead-ends). Add one root through the modal at the very end
  // of this fixture so the previously checked round is untouched.
  const m19TemplatePath = 'G:\\投标系统\\服务类投标技术文件模板1214\\模板包\\模板-技术文件格式.docx';
  assert.ok(fs.existsSync(m19TemplatePath), 'M19 real format template should exist for UI regression');
  const m19Form = new FormData();
  m19Form.append('role', 'format');
  m19Form.append('file', new Blob([fs.readFileSync(m19TemplatePath)],
    { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }), 'M19选用格式模板.docx');
  const m19TemplateResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/templates`, { method: 'POST', body: m19Form });
  assert.ok(m19TemplateResponse.ok, `M19 format template upload should work: HTTP ${m19TemplateResponse.status}`);
  const m19Template = (await m19TemplateResponse.json()).data;
  const m19GuideForm = new FormData();
  m19GuideForm.append('kind', 'previous_bid');
  m19GuideForm.append('title', 'M19往期完整技术文件样例');
  m19GuideForm.append('file', new Blob([fs.readFileSync(path.join(fixtures, '技术规范书.docx'))],
    { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }), 'M19往期完整技术文件样例.docx');
  const m19GuideResponse = await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`, { method: 'POST', body: m19GuideForm });
  assert.ok(m19GuideResponse.ok, `M19 prior-bid guide upload should work: HTTP ${m19GuideResponse.status}`);
  const m19Guide = (await m19GuideResponse.json()).data;
  click(findNavTab(window.document, '资料与底册'), 'M19 leave plan to refresh template and asset lists');
  await waitFor(() => norm(window.document.body.textContent).includes('上传采购资料'), 'M19 navigated away', 15000);
  click(findNavTab(window.document, '计划与目录'), 'M19 return to editable plan with build options');
  const m19Options = await waitFor(() => {
    const box = window.document.querySelector('.bd-outline-build-options');
    const selects = box ? Array.from(box.querySelectorAll('select')) : [];
    const templatesReady = selects[0] && Array.from(selects[0].options).some((opt) => opt.textContent.includes('M19选用格式模板.docx'));
    const guidesReady = selects[1] && Array.from(selects[1].options).some((opt) => opt.textContent.includes('M19往期完整技术文件样例'));
    return selects.length === 2 && templatesReady && guidesReady ? { box, selects } : null;
  }, 'M19 plan exposes template and prior-bid selectors', 20000);
  assert.ok(norm(m19Options.box.textContent).includes('技术文件格式模板（定一、二级标题）'));
  assert.ok(Array.from(m19Options.selects[0].options).some((opt) => opt.textContent.includes('M19选用格式模板.docx')));
  assert.ok(Array.from(m19Options.selects[1].options).some((opt) => opt.textContent.includes('M19往期完整技术文件样例')));
  m19Options.selects[0].value = String(m19Template.id);
  m19Options.selects[0].dispatchEvent(new window.Event('change', { bubbles: true }));
  m19Options.selects[1].value = String(m19Guide.id);
  m19Options.selects[1].dispatchEvent(new window.Event('change', { bubbles: true }));
  const m19ManageButtons = Array.from(window.document.querySelectorAll('.bd-outline-manage button'));
  for (const label of ['上移', '下移', '新增下级', '删除']) {
    assert.ok(m19ManageButtons.some((button) => norm(button.textContent).includes(label) && !button.disabled),
      `M19 enabled outline action should be present: ${label}`);
  }
  const m19AddRoot = await waitFor(() => {
    const button = findButtonContaining(window.document, '新增一级章节');
    return button && !button.disabled ? button : null;
  }, 'M19 add-root button is enabled after reopen', 10000);
  click(m19AddRoot, 'open M19 controlled add-chapter modal');
  const m19TitleInput = await waitFor(() => window.document.getElementById('bd-outline-add-title'),
    'M19 add-chapter modal opens (does not use blocking window.prompt)', 10000);
  setInputValue(window, m19TitleInput, 'M19界面新增验证');
  const m19Confirm = await waitFor(() => {
    const button = findButton(window.document, '确认新增');
    return button && !button.disabled ? button : null;
  }, 'M19 modal confirm button enables after title input', 10000);
  click(m19Confirm, 'M19 add one root chapter through modal');
  await waitFor(async () => {
    const data = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/outline`)).json()).data.items;
    return data.some((item) => item.title === 'M19界面新增验证' && Number(item.level) === 1);
  }, 'M19 modal-added chapter persisted through real API', 20000);
  console.log('UI M19 PASS: explicit directory template/guide selectors and working add/delete/move controls');

  // M20: a project-owned asset can be selected and promoted to global
  // sharing from the real materials page; the API must persist the scope.
  const m20Assets = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`)).json()).data;
  const m20AssetRows = Array.isArray(m20Assets) ? m20Assets : (m20Assets.items || []);
  const m20LocalAsset = m20AssetRows.find((asset) => asset.status === 'active' && !asset.isGlobal);
  assert.ok(m20LocalAsset, 'M20 fixture should have an active project-owned asset to promote');
  click(findNavTab(window.document, '素材与证据'), 'M20 materials tab for bulk global sharing');
  const m20AssetRow = await waitFor(() => {
    const rows = Array.from(window.document.querySelectorAll('.bd-material-item'));
    return rows.find((row) => norm(row.textContent).includes(m20LocalAsset.title)) || null;
  }, 'M20 project asset row visible', 20000);
  const m20Checkbox = m20AssetRow.querySelector('input[type=checkbox][aria-label^="选中素材"]');
  assert.ok(m20Checkbox && !m20Checkbox.checked, 'M20 asset row should be selectable');
  click(m20Checkbox, 'select asset for bulk global sharing');
  const m20BulkShare = await waitFor(() => {
    const button = findButtonContaining(window.document, '批量设为全局共享');
    return button && !button.disabled ? button : null;
  }, 'M20 bulk global sharing action enabled', 10000);
  click(m20BulkShare, 'promote selected asset to global');
  await waitFor(async () => {
    const now = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/assets`)).json()).data;
    const rows = Array.isArray(now) ? now : (now.items || []);
    return rows.some((asset) => asset.id === m20LocalAsset.id && asset.isGlobal === true);
  }, 'M20 asset scope persisted globally', 20000);
  console.log('UI M20 PASS: selected material can be promoted to global through the workbench');

  // M21: task center is reachable from every workspace, a held generation job
  // pauses at a real model-call boundary, survives navigation, and resumes
  // through the same job id with all sections ultimately generated.
  const m21State = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}`)).json()).data;
  if (m21State.stage !== 'outline_confirmed') {
    const confirmed = await fetch(`${base}/bid-doc/api/projects/${project.id}/outline/confirm`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    assert.ok(confirmed.ok, `M21 fixture outline should confirm before job-control test: HTTP ${confirmed.status}`);
  }
  const m21ActiveBefore = (await (await fetch(`${base}/bid-doc/api/jobs`)).json()).data;
  assert.ok(!(m21ActiveBefore.jobs || []).some((job) => ['queued', 'running', 'paused'].includes(job.status)),
    'M21 fixture should start without another active background job');
  const heldStream = llm.holdNextStream();
  const m21Start = await fetch(`${base}/bid-doc/api/projects/${project.id}/generate-all`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ instruction: 'M21任务管理暂停继续验证' }),
  });
  assert.equal(m21Start.status, 202, await m21Start.clone().text());
  const m21JobId = (await m21Start.json()).data.jobId;
  await Promise.race([
    heldStream.reached,
    sleep(15000).then(() => { throw new Error('M21 held model stream was not reached'); }),
  ]);
  const m21Entry = await waitFor(() => {
    const button = window.document.querySelector('.bd-task-entry');
    return button && norm(button.textContent).includes('运行') ? button : null;
  }, 'M21 workspace header shows running task entry', 15000);
  click(m21Entry, 'open task management from workspace');
  let m21Modal = await waitFor(() => window.document.querySelector('.bd-task-modal'), 'M21 task center opens', 10000);
  await waitFor(() => {
    const pausedButton = findButton(m21Modal, '暂停任务');
    return norm(m21Modal.textContent).includes(`#${m21JobId}`) && pausedButton && !pausedButton.disabled;
  }, 'M21 running job row offers pause in task center', 20000);
  click(findButton(m21Modal, '暂停任务'), 'pause held generation job');
  const m21Paused = await waitFor(async () => {
    const payload = (await (await fetch(`${base}/bid-doc/api/jobs?status=paused`)).json()).data;
    return (payload.jobs || []).find((job) => Number(job.id) === Number(m21JobId) && job.status === 'paused') || null;
  }, 'M21 worker parks job at real safe point', 25000);
  assert.equal(Number(m21Paused.resume_index), 0);
  await waitFor(() => findButton(m21Modal, '继续任务'), 'M21 task center reflects paused state and offers resume', 15000);
  click(findButton(m21Modal, '关闭'), 'close task center while job paused');
  await waitFor(() => !window.document.querySelector('.bd-task-modal'), 'M21 task center closed', 10000);
  await waitFor(() => norm(window.document.querySelector('.bd-task-entry')?.textContent).includes('已暂停'), 'M21 header shows paused badge after closing task center', 15000);
  click(findNavTab(window.document, '写作与采纳'), 'M21 switch page while task is paused');
  await waitFor(() => {
    const dock = window.document.querySelector('.bd-jobdock');
    const resume = findButton(dock, '继续任务');
    return norm(dock?.textContent).includes('已暂停') && resume && !resume.disabled;
  }, 'M21 paused job stays visible and resumable after page switch', 15000);
  click(findButton(window.document.querySelector('.bd-jobdock'), '任务管理'), 'reopen task center from paused job dock');
  m21Modal = await waitFor(() => window.document.querySelector('.bd-task-modal'), 'M21 task center reopens', 10000);
  const m21Resume = await waitFor(() => {
    const button = findButton(m21Modal, '继续任务');
    return button && !button.disabled ? button : null;
  }, 'M21 paused job can be resumed from task center', 15000);
  click(m21Resume, 'resume paused job through UI');
  await waitFor(async () => {
    const payload = (await (await fetch(`${base}/bid-doc/api/jobs`)).json()).data;
    const row = (payload.jobs || []).find((job) => Number(job.id) === Number(m21JobId));
    return row && ['queued', 'running', 'succeeded'].includes(row.status);
  }, 'M21 job requeued after UI resume', 15000);
  heldStream.release();
  const m21Done = await waitFor(async () => {
    const payload = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    return (payload || []).find((job) => Number(job.id) === Number(m21JobId) && job.status === 'succeeded') || null;
  }, 'M21 resumed job completes with all planned sections', 90000);
  assert.equal(Number(m21Done.resume_count), 1);
  await waitFor(() => !norm(window.document.querySelector('.bd-task-entry')?.textContent).includes('已暂停'), 'M21 paused badge clears after resume completes', 15000);
  const m21After = (await (await fetch(`${base}/bid-doc/api/jobs`)).json()).data;
  assert.equal(Number(m21After.counts.paused || 0), 0);
  assert.ok(Number(m21After.counts.succeeded || 0) >= 1);
  click(findButton(m21Modal, '关闭'), 'close task center after completed job');
  console.log('UI M21 PASS: task center lists job, pauses at safe point, survives navigation, resumes same job to completion');

  // M22: a failed generation reports exact completed/failed/pending units and
  // the recovery pointer. Its real latest prompt is visible by source section,
  // and a compressed retry resumes the same job without regenerating the first
  // unit that had already succeeded.
  const m21DetailBefore = await (await fetch(`${base}/bid-doc/api/jobs/${m21JobId}`)).json();
  assert.ok(m21DetailBefore.ok, 'M21 job detail is readable for the recovery fixture');
  const m22Total = Number(m21DetailBefore.data.unitTotal);
  assert.ok(m22Total >= 3, 'M22 needs at least three fixture sections');
  const m22CallsBefore = llm.calls;
  llm.emptyResponseOnCall(m22CallsBefore + 2);
  const m22Start = await fetch(`${base}/bid-doc/api/projects/${project.id}/generate-all`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ instruction: 'M22失败诊断与上下文压缩恢复验证' }),
  });
  assert.equal(m22Start.status, 202, await m22Start.clone().text());
  const m22JobId = (await m22Start.json()).data.jobId;
  const m22Failed = await waitFor(async () => {
    const detail = await (await fetch(`${base}/bid-doc/api/jobs/${m22JobId}`)).json();
    return detail.ok && detail.data.status === 'failed' ? detail.data : null;
  }, 'M22 second model call fails with empty body and job becomes resumable', 45000);
  assert.equal(m22Failed.unitDone, 1, 'M22 failed job must retain the already finished unit');
  assert.equal(m22Failed.unitFailed, 1, 'M22 failed job identifies the failed unit');
  assert.equal(m22Failed.unitPending, m22Total - 2);
  assert.equal(m22Failed.nextUnitIndex, 1);
  assert.equal(m22Failed.nextUnit.code, m22Failed.units[1].code);
  assert.equal(m22Failed.diagnosis.code, 'empty_response');
  assert.match(m22Failed.diagnosis.where, new RegExp(m22Failed.units[1].code.replaceAll('.', '\\.')));
  assert.equal(m22Failed.units[0].status, 'done');
  assert.equal(m22Failed.units[0].candidateVersion, m21DetailBefore.data.units[0].candidateVersion + 1);
  assert.equal(m22Failed.units[1].status, 'failed');
  const m22FirstCandidateVersion = m22Failed.units[0].candidateVersion;

  const m22Entry = await waitFor(() => {
    const button = window.document.querySelector('.bd-task-entry');
    return button && norm(button.textContent).includes('失败') ? button : null;
  }, 'M22 workspace header exposes failed job count', 15000);
  click(m22Entry, 'open task management for failed job');
  const m22Modal = await waitFor(() => window.document.querySelector('.bd-task-modal'), 'M22 task center opens', 10000);
  const m22Row = await waitFor(() => {
    const row = Array.from(m22Modal.querySelectorAll('.bd-task-row')).find((el) => norm(el.textContent).includes(`#${m22JobId}`));
    return row && norm(row.textContent).includes(`已完成 1 / ${m22Total} 个单元`) ? row : null;
  }, 'M22 failed row shows exact completed / total units', 20000);
  assert.match(norm(m22Row.textContent), new RegExp(`恢复起点：第 2 / ${m22Total} 个单元`));
  assert.ok(norm(m22Row.textContent).includes(m22Failed.units[1].code), 'M22 row names the failed recovery section');
  click(findButton(m22Row, '查看执行明细与上下文'), 'open M22 execution detail and context viewer');
  let m22Detail = await waitFor(() => window.document.querySelector('.bd-job-detail'), 'M22 detail panel appears', 15000);
  await waitFor(() => {
    const text = norm(m22Detail.textContent);
    return text.includes('模型上下文查看器') && text.includes('逐单元执行进度') && text.includes('章节写作提示词') && text.includes('来源材料与企业素材');
  }, 'M22 detail shows per-unit progress, diagnosis and real prompt sections', 20000);
  let m22Text = norm(m22Detail.textContent);
  assert.ok(m22Text.includes('已完成 1 / ' + m22Total + ' 个单元'));
  assert.equal(m22Detail.querySelectorAll('.bd-unit-strip .bd-unit-seg.is-failed').length, 1, 'M22 per-unit strip marks exactly one failed unit');
  assert.ok(m22Detail.querySelector('.bd-unit-row.is-next'), 'M22 unit list marks the recovery unit');
  assert.match(m22Text, /失败\s*1/);
  assert.ok(m22Text.includes('恢复起点'));
  assert.ok(m22Text.includes('模型上下文查看器'));
  assert.ok(m22Text.includes('查看本次实际发送给模型的提示词全文'));
  assert.ok(m22Text.includes('只压外围参考资料，保留底册事实、强制条款、已确认名单与已成功候选'), 'M22 pre-retry hint explains what compaction preserves');
  assert.ok(m22Text.includes('当前没有启用上下文压缩'));
  const m22Compact = findButton(m22Detail, '压缩上下文并重试');
  assert.ok(m22Compact && !m22Compact.disabled, 'M22 detail offers compressed retry');
  const m22CallsAtRetry = llm.calls;
  click(m22Compact, 'retry failed generation with compressed context through UI');
  const m22Done = await waitFor(async () => {
    const detail = await (await fetch(`${base}/bid-doc/api/jobs/${m22JobId}`)).json();
    return detail.ok && detail.data.status === 'succeeded' ? detail.data : null;
  }, 'M22 compressed retry resumes from failed unit and completes same job', 120000);
  assert.equal(m22Done.unitDone, m22Total);
  assert.equal(m22Done.unitFailed, 0);
  assert.equal(m22Done.units[0].candidateVersion, m22FirstCandidateVersion, 'M22 did not regenerate the already completed first unit');
  assert.equal(m22Done.resume_count, 1, 'M22 compressed retry records one resume on the same job');
  assert.equal(llm.calls - m22CallsBefore, m22Total + 1, 'M22 compressed retry reused the first candidate and only retried failed/remaining units');
  assert.ok(m22Done.context.compaction, 'M22 compressed retry records the applied context compaction');
  assert.equal(Number(m22Done.context.compaction.scale), 0.55);
  assert.equal(Number(m22Done.context.compaction.round), 1);
  assert.ok(Number(m22Done.context.compressedCalls.length) >= 1, 'M22 at least one actual resumed call used reduced context');
  assert.ok(m22Done.context.compaction.appliedAt, 'M22 compaction marked applied after worker used it');
  m22Detail = await waitFor(() => {
    const el = window.document.querySelector('.bd-job-detail');
    const text = el ? norm(el.textContent) : '';
    return text.includes('第 1 轮 · 外围参考资料按原预算 55%')
      && text.includes(`已完成 ${m22Total} / ${m22Total} 个单元（100%）`) ? el : null;
  }, 'M22 open detail automatically reflects compressed retry and new context', 20000);
  m22Text = norm(m22Detail.textContent);
  assert.ok(m22Text.includes(`已完成 ${m22Total} / ${m22Total} 个单元（100%）`));
  assert.ok(m22Text.includes('该压缩预算已在实际调用中生效'));
  assert.ok(m22Text.includes('保留不动：已确认底册事实、强制技术条款、已确认写作名单、已成功生成的候选'));
  click(findButton(m22Detail, '收起明细'), 'collapse M22 detail after verification');
  click(findButton(m22Modal, '关闭'), 'close task center after M22 check');
  await waitFor(() => !window.document.querySelector('.bd-task-modal'), 'M22 task center closed', 10000);
  console.log('UI M22 PASS: per-unit progress, recovery pointer, diagnosis, prompt viewer, compressed retry resumes same job without regenerating done units');

  // M23: reusable review-policy templates, actionable rule guidance, and export
  // completeness are covered end-to-end through the live React workbench.
  click(findNavTab(window.document, '检查与问题'), 'M23 open check tab');
  const m23Library = await waitFor(() => {
    const el = window.document.querySelector('.bd-policy-library');
    return el && norm(el.textContent).includes('不会自动应用') ? el : null;
  }, 'M23 policy template library appears without auto applying', 30000);
  const m23Details = window.document.querySelector('#bd-policy-details');
  if (!m23Details.open) click(m23Details.querySelector('summary'), 'open M23 project policy editor');
  const m23Select = await waitFor(() => window.document.querySelector('select[aria-label="选择策略模板"]'), 'M23 policy template selector', 10000);
  assert.equal(m23Select.options.length, 5, 'M23 four builtin templates plus placeholder option are available');
  assert.ok(Array.from(m23Select.options).some((opt) => norm(opt.textContent).includes('服务类 v22 · 起稿质量推荐基线') && norm(opt.textContent).includes('全局')));
  assert.ok(findButton(m23Library, '应用模板到项目'), 'M23 apply-template action is present');
  assert.ok(findButton(m23Library, '新建模板'), 'M23 create-template action is present');
  assert.ok(findButton(m23Library, '管理模板'), 'M23 manage-template action is present');

  const m23RuleDetails = Array.from(window.document.querySelectorAll('.bd-rules-details')).find((el) => norm(el.textContent).includes('查看逐项规则结果'));
  assert.ok(m23RuleDetails, 'M23 rule results panel is present');
  const m23RuleChecks = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/checks`)).json()).data.run.metrics.ruleResults || [];
  assert.ok(m23RuleChecks.length > 0, 'M23 fixture has rule checks');
  const m23RuleItems = Array.from(window.document.querySelectorAll('.bd-rule-item'));
  assert.equal(m23RuleItems.length, m23RuleChecks.length, 'M23 every rule result is rendered individually');
  for (const item of m23RuleItems) {
    const guide = item.querySelector('.bd-rule-next');
    assert.ok(guide && norm(guide.textContent).length > 8, 'M23 each rule status carries explicit next-step guidance');
    if (norm(item.textContent).includes('未通过')) assert.match(norm(guide.textContent), /定位项修改|重新检查/);
    if (norm(item.textContent).includes('待人工')) assert.match(norm(guide.textContent), /人工|按本项目|核对|配置|确认/);
  }
  const m23PolicyAction = Array.from(window.document.querySelectorAll('.bd-rule-next button')).find((btn) => !btn.disabled && norm(btn.textContent).includes('编辑项目策略'));
  assert.ok(m23PolicyAction, 'M23 a configurable rule links directly to the project policy editor');
  click(m23PolicyAction, 'M23 invoke policy remedy action');

  // Create a globally shared template through the visible management form.
  const m23NewButton = await waitFor(() => {
    const host = window.document.querySelector('.bd-policy-library');
    const button = host && findButton(host, '新建模板');
    return button && !button.disabled ? button : null;
  }, 'M23 new-template button ready after rule-action rerender', 10000);
  click(m23NewButton, 'M23 open new template editor');
  const m23Editor = await waitFor(() => window.document.querySelector('.bd-policy-template-editor'), 'M23 template editor', 10000);
  setInputValue(window, m23Editor.querySelector('input[aria-label="模板名称"]'), '界面回归自定义策略');
  setInputValue(window, m23Editor.querySelector('select[aria-label="模板适用范围"]'), 'global');
  setInputValue(window, m23Editor.querySelector('input[aria-label="模板说明"]'), '只用于 M23 界面自动化验证');
  setInputValue(window, m23Editor.querySelector('input[aria-label="模板依据出处"]'), '界面自动化测试评分表');
  const m23TemplatePolicy = { version: 1, G5: { forbidden: [{ name: '待补充', scope: 'all' }] }, G19: { enforce: true, minChars: 140, maxChars: 320, minCues: 4 } };
  setInputValue(window, m23Editor.querySelector('textarea[aria-label="模板策略配置"]'), JSON.stringify(m23TemplatePolicy, null, 2));
  click(findButton(m23Editor, '保存为新模板'), 'M23 save new global template');
  const m23Created = await waitFor(async () => {
    const items = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/policy-templates`)).json()).data.items;
    return items.find((item) => item.name === '界面回归自定义策略' && item.global && !item.builtin) || null;
  }, 'M23 global template is persisted', 20000);
  const m23CreatedId = Number(m23Created.id);
  let m23List = await waitFor(() => {
    const el = Array.from(window.document.querySelectorAll('.bd-policy-template-item')).find((item) => norm(item.textContent).includes('界面回归自定义策略'));
    return el && norm(el.textContent).includes('全局共用') ? el : null;
  }, 'M23 custom template listed as global', 15000);
  click(findButton(m23List, '停用'), 'M23 disable reusable template');
  await waitFor(async () => {
    const item = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/policy-templates`)).json()).data.items.find((x) => x.id === m23CreatedId);
    return item && item.enabled === false;
  }, 'M23 template toggle persisted disable', 15000);
  const m23EnableButton = await waitFor(() => {
    const item = Array.from(window.document.querySelectorAll('.bd-policy-template-item')).find((row) => norm(row.textContent).includes('界面回归自定义策略'));
    const button = item && findButton(item, '启用');
    return button && !button.disabled ? button : null;
  }, 'M23 disabled template exposes re-enable control', 10000);
  click(m23EnableButton, 'M23 re-enable reusable template');
  await waitFor(async () => {
    const item = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/policy-templates`)).json()).data.items.find((x) => x.id === m23CreatedId);
    return item && item.enabled === true;
  }, 'M23 template toggle persisted enable', 15000);
  // Edit from its row and save an updated name, keeping the reusable body.
  const m23EditButton = await waitFor(() => {
    const row = Array.from(window.document.querySelectorAll('.bd-policy-template-item')).find((item) => norm(item.textContent).includes('界面回归自定义策略'));
    const button = row && findButton(row, '编辑');
    return button && !button.disabled ? button : null;
  }, 'M23 enabled template editable', 10000);
  click(m23EditButton, 'M23 edit custom template');
  const m23EditForm = await waitFor(() => window.document.querySelector('.bd-policy-template-editor'), 'M23 edit form visible', 10000);
  setInputValue(window, m23EditForm.querySelector('input[aria-label="模板名称"]'), '界面回归自定义策略（更新）');
  click(findButton(m23EditForm, '保存模板修改'), 'M23 save updated template');
  await waitFor(async () => {
    const item = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/policy-templates`)).json()).data.items.find((x) => x.id === m23CreatedId);
    return item && item.name === '界面回归自定义策略（更新）';
  }, 'M23 template edit persisted', 15000);
  // Apply the chosen template to the project; its policy is stored as a snapshot.
  const m23ApplyButton = await waitFor(() => {
    const lib = window.document.querySelector('.bd-policy-library');
    const button = lib && findButton(lib, '应用模板到项目');
    return button && !button.disabled ? button : null;
  }, 'M23 apply selected template enabled', 15000);
  click(m23ApplyButton, 'M23 apply reusable template to project');
  const m23Applied = await waitFor(async () => {
    const pol = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/policy`)).json()).data;
    return pol.configured && pol.policy && pol.policy.G19 && pol.policy.G19.minChars === 140 ? pol : null;
  }, 'M23 applied template saved as project policy snapshot', 20000);
  assert.ok(m23Applied.sourceNote.includes('界面自动化测试评分表'), 'M23 applied policy retains source note');
  // Delete the custom template via UI. Already-applied snapshot must survive.
  const m23DeleteButton = await waitFor(() => {
    const row = Array.from(window.document.querySelectorAll('.bd-policy-template-item')).find((item) => norm(item.textContent).includes('界面回归自定义策略（更新）'));
    const button = row && findButton(row, '删除');
    return button && !button.disabled ? button : null;
  }, 'M23 updated template delete control ready', 15000);
  click(m23DeleteButton, 'M23 delete custom template');
  await waitFor(async () => {
    const items = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/policy-templates`)).json()).data.items;
    return !items.some((item) => item.id === m23CreatedId);
  }, 'M23 template delete persisted', 15000);
  const m23AfterDelete = await (await fetch(`${base}/bid-doc/api/projects/${project.id}/policy`)).json();
  assert.equal(Number(m23AfterDelete.data.policy.G19.minChars), 140, 'M23 deleting reusable template does not rewrite applied project snapshot');
  console.log('UI M23 PASS: builtin templates visible but not auto-applied, custom template CRUD/global/apply persisted, rule next steps actionable, applied snapshot survives template deletion');

  // M24: delivery must use the compact outline and media counters on entry,
  // not transfer the whole outline/media OCR nor force a full check.
  window.__m24RpcLog = [];
  click(findNavTab(window.document, '预览与交付'), 'M24 open delivery tab');
  await waitFor(() => window.document.querySelector('.bd-delivery-layout .bd-export-list'), 'M24 delivery page loaded', 30000);
  const m24InitialCalls = (window.__m24RpcLog || []).filter((entry) =>
    entry.path.startsWith(`/projects/${project.id}/`));
  assert.ok(m24InitialCalls.some((entry) => entry.method === 'GET' && entry.path === `/projects/${project.id}/outline?summary=1`), 'M24 delivery entry should request the compact outline summary');
  assert.ok(m24InitialCalls.some((entry) => entry.method === 'GET' && entry.path === `/projects/${project.id}/media-stats`), 'M24 delivery entry should request aggregate media counters only');
  assert.ok(!m24InitialCalls.some((entry) => entry.path.includes('/checks?refresh=1')), 'M24 delivery entry must not force a full check recomputation');
  assert.ok(!m24InitialCalls.some((entry) => entry.path === `/projects/${project.id}/outline`), 'M24 delivery entry must not request full outline bodies');
  assert.ok(!m24InitialCalls.some((entry) => entry.path === `/projects/${project.id}/media`), 'M24 delivery entry must not request full OCR media rows');
  assert.ok(window.document.querySelectorAll('.bd-delivery-tree .bd-tree-leaf').length > 0, 'M24 compact outline summary still renders the chapter tree');
  console.log('UI M24 PASS: delivery entry requests compact outline + media stats and skips forced check recompute');

  // The explicit refresh is the only entry point that requests recomputation.
  const m24RefreshButton = await waitFor(() => {
    const button = findButton(window.document.querySelector('.bd-page-head .bd-head-actions'), '刷新');
    return button && !button.disabled ? button : null;
  }, 'M24 explicit delivery refresh button', 10000);
  window.__m24RpcLog = [];
  click(m24RefreshButton, 'M24 explicit refresh delivery');
  await waitFor(() => (window.__m24RpcLog || []).some((entry) => entry.path === `/projects/${project.id}/checks?refresh=1`), 'M24 explicit refresh forces fresh checks', 15000);
  console.log('UI M24 PASS: explicit refresh still recomputes the checks');

  // Delete one generated copy from the visible list. Accepted sections and the
  // remaining exports must survive; the removed file must disappear from API.
  const m24ExportsBefore = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/exports`)).json()).data;
  assert.ok(m24ExportsBefore.length >= 1, 'M24 fixture should have at least one export to delete');
  const m24Victim = m24ExportsBefore[m24ExportsBefore.length - 1];
  const m24VictimRow = await waitFor(() => {
    const row = Array.from(window.document.querySelectorAll('.bd-export-item')).find((item) =>
      norm(item.querySelector('.bd-export-file strong')?.textContent) === m24Victim.filename);
    return row && findButton(row, '删除文件') ? row : null;
  }, 'M24 export row with delete action', 15000);
  const m24DeleteButton = findButton(m24VictimRow, '删除文件');
  assert.ok(m24DeleteButton && !m24DeleteButton.disabled, 'M24 delete-file action should be enabled');
  const m24AcceptedBefore = Number((await (await fetch(`${base}/bid-doc/api/projects/${project.id}`)).json()).data.acceptedCount || 0);
  click(m24DeleteButton, 'M24 delete one export file');
  await waitFor(async () => {
    const rows = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/exports`)).json()).data;
    return !rows.some((row) => Number(row.id) === Number(m24Victim.id)) &&
      window.document.querySelectorAll('.bd-export-item').length === m24ExportsBefore.length - 1;
  }, 'M24 export deleted from API and visible list', 20000);
  const m24AfterDelete = await (await fetch(`${base}/bid-doc/api/projects/${project.id}`)).json();
  assert.equal(Number(m24AfterDelete.data.acceptedCount || 0), m24AcceptedBefore, 'M24 deleting an export must not alter accepted chapters');
  console.log(`UI M24 PASS: deleted one generated file from ${m24ExportsBefore.length} exports; UI/API updated and accepted chapters preserved`);

  // M26: while a real generation job is running, the high-frequency refresh
  // must not keep transferring requirements/events or full outline every tick.
  click(findNavTab(window.document, '写作与采纳'), 'M26 return to writing to start a real background job');
  const m26Held = llm.holdNextStream();
  window.__m26RpcLog = [];
  const m26Generate = await waitFor(() => {
    const button = findButton(window.document, '生成整篇草案');
    return button && !button.disabled ? button : null;
  }, 'M26 generate-all control ready', 15000);
  click(m26Generate, 'M26 start generation through UI so workspace observes active job');
  await Promise.race([
    m26Held.reached,
    sleep(15000).then(() => { throw new Error('M26 held model stream was not reached'); }),
  ]);
  const m26Job = await waitFor(async () => {
    const rows = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    return (rows || []).find((job) => ['running', 'queued'].includes(job.status) && job.kind === 'generate_all') || null;
  }, 'M26 UI-started generate-all job visible', 15000);
  const m26JobId = m26Job.id;
  await waitFor(() => norm(window.document.querySelector('.bd-jobdock')?.textContent).includes('暂停任务'), 'M26 job dock visible while model stream is held', 15000);
  // The click itself performs one action-triggered full refresh; exclude that
  // bounded kickoff and the writing-tab's initial outline load from the
  // heartbeat measurement that starts afterwards.
  await waitFor(() => (window.__m26RpcLog || []).some((entry) => entry.path === `/projects/${project.id}/requirements`), 'M26 action-triggered full refresh observed', 15000);
  await waitFor(() => (window.__m26RpcLog || []).some((entry) => entry.method === 'GET' && entry.path.startsWith(`/projects/${project.id}/outline`)), 'M26 writing tab initial outline load observed', 15000);
  await sleep(350);
  window.__m26RpcLog = [];
  const m26LiveLogStart = performance.now();
  await sleep(3600);
  const m26ProjectPrefix = `/projects/${project.id}`;
  const m26LiveCalls = (window.__m26RpcLog || []).filter((entry) =>
    entry.method === 'GET' && (entry.path === m26ProjectPrefix || entry.path.startsWith(`${m26ProjectPrefix}/`)));
  console.log('UI M26 poll trace:', JSON.stringify(m26LiveCalls));
  assert.ok(m26LiveCalls.some((entry) => entry.path === `/projects/${project.id}/jobs`), 'M26 active-job refresh should poll the lightweight jobs list');
  assert.ok(!m26LiveCalls.some((entry) => entry.path === `/projects/${project.id}/requirements`), 'M26 active-job refresh must not repeat the multi-MB requirements list every tick');
  assert.ok(!m26LiveCalls.some((entry) => entry.path === `/projects/${project.id}/events`), 'M26 active-job refresh must not repeat the full event ledger every tick');
  assert.ok(!m26LiveCalls.some((entry) => entry.path.startsWith(`/projects/${project.id}/outline`)), 'M26 active-job refresh must not fetch the outline every tick');
  const m26ProjectPolls = m26LiveCalls.filter((entry) => entry.path === `/projects/${project.id}`);
  assert.ok(m26ProjectPolls.length >= 1 && m26ProjectPolls.length <= 4, `M26 lightweight poll cadence should be sparse, saw ${m26ProjectPolls.length} project summary calls in ~3.6s`);
  const m26LiveElapsed = Math.round(performance.now() - m26LiveLogStart);
  m26Held.release();
  const m26Done = await waitFor(async () => {
    const rows = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/jobs`)).json()).data;
    return (rows || []).find((job) => Number(job.id) === Number(m26JobId) && job.status === 'succeeded') || null;
  }, 'M26 held job completes after release', 90000);
  assert.equal(Number(m26Done.id), Number(m26JobId));
  console.log(`UI M26 PASS: generation heartbeat polled only lightweight project+jobs (${m26LiveCalls.length} project-scope GETs in the measured ${m26LiveElapsed}ms hold window), skipped requirements/events/outline`);

  // M28: model profiles are managed from the writing-model pill, scoped to the
  // open project, and activating one updates the project model mirror.
  const m28Trigger = await waitFor(() => window.document.querySelector('button[aria-label="管理写作模型配置"]'), 'M28 model pill control', 15000);
  click(m28Trigger, 'M28 open model config modal');
  const m28Modal = await waitFor(() => {
    const modal = window.document.querySelector('.bd-model-config-modal');
    return modal && norm(modal.textContent).includes('默认写作配置') && !modal.textContent.includes('正在读取模型配置') ? modal : null;
  }, 'M28 model config modal loaded', 20000);
  assert.ok(norm(m28Modal.textContent).includes('当前项目'), 'M28 modal identifies the current project scope');
  assert.ok(norm(m28Modal.textContent).includes('宿主平台发现 3 条可用路由'), 'M28 modal shows host model catalog availability');
  click(findButton(m28Modal, '＋ 新增配置'), 'M28 add model config');
  const m28Editor = await waitFor(() => window.document.querySelector('.bd-model-config-editor'), 'M28 model config editor', 10000);
  setInputValue(window, m28Editor.querySelector('input[aria-label="模型配置名称"]'), '界面验收长文配置');
  setInputValue(window, m28Editor.querySelector('select:not([aria-label="思考强度"])'), 'ui-api::pro');
  setInputValue(window, m28Editor.querySelector('input[aria-label="最大输出 token"]'), '9000');
  setInputValue(window, m28Editor.querySelector('input[aria-label="温度"]'), '0.4');
  setInputValue(window, m28Editor.querySelector('select[aria-label="思考强度"]'), 'high');
  assert.equal(m28Editor.querySelector('.bd-model-config-check input[type="checkbox"]').checked, true, 'M28 new profile can activate immediately');
  const m28Save = await waitFor(() => {
    const button = findButton(m28Editor, '保存配置');
    return button && !button.disabled ? button : null;
  }, 'M28 save model config enabled', 10000);
  click(m28Save, 'M28 save model config');
  await waitFor(async () => {
    const payload = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/model-configs`)).json()).data;
    const item = payload.items.find((row) => row.name === '界面验收长文配置');
    return item && item.active && item.maxTokens === 9000 && item.temperature === 0.4 && item.reasoningEffort === 'high' && item.provider === 'ui-api' && item.model === 'pro';
  }, 'M28 created active profile persisted', 20000);
  const m28Project = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}`)).json()).data;
  assert.equal(m28Project.model_provider, 'ui-api', 'M28 activating profile updates project provider mirror');
  assert.equal(m28Project.model_id, 'pro', 'M28 activating profile updates project model mirror');
  console.log('UI M28 PASS: create and activate model profile persists route and generation parameters');

  let m28Row = Array.from(m28Modal.querySelectorAll('.bd-model-config-item')).find((item) => norm(item.textContent).includes('界面验收长文配置'));
  assert.ok(m28Row && norm(m28Row.textContent).includes('当前启用'), 'M28 active profile highlighted in visible list');
  click(findButton(m28Row, '编辑'), 'M28 edit model config');
  const m28Edit = await waitFor(() => window.document.querySelector('.bd-model-config-editor'), 'M28 edit form', 10000);
  assert.equal(m28Edit.querySelector('input[aria-label="模型配置名称"]').value, '界面验收长文配置');
  setInputValue(window, m28Edit.querySelector('input[aria-label="最大输出 token"]'), '12000');
  setInputValue(window, m28Edit.querySelector('input[aria-label="温度"]'), '0.2');
  setInputValue(window, m28Edit.querySelector('select[aria-label="思考强度"]'), 'medium');
  click(findButton(m28Edit, '保存修改'), 'M28 save edited model config');
  await waitFor(async () => {
    const payload = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/model-configs`)).json()).data;
    const item = payload.items.find((row) => row.name === '界面验收长文配置');
    return item && item.maxTokens === 12000 && item.temperature === 0.2 && item.reasoningEffort === 'medium' && item.active;
  }, 'M28 edited profile persisted', 20000);
  console.log('UI M28 PASS: edit form persists model output limit, temperature and reasoning effort');

  const m28DefaultRow = Array.from(m28Modal.querySelectorAll('.bd-model-config-item')).find((item) => norm(item.textContent).includes('默认写作配置'));
  click(findButton(m28DefaultRow, '启用'), 'M28 activate default profile');
  await waitFor(async () => {
    const payload = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}/model-configs`)).json()).data;
    return payload.active && payload.active.name === '默认写作配置' && payload.active.provider === 'ui-fake';
  }, 'M28 reactivated default profile persisted', 20000);
  const m28RestoredProject = (await (await fetch(`${base}/bid-doc/api/projects/${project.id}`)).json()).data;
  assert.equal(m28RestoredProject.model_provider, 'ui-fake', 'M28 reactivating profile restores project provider mirror');
  assert.equal(m28RestoredProject.model_id, 'writer', 'M28 reactivating profile restores project model mirror');
  click(findButton(m28Modal, '关闭'), 'M28 close model config modal');
  await waitFor(() => !window.document.querySelector('.bd-model-config-modal'), 'M28 modal closed', 10000);
  console.log('UI M28 PASS: switch active profile, project mirror sync, and modal close');
} catch (error) {
  console.error('UI E2E FAIL:', error);
  if (dom?.window?.document?.body) console.error('UI text tail:', norm(dom.window.document.body.textContent).slice(-2500));
  console.error('Engine log tail:', engineLog.slice(-7000));
  process.exitCode = 1;
} finally {
  try { root?.unmount(); } catch { /* already gone */ }
  try { dom?.window?.close(); } catch { /* already closed */ }
  try { runtime?.stop(); } catch { /* best effort */ }
  await new Promise((resolve) => { if (!gateway?.listening) return resolve(); gateway.close(resolve); setTimeout(resolve, 1000).unref?.(); });
  try { engine?.kill(); } catch { /* best effort */ }
  await sleep(400);
  dropDatabase();
  try { fs.rmSync(dataRoot, { recursive: true, force: true }); } catch { /* Windows may hold a short-lived log handle */ }
}
// jsdom/runtime/http keep-alive handles can outlive all assertions on Windows.
// All work and cleanup are complete here; exit explicitly with the test verdict.
process.exit(process.exitCode || 0);

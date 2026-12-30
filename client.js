window.__ModuleLoader__.load({
  id: 'dsh-plugin-bid-doc',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const { useState, useEffect, useRef, useCallback, useMemo } = React;
    // All transport goes through DSH's authenticated `/api` channel.  Plain
    // custom web-server prefixes are not reachable from the desktop shell, so
    // the client must never depend on them.
    const runtimeEndpoint = '/api/bid-doc.runtime';
    const retryEndpoint = '/api/bid-doc.runtime-retry';
    const modelsEndpoint = '/api/bid-doc.models';
    const rpcEndpoint = '/api/bid-doc.rpc';
    const uploadEndpoint = '/api/bid-doc.upload';
    const downloadEndpoint = '/api/bid-doc.download';

    class ApiError extends Error {
      constructor(message, status, payload) {
        super(message);
        this.status = status;
        this.payload = payload;
      }
    }

    async function api(path, options = {}) {
      let response;
      try {
        if (options.form) {
          const matched = String(path).match(/^\/projects\/(\d+)\/(sources|assets|templates|media|evidence\/parse)$/);
          if (!matched) throw new ApiError('不支持的文件上传目标', 400, null);
          response = await fetch(uploadEndpoint + '?project=' + matched[1] + '&target=' + matched[2], {
            method: 'POST',
            headers: { Accept: 'application/json' },
            credentials: 'same-origin',
            signal: options.signal,
            body: options.form,
          });
        } else {
          response = await fetch(rpcEndpoint, {
            method: 'POST',
            headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            signal: options.signal,
            body: JSON.stringify({ method: options.method || 'GET', path, body: options.body }),
          });
        }
      } catch (error) {
        if (error instanceof ApiError) throw error;
        throw new ApiError('无法连接标书工作台服务：' + (error.message || error), 0, null);
      }
      const text = await response.text().catch(() => '');
      let payload = null;
      if (text.trim()) {
        try { payload = JSON.parse(text); } catch { payload = { ok: false, data: text }; }
      }
      if (!response.ok || !payload || payload.ok === false) {
        const authHint = [401, 403].includes(response.status) ? '平台授权会话尚未就绪，请稍后重试；若持续出现，请刷新或重开工作台' : '';
        throw new ApiError(
          localizeMessage((payload && (payload.error || payload.message)) || authHint || `请求失败（状态码 ${response.status}）`),
          response.status,
          payload,
        );
      }
      return payload && Object.prototype.hasOwnProperty.call(payload, 'data') ? payload.data : payload;
    }

    async function runtimeInfo() {
      try {
        const response = await fetch(runtimeEndpoint, {
          headers: { Accept: 'application/json' }, credentials: 'same-origin', cache: 'no-store',
        });
        const text = await response.text().catch(() => '');
        let payload = null;
        if (text.trim()) {
          try { payload = JSON.parse(text); } catch { payload = null; }
        }
        if (!response.ok || !payload?.ok || !payload?.data) {
          const authHint = [401, 403].includes(response.status)
            ? '平台授权会话尚未就绪，正在自动重试；若持续超过十秒，请刷新页面或重开工作台'
            : '';
          return { ready: false, lastError: localizeMessage(payload?.error || authHint || `标书工作台响应异常（状态码 ${response.status}）`) };
        }
        return payload.data;
      } catch (error) {
        return { ready: false, lastError: '无法连接标书工作台服务，请确认本地内核正在运行后重试。' };
      }
    }

    function errorText(error) {
      if (!error) return '未知错误';
      return localizeMessage(error.message || error.error || String(error));
    }

    function localizeMessage(value) {
      let text = String(value === null || value === undefined ? '' : value);
      const replacements = [
        [/DSH/g, '宿主平台'], [/LibreOffice/gi, '本机办公套件'], [/python-docx/gi, '内置文档引擎'],
        [/Word/gi, '文字处理软件'], [/PDF/g, '便携文档'], [/DOCX/g, '文字文档'], [/OCR/g, '文字识别'],
        [/SHA-256/gi, '内容指纹'], [/JSON/gi, '配置文本'], [/HTTP/g, '网络请求'], [/MySQL/gi, '数据库'],
        [/Python/gi, '运行环境'], [/tokens/gi, '用量单位'], [/\bAI\b/g, '模型'], [/\bdpi\b/gi, '每英寸像素数'],
        [/\bIP\b/gi, '网络地址'], [/\bAPI\b/gi, '接口'], [/\bURL\b/gi, '链接'], [/\bMIME\b/gi, '文件类型'],
        [/\bDOC\b/gi, '旧版文字文档'], [/\b(?:XLSX|XLSM|XLS)\b/gi, '电子表格'], [/\bCSV\b/gi, '逗号分隔表格'],
        [/\bTXT\b/gi, '纯文本'], [/\bMD\b/gi, '标记文本'], [/\b(?:PNG|JPG|JPEG|BMP|TIFF|TIF|WEBP)\b/gi, '图片'],
        [/\b(done|empty|failed|skipped|active|inactive|draft|accepted|signed|queued|running|succeeded|cancelled)\b/gi,
          (word) => ({
            done: '已完成', empty: '无内容', failed: '失败', skipped: '已跳过', active: '启用', inactive: '停用',
            draft: '草稿', accepted: '已采纳', signed: '已签认', queued: '排队中', running: '进行中',
            succeeded: '已完成', cancelled: '已取消',
          }[word.toLowerCase()] || word)],
      ];
      for (const [pattern, label] of replacements) text = text.replace(pattern, label);
      if (!/[\u3400-\u9fff]/.test(text) && /[A-Za-z]{3,}/.test(text)) return '操作未完成，请稍后重试或检查本地内核日志。';
      return text;
    }

    function cls() {
      return Array.prototype.slice.call(arguments).filter(Boolean).join(' ');
    }

    function formatTime(value) {
      if (!value) return '—';
      const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : value + 'Z');
      if (Number.isNaN(date.getTime())) return String(value);
      const now = Date.now();
      const diff = Math.max(0, now - date.getTime());
      if (diff < 60000) return '刚刚';
      if (diff < 3600000) return Math.floor(diff / 60000) + ' 分钟前';
      if (diff < 86400000) return Math.floor(diff / 3600000) + ' 小时前';
      return date.toLocaleString('zh-CN', {
        month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
      });
    }

    function fullTime(value) {
      if (!value) return '—';
      const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : value + 'Z');
      return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false });
    }

    function formatBytes(value) {
      const n = Number(value) || 0;
      if (n < 1024) return n + ' 字节';
      if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' 千字节';
      return (n / 1024 / 1024).toFixed(1) + ' 兆字节';
    }

    function formatNumber(value) {
      return (Number(value) || 0).toLocaleString('zh-CN');
    }

    // A small, escaping-by-default Markdown preview for chapter drafts.  The
    // source stored in the database stays plain Markdown so editing, versioning
    // and Word export continue to use one canonical representation.
    function draftInline(text) {
      return String(text || '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]))
        .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
        .replace(/`([^`\n]+)`/g, '<code>$1</code>');
    }

    function renderDraftHtml(markdown) {
      const lines = String(markdown || '').replace(/\r/g, '').split('\n');
      const out = [];
      let para = [];
      let list = null;
      let table = [];
      let code = false;
      const flushPara = () => { if (para.length) { out.push('<p>' + para.map(draftInline).join('<br>') + '</p>'); para = []; } };
      const flushList = () => { if (list) { out.push(`<${list.type}>` + list.rows.map((row) => '<li>' + draftInline(row) + '</li>').join('') + `</${list.type}>`); list = null; } };
      const flushTable = () => {
        if (!table.length) return;
        const rows = table.filter((row) => !row.every((cell) => /^:?-{2,}:?$/.test(cell.trim())));
        if (!rows.length) { table = []; return; }
        const head = rows[0].map((cell) => '<th>' + draftInline(cell.trim()) + '</th>').join('');
        const body = rows.slice(1).map((row) => '<tr>' + row.map((cell) => '<td>' + draftInline(cell.trim()) + '</td>').join('') + '</tr>').join('');
        out.push('<table><thead><tr>' + head + '</tr></thead>' + (body ? '<tbody>' + body + '</tbody>' : '') + '</table>');
        table = [];
      };
      for (const line of lines) {
        if (/^\s*```/.test(line)) { flushPara(); flushList(); flushTable(); code = !code; continue; }
        if (code) { out.push(draftInline(line) + '<br>'); continue; }
        const trimmed = line.trim();
        const pipeMatch = trimmed.startsWith('|') && trimmed.endsWith('|');
        if (pipeMatch) { flushPara(); flushList(); table.push(trimmed.slice(1, -1).split('|')); continue; }
        flushTable();
        if (!trimmed) { flushPara(); flushList(); continue; }
        const templateFigure = trimmed.match(/^!\[([^\]]*)\]\(templateimg:(\d+):(\d+):(\d+)\)$/);
        if (templateFigure) {
          flushPara(); flushList();
          const figureSrc = downloadEndpoint + '?templateBlockImage=' + encodeURIComponent(templateFigure[2] + ':' + templateFigure[3] + ':' + templateFigure[4]);
          out.push('<figure class="bd-template-figure"><img src="' + figureSrc + '" alt="' + draftInline(templateFigure[1]).replace(/"/g, '&quot;') + '" loading="lazy"><figcaption>' + draftInline(templateFigure[1]) + '</figcaption></figure>');
          continue;
        }
        const heading = trimmed.match(/^(#{1,6})\s+(.+?)\s*#*\s*$/);
        if (heading) { flushPara(); flushList(); out.push('<h4>' + draftInline(heading[2]) + '</h4>'); continue; }
        const bullet = trimmed.match(/^[-*•]\s+(.+)$/);
        if (bullet) { flushPara(); if (!list || list.type !== 'ul') { flushList(); list = { type: 'ul', rows: [] }; } list.rows.push(bullet[1]); continue; }
        const numbered = trimmed.match(/^\d+[.、)]\s+(.+)$/);
        if (numbered) { flushPara(); if (!list || list.type !== 'ol') { flushList(); list = { type: 'ol', rows: [] }; } list.rows.push(numbered[1]); continue; }
        if (/^[-*_]{3,}$/.test(trimmed)) { flushPara(); flushList(); out.push('<hr>'); continue; }
        flushList();
        para.push(trimmed);
      }
      flushPara(); flushList(); flushTable();
      return out.join('');
    }

    function shortModel(project, models) {
      if (!project || !project.model_provider || !project.model_id) return '未配置模型';
      const route = modelRoutes(models).find((item) => item.provider === project.model_provider && item.model === project.model_id);
      return route ? modelRouteLabel(route) : '所选模型当前不可用';
    }

    function rulesetLabel(value) {
      const text = String(value || '');
      const match = text.match(/^service-core-(\d{4})\.(\d+)-m(\d+)$/);
      if (match) return `服务类规则包（${match[1]}年${Number(match[2])}月，第${match[3]}版）`;
      return '服务类规则包';
    }

    const ISSUE_CODE_LABEL = {
      'SRC-EMPTY': '来源为空', 'SRC-FAIL': '来源解析失败', 'BASELINE-UNFIXED': '底册未固定',
      'REQ-EMPTY': '技术条款为空', 'OUTLINE-EMPTY': '目录未生成', 'OUTLINE-UNFIXED': '目录未确认',
      'OUTLINE-NO-LEAF': '无应答章节', 'COVERAGE-GAP': '应答未覆盖', 'CHAPTER-TODO': '章节未采纳',
      'NUMBER-UNSOURCED': '数字无来源', 'PLACEHOLDER-OPEN': '占位未补齐', 'OUTLINE-NUMBERING': '目录编号异常',
      'RESPONSE-MISSING': '缺应答标记', 'METRIC-CONFLICT': '指标冲突', 'OLD-VALUE-RESIDUE': '旧值残留',
      'SECTION-SHORT': '章节篇幅偏短', 'VETO-REVIEW': '否决条款待复核', 'ASSET-REVIEW': '素材待核验',
      'MEDIA-EVIDENCE-REVIEW': '影像证据待确认', 'MEDIA-FILE-MISSING': '影像原件缺失',
      'MEDIA-OCR-PENDING': '影像待文字识别', 'ASSET-EXPIRED': '素材已过期', 'EXPORT-MISSING': '尚未导出',
    };

    function issueCodeLabel(code) {
      const key = String(code || '');
      if (ISSUE_CODE_LABEL[key]) return ISSUE_CODE_LABEL[key];
      if (key.startsWith('POLICY-')) return '项目策略检查';
      if (key.startsWith('EVIDENCE-')) return '证据完备检查';
      return '检查项';
    }

    const STAGE = {
      created: ['待上传资料', 'neutral'],
      sources_ready: ['资料已入库', 'blue'],
      baseline_confirmed: ['底册已固定', 'teal'],
      outline_candidate: ['目录草稿', 'amber'],
      outline_confirmed: ['目录已固定', 'teal'],
      writing: ['写作中', 'amber'],
      review: ['待交付', 'violet'],
    };

    const KIND_LABEL = {
      notice: '采购公告', procurement: '采购文件', spec: '技术规范书', template: '模板与格式', other: '其他资料',
    };

    const CATEGORY_LABEL = {
      technical: '技术条款', veto: '否决 / 资格', scoring: '评分办法', qualification: '资格条件',
      commercial: '商务条款', other: '其他要求',
    };

    const ASSET_KIND_LABEL = {
      qualification: '资质 / 证照', case: '项目案例', personnel: '人员 / 团队',
      performance: '业绩证明', service_commitment: '服务保障', previous_bid: '往期同题成稿', other: '其他企业材料',
    };

    const EVIDENCE_STATUS_LABEL = {
      traced: '已追溯', unsourced: '待补来源', blocked: '阻断', verified: '已核对',
    };

    const JOB_LABEL = {
      generate_section: '章节生成', generate_sections: '批量生成', generate_all: '整篇生成',
      export_document: '生成技术文件', render_document: '渲染回读',
      import_source: '导入采购资料', import_asset: '登记企业素材', import_template: '导入参考模板',
      import_media: '提取影像凭证', parse_evidence: '解析结构化证据',
    };
    const JOB_STATUS_LABEL = { queued: '排队中', running: '运行中', succeeded: '已完成', failed: '失败', cancelled: '已取消', paused: '已暂停' };
    const BLOCK_TYPE_LABEL = { paragraph: '段落', table: '表格', heading: '标题', list: '列表', image: '图片' };
    const REVIEW_POLICY_TEMPLATE = {
      version: 1,
      G5: { required: [], forbidden: [] },
      G14: { headings: [] },
      G17: { elements: [], minMatchRatio: 1 },
      G24: { headings: [] },
      G34: { allowedTitles: [], allowedOrigins: [] },
    };
    const DELIVERY_CHECKLIST = [
      '逐条核对技术规范书响应，无漏项、无负偏离',
      '核对全部数字、时间、人员、服务承诺与引用来源',
      '按采购文件要求完成签字、盖章、密封与命名',
      '套用采购方模板，更新目录、页码、页眉页脚与字体',
      '核查暗标要求：不得出现供应商名称、品牌或可识别标记',
      '最终文件由投标负责人复核后再提交',
    ];

    const ACTIVE_JOB = { queued: true, running: true };
    const PAUSABLE_GENERATION_KINDS = ['generate_sections', 'generate_all'];

    function isGenerationJob(job) {
      return Boolean(job && PAUSABLE_GENERATION_KINDS.includes(job.kind));
    }

    function jobLeaseExpired(job) {
      if (!job || job.status !== 'running' || Number(job.pause_requested)) return false;
      const until = job.lease_until ? new Date(job.lease_until).getTime() : 0;
      return until > 0 && until < Date.now();
    }

    function jobStatusDisplay(job) {
      if (jobLeaseExpired(job)) return { text: '疑似中断', tone: 'red' };
      if (job.status === 'running' && Number(job.pause_requested)) return { text: '正在暂停', tone: 'amber' };
      if (job.status === 'paused') return { text: '已暂停', tone: 'amber' };
      if (job.status === 'running') return { text: '运行中', tone: 'blue' };
      if (job.status === 'queued') return { text: '排队中', tone: 'blue' };
      if (job.status === 'succeeded') return { text: '已完成', tone: 'teal' };
      if (job.status === 'failed') return { text: '失败', tone: 'red' };
      return { text: '已取消', tone: 'neutral' };
    }

    function Badge({ children, tone = 'neutral', className }) {
      return h('span', { className: cls('bd-badge', 'bd-badge-' + tone, className) }, children);
    }

    function Btn({ children, onClick, kind = 'secondary', disabled, busy, title, className, type }) {
      return h('button', {
        type: type || 'button', className: cls('bd-btn', 'bd-btn-' + kind, className),
        onClick, disabled: disabled || busy, title,
      }, busy ? h('span', { className: 'bd-spinner' }) : null, children);
    }

    const PAGE_SIZE_OPTIONS = [10, 20, 50, 100, 200];
    const DEFAULT_PAGE_SIZE = 20;

    function Pager({ page, pageCount, total, onChange, unit = '条', pageSize = DEFAULT_PAGE_SIZE, onPageSizeChange }) {
      if (!total) return null;
      return h('div', { className: 'bd-pager' },
        h('span', null, `共 ${total} ${unit} · 第 ${page} / ${pageCount} 页`),
        h('div', { className: 'bd-pager-btns' },
          onPageSizeChange ? h('label', { className: 'bd-page-size' },
            '每页 ',
            h('select', {
              className: 'bd-select bd-page-size-select',
              value: String(pageSize),
              'aria-label': '每页条数',
              onChange: (event) => onPageSizeChange(Number(event.target.value) || DEFAULT_PAGE_SIZE),
            }, PAGE_SIZE_OPTIONS.map((size) => h('option', { key: size, value: String(size) }, `${size} ${unit}`))),
          ) : null,
          h('button', { type: 'button', className: 'bd-link-btn', disabled: page <= 1, onClick: () => onChange(page - 1) }, '上一页'),
          h('button', { type: 'button', className: 'bd-link-btn', disabled: page >= pageCount, onClick: () => onChange(page + 1) }, '下一页'),
        ),
      );
    }

    function Empty({ title, text, children, compact }) {
      return h('div', { className: cls('bd-empty', compact && 'bd-empty-compact') },
        h('div', { className: 'bd-empty-mark' }, '◇'),
        h('div', { className: 'bd-empty-title' }, title),
        text ? h('div', { className: 'bd-empty-text' }, text) : null,
        children ? h('div', { className: 'bd-empty-actions' }, children) : null,
      );
    }

    function Notice({ tone = 'info', children, action }) {
      return h('div', { className: cls('bd-notice', 'bd-notice-' + tone) },
        h('span', { className: 'bd-notice-dot' }),
        h('div', { className: 'bd-notice-body' }, children),
        action || null,
      );
    }

    function Loading({ label = '正在载入…' }) {
      return h('div', { className: 'bd-loading' }, h('span', { className: 'bd-spinner bd-spinner-large' }), label);
    }

    function uploadLimitMB(runtime) {
      const bytes = Number(runtime && runtime.maxUploadBytes);
      if (bytes > 0) return Math.max(1, Math.floor(bytes / (1024 * 1024)));
      const mb = Number(runtime && runtime.maxUploadMB);
      return mb > 0 ? mb : 500;
    }

    function FileDrop({ file, onFile, onError, accept, disabled, runtime, title, hint, id }) {
      const [over, setOver] = useState(false);
      const inputRef = useRef(null);
      const maxMB = uploadLimitMB(runtime);
      const limit = maxMB * 1024 * 1024;
      const choose = (candidate) => {
        if (!candidate || disabled) return;
        if (Number(candidate.size) > limit) {
          if (onError) onError(`文件「${candidate.name}」为 ${formatBytes(candidate.size)}，超过全局上传上限 ${maxMB} MB`);
          return;
        }
        onFile(candidate);
      };
      const drop = (event) => {
        event.preventDefault();
        event.stopPropagation();
        setOver(false);
        if (disabled) return;
        const files = event.dataTransfer && event.dataTransfer.files;
        if (files && files.length) choose(files[0]);
      };
      return h('div', {
        role: 'button', tabIndex: disabled ? -1 : 0, 'aria-disabled': disabled ? 'true' : 'false',
        'aria-label': title || '拖入或选择文件',
        'data-file-drop': id || true,
        className: cls('bd-dropzone', 'bd-upload-zone', over && 'bd-dropzone-over', disabled && 'bd-dropzone-busy'),
        onClick: () => { if (!disabled) inputRef.current?.click(); },
        onKeyDown: (event) => {
          if (!disabled && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault();
            inputRef.current?.click();
          }
        },
        onDragOver: (event) => { event.preventDefault(); if (!disabled) setOver(true); },
        onDragLeave: () => setOver(false),
        onDrop: drop,
      },
        h('div', { className: 'bd-drop-icon' }, '⇧'),
        h('div', { className: 'bd-drop-copy' },
          h('strong', null, disabled ? '正在处理，请稍候…' : (file ? file.name : (title || '拖入文件，或点击选择'))),
          h('span', null, file
            ? `${formatBytes(file.size)} · 点击或拖入其他文件替换`
            : (hint || `单个文件不超过 ${maxMB} MB`)),
        ),
        h('input', {
          ref: inputRef, type: 'file', accept, disabled: Boolean(disabled), style: { display: 'none' },
          'data-testid': id,
          onClick: (event) => event.stopPropagation(),
          onChange: (event) => {
            const picked = event.target.files && event.target.files[0];
            if (picked) choose(picked);
            event.target.value = '';
          },
        }),
      );
    }

    function Toast({ notice, onClose }) {
      if (!notice) return null;
      return h('div', { className: cls('bd-toast', 'bd-toast-' + (notice.tone || 'info')), role: 'status' },
        h('span', { className: 'bd-toast-icon' }, notice.tone === 'error' ? '!' : '✓'),
        h('span', { className: 'bd-toast-text' }, notice.text),
        h('button', { type: 'button', className: 'bd-toast-close', onClick: onClose, title: '关闭' }, '×'),
      );
    }

    const MODELS_ROUTE_SEP = '::';

    function providerLabel(provider) {
      const id = String(provider?.id || '').trim();
      const name = String(provider?.name || id).trim();
      // The host directory exposes the built-in account route as
      // "DeepSeek Account"; the native picker localizes that group label.
      if (id === 'deepseek-account' || name === 'DeepSeek Account') return 'DeepSeek 账号';
      return name;
    }

    function orderedModelProviders(models) {
      // Match the native picker: account first, API-key route second, then
      // third-party providers in the host directory's registration order.
      const rank = (provider) => {
        const id = String(provider?.id || '').trim();
        const label = providerLabel(provider);
        if (id === 'deepseek-account' || label === 'DeepSeek 账号') return 0;
        if (id === 'deepseek-api' || id === 'deepseek' || label === 'DeepSeek API') return 1;
        return 2;
      };
      return (Array.isArray(models) ? models : [])
        .map((provider, index) => ({ provider, index }))
        .sort((left, right) => rank(left.provider) - rank(right.provider) || left.index - right.index)
        .map((entry) => entry.provider);
    }

    function modelBadgeText(badge) {
      const text = badge && typeof badge === 'object' && !Array.isArray(badge) && badge.text !== undefined ? badge.text : badge;
      if (typeof text === 'string') return text.trim();
      if (text && typeof text === 'object' && !Array.isArray(text)) {
        const localizedKey = Object.keys(text).find((key) => key.toLowerCase().startsWith('zh'));
        return String(localizedKey ? text[localizedKey] : (text.en || '')).trim();
      }
      return '';
    }

    function modelRouteLabel(route) {
      const name = String(route.modelName || route.model || '').trim();
      return route.badgeText ? name + ' · ' + route.badgeText : name;
    }

    function modelRoutes(models) {
      const routes = [];
      orderedModelProviders(models).forEach((provider) => {
        (provider.models || []).forEach((model) => {
          routes.push({
            key: provider.id + MODELS_ROUTE_SEP + model.id,
            provider: provider.id, providerName: providerLabel(provider),
            model: model.id, modelName: model.name || model.id,
            badgeText: modelBadgeText(model.badge),
            description: model.description || '',
          });
        });
      });
      return routes;
    }

    function ModelSelect({ models, provider, model, onChange, label, hint }) {
      const routes = modelRoutes(models);
      const value = provider && model ? provider + MODELS_ROUTE_SEP + model : '';
      const found = routes.some((route) => route.key === value);
      const groups = orderedModelProviders(models).map((group) => ({
        id: group.id,
        name: providerLabel(group),
        models: Array.isArray(group.models) ? group.models : [],
      })).filter((group) => group.models.length > 0);
      return h('label', { className: 'bd-field' },
        h('span', { className: 'bd-field-label' }, label || '模型路由'),
        h('select', {
          className: 'bd-input', value, onChange: (event) => {
            const route = routes.find((item) => item.key === event.target.value);
            onChange(route ? { provider: route.provider, model: route.model } : { provider: '', model: '' });
          },
        },
            h('option', { value: '' }, routes.length ? '请选择宿主平台已配置的模型' : '未发现可用模型，稍后可在项目设置中选择'),
        value && !found ? h('option', { value }, '当前所选模型当前不可用') : null,
        groups.map((group) => h('optgroup', { key: group.id, label: group.name },
          group.models.map((item) => {
            const route = routes.find((candidate) => candidate.provider === group.id && candidate.model === item.id);
            return route ? h('option', { key: route.key, value: route.key }, modelRouteLabel(route)) : null;
          }),
        )),
      ),
        hint ? h('span', { className: 'bd-field-hint' }, hint) : null,
      );
    }

    function Rail({ project, tab, setTab, counts }) {
      const items = [
        ['overview', '01', '项目总览'],
        ['sources', '02', '资料与底册'],
        ['materials', '03', '素材与证据'],
        ['outline', '04', '计划与目录'],
        ['writing', '05', '写作与采纳'],
        ['check', '06', '检查与问题'],
        ['delivery', '07', '预览与交付'],
      ];
      return h('aside', { className: 'bd-rail' },
        h('div', { className: 'bd-brand' },
          h('div', { className: 'bd-brand-mark' }, '标'),
          h('div', { className: 'bd-brand-text' },
            h('strong', null, '投标技术文件'),
            h('span', null, '服务类技术文件编制工作台'),
          ),
        ),
        h('div', { className: 'bd-rail-section' }, '项目工作区'),
        h('nav', { className: 'bd-nav', 'aria-label': '项目工作区导航' }, items.map(([id, no, name]) => {
          const badge = id === 'sources' && counts && counts.failedSources ? counts.failedSources : null;
          return h('button', {
            key: id, type: 'button', className: cls('bd-nav-item', tab === id && 'bd-nav-active'),
            onClick: () => setTab(id),
          }, h('span', { className: 'bd-nav-no' }, no), h('span', { className: 'bd-nav-label' }, name),
            badge ? h('span', { className: 'bd-nav-warn' }, badge) : null);
        })),
        h('div', { className: 'bd-rail-foot' },
          h('div', { className: 'bd-rail-project' }, project.name),
          h('div', { className: 'bd-rail-stage' }, STAGE[project.stage]?.[0] || '状态待确认'),
          h('div', { className: 'bd-rail-health' }, h('span', { className: 'bd-live-dot' }), '标书内核已连接'),
        ),
      );
    }

    function TaskCenterButton({ tasks = {}, onClick, home = false }) {
      const active = (Number(tasks.queued) || 0) + (Number(tasks.running) || 0);
      const paused = Number(tasks.paused) || 0;
      const failed = Number(tasks.failed) || 0;
      const cancelled = Number(tasks.cancelled) || 0;
      return h('button', {
        type: 'button', className: cls('bd-btn', home ? 'bd-btn-hero' : 'bd-btn-secondary', 'bd-task-entry'),
        onClick, title: '查看和处理全部项目的后台任务',
      },
        h('span', { className: 'bd-task-entry-label' }, '任务管理'),
        active ? h('span', { className: 'bd-task-count bd-task-count-active' }, `运行 ${active}`) : null,
        paused ? h('span', { className: 'bd-task-count bd-task-count-paused' }, `已暂停 ${paused}`) : null,
        failed ? h('span', { className: 'bd-task-count bd-task-count-failed' }, `失败 ${failed}`) : null,
        !active && !paused && !failed && cancelled ? h('span', { className: 'bd-task-count' }, `已取消 ${cancelled}`) : null,
      );
    }

    function ProjectHome({ models, projects, loading, onOpen, onNew, onRefresh, error, tasks, onTasks }) {
      return h('div', { className: 'bd-home' },
        h('section', { className: 'bd-home-hero' },
          h('div', { className: 'bd-home-brand' },
            h('div', { className: 'bd-brand-mark bd-brand-mark-light' }, '标'),
            h('div', null,
              h('div', { className: 'bd-home-kicker' }, '服务类技术文件编制工作台'),
              h('h1', null, '投标技术文件工作台'),
              h('p', null, '把采购公告、采购文件和技术规范书，整理成一份有出处、可修订、可追溯的本次投标技术文件。'),
            ),
          ),
          h('div', { className: 'bd-home-hero-actions' },
            h(TaskCenterButton, { tasks, onClick: onTasks, home: true }),
            h('button', { type: 'button', className: 'bd-btn bd-btn-hero', onClick: onNew }, '＋ 新建投标项目'),
          ),
        ),
        h('div', { className: 'bd-home-body' },
          h('div', { className: 'bd-home-section-head' },
            h('div', null, h('h2', null, '我的项目'), h('p', null, projects.length ? `共 ${projects.length} 个投标项目` : '还没有项目，从建立资料库开始')),
            h('button', { type: 'button', className: 'bd-btn bd-btn-ghost', onClick: onRefresh, disabled: loading }, loading ? '刷新中…' : '刷新列表'),
          ),
          error ? h(Notice, { tone: 'error' }, error) : null,
          loading && !projects.length ? h(Loading, { label: '正在读取投标项目…' })
            : projects.length === 0 ? h('div', { className: 'bd-home-empty' },
              h(Empty, { title: '建立第一个投标项目', text: '每个项目独立保存来源文件、条款底册、目录版本与已采纳正文。资料不会写到插件安装目录。' },
                h(Btn, { kind: 'primary', onClick: onNew }, '新建项目')),
            )
              : h('div', { className: 'bd-project-grid' }, projects.map((project) => {
                const c = project.counts || {};
                const leaf = Number(c.leafSections || 0);
                const accepted = Number(c.acceptedSections || 0);
                const percent = leaf ? Math.round(accepted * 100 / leaf) : 0;
                const stage = STAGE[project.stage] || ['状态待确认', 'neutral'];
                return h('button', { key: project.id, type: 'button', className: 'bd-project-card', onClick: () => onOpen(project.id) },
                  h('div', { className: 'bd-project-card-top' },
                    h(Badge, { tone: stage[1] }, stage[0]),
                    project.model_provider && project.model_id ? h('span', { className: 'bd-project-model' }, shortModel(project, models)) : h(Badge, { tone: 'amber' }, '尚未配置模型'),
                  ),
                  h('h3', null, project.name),
                  h('div', { className: 'bd-project-meta' },
                    project.tender_no ? h('span', null, '编号 ' + project.tender_no) : null,
                    project.package_name ? h('span', null, project.package_name) : null,
                    project.owner_name ? h('span', null, project.owner_name) : null,
                  ),
                  h('div', { className: 'bd-project-progress-row' },
                    h('span', null, '已采纳章节'),
                    h('strong', null, leaf ? `${accepted} / ${leaf}` : '—'),
                    h('span', { className: 'bd-project-percent' }, leaf ? percent + '%' : '未建目录'),
                  ),
                  h('div', { className: 'bd-progress' }, h('i', { style: { width: percent + '%' } })),
                  h('div', { className: 'bd-project-card-foot' },
                    h('span', null, `${Number(c.parsedSources || 0)} 份已解析资料`),
                    h('span', null, `${Number(c.technicalRequirements || 0)} 条技术条款`),
                    h('span', null, formatTime(project.updated_at) + '更新'),
                  ),
                );
              }))
          ,
          h('div', { className: 'bd-home-trust' },
            h('div', null, h('strong', null, '来源只读'), h('span', null, '原件和解析块带内容指纹、页码与出处，模型不能改写来源。')),
            h('div', null, h('strong', null, '版本先行'), h('span', null, '重新生成不覆盖已采纳稿；人工修订会固化成新版本。')),
            h('div', null, h('strong', null, '用户模型'), h('span', null, `沿用宿主平台已配置模型（当前发现 ${modelRoutes(models).length} 条路由），不在引擎另存密钥。`)),
          ),
        ),
      );
    }

    function ProjectModal({ project, models, onClose, onSave, busy, error }) {
      const [name, setName] = useState(project?.name || '');
      const [tenderNo, setTenderNo] = useState(project?.tender_no || '');
      const [packageName, setPackageName] = useState(project?.package_name || '');
      const [ownerName, setOwnerName] = useState(project?.owner_name || '');
      const routes = modelRoutes(models);
      const initialProvider = project?.model_provider || (routes[0] ? routes[0].provider : '');
      const initialModel = project?.model_id || (routes[0] ? routes[0].model : '');
      const [provider, setProvider] = useState(initialProvider);
      const [model, setModel] = useState(initialModel);
      const title = project ? '项目设置' : '新建投标项目';
      return h('div', { className: 'bd-modal-back', onMouseDown: (event) => { if (event.target === event.currentTarget && !busy) onClose(); } },
        h('form', {
          className: 'bd-modal', onSubmit: (event) => {
            event.preventDefault();
            if (!name.trim()) return;
            onSave({ name: name.trim(), tenderNo: tenderNo.trim(), packageName: packageName.trim(), ownerName: ownerName.trim(), provider, model });
          },
        },
          h('div', { className: 'bd-modal-head' },
            h('div', null, h('div', { className: 'bd-eyebrow' }, '项目设置'), h('h2', null, title)),
            h('button', { type: 'button', className: 'bd-icon-btn', onClick: onClose, disabled: busy, title: '关闭' }, '×'),
          ),
          h('div', { className: 'bd-modal-body' },
            h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '项目名称 ', h('i', { className: 'bd-required' }, '*')),
              h('input', { className: 'bd-input', value: name, onChange: (e) => setName(e.target.value), placeholder: '例如：某公司 2027 年数据应用运维服务', autoFocus: true, maxLength: 255 }),
            ),
            h('div', { className: 'bd-form-grid' },
              h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '采购编号 / 招标编号'),
                h('input', { className: 'bd-input', value: tenderNo, onChange: (e) => setTenderNo(e.target.value), placeholder: '选填，以公告为准', maxLength: 160 })),
              h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '包号 / 标段'),
                h('input', { className: 'bd-input', value: packageName, onChange: (e) => setPackageName(e.target.value), placeholder: '选填，例如：包 1', maxLength: 255 })),
            ),
            h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '投标主体 / 实施单位'),
              h('input', { className: 'bd-input', value: ownerName, onChange: (e) => setOwnerName(e.target.value), placeholder: '选填，正文中的“我方”可指向该主体', maxLength: 255 })),
            h(ModelSelect, { models, provider, model, onChange: ({ provider: p, model: m }) => { setProvider(p); setModel(m); }, hint: '写作和重写会按节调用这里选择的模型；生成任务在后台执行，可关闭页面后再回来查看。' }),
            error ? h(Notice, { tone: 'error' }, error) : null,
          ),
          h('div', { className: 'bd-modal-foot' },
            h(Btn, { onClick: onClose, disabled: busy }, '取消'),
            h(Btn, { type: 'submit', kind: 'primary', busy, disabled: !name.trim() }, project ? '保存设置' : '创建并进入项目'),
          ),
        ),
      );
    }

    const MODEL_REASONING_LABEL = { auto: '自动', off: '关闭', low: '低', medium: '中', high: '高' };

    function modelConfigRouteText(config, models) {
      const route = modelRoutes(models).find((item) => item.provider === config.provider && item.model === config.model);
      if (route) return route.providerName + ' · ' + modelRouteLabel(route);
      return (config.provider || '未选择供应商') + ' · ' + (config.model || '未选择模型') + '（宿主目录中未发现）';
    }

    function ModelConfigModal({ project, models, onClose, onActiveChange, notify }) {
      const base = '/projects/' + project.id + '/model-configs';
      const [data, setData] = useState({ items: [], active: null });
      const [loading, setLoading] = useState(true);
      const [error, setError] = useState('');
      const [busyAction, setBusyAction] = useState('');
      const [editing, setEditing] = useState(null);
      const [pendingDelete, setPendingDelete] = useState(null);
      const routes = modelRoutes(models);

      const acceptPayload = useCallback((payload) => {
        const next = payload && Array.isArray(payload.items) ? payload : { items: [], active: null };
        setData(next);
        if (onActiveChange) onActiveChange(next.active || null);
      }, [onActiveChange]);

      const loadConfigs = useCallback(async () => {
        setLoading(true);
        setError('');
        try {
          acceptPayload(await api(base));
        } catch (loadError) {
          setError(errorText(loadError));
        } finally {
          setLoading(false);
        }
      }, [base, acceptPayload]);

      useEffect(() => { loadConfigs(); }, [loadConfigs]);

      const openCreate = () => {
        const route = routes[0] || null;
        setError('');
        setPendingDelete(null);
        setEditing({
          id: null, name: '', provider: route ? route.provider : '', model: route ? route.model : '',
          maxTokens: '16000', temperature: '', reasoningEffort: 'auto', activate: true,
        });
      };

      const openEdit = (item) => {
        setError('');
        setPendingDelete(null);
        setEditing({
          id: item.id, name: item.name, provider: item.provider, model: item.model,
          maxTokens: String(item.maxTokens), temperature: item.temperature === null || item.temperature === undefined ? '' : String(item.temperature),
          reasoningEffort: item.reasoningEffort || 'auto', activate: false,
        });
      };

      const mutate = async (path, options, busyKey, successText) => {
        setBusyAction(busyKey);
        setError('');
        try {
          const payload = await api(path, options);
          acceptPayload(payload);
          if (notify) notify(successText);
          return payload;
        } catch (mutationError) {
          setError(errorText(mutationError));
          return null;
        } finally {
          setBusyAction('');
        }
      };

      const saveEditing = async (event) => {
        if (event) event.preventDefault();
        if (!editing) return;
        const body = {
          name: editing.name.trim(), provider: editing.provider, model: editing.model,
          maxTokens: editing.maxTokens === '' ? null : Number(editing.maxTokens),
          temperature: editing.temperature === '' ? null : Number(editing.temperature),
          reasoningEffort: editing.reasoningEffort,
        };
        if (!editing.id) body.activate = Boolean(editing.activate);
        const path = editing.id ? base + '/' + editing.id : base;
        const payload = await mutate(path, { method: editing.id ? 'PATCH' : 'POST', body }, 'save', editing.id ? '模型配置已更新' : '模型配置已新增');
        if (payload) setEditing(null);
      };

      const activate = async (item) => {
        const payload = await mutate(base + '/' + item.id + '/activate', { method: 'POST' }, 'activate-' + item.id, `已启用「${item.name}」`);
        if (payload) setEditing(null);
      };

      const remove = async (item) => {
        const payload = await mutate(base + '/' + item.id, { method: 'DELETE' }, 'delete-' + item.id, `已删除「${item.name}」`);
        if (payload) {
          setPendingDelete(null);
          if (editing && editing.id === item.id) setEditing(null);
        }
      };

      const providerById = (id) => (models || []).find((provider) => provider.id === id);
      const editingRouteAvailable = Boolean(editing && routes.some((route) => route.provider === editing.provider && route.model === editing.model));
      const configuredCount = data.items.length;
      return h('div', {
        className: 'bd-modal-back', 'aria-label': '写作模型配置管理',
        onMouseDown: (event) => { if (event.target === event.currentTarget && !busyAction) onClose(); },
      },
        h('section', { className: 'bd-modal bd-model-config-modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': '模型配置管理' },
          h('div', { className: 'bd-modal-head' },
            h('div', null,
              h('div', { className: 'bd-eyebrow' }, '写作模型'),
              h('h2', null, '模型配置管理'),
              h('p', null, '为当前项目保存不同的模型路由和生成参数；启用后，新启动的写作、重写和检查任务会使用该配置。'),
            ),
            h('button', { type: 'button', className: 'bd-icon-btn', onClick: onClose, disabled: Boolean(busyAction), title: '关闭' }, '×'),
          ),
          h('div', { className: 'bd-modal-body' },
            h('div', { className: 'bd-model-config-current' },
              h('div', null,
                h('span', { className: 'bd-model-config-current-label' }, '当前项目'),
                h('strong', null, project.name),
                h('span', { className: 'bd-model-config-current-route' }, data.active ? `已启用「${data.active.name}」 · ${modelConfigRouteText(data.active, models)}` : '尚未配置启用的写作模型'),
              ),
              h(Btn, {
                kind: 'primary', onClick: openCreate, disabled: Boolean(busyAction) || loading || !routes.length,
              }, '＋ 新增配置'),
            ),
            h('div', { className: 'bd-model-config-note' },
              h('span', null, '模型供应商的登录和密钥由宿主平台保管；这里只保存可公开展示的路由标识和非敏感参数。'),
              h('span', null, `宿主平台发现 ${routes.length} 条可用路由 · 当前项目已保存 ${configuredCount} 个配置`),
            ),
            error ? h(Notice, { tone: 'error' }, error) : null,
            loading ? h(Loading, { label: '正在读取模型配置…' }) : null,
            !loading && editing ? h('form', { className: 'bd-model-config-editor', onSubmit: saveEditing },
              h('div', { className: 'bd-model-config-editor-head' },
                h('h3', null, editing.id ? `编辑模型配置：${editing.name}` : '新增模型配置'),
                h('span', null, '参数从下一次模型调用开始生效；已经生成且已保存的正文不会被修改。'),
              ),
              h('label', { className: 'bd-field' },
                h('span', { className: 'bd-field-label' }, '配置名称 ', h('i', { className: 'bd-required' }, '*')),
                h('input', {
                  className: 'bd-input', value: editing.name, autoFocus: true, maxLength: 120,
                  'aria-label': '模型配置名称', placeholder: '例如：长文深度思考、日常快速写作',
                  onChange: (event) => setEditing((previous) => ({ ...previous, name: event.target.value })),
                }),
                h('span', { className: 'bd-field-hint' }, '同一项目内名称不能重复，便于在列表中识别。'),
              ),
              h(ModelSelect, {
                models, provider: editing.provider, model: editing.model, label: '模型路由',
                onChange: ({ provider, model }) => setEditing((previous) => ({ ...previous, provider, model })),
                hint: routes.length
                  ? '模型来自宿主平台已经配置好的目录。若当前配置的模型已不可用，请改选可用路由。'
                  : '没有从宿主平台发现可用模型；请先在宿主平台完成模型账号或密钥配置，再重新打开本页面。',
              }),
              h('div', { className: 'bd-form-grid bd-model-config-grid' },
                h('label', { className: 'bd-field' },
                  h('span', { className: 'bd-field-label' }, '最大输出 token'),
                  h('input', {
                    className: 'bd-input', type: 'number', min: 1024, max: 65536, step: 1, value: editing.maxTokens,
                    'aria-label': '最大输出 token', onChange: (event) => setEditing((previous) => ({ ...previous, maxTokens: event.target.value })),
                  }),
                  h('span', { className: 'bd-field-hint' }, '单个模型调用允许生成的正文长度上限；不是输入上下文长度。'),
                ),
                h('label', { className: 'bd-field' },
                  h('span', { className: 'bd-field-label' }, '温度'),
                  h('input', {
                    className: 'bd-input', type: 'number', min: 0, max: 2, step: 0.1, value: editing.temperature, placeholder: '留空 = 平台默认',
                    'aria-label': '温度', onChange: (event) => setEditing((previous) => ({ ...previous, temperature: event.target.value })),
                  }),
                  h('span', { className: 'bd-field-hint' }, '0–2，越低越稳定；留空时不覆盖宿主平台默认值。'),
                ),
                h('label', { className: 'bd-field' },
                  h('span', { className: 'bd-field-label' }, '思考强度'),
                  h('select', {
                    className: 'bd-input', value: editing.reasoningEffort, 'aria-label': '思考强度',
                    onChange: (event) => setEditing((previous) => ({ ...previous, reasoningEffort: event.target.value })),
                  }, Object.keys(MODEL_REASONING_LABEL).map((value) => h('option', { key: value, value }, MODEL_REASONING_LABEL[value]))),
                  h('span', { className: 'bd-field-hint' }, '自动沿用宿主与模型策略；模型不支持的档位会明确报错，不会悄悄回退。'),
                ),
              ),
              !editing.id ? h('label', { className: 'bd-model-config-check' },
                h('input', { type: 'checkbox', checked: Boolean(editing.activate), onChange: (event) => setEditing((previous) => ({ ...previous, activate: event.target.checked })) }),
                h('span', null, '保存后立即启用此配置'),
              ) : null,
              h('div', { className: 'bd-model-config-editor-actions' },
                h(Btn, { onClick: () => { setEditing(null); setError(''); }, disabled: busyAction === 'save' }, '取消编辑'),
                h(Btn, {
                  type: 'submit', kind: 'primary', busy: busyAction === 'save',
                  disabled: !editing.name.trim() || !editing.provider || !editing.model || !providerById(editing.provider) || !editingRouteAvailable,
                }, editing.id ? '保存修改' : '保存配置'),
              ),
            ) : null,
            !loading && !data.items.length ? h(Empty, {
              title: '还没有写作模型配置',
              text: routes.length ? '新增一个配置后即可用于本项目的写作任务。' : '宿主平台当前没有可用模型路由。',
              children: routes.length ? h(Btn, { kind: 'primary', onClick: openCreate }, '新增第一个配置') : null,
            }) : null,
            !loading && data.items.length ? h('div', { className: 'bd-model-config-list' }, data.items.map((item) => {
              const active = Boolean(item.active);
              const activating = busyAction === 'activate-' + item.id;
              const deleting = busyAction === 'delete-' + item.id;
              return h('article', { key: item.id, className: cls('bd-model-config-item', active && 'bd-model-config-item-active'), 'data-model-config-id': item.id },
                h('div', { className: 'bd-model-config-main' },
                  h('div', { className: 'bd-model-config-title' },
                    h('strong', null, item.name),
                    active ? h(Badge, { tone: 'teal' }, '当前启用') : null,
                  ),
                  h('div', { className: 'bd-model-config-route' }, modelConfigRouteText(item, models)),
                  h('div', { className: 'bd-model-config-params' },
                    h('span', null, `最大输出 ${Number(item.maxTokens).toLocaleString()} token`),
                    h('span', null, `温度 ${item.temperature === null || item.temperature === undefined ? '平台默认' : item.temperature}`),
                    h('span', null, `思考强度 ${MODEL_REASONING_LABEL[item.reasoningEffort] || item.reasoningEffort}`),
                  ),
                  active ? h('div', { className: 'bd-model-config-hint' }, '新的写作任务将使用此路由和参数；修改名称或参数不影响已有候选正文。') : null,
                ),
                h('div', { className: 'bd-model-config-actions' },
                  !active ? h(Btn, { kind: 'secondary', onClick: () => activate(item), busy: activating, disabled: Boolean(busyAction) || loading }, activating ? '正在启用…' : '启用') : null,
                  h(Btn, { kind: 'secondary', onClick: () => openEdit(item), disabled: Boolean(busyAction) || loading || activating || deleting }, '编辑'),
                  pendingDelete === item.id
                    ? h('div', { className: 'bd-model-config-confirm' },
                        h('span', null, active ? '删除后会自动启用另一配置；无其他配置则需重新新增。' : '确认删除这个配置？'),
                        h(Btn, { kind: 'danger', onClick: () => remove(item), busy: deleting, disabled: Boolean(busyAction) }, deleting ? '正在删除…' : '确认删除'),
                        h(Btn, { onClick: () => setPendingDelete(null), disabled: deleting }, '取消'),
                      )
                    : h(Btn, { kind: 'danger', onClick: () => { setPendingDelete(item.id); setError(''); }, disabled: Boolean(busyAction) || loading }, '删除'),
                ),
              );
            })) : null,
          ),
          h('div', { className: 'bd-modal-foot' },
            h('span', { className: 'bd-model-config-foot-note' }, '项目切换后配置互不串用。参数会随每次模型调用留痕，便于核对当时使用的模型。'),
            h(Btn, { onClick: onClose, disabled: Boolean(busyAction) }, '关闭'),
          ),
        ),
      );
    }

    function App() {
      const [boot, setBoot] = useState({ state: 'loading' });
      const [projects, setProjects] = useState([]);
      const [models, setModels] = useState([]);
      const [project, setProject] = useState(null);
      const [projectsLoading, setProjectsLoading] = useState(false);
      const [projectsError, setProjectsError] = useState('');
      const [notice, setNotice] = useState(null);
      const [modal, setModal] = useState(null);
      const [modalBusy, setModalBusy] = useState(false);
      const [modalError, setModalError] = useState('');
      const [taskCenterOpen, setTaskCenterOpen] = useState(false);
      const [modelConfigOpen, setModelConfigOpen] = useState(false);
      const [taskCounts, setTaskCounts] = useState({});
      const [taskVersion, setTaskVersion] = useState(0);
      const noticeTimer = useRef(null);

      const notify = useCallback((text, tone = 'info') => {
        setNotice({ text, tone });
        clearTimeout(noticeTimer.current);
        noticeTimer.current = setTimeout(() => setNotice(null), 5200);
      }, []);

      const loadProjects = useCallback(async (quiet = false) => {
        if (!quiet) setProjectsLoading(true);
        setProjectsError('');
        try {
          const rows = await api('/projects');
          setProjects(Array.isArray(rows) ? rows : []);
        } catch (error) {
          setProjectsError(errorText(error));
        } finally {
          if (!quiet) setProjectsLoading(false);
        }
      }, []);

      const loadModels = useCallback(async () => {
        try {
          const response = await fetch(modelsEndpoint, {
            headers: { Accept: 'application/json' }, credentials: 'same-origin', cache: 'no-store',
          });
          const text = await response.text().catch(() => '');
          let payload = null;
          try { payload = text ? JSON.parse(text) : null; } catch { payload = null; }
        if (!response.ok || !payload?.ok) throw new Error(localizeMessage(payload?.error || `模型配置读取失败（状态码 ${response.status}）`));
          setModels(Array.isArray(payload.data) ? payload.data : []);
          return true;
        } catch { return false; }
      }, []);

      const enterProject = useCallback(async (id, quiet = false) => {
        try {
          const detail = await api('/projects/' + id);
          setProject(detail);
          if (!quiet) {
            try { localStorage.setItem('bid-doc-current-project', String(id)); } catch { /* storage disabled */ }
          }
          return true;
        } catch (error) {
          notify(errorText(error), 'error');
          return false;
        }
      }, [notify]);

      const bootSystem = useCallback(async () => {
        setBoot((prev) => prev.state === 'ready' ? prev : { state: 'loading' });
        const runtime = await runtimeInfo();
        if (!runtime || !runtime.ready) {
          setBoot({ state: 'notready', runtime: runtime || {} });
          return;
        }
        await Promise.all([loadProjects(true), loadModels()]);
        setBoot({ state: 'ready', runtime });
        let stored = null;
        try { stored = localStorage.getItem('bid-doc-current-project'); } catch { /* storage disabled */ }
        if (stored) {
          const ok = await enterProject(Number(stored), true);
          if (!ok) { try { localStorage.removeItem('bid-doc-current-project'); } catch { /* storage disabled */ } }
        }
      }, [loadProjects, loadModels, enterProject]);

      useEffect(() => { bootSystem(); return () => clearTimeout(noticeTimer.current); }, []);

      useEffect(() => {
        if (boot.state !== 'notready') return undefined;
        const timer = setInterval(async () => {
          const runtime = await runtimeInfo();
          if (runtime && runtime.ready) bootSystem();
          else setBoot({ state: 'notready', runtime: runtime || {} });
        }, 3000);
        return () => clearInterval(timer);
      }, [boot.state, bootSystem]);

      const refreshTaskCounts = useCallback(async () => {
        try {
          const projectId = project && project.id;
          const payload = await api(projectId ? '/jobs?projectId=' + encodeURIComponent(projectId) : '/jobs');
          setTaskCounts(payload && payload.counts ? payload.counts : {});
        } catch { /* 任务入口沿用上次计数，不打断当前页面 */ }
      }, [project && project.id]);

      useEffect(() => {
        if (boot.state !== 'ready') return undefined;
        refreshTaskCounts();
        const timer = setInterval(refreshTaskCounts, 4500);
        return () => clearInterval(timer);
      }, [boot.state, refreshTaskCounts]);

      const retryBoot = async () => {
        setBoot({ state: 'loading' });
        try { await fetch(retryEndpoint, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' } }); } catch { /* bootSystem reports detail */ }
        await bootSystem();
      };

      const openProject = async (id) => {
        const ok = await enterProject(id);
        if (ok) setBoot((prev) => ({ state: 'ready', runtime: prev.runtime || {} }));
      };

      const backHome = () => {
        setProject(null);
        setModelConfigOpen(false);
        setModal(null);
        try { localStorage.removeItem('bid-doc-current-project'); } catch { /* storage disabled */ }
        loadProjects(true);
      };

      // Re-read the host model directory whenever a selection surface opens:
      // providers/accounts can be added or signed in after the workbench booted.
      const openProjectModal = (target) => {
        setModalError('');
        setModelConfigOpen(false);
        setModal({ project: target });
        loadModels();
      };

      const openModelConfig = () => {
        setModal(null);
        setModelConfigOpen(true);
        loadModels();
      };

      const activeModelChanged = useCallback((active) => {
        setProject((previous) => previous ? {
          ...previous,
          model_provider: active ? active.provider : '',
          model_id: active ? active.model : '',
        } : previous);
        loadProjects(true);
      }, [loadProjects]);

      const saveProject = async (values) => {
        setModalBusy(true);
        setModalError('');
        try {
          let saved;
          if (modal && modal.project) {
            saved = await api('/projects/' + modal.project.id, { method: 'PATCH', body: values });
            saved = saved && saved.project ? saved.project : saved;
            if (saved && saved.id) setProject(saved);
            await loadProjects(true);
            if (!saved || !saved.id) await enterProject(modal.project.id, true);
          } else {
            saved = await api('/projects', { method: 'POST', body: values });
            saved = saved && saved.project ? saved.project : saved;
            await loadProjects(true);
            if (saved && saved.id) {
              setProject(saved);
              try { localStorage.setItem('bid-doc-current-project', String(saved.id)); } catch { /* storage disabled */ }
            }
          }
          notify(modal && modal.project ? '项目设置已保存' : '项目已建立，先上传采购资料');
          setModal(null);
        } catch (error) {
          setModalError(errorText(error));
        } finally {
          setModalBusy(false);
        }
      };

      const taskChanged = useCallback(async () => {
        setTaskVersion((value) => value + 1);
        await refreshTaskCounts();
        if (project && project.id) await enterProject(project.id, true);
      }, [refreshTaskCounts, project, enterProject]);

      if (boot.state === 'loading') {
        return h('div', { className: 'bd-app bd-boot' }, h('style', null, CSS),
          h('div', { className: 'bd-boot-card' }, h(Loading, { label: '正在启动投标技术文件工作台…' }),
            h('p', null, '检查宿主平台模型配置并连接本地标书内核')),
        );
      }

      if (boot.state === 'notready') {
        const rt = boot.runtime || {};
        return h('div', { className: 'bd-app bd-boot' }, h('style', null, CSS),
          h('div', { className: 'bd-boot-card bd-boot-error' },
            h('div', { className: 'bd-boot-mark' }, '!'),
            h('h2', null, '标书内核尚未就绪'),
            h('p', null, localizeMessage(rt.lastError || rt.error || '工作台已经加载，但本地标书内核没有通过健康检查。')),
            h('dl', { className: 'bd-boot-info' },
              h('dt', null, '内核目录'), h('dd', null, rt.engineRoot || 'G:\\投标系统\\engine'),
              h('dt', null, '服务地址'), h('dd', null, '127.0.0.1:' + (rt.port || 8791)),
              h('dt', null, '数据根目录'), h('dd', null, rt.dataRoot || '以本地配置文件为准'),
            ),
            h('div', { className: 'bd-boot-actions' },
              h(Btn, { kind: 'primary', onClick: retryBoot }, '重新启动内核'),
              h('span', { className: 'bd-boot-hint' }, '将自动重试；请确认数据库正在运行，且运行依赖已安装。'),
            ),
            h('div', { className: 'bd-boot-raw' }, localizeMessage(rt.lastError || '')),
          ),
        );
      }

      if (!project) {
        return h('div', { className: 'bd-app' }, h('style', null, CSS),
          h(ProjectHome, {
            models, projects, loading: projectsLoading, error: projectsError,
            onOpen: openProject,
            onNew: () => openProjectModal(null),
            onRefresh: () => loadProjects(),
            tasks: taskCounts, onTasks: () => setTaskCenterOpen(true),
          }),
          modal ? h(ProjectModal, {
            project: modal.project, models, onClose: () => !modalBusy && setModal(null), onSave: saveProject, busy: modalBusy, error: modalError,
          }) : null,
          h(TaskCenter, {
            open: taskCenterOpen, onClose: () => setTaskCenterOpen(false), notify,
            onChanged: taskChanged, currentProjectId: null, onOpenProject: openProject,
          }),
          h(Toast, { notice, onClose: () => setNotice(null) }),
        );
      }

      return h('div', { className: 'bd-app' }, h('style', null, CSS),
        h(Workspace, {
          project, setProject, models, notify, onBack: backHome,
          onEdit: () => openProjectModal(project),
          onModels: openModelConfig,
          runtime: boot.runtime || {},
          tasks: taskCounts, onTasks: () => setTaskCenterOpen(true), taskVersion, onTasksChanged: taskChanged,
        }),
        modal ? h(ProjectModal, {
          project: modal.project, models, onClose: () => !modalBusy && setModal(null), onSave: saveProject, busy: modalBusy, error: modalError,
        }) : null,
        modelConfigOpen ? h(ModelConfigModal, {
          project, models, onClose: () => !modalBusy && setModelConfigOpen(false), onActiveChange: activeModelChanged, notify,
        }) : null,
        h(TaskCenter, {
          open: taskCenterOpen, onClose: () => setTaskCenterOpen(false), notify,
          onChanged: taskChanged, currentProjectId: project.id, onOpenProject: openProject,
        }),
        h(Toast, { notice, onClose: () => setNotice(null) }),
      );
    }

    function Workspace({ project, setProject, models, notify, onBack, onEdit, onModels, runtime, tasks, onTasks, taskVersion, onTasksChanged }) {
      const [tab, setTab] = useState('overview');
      const [jobs, setJobs] = useState([]);
      const [events, setEvents] = useState([]);
      const [requirements, setRequirements] = useState([]);
      const [refreshToken, setRefreshToken] = useState(0);
      const wasWorking = useRef(false);
      const watchedJob = useRef(null);

      const refreshSide = useCallback(async () => {
        try {
          const [detail, jobRows, eventRows, reqRows] = await Promise.all([
            api('/projects/' + project.id),
            api('/projects/' + project.id + '/jobs'),
            api('/projects/' + project.id + '/events'),
            api('/projects/' + project.id + '/requirements'),
          ]);
          // A heartbeat often returns exactly the same snapshot.  Keeping the
          // previous object identity lets React skip re-rendering the whole
          // writing workspace (and its large roster/evidence tree) on those
          // ticks; only a real progress/state change reaches the UI.
          const nextJobs = Array.isArray(jobRows) ? jobRows : [];
          // The worker renews its lease while a model call waits; that volatile
          // timestamp must not make every heartbeat look like a UI change.
          const visibleJobSignature = (rows) => JSON.stringify(rows.map((row) => {
            const { lease_until, ...visible } = row;
            return visible;
          }));
          setProject((previous) => JSON.stringify(previous) === JSON.stringify(detail) ? previous : detail);
          setJobs((previous) => visibleJobSignature(previous) === visibleJobSignature(nextJobs) ? previous : nextJobs);
          setEvents(Array.isArray(eventRows) ? eventRows : []);
          setRequirements(Array.isArray(reqRows) ? reqRows : []);
          return detail;
        } catch (error) {
          notify(errorText(error), 'error');
          return null;
        }
      }, [project.id, setProject, notify]);

      // 高频轮询只取“项目摘要 + 当前任务”。事件、需求和完整大纲变化慢，
      // 留在 refreshSide 中，避免生成期间每个心跳都重复传输数 MB 数据。
      const refreshLive = useCallback(async () => {
        if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
        try {
          const [detail, jobRows] = await Promise.all([
            api('/projects/' + project.id),
            api('/projects/' + project.id + '/jobs'),
          ]);
          const nextJobs = Array.isArray(jobRows) ? jobRows : [];
          // 生成期间每次心跳都可能只改 lease_until。不要把无内容的轮询
          // 变成整页重渲染；项目摘要和任务都保持旧对象直到真正有变化。
          const visibleJobSignature = (rows) => JSON.stringify(rows.map((row) => {
            const { lease_until, ...visible } = row;
            return visible;
          }));
          setProject((previous) => JSON.stringify(previous) === JSON.stringify(detail) ? previous : detail);
          setJobs((previous) => visibleJobSignature(previous) === visibleJobSignature(nextJobs) ? previous : nextJobs);
        } catch {
          // 瞬时网络抖动不打断用户；结束态会由下一次完整刷新和错误提示兜底。
        }
      }, [project.id, setProject]);

      useEffect(() => {
        setJobs([]);
        setEvents([]);
        setRequirements([]);
        setRefreshToken(0);
        wasWorking.current = false;
        watchedJob.current = null;
        refreshSide();
      }, [project.id]);

      const activeJob = jobs.find((job) => ACTIVE_JOB[job.status] || job.status === 'paused') || null;
      const working = jobs.some((job) => ACTIVE_JOB[job.status]);
      const pollingJob = Boolean(activeJob);

      // 任务运行期间核对服务端状态。使用普通请求而非自定义 EventSource
      // 地址，保证桌面端和浏览器端走同一条 DSH 认证通道。
      useEffect(() => {
        if (!pollingJob) return undefined;
        const timer = setInterval(() => { refreshLive(); }, 1500);
        return () => clearInterval(timer);
      }, [pollingJob, refreshLive]);

      useEffect(() => {
        if (wasWorking.current && !working) {
          setRefreshToken((value) => value + 1);
          refreshSide();
        }
        wasWorking.current = working;
      }, [working]);

      useEffect(() => {
        if (taskVersion > 0) refreshSide();
      }, [taskVersion]);

      useEffect(() => {
        if (activeJob) { watchedJob.current = activeJob; return; }
        const previous = watchedJob.current;
        if (!previous) return;
        watchedJob.current = null;
        if (!['export_document', 'render_document'].includes(previous.kind)) return;
        const finished = jobs.find((job) => job.id === previous.id);
        if (!finished) return;
        const label = JOB_LABEL[finished.kind] || '后台任务';
        if (finished.status === 'succeeded') {
          const result = finished.result || {};
          if (finished.kind === 'export_document') {
            notify(`后台任务 #${finished.id} 完成：${label}成功${result.filename ? '，已生成《' + result.filename + '》' : ''}。`);
          } else {
            notify(`后台任务 #${finished.id} 完成：${label}成功${result.pageCount ? '，共 ' + result.pageCount + ' 页' : ''}。`);
          }
        } else if (finished.status === 'failed') {
          notify(`后台任务 #${finished.id} ${label}失败：${localizeMessage(finished.error_text || '请到任务列表查看详情')}`, 'error');
        }
      }, [working, jobs, notify]);

      const actOnJob = async (action) => {
        if (!activeJob) return;
        try {
          const result = await api('/jobs/' + activeJob.id + '/' + action, { method: 'POST' });
          if (action === 'pause') {
            notify(result && result.status === 'pausing'
              ? '已请求暂停，将在当前模型调用或章节安全点保存进度后暂停'
              : '任务已暂停，可在任务管理中继续');
          } else if (action === 'resume') {
            notify('任务已继续，将从上次保存的检查点接着执行');
          } else if (result && result.status === 'cancelling') {
            notify('已请求取消任务，当前调用结束后停止');
          } else {
            notify('任务已取消');
          }
          await refreshSide();
          if (onTasksChanged) await onTasksChanged();
        } catch (error) {
          notify(errorText(error), 'error');
        }
      };

      const counts = project.counts || {};
      const stage = STAGE[project.stage] || ['状态待确认', 'neutral'];
      const tabProps = {
        project, setProject, models, notify, jobs, events, requirements,
        refreshToken, refreshSide, activeJob, setTab, runtime, onEdit,
      };
      return h('div', { className: 'bd-frame' },
        h(Rail, { project, tab, setTab, counts }),
        h('div', { className: 'bd-main' },
          h('header', { className: 'bd-head' },
            h('div', { className: 'bd-head-title-wrap' },
              h('button', { type: 'button', className: 'bd-back', onClick: onBack }, '← 项目列表'),
              h('div', { className: 'bd-head-titles' },
                h('h1', null, project.name),
                h('div', { className: 'bd-head-sub' },
                  h(Badge, { tone: stage[1] }, stage[0]),
                  project.tender_no ? h('span', null, '编号 ' + project.tender_no) : null,
                  project.package_name ? h('span', null, project.package_name) : null,
                  h('span', null, formatTime(project.updated_at) + '更新'),
                ),
              ),
            ),
            h('div', { className: 'bd-head-actions' },
              h(TaskCenterButton, { tasks, onClick: onTasks }),
              h('button', {
                type: 'button', className: cls('bd-model-pill', 'bd-model-pill-button', (!project.model_provider || !project.model_id) && 'bd-model-pill-warn'),
                onClick: onModels, title: '管理写作模型配置', 'aria-label': '管理写作模型配置',
              },
                h('span', { className: 'bd-model-pill-dot' }),
                h('div', null,
                  h('small', null, '写作模型'),
                  h('strong', null, shortModel(project, models)),
                ),
              ),
              h(Btn, { onClick: onEdit }, '项目设置'),
            ),
          ),
          h('div', { className: 'bd-scroll' },
            tab === 'overview' ? h(OverviewTab, tabProps) : null,
            tab === 'sources' ? h(SourcesTab, tabProps) : null,
            tab === 'materials' ? h(MaterialsTab, tabProps) : null,
            tab === 'outline' ? h(OutlineTab, tabProps) : null,
            tab === 'writing' ? h(WritingTab, tabProps) : null,
            tab === 'check' ? h(CheckTab, tabProps) : null,
            tab === 'delivery' ? h(DeliveryTab, tabProps) : null,
          ),
          h(JobDock, {
            job: activeJob,
            onPause: () => actOnJob('pause'),
            onResume: () => actOnJob('resume'),
            onCancel: () => actOnJob('cancel'),
            onOpenTasks: onTasks,
          }),
        ),
      );
    }

    function JobDock({ job, onPause, onResume, onCancel, onOpenTasks }) {
      if (!job) return null;
      const pct = Number(job.progress) || 0;
      const documentJob = job.kind === 'export_document' || job.kind === 'render_document';
      const paused = job.status === 'paused';
      const pausing = job.status === 'running' && Number(job.pause_requested);
      const canPause = job.status === 'queued' || (job.status === 'running' && isGenerationJob(job) && !pausing);
      const canCancel = ['queued', 'running', 'paused'].includes(job.status);
      const detail = paused
        ? `已暂停，进度已保存 · ${pct}%${Number(job.resume_index) > 0 ? ` · 将从第 ${Number(job.resume_index) + 1} 个单元继续` : ''}`
        : pausing
          ? `已请求暂停，正在等待当前模型调用结束并保存安全点 · ${pct}%`
          : job.status === 'queued'
        ? (documentJob ? '已排队，等待后台生成文档' : '已排队，等待后台任务领取')
        : job.kind === 'render_document'
          ? `正在调用本机办公引擎渲染回读 · ${pct}%`
          : job.kind === 'export_document'
            ? `正在生成文档并保存导出包 · ${pct}%`
            : `正在调用模型并校验候选 · ${pct}%`;
      return h('div', { className: 'bd-jobdock' },
        h('div', { className: 'bd-jobdock-main' },
          paused ? h('span', { className: 'bd-jobdock-paused' }, 'Ⅱ') : h('span', { className: 'bd-spinner' }),
          h('div', { className: 'bd-jobdock-text' },
        h('strong', null, `任务 #${job.id} · ${JOB_LABEL[job.kind] || '文本生成'}`),
        h('span', null, detail),
          ),
          h('div', { className: 'bd-jobdock-progress' }, h('i', { style: { width: Math.max(3, pct) + '%' } })),
          h('div', { className: 'bd-jobdock-actions' },
            canPause ? h(Btn, { kind: 'ghost', onClick: onPause }, '暂停任务') : null,
            paused ? h(Btn, { kind: 'primary', onClick: onResume }, '继续任务') : null,
            canCancel ? h(Btn, { kind: 'ghost', onClick: onCancel }, '取消任务') : null,
            h(Btn, { kind: 'ghost', onClick: onOpenTasks }, '任务管理'),
          ),
        ),
      );
    }

    const TASK_UNIT_STATE = {
      done: '已完成', failed: '失败', running: '执行中', pending: '待执行',
      skipped: '已跳过', cancelled: '已取消', missing: '无对应章节',
    };

    function taskUnitPercent(job) {
      const total = Number(job?.unitTotal) || 0;
      if (total > 0) return Math.max(0, Math.min(100, Math.round((Number(job.unitDone) || 0) * 100 / total)));
      return Math.max(0, Math.min(100, Number(job?.progress) || 0));
    }

    function taskProgressNarrative(job) {
      const total = Number(job?.unitTotal) || 0;
      if (!total) return `后台进度 ${Number(job?.progress) || 0}%`;
      const c = job.unitCounts || {};
      const chunks = [`已完成 ${Number(job.unitDone) || 0} / ${total} 个单元（${taskUnitPercent(job)}%）`];
      if (Number(c.running)) chunks.push(`执行中 ${Number(c.running)}`);
      if (Number(c.failed)) chunks.push(`失败 ${Number(c.failed)}`);
      if (Number(c.cancelled)) chunks.push(`取消 ${Number(c.cancelled)}`);
      if (Number(c.skipped)) chunks.push(`跳过 ${Number(c.skipped)}`);
      if (Number(c.missing)) chunks.push(`未对应已删章节 ${Number(c.missing)}`);
      if (Number(job.unitPending)) chunks.push(`尚未执行 ${Number(job.unitPending)}`);
      return chunks.join(' · ');
    }

    function taskResumeLabel(job) {
      const total = Number(job?.unitTotal) || 0;
      if (!total) return '';
      const next = job.nextUnit;
      if (!next) return (Number(job.unitDone) || 0) >= total ? '全部单元均已完成，不需要恢复执行。' : '';
      const prefix = job.status === 'paused' ? '继续起点' : job.status === 'failed' ? '恢复起点' : '下一待执行单元';
      return `${prefix}：第 ${next.ordinal} / ${total} 个单元 · ${next.code || ''} ${next.title || ''}`;
    }

    function taskCompactionLabel(job, paused) {
      const prior = job?.contextCompaction;
      if (paused) return prior ? '按已配置压缩预算继续' : '压缩上下文至 55% 后继续';
      if (prior?.round) return `进一步压缩后重试（已压缩 ${prior.round} 轮）`;
      return '压缩上下文并重试';
    }

    function TaskContextCallHistory({ calls }) {
      if (!Array.isArray(calls) || !calls.length) return null;
      const stateLabel = { succeeded: '成功', failed: '失败', running: '执行中', cancelled: '已取消' };
      return h('details', { className: 'bd-job-fold' },
        h('summary', null, `最近 ${calls.length} 次模型调用（含失败原因与实际输入体量）`),
        h('div', { className: 'bd-call-list' }, calls.map((call) => h('div', { key: call.id, className: cls('bd-call-row', call.status === 'failed' && 'is-failed') },
          h('div', { className: 'bd-call-head' },
            h('strong', null, `调用 #${call.id}`),
            h('span', { className: cls('bd-call-state', 'is-' + call.status) }, stateLabel[call.status] || call.status || '状态未知'),
            h('span', null, `${formatTime(call.createdAt)}`),
            call.durationSeconds != null ? h('span', null, `耗时 ${Number(call.durationSeconds).toFixed(1)} 秒`) : null,
          ),
          h('div', { className: 'bd-call-meta' },
            `输入 ${Number(call.totalChars || 0).toLocaleString('zh-CN')} 字符（系统 ${Number(call.systemChars || 0).toLocaleString('zh-CN')} / 用户 ${Number(call.userChars || 0).toLocaleString('zh-CN')}）`,
            call.finishReason ? ` · 结束原因 ${call.finishReason}` : '',
            call.maxTokens ? ` · 输出上限 ${call.maxTokens}` : '',
          ),
          call.errorText ? h('div', { className: 'bd-call-error' }, localizeMessage(call.errorText)) : null,
        ))),
      );
    }

    function TaskDetailPanel({ job, detail, loading, onClose, onRefresh, actionButton }) {
      if (loading && !detail) return h('section', { className: 'bd-job-detail' }, h('div', { className: 'bd-job-detail-loading' }, h('span', { className: 'bd-spinner' }), '正在读取执行单元与最近一次模型上下文…'));
      if (!detail) return null;
      const ctx = detail.context || {};
      const diag = detail.diagnosis || {};
      const compaction = ctx.compaction || detail.contextCompaction || null;
      const failed = detail.status === 'failed';
      const canceled = detail.status === 'cancelled';
      const retryable = failed || canceled;
      const paused = detail.status === 'paused';
      const counts = detail.unitCounts || {};
      const units = Array.isArray(detail.units) ? detail.units : [];
      const segments = Array.isArray(ctx.segments) ? ctx.segments : [];
      const totalChars = Number(ctx.totalChars) || 0;
      const resume = taskResumeLabel(detail);
      const generation = isGenerationJob(detail);
      return h('section', { className: 'bd-job-detail', 'aria-label': `任务 #${detail.id} 执行明细` },
        h('div', { className: 'bd-job-detail-head' },
          h('div', null,
            h('div', { className: 'bd-eyebrow' }, `任务 #${detail.id} · 执行明细`),
            h('h3', null, jobStatusDisplay(detail).text),
            h('p', null, taskProgressNarrative(detail), resume ? h('strong', null, resume) : null),
          ),
          h('div', { className: 'bd-job-detail-actions' },
            paused && generation ? actionButton(detail, 'resume', '继续任务', 'primary') : null,
            retryable && generation ? actionButton(detail, 'retry', taskCompactionLabel(detail, false), 'primary', { compactionScale: 0.55 }) : null,
            retryable && generation && compaction ? actionButton(detail, 'retry', '原上下文重试', 'ghost') : null,
            h(Btn, { kind: 'ghost', onClick: onRefresh, busy: loading }, '刷新明细'),
            h(Btn, { kind: 'ghost', onClick: onClose }, '收起明细'),
          ),
        ),
        diag.title ? h('div', { className: cls('bd-job-diagnosis', (failed || canceled) && 'is-error') },
          h('div', { className: 'bd-job-diagnosis-title' }, h('strong', null, diag.title), diag.code ? h('span', { className: 'bd-job-code' }, diag.code) : null),
          diag.detail ? h('p', null, diag.detail) : null,
          diag.where ? h('div', { className: 'bd-job-where' }, diag.where) : null,
          diag.raw ? h('details', { className: 'bd-job-fold' }, h('summary', null, '查看原始错误'), h('pre', { className: 'bd-job-raw' }, localizeMessage(diag.raw))) : null,
          Array.isArray(diag.suggestions) && diag.suggestions.length ? h('ol', { className: 'bd-job-advice' }, diag.suggestions.map((item, idx) => h('li', { key: idx }, item))) : null,
        ) : null,
        h('div', { className: 'bd-job-block' },
          h('div', { className: 'bd-job-block-head' },
            h('strong', null, '逐单元执行进度'),
            h('span', null, `共 ${detail.unitTotal} 个单元 · 完成 ${detail.unitDone} · 失败 ${detail.unitFailed} · 待执行 ${detail.unitPending}${counts.running ? ` · 执行中 ${counts.running}` : ''}`),
          ),
          h('div', { className: 'bd-unit-strip', role: 'img', 'aria-label': `已完成 ${detail.unitDone} 个，失败 ${detail.unitFailed} 个，待执行 ${detail.unitPending} 个` },
            units.map((unit) => h('i', { key: unit.index, className: 'bd-unit-seg is-' + unit.status, title: `第 ${unit.ordinal} 个 · ${unit.code || ''} ${unit.title || ''} · ${TASK_UNIT_STATE[unit.status] || unit.status}` })),
          ),
          h('div', { className: 'bd-unit-legend' },
            ['done', 'running', 'failed', 'pending', 'cancelled', 'skipped', 'missing'].filter((key) => Number(counts[key]) > 0).map((key) => h('span', { key }, h('i', { className: 'bd-unit-seg is-' + key }), `${TASK_UNIT_STATE[key]} ${Number(counts[key])}`)),
          ),
          resume ? h('div', { className: 'bd-unit-resume' }, resume) : null,
          units.length ? h('details', { className: 'bd-job-fold' },
            h('summary', null, `查看全部 ${units.length} 个执行单元`),
            h('div', { className: 'bd-unit-list' }, units.map((unit) => h('div', { key: unit.index, className: cls('bd-unit-row', 'is-' + unit.status, detail.nextUnit && detail.nextUnit.index === unit.index && 'is-next') },
              h('span', { className: 'bd-unit-ord' }, `第 ${unit.ordinal} 个`),
              h('span', { className: 'bd-unit-code' }, unit.code || '—'),
              h('span', { className: 'bd-unit-title' }, unit.title || '未对应章节'),
              h('span', { className: cls('bd-unit-state', 'is-' + unit.status) }, TASK_UNIT_STATE[unit.status] || unit.status),
              unit.candidateVersion ? h('span', { className: 'bd-unit-extra' }, `候选第 ${unit.candidateVersion} 稿`) : null,
              detail.nextUnit && detail.nextUnit.index === unit.index ? h('b', { className: 'bd-unit-next' }, '从这里继续') : null,
              unit.error && detail.nextUnit && detail.nextUnit.index === unit.index ? h('small', { className: 'bd-unit-error' }, localizeMessage(unit.error)) : null,
            ))),
          ) : null,
        ),
        !ctx.available ? h('div', { className: 'bd-job-context-empty' }, h('strong', null, '最近一次模型上下文暂不可用'), h('p', null, ctx.reason || ctx.message || '该任务尚未调用模型，或历史调用记录没有保存提示词正文。重试后会产生新的上下文记录。'))
          : h('div', { className: 'bd-job-context' },
            h('div', { className: 'bd-job-block-head' },
              h('div', null,
                h('div', { className: 'bd-eyebrow' }, '最近一次模型调用 · 上下文来源'),
                h('h3', null, '模型上下文查看器'),
              ),
              h('span', null, ctx.callId ? `调用 #${ctx.callId}${ctx.status === 'failed' ? ' · 失败' : ctx.status === 'succeeded' ? ' · 成功' : ''}` : ''),
            ),
            h('div', { className: 'bd-ctx-stats' },
              h('div', null, h('span', null, '总输入字符'), h('strong', null, `${totalChars.toLocaleString('zh-CN')}`), h('small', null, `系统 ${Number(ctx.systemChars || 0).toLocaleString('zh-CN')} · 用户 ${Number(ctx.userChars || 0).toLocaleString('zh-CN')}`)),
              h('div', null, h('span', null, '输入体量估算'), h('strong', null, `约 ${Number(ctx.approxTokens || 0).toLocaleString('zh-CN')}`), h('small', null, '按字符粗估，不是计费 token 精确值')),
              h('div', null, h('span', null, '输出长度上限'), h('strong', null, `${Number(ctx.maxTokens || 0).toLocaleString('zh-CN')}`), h('small', null, '模型单次生成的最大输出')),
              h('div', null, h('span', null, '上下文压缩轮次'), h('strong', null, `${Number(compaction?.round || 0)}`), h('small', null, compaction ? `外围参考预算 ${Math.round(Number(compaction.scale || 0) * 100)}%` : '当前使用原始完整预算')),
            ),
            h('div', { className: 'bd-ctx-route' },
              h('span', null, `模型路由：${ctx.provider || '未知'} / ${ctx.model || '未知'}`),
              ctx.finishReason ? h('span', null, `结束原因：${ctx.finishReason}`) : null,
              ctx.totalChars ? h('span', null, `上下文占用参考：约 ${Math.round(Number(ctx.approxTokens || 0) / 32000 * 100)}%（按 32,000 输入体量估算，仅供排障）`) : null,
            ),
            h('div', { className: 'bd-ctx-stacked', 'aria-label': '上下文字符构成占比' },
              segments.filter((s) => Number(s.chars) > 0).map((s) => h('i', { key: s.key, className: 'bd-ctx-part is-' + s.key, style: { width: `${(Number(s.chars) || 0) * 100 / Math.max(1, totalChars)}%` }, title: `${s.label || s.key}：${s.chars} 字符` })),
            ),
            h('div', { className: 'bd-ctx-segments' }, segments.map((s) => h('details', { key: s.key, className: 'bd-ctx-segment' },
              h('summary', null,
                h('i', { className: 'bd-ctx-dot is-' + s.key }),
                h('strong', null, s.label || s.key),
                h('span', { className: 'bd-ctx-chars' }, `${Number(s.chars || 0).toLocaleString('zh-CN')} 字符 · 约 ${Number(s.approxTokens || 0).toLocaleString('zh-CN')} · 占 ${totalChars ? Math.round((Number(s.chars) || 0) * 100 / totalChars) : 0}%`),
              ),
              s.preview ? h('pre', { className: 'bd-ctx-preview' }, s.preview) : null,
            ))),
            h('details', { className: 'bd-job-fold bd-prompt-fold' },
              h('summary', null, '查看本次实际发送给模型的提示词全文'),
              h('p', { className: 'bd-prompt-note' }, '以下为后台保存的只读副本，用于排查空正文、超时、内容是否来自本项目和模板。压缩上下文后，下一次调用会重新生成并保存新记录。'),
              h('div', { className: 'bd-prompt-pane' }, h('strong', null, `系统规则（${Number(ctx.systemChars || 0).toLocaleString('zh-CN')} 字符）`), h('pre', { className: 'bd-prompt-pre' }, localizeMessage(ctx.systemPrompt || ''))),
              h('div', { className: 'bd-prompt-pane' }, h('strong', null, `用户消息（${Number(ctx.userChars || 0).toLocaleString('zh-CN')} 字符）`), h('pre', { className: 'bd-prompt-pre' }, localizeMessage(ctx.userPrompt || ''))),
            ),
            compaction ? h('div', { className: 'bd-compaction-box' },
              h('strong', null, `上下文压缩：第 ${Number(compaction.round) || 1} 轮 · 外围参考资料按原预算 ${Math.round(Number(compaction.scale) * 100)}% 提供`),
              h('p', null, compaction.appliedAt ? '该压缩预算已在实际调用中生效。' : '压缩预算已经登记，任务重新排队后会从恢复起点调用模型；成功后底册事实、强制条款、已确认名单与既有候选不丢失。'),
              h('p', null, '保留不动：' + ((compaction.keeps || ['底册事实', '强制技术条款', '已确认写作名单', '已完成候选']).join('、')) + '。只压企业素材、模板节选、结构化证据节选、影像 OCR 等外围参考预算。'),
              h('small', null, '若重试仍为空正文，可再次点击“进一步压缩后重试”，系统会逐轮降低预算，最低约 30%。'),
            ) : h('div', { className: 'bd-compaction-box is-hint' },
              h('strong', null, '当前没有启用上下文压缩'),
              h('p', null, '若原上下文重试仍失败，优先点“压缩上下文并重试”：只压外围参考资料，保留底册事实、强制条款、已确认名单与已成功候选。'),
            ),
            h('div', { className: 'bd-compaction-history' }, `已发生 ${Number(ctx.compressedCalls?.length || 0)} 次带压缩预算的模型调用${compaction?.appliedAt ? '，说明压缩已经在执行中使用。' : '。'}`),
          ),
        TaskContextCallHistory({ calls: ctx.history || [] }),
        Array.isArray(diag.suggestions) && diag.suggestions.length ? null : null,
      );
    }

    function TaskCenter({ open, onClose, notify, onChanged, currentProjectId, onOpenProject }) {
      const [jobs, setJobs] = useState([]);
      const [counts, setCounts] = useState({});
      const [worker, setWorker] = useState(null);
      const [total, setTotal] = useState(0);
      const [loading, setLoading] = useState(false);
      const [error, setError] = useState('');
      const [busy, setBusy] = useState('');
      const [statusFilter, setStatusFilter] = useState('all');
      const [projectFilter, setProjectFilter] = useState('all');
      const [detail, setDetail] = useState(null);
      const [detailLoading, setDetailLoading] = useState(false);
      const detailIdRef = useRef(null);
      const scoped = currentProjectId !== null && currentProjectId !== undefined && currentProjectId !== '';
      const endpoint = scoped ? '/jobs?projectId=' + encodeURIComponent(currentProjectId) : '/jobs';

      const load = useCallback(async (quiet = false) => {
        if (!quiet) setLoading(true);
        try {
          const payload = await api(endpoint);
          setJobs(Array.isArray(payload?.jobs) ? payload.jobs : []);
          setCounts(payload?.counts || {});
          setWorker(payload?.worker || null);
          setTotal(Number(payload?.total) || 0);
          setError('');
          return payload;
        } catch (failure) {
          setError(errorText(failure));
          return null;
        } finally {
          if (!quiet) setLoading(false);
        }
      }, [endpoint]);

      useEffect(() => {
        if (!open) return undefined;
        load(true);
        const timer = setInterval(() => load(true), 3000);
        return () => clearInterval(timer);
      }, [open, load]);

      useEffect(() => {
        if (open) return;
        detailIdRef.current = null;
        setDetail(null);
        setDetailLoading(false);
      }, [open]);

      useEffect(() => {
        detailIdRef.current = null;
        setDetail(null);
        setDetailLoading(false);
        setStatusFilter('all');
        setProjectFilter('all');
      }, [currentProjectId]);

      const loadDetail = useCallback(async (jobId, quiet = false) => {
        if (!jobId) return;
        if (!quiet) setDetailLoading(true);
        try {
          const payload = await api('/jobs/' + jobId);
          if (detailIdRef.current === jobId) setDetail(payload);
        } catch (failure) {
          if (detailIdRef.current === jobId) {
            setDetail(null);
            if (!quiet) notify(errorText(failure), 'error');
          }
        } finally {
          if (detailIdRef.current === jobId) setDetailLoading(false);
        }
      }, [notify]);

      useEffect(() => {
        if (!open) return undefined;
        const timer = setInterval(() => {
          if (detailIdRef.current) loadDetail(detailIdRef.current, true);
        }, 4000);
        return () => clearInterval(timer);
      }, [open, loadDetail]);

      const toggleDetail = async (job) => {
        if (detailIdRef.current === job.id) {
          detailIdRef.current = null;
          setDetail(null);
          setDetailLoading(false);
          return;
        }
        detailIdRef.current = job.id;
        setDetail(null);
        await loadDetail(job.id);
      };

      const runAction = async (job, action, payload = null) => {
        setBusy(job.id + ':' + action);
        try {
          const result = await api('/jobs/' + job.id + '/' + action, { method: 'POST', body: payload || undefined });
          if (action === 'pause') {
            notify(result?.status === 'pausing'
              ? `任务 #${job.id} 已请求暂停，将在模型调用或章节安全点停下并保存进度`
              : `任务 #${job.id} 已暂停，可稍后在任务管理中继续`);
          } else if (action === 'resume') {
            notify(payload?.compactionScale
              ? `任务 #${job.id} 已按 ${Math.round(payload.compactionScale * 100)}% 外围参考预算继续，将从保存的检查点接着执行`
              : `任务 #${job.id} 已继续，将从上次保存的检查点接着执行`);
          } else if (action === 'retry') {
            notify(payload?.compactionScale
              ? `任务 #${job.id} 已压缩上下文并重新排队，将保留原任务编号与已保存进度`
              : `任务 #${job.id} 已重新排队，将保留原任务编号与已保存进度`);
          } else if (result?.status === 'cancelling') {
            notify(`任务 #${job.id} 已请求取消，当前步骤结束后停止；导出或渲染中不会强行打断`);
          } else {
            notify(`任务 #${job.id} 已取消`);
          }
          await load(true);
          if (onChanged) await onChanged();
          if (detailIdRef.current) await loadDetail(detailIdRef.current, true);
        } catch (failure) {
          notify(errorText(failure), 'error');
          await load(true);
        } finally {
          setBusy('');
        }
      };

      const projects = useMemo(() => {
        const map = new Map();
        jobs.forEach((job) => {
          if (!map.has(job.project_id)) map.set(job.project_id, job.project_name || `项目 #${job.project_id}`);
        });
        return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
      }, [jobs]);

      const visible = useMemo(() => jobs.filter((job) => {
        if (projectFilter !== 'all' && String(job.project_id) !== String(projectFilter)) return false;
        if (statusFilter === 'all') return true;
        if (statusFilter === 'active') return ACTIVE_JOB[job.status];
        if (statusFilter === 'abnormal') return ['failed', 'cancelled'].includes(job.status) || jobLeaseExpired(job);
        return job.status === statusFilter;
      }), [jobs, projectFilter, statusFilter]);

      if (!open) return null;

      const activeCount = (Number(counts.queued) || 0) + (Number(counts.running) || 0);
      const countCard = (label, value, hint, tone) => h('div', { className: cls('bd-task-stat', tone && 'bd-task-stat-' + tone) },
        h('span', { className: 'bd-task-stat-label' }, label),
        h('strong', null, Number(value) || 0),
        h('small', null, hint),
      );
      const actionButton = (job, action, label, kind = 'secondary', payload = null) => h(Btn, {
        kind, busy: busy === job.id + ':' + action,
        disabled: Boolean(busy),
        onClick: () => runAction(job, action, payload),
      }, label);

      return h('div', {
        className: 'bd-modal-back bd-task-layer',
        onMouseDown: (event) => { if (event.target === event.currentTarget && !busy) onClose(); },
      },
        h('div', { className: 'bd-modal bd-task-modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': '任务管理' },
          h('div', { className: 'bd-modal-head' },
            h('div', null,
              h('div', { className: 'bd-eyebrow' }, scoped ? '本项目后台任务' : '全站后台任务'),
              h('h2', null, '任务管理'),
              h('p', null, scoped
                ? '当前只显示本项目的后台任务；暂停的任务在这里继续，失败或疑似中断的任务可重新排队。'
                : '暂停的任务在这里继续；失败或疑似中断的任务可重新排队。切换页面不会停止后台任务。'),
            ),
            h('button', { type: 'button', className: 'bd-icon-btn', onClick: onClose, disabled: Boolean(busy), title: '关闭' }, '×'),
          ),
          h('div', { className: 'bd-modal-body bd-task-body' },
            h('div', { className: 'bd-task-toolbar' },
              h('div', { className: 'bd-task-worker' },
                h('span', { className: cls('bd-task-worker-dot', worker?.alive ? 'is-online' : 'is-offline') }),
                h('div', null,
                  h('strong', null, worker?.alive ? '后台执行器在线' : '后台执行器未运行'),
                  h('small', null, worker?.heartbeat ? `最近心跳 ${formatTime(worker.heartbeat)}` : '完成任务需要执行器在线'),
                ),
              ),
              h('div', { className: 'bd-task-toolbar-actions' },
                h(Btn, { kind: 'ghost', onClick: () => load(), busy: loading }, '刷新列表'),
              ),
            ),
            error ? h(Notice, { tone: 'error' }, error) : null,
            h('div', { className: 'bd-task-stats' },
              countCard('运行中 / 排队中', activeCount, `排队 ${Number(counts.queued) || 0} · 运行 ${Number(counts.running) || 0}`, 'blue'),
              countCard('已暂停', counts.paused, '保留进度，等待继续', 'amber'),
              countCard('失败 / 疑似中断', (Number(counts.failed) || 0) + jobs.filter(jobLeaseExpired).length, '可重新排队', 'red'),
              countCard('已完成 / 已取消', (Number(counts.succeeded) || 0) + (Number(counts.cancelled) || 0), `全部 ${total} 项任务`, 'neutral'),
            ),
            h('div', { className: 'bd-task-filters' },
              h('label', null, '任务状态',
                h('select', {
                  className: 'bd-select', value: statusFilter, 'aria-label': '筛选任务状态',
                  onChange: (event) => setStatusFilter(event.target.value),
                },
                  [['all', '全部'], ['active', '运行中 / 排队中'], ['paused', '已暂停'], ['abnormal', '失败 / 已取消 / 中断'], ['succeeded', '已完成']].map(([value, label]) => h('option', { key: value, value }, label)),
                ),
              ),
              scoped
                ? h('div', { className: 'bd-task-scope-note' }, h('span', null, '任务范围'), h('strong', null, '仅本项目'))
                : h('label', null, '所属项目',
                  h('select', {
                    className: 'bd-select', value: String(projectFilter), 'aria-label': '筛选所属项目',
                    onChange: (event) => setProjectFilter(event.target.value),
                  },
                    h('option', { value: 'all' }, '全部项目'),
                    projects.map((item) => h('option', { key: item.id, value: String(item.id) }, item.name)),
                  ),
                ),
              h('span', { className: 'bd-task-filter-note' }, `显示 ${visible.length} / ${jobs.length} 项，最近任务优先`),
            ),
            loading && !jobs.length ? h(Loading, { label: '正在读取后台任务…' })
              : !visible.length ? h(Empty, { compact: true, title: jobs.length ? '没有符合筛选条件的任务' : (scoped ? '当前项目还没有后台任务' : '还没有后台任务'), text: '生成、导出、渲染、导入等后台任务都会出现在这里。' })
                : h('div', { className: 'bd-task-list' }, visible.map((job) => {
                  const view = jobStatusDisplay(job);
                  const stale = jobLeaseExpired(job);
                  const pausing = job.status === 'running' && Number(job.pause_requested);
                  const pct = taskUnitPercent(job);
                  const paused = job.status === 'paused';
                  const pauseable = job.status === 'queued' || (job.status === 'running' && isGenerationJob(job) && !pausing && !stale);
                  const retryable = ['failed', 'cancelled'].includes(job.status) || stale;
                  const cancelable = ['queued', 'paused'].includes(job.status) || (job.status === 'running' && !stale);
                  const generation = isGenerationJob(job);
                  const compaction = job.contextCompaction || null;
                  const resumeText = taskResumeLabel(job);
                  const detailText = stale
                    ? '执行租约已过期，后台进程可能已中断。此任务不会自行继续，请重新排队重试或取消。'
                    : paused
                      ? `已保存进度点${Number(job.resume_index) > 0 ? `：将从第 ${Number(job.resume_index) + 1} 个单元继续` : ''}。继续后会复用原任务编号，已完成单元不会重复生成。`
                      : pausing
                        ? '正在等待当前模型调用或章节步骤到达安全检查点，随后保存进度并暂停。'
                        : job.status === 'running' && !isGenerationJob(job)
                          ? '文档/文件处理正在执行，不能安全地中途暂停；可等待完成或请求取消。'
                          : job.status === 'queued'
                            ? '等待后台执行器领取。'
                            : job.status === 'succeeded'
                              ? '任务已完成，结果文件或候选已保存在原项目中。'
                              : job.status === 'cancelled'
                                ? '任务已取消，可从已保存的进度重新排队。'
                              : job.error_text ? localizeMessage(job.error_text) : '任务执行失败，请展开“查看执行明细”定位原因。';
                  return h('article', { key: job.id, className: cls('bd-task-row', stale && 'bd-task-row-stale') },
                    h('div', { className: 'bd-task-row-main' },
                      h('div', { className: 'bd-task-row-title' },
                        h('span', { className: 'bd-task-id' }, `#${job.id}`),
                        h('strong', null, JOB_LABEL[job.kind] || '后台任务'),
                        h(Badge, { tone: view.tone }, view.text),
                        Number(job.pause_requested) && !stale ? h(Badge, { tone: 'amber' }, '暂停请求已登记') : null,
                      ),
                      h('div', { className: 'bd-task-project' },
                        h('span', null, job.project_name || `项目 #${job.project_id}`),
                        job.project_code ? h('small', null, '编号 ' + job.project_code) : null,
                      ),
                      h('div', { className: 'bd-task-progress' },
                        h('div', { className: 'bd-progress' }, h('i', { style: { width: pct + '%' } })),
                        h('span', null, `${pct}%`),
                      ),
                      h('div', { className: 'bd-task-units' },
                        h('strong', null, taskProgressNarrative(job)),
                        resumeText ? h('span', null, resumeText) : null,
                      ),
                      h('p', { className: cls('bd-task-detail', ['failed', 'cancelled'].includes(job.status) || stale ? 'is-error' : '') }, detailText),
                      h('div', { className: 'bd-task-meta' },
                        h('span', null, `${formatTime(job.created_at)}创建`),
                        job.started_at ? h('span', null, `${formatTime(job.started_at)}开始`) : null,
                        job.finished_at ? h('span', null, `${formatTime(job.finished_at)}结束`) : null,
                        h('span', null, `第 ${Math.max(0, Number(job.resume_count) || 0) + 1} 次运行`),
                        Number(job.attempts) > 0 ? h('span', null, `尝试 ${job.attempts} 次`) : null,
                      ),
                    ),
                    h('div', { className: 'bd-task-row-actions' },
                      pauseable ? actionButton(job, 'pause', pausing ? '正在暂停…' : '暂停任务') : null,
                      pausing ? h(Btn, { kind: 'secondary', disabled: true }, '等待安全点…') : null,
                      paused ? actionButton(job, 'resume', '继续任务', 'primary') : null,
                      paused && generation ? actionButton(job, 'resume', taskCompactionLabel(job, true), 'secondary', { compactionScale: 0.55 }) : null,
                      retryable && generation ? actionButton(job, 'retry', taskCompactionLabel(job, false), compaction ? 'secondary' : 'primary', { compactionScale: 0.55 }) : null,
                      retryable ? actionButton(job, 'retry', stale ? '原上下文重新排队' : '原上下文重试', retryable && generation ? 'ghost' : 'primary') : null,
                      cancelable && !stale ? actionButton(job, 'cancel', pausing ? '取消任务' : '取消任务', 'ghost') : null,
                      generation || retryable ? h(Btn, { kind: 'ghost', onClick: () => toggleDetail(job) }, detailIdRef.current === job.id ? '收起执行明细' : '查看执行明细与上下文') : null,
                      onOpenProject && job.project_id !== currentProjectId ? h(Btn, {
                        kind: 'ghost',
                        onClick: () => { onClose(); onOpenProject(job.project_id); },
                      }, '进入项目') : null,
                    ),
                    detailIdRef.current === job.id ? h(TaskDetailPanel, {
                      job, detail, loading: detailLoading, onClose: () => toggleDetail(job), onRefresh: () => loadDetail(job.id, true), actionButton,
                    }) : null,
                  );
                })),
          ),
          h('div', { className: 'bd-modal-foot bd-task-foot' },
            h('span', null, '说明：running 生成任务会在安全点暂停；文档导出或渲染运行中不可安全暂停，只能等待完成或取消。'),
            h(Btn, { onClick: onClose, disabled: Boolean(busy) }, '关闭'),
          ),
        ),
      );
    }

    function Stat({ label, value, note, tone }) {
      return h('div', { className: 'bd-stat' },
        h('div', { className: 'bd-stat-label' }, label),
        h('div', { className: cls('bd-stat-value', tone && 'bd-text-' + tone) }, value),
        h('div', { className: 'bd-stat-note' }, note),
      );
    }

    function OverviewTab({ project, models, jobs, events, requirements, setTab, onEdit, activeJob, refreshSide }) {
      const c = project.counts || {};
      const leaf = Number(c.leafSections || 0);
      const accepted = Number(c.acceptedSections || 0);
      const percent = leaf ? Math.round(accepted * 100 / leaf) : 0;
      const modelReady = modelRoutes(models).some((route) => route.provider === project.model_provider && route.model === project.model_id);
      const vetoes = Array.isArray(requirements) ? requirements.filter((item) => item.category === 'veto') : [];
      const unverifiedVetoes = vetoes.filter((item) => item.status === 'draft').length;
      const readyStage = leaf > 0 && c.baselineConfirmed !== false && ['outline_confirmed', 'writing', 'review'].includes(project.stage);
      const sourcesReady = c.requiredSourcesReady ?? (Number(c.parsedSources) >= 3 && !Number(c.failedSources));
      const baselineReady = c.baselineConfirmed ?? (readyStage || leaf > 0);
      const failedSources = Number(c.failedSources || 0);
      const usage = project.modelUsage || {};
      const totalTokens = Number(usage.input_tokens || 0) + Number(usage.output_tokens || 0);
      let next = ['sources', '上传采购资料'];
      if (sourcesReady) next = ['sources', '核对并确认底册'];
      if (baselineReady) next = ['outline', leaf ? '检查目录' : '生成应答目录'];
      if (readyStage) next = accepted > 0 ? ['writing', '继续写作与采纳'] : ['writing', '开始逐章写作'];
      if (readyStage && accepted >= leaf) next = ['delivery', '导出技术文件'];
      if (readyStage && accepted > 0 && accepted < leaf) next = ['writing', '继续写作与采纳'];
      if (failedSources > 0) next = ['sources', '处理解析失败文件'];
      const steps = [
        { no: '01', title: '收齐采购资料', done: sourcesReady, detail: `${Number(c.parsedSources || 0)} 份已解析${failedSources ? ` · ${failedSources} 份需处理` : ''}`, tab: 'sources' },
        { no: '02', title: '固定底册与目录', done: readyStage, detail: leaf ? `${leaf} 个应答章节` : '尚未生成目录', tab: 'outline' },
        { no: '03', title: '写作与人工采纳', done: leaf > 0 && accepted >= leaf, detail: leaf ? `${accepted} / ${leaf} 节已采纳` : '等待目录', tab: 'writing' },
        { no: '04', title: '检查与交付', done: false, detail: '以已采纳版本为准', tab: 'delivery' },
      ];
      const sortedEvents = (events || []).slice(-14).reverse();
      return h('div', { className: 'bd-page bd-overview' },
        h('section', { className: 'bd-hero-card' },
          h('div', null,
            h('div', { className: 'bd-eyebrow' }, '本次投标 · 技术响应'),
            h('h2', null, readyStage ? (modelReady ? '目录已确认，可以编写技术文件' : '目录已确认，请选择写作模型') : next[1]),
            h('p', null, '系统只把已成功解析的来源写进底册；写作产出先成为候选，人工采纳后才进入本次交付版本。'),
          ),
          h('div', { className: 'bd-hero-actions' },
            h(Badge, { tone: modelReady ? 'teal' : 'amber' }, modelReady ? '模型路由就绪' : '模型未配置'),
            modelReady ? null : h(Btn, { onClick: onEdit }, '去配置模型'),
            h(Btn, { kind: 'primary', onClick: () => setTab(next[0]) }, next[1] + ' →'),
          ),
        ),
        failedSources > 0 ? h(Notice, { tone: 'error', action: h(Btn, { kind: 'ghost', onClick: () => setTab('sources') }, '查看问题') },
          `有 ${failedSources} 份资料解析失败。失败文件不会生成来源块，也不会进入条款底册；补传可用版本后再开始写作。`) : null,
        !modelReady ? h(Notice, { tone: 'warn', action: h(Btn, { kind: 'ghost', onClick: onEdit }, '选择模型') },
          '尚未配置写作模型。目录和资料整理不调用模型，但单节生成会失败。当前发现的宿主平台路由数量：' + modelRoutes(models).length + '。') : null,
        h('section', { className: 'bd-stat-grid' },
          h(Stat, { label: '已解析来源', value: `${Number(c.parsedSources || 0)} / ${Number(c.sources || 0)}`, note: failedSources ? `${failedSources} 份失败，需要替换` : '公告 / 采购文件 / 技术规范书', tone: failedSources ? 'red' : 'teal' }),
          h(Stat, { label: '技术与否决条款', value: formatNumber(c.technicalRequirements || 0), note: `其中否决 / 资格条款 ${formatNumber(c.vetoes || 0)} 条`, tone: 'blue' }),
          h(Stat, { label: '已采纳章节', value: leaf ? `${accepted} / ${leaf}` : '—', note: leaf ? `本稿完成度 ${percent}%` : '目录确认后开始写作', tone: 'purple' }),
          h(Stat, { label: '累计模型用量', value: totalTokens ? formatNumber(totalTokens) : '0', note: `${formatNumber(usage.calls || 0)} 次调用 · 输入 ${formatNumber(usage.input_tokens || 0)} / 输出 ${formatNumber(usage.output_tokens || 0)} 用量单位`, tone: 'neutral' }),
        ),
        h('div', { className: 'bd-overview-grid' },
          h('section', { className: 'bd-card bd-steps-card' },
            h('div', { className: 'bd-card-head' }, h('div', null, h('h3', null, '编制流程'), h('p', null, '任一环节都能返回上一阶段补齐，不跳过确认门禁。'))),
            h('div', { className: 'bd-steps' }, steps.map((step, index) => h('button', {
              key: step.no, type: 'button', className: cls('bd-step', step.done && 'bd-step-done'), onClick: () => setTab(step.tab),
            },
              h('span', { className: 'bd-step-no' }, step.done ? '✓' : step.no),
              h('div', { className: 'bd-step-text' }, h('strong', null, step.title), h('span', null, step.detail)),
              index < steps.length - 1 ? h('span', { className: 'bd-step-arrow' }, '→') : null,
            ))),
            h('div', { className: 'bd-progress bd-progress-wide' }, h('i', { style: { width: percent + '%' } })),
            h('div', { className: 'bd-progress-caption' }, h('span', null, `已采纳 ${accepted} 节，共 ${leaf || 0} 节`), h('strong', null, leaf ? percent + '%' : '等待目录')),
          ),
          h('section', { className: 'bd-card bd-gate-card' },
            h('div', { className: 'bd-card-head' }, h('div', null, h('h3', null, '当前门禁与提醒'), h('p', null, '系统直接展示已确认状态，不替用户猜测缺失事实。'))),
            h('div', { className: 'bd-gate-list' },
              h('div', { className: 'bd-gate-row' }, h('span', { className: cls('bd-gate-icon', readyStage ? 'ok' : '') }, readyStage ? '✓' : '·'), h('div', null, h('strong', null, readyStage ? '目录已由人工确认' : leaf ? '目录待人工确认' : '目录尚未生成'), h('small', null, readyStage ? '写作只能使用已固定目录与输入快照' : '确认目录后才能创建生成任务'))),
              h('div', { className: 'bd-gate-row' }, h('span', { className: cls('bd-gate-icon', modelReady ? 'ok' : 'warn') }, modelReady ? '✓' : '!'), h('div', null, h('strong', null, '模型路由'), h('small', null, modelReady ? shortModel(project, models) : '需要在项目设置中选择宿主平台已配置的模型'))),
              h('div', { className: 'bd-gate-row' }, h('span', { className: cls('bd-gate-icon', vetoes.length && unverifiedVetoes ? 'warn' : vetoes.length ? 'ok' : '') }, vetoes.length && unverifiedVetoes ? '!' : vetoes.length ? '✓' : '·'), h('div', null, h('strong', null, '否决 / 资格条款核对'), h('small', null, vetoes.length ? `${vetoes.length} 条，${unverifiedVetoes} 条仍为草稿待核对` : '尚未抽取到否决 / 资格条款，请人工回查原件'))),
              h('div', { className: 'bd-gate-row' }, h('span', { className: cls('bd-gate-icon', accepted > 0 ? 'ok' : '') }, accepted > 0 ? '✓' : '·'), h('div', null, h('strong', null, accepted > 0 ? '已有章节获人工采纳' : '暂无已采纳章节'), h('small', null, accepted > 0 ? `${accepted} 节已纳入本次稿，重新生成不会覆盖` : '未采纳的模型候选不计入交付稿'))),
            ),
            h('div', { className: 'bd-gate-foot' },
              h('span', null, `上次更新：${formatTime(project.updated_at)}`),
              h('button', { type: 'button', className: 'bd-link', onClick: refreshSide }, '刷新状态'),
            ),
          ),
        ),
        h('div', { className: 'bd-overview-grid bd-overview-grid-even' },
          h('section', { className: 'bd-card' },
            h('div', { className: 'bd-card-head' }, h('div', null, h('h3', null, '最近动态'), h('p', null, '来源上传、目录确认、候选生成与人工采纳均留痕。'))),
            sortedEvents.length ? h('div', { className: 'bd-timeline' }, sortedEvents.map((event) => h('div', { key: event.id, className: 'bd-timeline-row' },
              h('span', { className: 'bd-timeline-dot' }),
              h('div', { className: 'bd-timeline-text' }, h('span', null, localizeMessage(event.message || '状态已更新')), h('small', { title: fullTime(event.created_at) }, formatTime(event.created_at))),
            ))) : h(Empty, { compact: true, title: '还没有动态', text: '上传第一份采购资料后，处理记录会出现在这里。' }),
          ),
          h('section', { className: 'bd-card' },
            h('div', { className: 'bd-card-head' }, h('div', null, h('h3', null, '本次任务'), h('p', null, activeJob ? '任务正在后台运行，可离开当前页面。' : '最近一次生成任务的状态。'))),
            jobs && jobs.length ? h('div', { className: 'bd-job-list' }, jobs.slice(0, 4).map((job) => h('div', { key: job.id, className: 'bd-job-row' },
              h('span', { className: cls('bd-job-state', 'is-' + job.status) }, job.status === 'succeeded' ? '✓' : job.status === 'failed' ? '!' : job.status === 'cancelled' ? '×' : '…'),
              h('div', { className: 'bd-job-text' }, h('strong', null, `#${job.id} ${JOB_LABEL[job.kind] || '文本生成'}`), h('small', null, job.error_text ? localizeMessage(job.error_text) : `${JOB_STATUS_LABEL[job.status] || '状态待确认'} · ${Number(job.progress) || 0}% · ${formatTime(job.created_at)}`)),
            ))) : h(Empty, { compact: true, title: '还没有生成任务', text: '确认目录后，在“写作与采纳”生成章节候选。' }),
          ),
        ),
        h('div', { className: 'bd-footnote' }, '本工作台只处理技术文件。报价、商务偏离、资格业绩证明等非技术部分不在这里生成。'),
      );
    }

    function inferKind(name) {
      const lower = String(name || '').toLowerCase();
      if (/技术规范|技术规格|规范书|需求书/.test(lower)) return 'spec';
      if (/(?:采购|招标|磋商|谈判|询价|比选|竞价)(?:项目|文件)?(?:的)?(?:变更|更正|澄清|答疑|补遗|修改|延期|补充|澄清修改)*(?:公告|通告)/.test(lower)
        || /(?:变更|更正|澄清|答疑|补遗)公告/.test(lower)) return 'notice';
      if (/采购文件|招标文件|磋商文件|谈判文件|询价文件|比选文件/.test(lower)) return 'procurement';
      if (/模板|格式|封面|目录样式/.test(lower)) return 'template';
      return 'other';
    }

    function SourceBlocksModal({ data, onClose }) {
      const blocks = data && data.blocks ? data.blocks : [];
      const [visibleLimit, setVisibleLimit] = useState(400);
      useEffect(() => { setVisibleLimit(400); }, [data && data.source && data.source.id]);
      const shown = blocks.slice(0, visibleLimit);
      return h('div', { className: 'bd-modal-back', onMouseDown: (event) => { if (event.target === event.currentTarget) onClose(); } },
        h('div', { className: 'bd-modal bd-modal-wide' },
          h('div', { className: 'bd-modal-head' },
            h('div', null, h('div', { className: 'bd-eyebrow' }, '只读原文块'),
              h('h2', null, data && data.source ? data.source.original_name : '来源解析块'),
              h('p', { className: 'bd-modal-sub' }, `共 ${blocks.length} 个只读块。原文内容不可在此修改。`)),
            h('button', { type: 'button', className: 'bd-icon-btn', onClick: onClose, title: '关闭' }, '×'),
          ),
          h('div', { className: 'bd-modal-body bd-blocks-body' },
            data && data.loading ? h(Loading, { label: '正在读取只读块…' }) : null,
            data && data.error ? h(Notice, { tone: 'error' }, localizeMessage(data.error)) : null,
            shown.map((block, index) => h('article', { key: block.id || index, className: 'bd-block' },
              h('div', { className: 'bd-block-meta' },
                h('span', null, '#' + block.ordinal), h('span', null, BLOCK_TYPE_LABEL[block.block_type] || '原文块'),
                block.clause_no ? h('span', null, '条款 ' + block.clause_no) : null,
                block.page_no ? h('span', null, '第 ' + block.page_no + ' 页') : null,
              ),
              block.heading_text ? h('h4', null, block.heading_text) : null,
              block.rich_html
                ? h('div', {
                    className: 'bd-block-content bd-rich-content',
                    dangerouslySetInnerHTML: { __html: block.rich_html },
                  })
                : h('div', { className: 'bd-block-content' }, block.content || '（空块）'),
            )),
            shown.length < blocks.length ? h('div', { style: { textAlign: 'center', padding: '12px 0' } },
              h('button', { type: 'button', className: 'bd-btn bd-btn-ghost', onClick: () => setVisibleLimit((n) => n + 400) },
                `再显示 ${Math.min(400, blocks.length - shown.length)} 个只读块`)) : null,
            !data?.loading && !blocks.length ? h(Empty, { compact: true, title: '没有可显示的块', text: '该文件可能解析失败，请查看来源卡片上的原因。' }) : null,
          ),
        ),
      );
    }

    const FACT_STATUS = {
      candidate: ['候选事实', 'amber'], confirmed: ['已确认', 'teal'],
      corrected: ['人工校正', 'violet'], dismissed: ['已排除', 'neutral'],
    };

    function quoteOf(text, max) {
      const clean = String(text || '').replace(/\s+/g, ' ').trim();
      return clean.length > max ? clean.slice(0, max) + '…' : clean;
    }

    function BaselineCard({ project, baseline, notify, onChanged }) {
      const [busy, setBusy] = useState('');
      const [editingId, setEditingId] = useState(0);
      const [factDraft, setFactDraft] = useState('');
      const [resolving, setResolving] = useState('');
      const [reopenArmed, setReopenArmed] = useState(false);
      const [gapAction, setGapAction] = useState(null);
      const [gapValue, setGapValue] = useState('');
      const [gapBasis, setGapBasis] = useState('');

      useEffect(() => {
        setEditingId(0);
        setFactDraft('');
        setResolving('');
        setReopenArmed(false);
        setGapAction(null);
        setGapValue('');
        setGapBasis('');
      }, [project.id, baseline && baseline.revision, baseline && baseline.confirmed]);

      if (!baseline) {
        return h('section', { className: 'bd-card' }, h(Loading, { label: '正在核对底册与事实…' }));
      }

      const run = async (key, work, success) => {
        setBusy(key);
        try {
          await work();
          await onChanged();
          if (success) notify(success);
        } catch (error) {
          notify(errorText(error), 'error');
        } finally {
          setBusy('');
        }
      };

      const confirm = () => run('confirm',
        () => api('/projects/' + project.id + '/baseline/confirm', { method: 'POST' }),
        `底册第 ${(baseline.latestRevision || 0) + 1} 版已固定；目录与写作将使用这一版输入快照`);

      const reopen = () => run('reopen',
        () => api('/projects/' + project.id + '/baseline/reopen', { method: 'POST' }),
        '底册已重新打开；修正缺口或冲突后需要再次确认');

      const resolve = async (field, value) => {
        setResolving(field);
        try {
          await api('/projects/' + project.id + '/baseline/resolve', {
            method: 'POST', body: { field, value },
          });
          await onChanged();
          notify(`已裁决「${value}」；其他取值一并排除，底册可以继续核对`);
        } catch (error) {
          notify(errorText(error), 'error');
        } finally {
          setResolving('');
        }
      };

      const patchFact = async (fact, body, success) => {
        setBusy('fact-' + fact.id);
        try {
          await api('/facts/' + fact.id, { method: 'PATCH', body });
          await onChanged();
          notify(success);
          setEditingId(0);
        } catch (error) {
          notify(errorText(error), 'error');
        } finally {
          setBusy('');
        }
      };

      const waiveGap = async (gap) => {
        const note = gapBasis.trim();
        if (note.length < 2) { notify('请填写为何该缺口不影响本次技术文件的依据或人工确认说明', 'error'); return; }
        setBusy('gap:' + gap.key);
        try {
          await api('/projects/' + project.id + '/baseline/gaps/waive', {
            method: 'POST', body: { key: gap.key, reason: note },
          });
          setGapAction(null);
          setGapBasis('');
          await onChanged();
          notify(`「${gap.label}」已由人工标记为不阻断；该决定会随本轮底册快照留痕`, 'info');
        } catch (error) {
          notify(errorText(error), 'error');
        } finally {
          setBusy('');
        }
      };

      const revokeGap = async (gap) => {
        setBusy('gap:' + gap.key);
        try {
          await api('/projects/' + project.id + '/baseline/gaps/revoke', {
            method: 'POST', body: { key: gap.key },
          });
          await onChanged();
          notify(`已撤销「${gap.label}」的不阻断标记；该缺口重新成为确认条件`, 'info');
        } catch (error) {
          notify(errorText(error), 'error');
        } finally {
          setBusy('');
        }
      };

      const addMissingFact = async (gap) => {
        const value = gapValue.trim();
        const basis = gapBasis.trim();
        if (value.length < 2) { notify('请填写实际的事实内容，不要留空或只写字段名', 'error'); return; }
        if (basis.length < 2) { notify('请填写人工补全的依据或来源说明，例如采购人澄清、合同文本或人工确认', 'error'); return; }
        setBusy('gap:' + gap.key);
        try {
          await api('/projects/' + project.id + '/facts', {
            method: 'POST', body: { field: gap.field, value, basis },
          });
          setGapAction(null);
          setGapValue('');
          setGapBasis('');
          await onChanged();
          notify(`「${gap.label}」已人工补全，并标明依据；它不是从原文自动抽取的事实`, 'info');
        } catch (error) {
          notify(errorText(error), 'error');
        } finally {
          setBusy('');
        }
      };

      const locked = baseline.confirmed;
      const activeFacts = (baseline.facts || []).filter((fact) => fact.status !== 'dismissed');
      const dismissedFacts = (baseline.facts || []).filter((fact) => fact.status === 'dismissed');
      const conflictIds = new Set();
      (baseline.conflicts || []).forEach((conflict) => conflict.facts.forEach((fact) => conflictIds.add(fact.id)));
      const gapRows = baseline.gaps || [];
      const blockingGaps = Array.isArray(baseline.blockingGaps)
        ? baseline.blockingGaps : gapRows.filter((gap) => !gap.waived);
      const waivedGaps = gapRows.filter((gap) => gap.waived);
      const blockers = [];
      baseline.missingRequired.forEach((item) => blockers.push(`缺少必交资料：${item.label}`));
      baseline.sourceIssues.forEach((item) => blockers.push(`${item.original_name}：${localizeMessage(item.error) || '尚未解析成功'}`));
      blockingGaps.forEach((item) => blockers.push(item.message));
      baseline.conflicts.forEach((item) => blockers.push(item.message));
      if (!baseline.canConfirm && !blockers.length) blockers.push('尚未抽取到可回答的技术条款或否决项');

      return h('section', { className: 'bd-card bd-baseline-card' },
        h('div', { className: 'bd-card-head bd-card-head-wrap' },
          h('div', null,
            h('div', { className: 'bd-eyebrow' }, '底册 · 可追溯事实'),
            h('h3', null, '底册确认'),
            h('p', null, '先核对事实、缺口与冲突，再固定本轮输入快照。之后目录、写作与检查都以这一版为准；任何变更都留版本痕迹。'),
          ),
          baseline.confirmed
            ? h(Badge, { tone: 'teal' }, `底册第 ${baseline.revision} 版 · 已固定`)
            : h(Badge, { tone: 'amber' }, baseline.latestRevision ? '底册已失效' : '底册待确认'),
        ),
        h('div', { className: 'bd-baseline-summary' },
          h('div', { className: 'bd-baseline-cell' },
            h('span', null, '三类必交资料'),
            h('div', { className: 'bd-baseline-pills' }, baseline.requiredKinds.map((item) =>
              h('span', { key: item.kind, className: cls('bd-kind-pill', item.present && 'bd-kind-ok') },
                item.present ? '✓ ' : '○ ', item.label))),
          ),
          h('div', { className: 'bd-baseline-cell' },
            h('span', null, '事实与缺口'),
            h('strong', null, `${baseline.counts.facts} 条`),
            h('small', null, `${activeFacts.length} 条有效 · ${baseline.conflicts.length} 组冲突 · ${blockingGaps.length} 项待处理${waivedGaps.length ? ` · ${waivedGaps.length} 项已豁免` : ''}`),
          ),
          h('div', { className: 'bd-baseline-cell' },
            h('span', null, '可写条款'),
            h('strong', null, `${baseline.counts.technicalAndVeto} 条`),
            h('small', null, `技术 / 否决类；全部要求 ${baseline.counts.requirements} 条`),
          ),
          h('div', { className: 'bd-baseline-cell' },
            h('span', null, '输入快照'),
            h('strong', null, baseline.confirmed ? `${baseline.snapshot.facts} 事实 / ${baseline.snapshot.requirements} 条款` : `尚未生成第 ${baseline.latestRevision + 1} 版`),
            h('small', null, baseline.confirmed ? '确认时 ' + formatTime(baseline.confirmedAt) : baseline.invalidatedAt ? '上次失效 ' + formatTime(baseline.invalidatedAt) : '确认后才允许生成正式目录'),
          ),
        ),
        baseline.confirmed
          ? h('div', { className: 'bd-baseline-action-row' },
            h('div', { className: 'bd-baseline-action-copy' },
              h('strong', null, '本版已锁定，可直接生成目录'),
              h('p', null, '重新打开会失效当前底册并清空未采纳目录；若已有采纳正文，系统会阻止直接变更，必须先走章节重写。'),
            ),
            reopenArmed
              ? h('div', { className: 'bd-baseline-confirm-inline' },
                h('span', null, '确认重新打开？'),
                h(Btn, { kind: 'ghost', onClick: () => setReopenArmed(false), disabled: Boolean(busy) }, '取消'),
                h(Btn, { kind: 'primary', busy: busy === 'reopen', onClick: reopen }, '确认重新打开'),
              )
              : h(Btn, { kind: 'secondary', onClick: () => setReopenArmed(true), disabled: Boolean(busy) }, '重新打开底册'),
          )
          : h('div', { className: 'bd-baseline-action-row bd-baseline-action-ready' },
            h('div', { className: 'bd-baseline-action-copy' },
              h('strong', null, baseline.canConfirm ? '底册已具备确认条件' : `还有 ${blockers.length} 项阻断，暂不能确认`),
              h('p', null, baseline.canConfirm
                ? '确认后生成不可静默覆盖的版本快照，再进入目录与覆盖计划。'
                : '请先补传资料、解析失败文件，或完成下方事实修正与冲突裁决。'),
            ),
            h(Btn, { kind: 'primary', busy: busy === 'confirm', disabled: !baseline.canConfirm || Boolean(busy), onClick: confirm },
              '确认底册并固定版本'),
          ),
        blockers.length ? h('div', { className: 'bd-baseline-blockers' },
          blockers.map((message, index) => h('div', { key: 'blocker-' + index, className: 'bd-baseline-blocker' },
            h('span', null, '!'), h('span', null, message))),
        ) : null,
        gapRows.length ? h('div', { className: 'bd-gap-panel' },
          h('div', { className: 'bd-subhead' },
            h('h4', null, '缺口人工处置'),
            h('span', null, '缺失事实可以手工补全并注明依据，也可以明确标记不阻断；补传/解析失败等资料问题不在此处豁免'),
          ),
          gapRows.map((gap) => {
            const isWaived = Boolean(gap.waived);
            const acting = gapAction && gapAction.key === gap.key;
            const busyKey = 'gap:' + gap.key;
            return h('div', { key: gap.key || ('gap-' + gap.type + '-' + gap.field), className: cls('bd-gap-row', isWaived && 'bd-gap-row-waived') },
              h('div', { className: 'bd-gap-head' },
                h('strong', null, gap.label || '底册缺口'),
                h(Badge, { tone: isWaived ? 'teal' : 'amber' }, isWaived ? '已标记不阻断' : '待人工处置'),
                h('span', { className: 'bd-gap-type' }, gap.type === 'missing_fact' ? '未抽取到事实' : '事实取值尚不确定'),
              ),
              h('p', { className: 'bd-gap-message' }, gap.message),
              isWaived
                ? h('div', { className: 'bd-gap-waiver' },
                  h('div', null,
                    h('strong', null, '不阻断依据：'), gap.waiver && gap.waiver.reason ? gap.waiver.reason : '未记录',
                    gap.waiver && gap.waiver.waivedAt ? h('small', null, ' · ' + formatTime(gap.waiver.waivedAt)) : null,
                  ),
                  locked ? null : h(Btn, { kind: 'ghost', busy: busy === busyKey, disabled: Boolean(busy), onClick: () => revokeGap(gap) }, '撤销不阻断'),
                )
                : locked ? null : h('div', null,
                  h('div', { className: 'bd-gap-actions' },
                    gap.type === 'missing_fact'
                      ? h(Btn, {
                        kind: 'primary', disabled: Boolean(busy),
                        onClick: () => { setGapAction({ key: gap.key, mode: 'fill', field: gap.field }); setGapValue(''); setGapBasis(''); },
                      }, '手工补全事实')
                      : h(Btn, {
                        kind: 'secondary', disabled: Boolean(busy),
                        onClick: () => {
                          const fact = (baseline.facts || []).find((item) => item.id === gap.factId);
                          if (!fact) { notify('未找到对应的事实条目，请刷新底册后重试', 'error'); return; }
                          setGapAction(null);
                          setEditingId(fact.id);
                          setFactDraft(fact.value || '');
                        },
                      }, '去修正这条事实'),
                    h(Btn, {
                      kind: 'secondary', disabled: Boolean(busy),
                      onClick: () => { setGapAction({ key: gap.key, mode: 'waive', field: gap.field }); setGapValue(''); setGapBasis(''); },
                    }, '标记为不阻断'),
                  ),
                  acting && gapAction.mode === 'fill' ? h('div', { className: 'bd-gap-form' },
                    h('div', { className: 'bd-gap-form-title' }, `人工补全「${gap.label}」`),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, `填写「${gap.label}」的实际内容（必填）`),
                      h('input', {
                        className: 'bd-input', value: gapValue, maxLength: 500, onChange: (event) => setGapValue(event.target.value),
                        placeholder: gap.field === 'servicePeriod' ? '例如：2027年1月1日至2027年12月31日' : gap.field === 'deadline' ? '例如：2027年1月5日09时00分' : '请填写经确认的真实内容',
                      }),
                    ),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '补全依据 / 来源（必填，将随底册快照保存）'),
                      h('input', {
                        className: 'bd-input', value: gapBasis, maxLength: 1000, onChange: (event) => setGapBasis(event.target.value),
                        placeholder: '例如：采购人澄清答复、合同原件、招标文件补充说明或人工确认记录',
                      }),
                    ),
                    h('div', { className: 'bd-gap-form-foot' },
                      h('span', null, '手工补全不会伪装成原文抽取；请保留可核验依据。'),
                      h(Btn, { kind: 'primary', busy: busy === busyKey, disabled: Boolean(busy) || !gapValue.trim() || gapBasis.trim().length < 2, onClick: () => addMissingFact(gap) }, '保存补全事实'),
                      h(Btn, { kind: 'ghost', disabled: Boolean(busy), onClick: () => { setGapAction(null); setGapValue(''); setGapBasis(''); } }, '取消'),
                    ),
                  ) : null,
                  acting && gapAction.mode === 'waive' ? h('div', { className: 'bd-gap-form' },
                    h('div', { className: 'bd-gap-form-title' }, `将「${gap.label}」标记为不阻断`),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '不阻断依据（必填）'),
                      h('input', {
                        className: 'bd-input', value: gapBasis, maxLength: 1000, onChange: (event) => setGapBasis(event.target.value),
                        placeholder: '请具体说明为何缺这项信息不影响本次技术文件，例如：采购公告和技术规范书均未约定服务期限，人工确认不作承诺',
                      }),
                    ),
                    h('div', { className: 'bd-gap-form-foot' },
                      h('span', null, '标记不是补造事实；可随时撤销，撤销后该缺口会重新阻断确认。'),
                      h(Btn, { kind: 'primary', busy: busy === busyKey, disabled: Boolean(busy) || gapBasis.trim().length < 2, onClick: () => waiveGap(gap) }, '确认不阻断并记录'),
                      h(Btn, { kind: 'ghost', disabled: Boolean(busy), onClick: () => { setGapAction(null); setGapBasis(''); } }, '取消'),
                    ),
                  ) : null,
                ),
            );
          }),
        ) : null,
        baseline.conflicts.length ? h('div', { className: 'bd-conflict-list' },
          h('div', { className: 'bd-subhead' }, h('h4', null, '事实冲突裁决'), h('span', null, '每组只能留下一个取值；被排除的事实会保留在记录里')),
          baseline.conflicts.map((conflict) => {
            const groups = [];
            const seen = {};
            conflict.facts.forEach((fact) => {
              if (!seen[fact.value]) { seen[fact.value] = []; groups.push(fact.value); }
              seen[fact.value].push(fact);
            });
            return h('div', { key: conflict.field, className: 'bd-conflict' },
              h('div', { className: 'bd-conflict-head' },
                h('strong', null, conflict.label),
                h(Badge, { tone: 'red' }, `${groups.length} 个取值冲突`),
              ),
              groups.map((value) => {
                const rows = seen[value];
                return h('div', { key: value, className: 'bd-conflict-option' },
                  h('div', { className: 'bd-conflict-value' },
                    h('strong', null, value),
                    rows.map((fact) => h('div', { key: fact.id, className: 'bd-conflict-source' },
                      `${fact.original_name || '未知来源'}${fact.source_page ? ' · 第 ' + fact.source_page + ' 页' : ''}：${quoteOf(fact.quote, 92)}`)),
                  ),
                  h(Btn, {
                    kind: 'secondary', busy: resolving === conflict.field, disabled: Boolean(busy) || Boolean(resolving),
                    onClick: () => resolve(conflict.field, value),
                  }, '采用此值并排除其余'),
                );
              }),
            );
          }),
        ) : null,
        h('div', { className: 'bd-facts-head' },
          h('div', { className: 'bd-subhead' }, h('h4', null, '事实账本'), h('span', null, '每条事实保留来源、原文引文与人工修正前的原值')),
          h('span', { className: 'bd-facts-lock' }, locked ? '底册已固定；如需修改请先重新打开' : '候选事实需人工确认或修正；自动抽取不会覆盖已有取值'),
        ),
        activeFacts.length ? h('div', { className: 'bd-fact-list' }, activeFacts.map((fact) => {
          const status = FACT_STATUS[fact.status] || ['状态待确认', 'neutral'];
          return h('div', { key: fact.id, className: 'bd-fact-row' },
            h('div', { className: 'bd-fact-main' },
              h('div', { className: 'bd-fact-title' },
                h('span', { className: 'bd-fact-label' }, fact.label),
                h(Badge, { tone: conflictIds.has(fact.id) ? 'red' : status[1] }, conflictIds.has(fact.id) ? '存在冲突' : status[0]),
                fact.original_value ? h('span', { className: 'bd-fact-original' }, '原值：' + fact.original_value) : null,
              ),
              editingId === fact.id
                ? h('div', { className: 'bd-fact-edit' },
                  h('input', { className: 'bd-input', value: factDraft, onChange: (event) => setFactDraft(event.target.value), maxLength: 2000 }),
                  h(Btn, { kind: 'primary', busy: busy === 'fact-' + fact.id, disabled: !factDraft.trim() || Boolean(busy),
                    onClick: () => patchFact(fact, { value: factDraft.trim() }, '事实已人工修正；原值保留，相关目录或底册会按规则重新核对') }, '保存修正'),
                  h(Btn, { kind: 'ghost', onClick: () => setEditingId(0), disabled: Boolean(busy) }, '取消'),
                )
                : h('div', { className: 'bd-fact-value' }, fact.value),
              h('div', { className: 'bd-fact-source' },
                fact.manual
                  ? `人工补全（非原文抽取） · 依据：${quoteOf(fact.quote, 160)}`
                  : `${fact.original_name || '未知来源'}${fact.source_page ? ' · 第 ' + fact.source_page + ' 页' : ''}：${quoteOf(fact.quote, 160)}`),
            ),
            locked ? null : h('div', { className: 'bd-fact-actions' },
              h(Btn, { kind: 'ghost', disabled: Boolean(busy), onClick: () => { setEditingId(fact.id); setFactDraft(fact.value || ''); } }, '修正'),
              h(Btn, { kind: 'ghost', disabled: Boolean(busy),
                onClick: () => patchFact(fact, { status: 'dismissed' }, '事实已排除；它不会进入底册快照，仍可在排除记录中恢复') }, '排除'),
            ),
          );
        })) : h(Empty, { compact: true, title: '尚未抽到事实', text: '上传并解析采购公告或采购文件后，系统会抽取项目名称、采购人、截止时间等线索。请检查来源文件是否包含这些内容。' }),
        dismissedFacts.length ? h('details', { className: 'bd-dismissed' },
          h('summary', null, `已排除事实 ${dismissedFacts.length} 条（保留可恢复）`),
          dismissedFacts.map((fact) => h('div', { key: fact.id, className: 'bd-dismissed-row' },
            h('span', null, `${fact.label}：${fact.value}`),
            locked ? null : h(Btn, { kind: 'ghost', disabled: Boolean(busy),
              onClick: () => patchFact(fact, { status: 'confirmed' }, '事实已恢复为已确认；如引起冲突需要重新裁决') }, '恢复'),
          )),
        ) : null,
        baseline.unclassified.length ? h('details', { className: 'bd-unclassified' },
          h('summary', null, `未归类来源块 ${baseline.unclassified.length} 个（仅作原文参考，不冒充已识别条款）`),
          h('p', { className: 'bd-unclassified-hint' }, '这些片段没有匹配到要求或事实规则。它们不进入目录或写作指令；可在来源文件“查看块”中阅读全文。'),
          baseline.unclassified.slice(0, 12).map((block) => h('div', { key: block.id, className: 'bd-unclassified-row' },
            h('span', null, `${block.original_name}${block.page_no ? ' · 第 ' + block.page_no + ' 页' : ''}${block.clause_no ? ' · ' + block.clause_no : ''}`),
            h('p', null, quoteOf(block.content, 220)),
          )),
          baseline.unclassified.length > 12 ? h('div', { className: 'bd-unclassified-more' }, `仅展示前 12 个，共 ${baseline.unclassified.length} 个`) : null,
        ) : null,
      );
    }

    function SourcesTab({ project, notify, refreshSide, runtime, refreshToken }) {
      const [sources, setSources] = useState([]);
      const [loaded, setLoaded] = useState(false);
      const [busy, setBusy] = useState('');
      const [sourceBusy, setSourceBusy] = useState(null);
      const [uploadKind, setUploadKind] = useState('auto');
      const [dragOver, setDragOver] = useState(false);
      const [blocksModal, setBlocksModal] = useState(null);
      const [reqs, setReqs] = useState([]);
      const [baseline, setBaseline] = useState(null);
      const [category, setCategory] = useState('all');
      const [reqQuery, setReqQuery] = useState('');
      const [reqPage, setReqPage] = useState(1);
      const [reqPageSize, setReqPageSize] = useState(DEFAULT_PAGE_SIZE);
      const [expanded, setExpanded] = useState(null);
      const [draft, setDraft] = useState(null);
      const [savingReq, setSavingReq] = useState(false);
      const fileRef = useRef(null);
      const mounted = useRef(true);

      const reload = useCallback(async (quiet = false) => {
        if (!quiet) setLoaded(false);
        try {
          const [sourceRows, reqRows, baselineRows] = await Promise.all([
            api('/projects/' + project.id + '/sources'),
            api('/projects/' + project.id + '/requirements'),
            api('/projects/' + project.id + '/baseline'),
          ]);
          if (!mounted.current) return;
          setSources(Array.isArray(sourceRows) ? sourceRows : []);
          setReqs(Array.isArray(reqRows) ? reqRows : []);
          if (baselineRows && Array.isArray(baselineRows.facts)) setBaseline(baselineRows);
          else setBaseline(null);
        } catch (error) {
          if (mounted.current) notify(errorText(error), 'error');
        } finally {
          if (mounted.current) setLoaded(true);
        }
      }, [project.id, notify]);

      useEffect(() => {
        mounted.current = true;
        reload();
        return () => { mounted.current = false; };
      }, [reload, refreshToken]);

      const handleFiles = async (incoming) => {
        const list = Array.prototype.slice.call(incoming || []);
        if (!list.length || busy) return;
        const limitMB = uploadLimitMB(runtime);
        const tooLarge = list.filter((file) => Number(file.size) > limitMB * 1024 * 1024);
        if (tooLarge.length) {
          notify(`超过全局上传上限（${limitMB} MB）：` + tooLarge.map((file) => `${file.name}（${formatBytes(file.size)}）`).join('、'), 'error');
          if (fileRef.current) fileRef.current.value = '';
          return;
        }
        let done = 0;
        for (const file of list) {
          setBusy(`正在解析 ${file.name}（${done + 1}/${list.length}）…`);
          const form = new FormData();
          form.append('file', file, file.name);
          form.append('kind', uploadKind === 'auto' ? 'auto' : uploadKind);
          form.append('background', '1');
          try {
            const result = await api('/projects/' + project.id + '/sources', { method: 'POST', form });
            if (result && result.duplicate) notify(result.status === 'failed'
              ? `${file.name} 已存在，但此前解析失败；请对这条来源点“重新解析”，或删除后重新上传`
              : `${file.name} 已存在，跳过重复入库`, result.status === 'failed' ? 'error' : 'info');
            else if (result && result.background) notify(`${file.name} 已提交后台解析，可继续浏览或切换页面；完成后自动刷新技术文档与底册`, 'info');
            else notify(`${file.name} 已解析并写入只读来源块`);
          } catch (error) {
            notify(`${file.name}：${errorText(error)}`, 'error');
          }
          done += 1;
          await reload(true);
        }
        setBusy('');
        if (fileRef.current) fileRef.current.value = '';
        await refreshSide();
      };

      const reparseSource = async (source) => {
        if (sourceBusy !== null) return;
        setSourceBusy({ id: source.id, action: 'reparse' });
        try {
          const result = await api('/sources/' + source.id + '/reparse', { method: 'POST', body: {} });
          const parsed = result && result.source ? result.source : source;
          const label = parsed.kind === 'notice' ? '采购公告' : (KIND_LABEL[parsed.kind] || '其他资料');
          notify(`${source.original_name} 已重新解析为${label}（${parsed.block_count || 0} 个只读块），条款与事实已刷新`);
          await reload(true);
          await refreshSide();
        } catch (error) {
          notify(`${source.original_name} 重新解析失败，原解析结果保留：${errorText(error)}`, 'error');
          await reload(true);
        } finally {
          setSourceBusy(null);
        }
      };

      const removeSource = async (source) => {
        if (sourceBusy !== null) return;
        const parsed = source.status === 'parsed';
        const message = `确定删除来源文件“${source.original_name}”吗？\n\n`
          + (parsed ? '该文件生成的只读来源块、已抽取条款和候选事实会一并清理；已确认底册会失效并需要重新确认。\n\n' : '该文件尚未解析成功，删除后可重新上传。\n\n')
          + '原文件不会保留，此操作不可撤销。';
        if (!window.confirm(message)) return;
        setSourceBusy({ id: source.id, action: 'delete' });
        try {
          await api('/sources/' + source.id, { method: 'DELETE' });
          notify(`${source.original_name} 已删除，可重新上传最新版本`);
          await reload(true);
          await refreshSide();
        } catch (error) {
          notify(`${source.original_name} 删除失败：${errorText(error)}`, 'error');
        } finally {
          setSourceBusy(null);
        }
      };

      const openBlocks = async (source) => {
        setBlocksModal({ loading: true, source: { original_name: source.original_name } });
        try {
          const data = await api('/sources/' + source.id + '/blocks');
          setBlocksModal({ loading: false, source: data.source, blocks: data.blocks || [] });
        } catch (error) {
          setBlocksModal({ loading: false, source: source, blocks: [], error: errorText(error) });
        }
      };

      const toggleReq = (req) => {
        if (expanded === req.id) { setExpanded(null); setDraft(null); return; }
        setExpanded(req.id);
        setDraft({ title: req.title || '', body: req.body || '', status: req.status || 'draft' });
      };

      const saveReq = async (req) => {
        if (!draft) return;
        setSavingReq(true);
        try {
          await api('/requirements/' + req.id, {
            method: 'PATCH', body: { title: draft.title, body: draft.body, status: draft.status },
          });
          notify('底册条目已保存，后续目录与写作会使用修订后的文字');
          setExpanded(null);
          setDraft(null);
          await reload(true);
          await refreshSide();
        } catch (error) {
          notify(errorText(error), 'error');
        } finally {
          setSavingReq(false);
        }
      };

      const cats = Array.from(new Set(reqs.map((req) => req.category))).sort((a, b) => {
        const order = ['veto', 'technical', 'scoring', 'qualification', 'commercial', 'other'];
        return order.indexOf(a) - order.indexOf(b);
      });
      const reqQ = reqQuery.trim().toLowerCase();
      const filtered = (category === 'all' ? reqs : reqs.filter((req) => req.category === category))
        .filter((req) => !reqQ || [req.code, req.title, req.body, req.source_quote, req.original_name].some((value) => String(value || '').toLowerCase().includes(reqQ)));
      const reqPageCount = Math.max(1, Math.ceil(filtered.length / reqPageSize));
      const reqSafePage = Math.min(reqPage, reqPageCount);
      const visibleReqs = filtered.slice((reqSafePage - 1) * reqPageSize, reqSafePage * reqPageSize);
      const failed = sources.filter((source) => source.status === 'failed').length;
      return h('div', { className: 'bd-page' },
        h('div', { className: 'bd-page-head' },
          h('div', null, h('div', { className: 'bd-eyebrow' }, '02 · 来源与事实台账'),
            h('h2', null, '资料与底册'), h('p', null, '上传本次采购公告、采购文件和技术的规范书。解析后形成只读来源块，再抽取成可核对的条款底册。')),
          failed ? h(Badge, { tone: 'red' }, `${failed} 份解析失败`) : sources.length ? h(Badge, { tone: 'teal' }, `${sources.length} 份资料已入库`) : null,
        ),
        h('section', { className: 'bd-card bd-upload-card' },
          h('div', { className: 'bd-upload-head' },
            h('div', null, h('h3', null, '上传采购资料'), h('p', null, `支持文字文档、表格、纯文本、标记文本与常见图片；单个文件不超过 ${uploadLimitMB(runtime)} MB（全局配置）。`)),
            h('label', { className: 'bd-inline-field' }, h('span', null, '资料类型'),
              h('select', { className: 'bd-input bd-input-small', value: uploadKind, onChange: (e) => setUploadKind(e.target.value), disabled: Boolean(busy) },
                h('option', { value: 'auto' }, '自动识别'),
                h('option', { value: 'notice' }, '采购公告'), h('option', { value: 'procurement' }, '采购文件'),
                h('option', { value: 'spec' }, '技术规范书'), h('option', { value: 'template' }, '模板与格式'), h('option', { value: 'other' }, '其他资料'),
              ),
            ),
          ),
          h('div', {
            className: cls('bd-dropzone', dragOver && 'bd-dropzone-over', busy && 'bd-dropzone-busy'),
            onDragOver: (event) => { event.preventDefault(); if (!busy) setDragOver(true); },
            onDragLeave: () => setDragOver(false),
            onDrop: (event) => { event.preventDefault(); setDragOver(false); if (!busy) handleFiles(event.dataTransfer.files); },
            onClick: () => { if (!busy) fileRef.current?.click(); },
          },
            busy ? h('span', { className: 'bd-spinner bd-spinner-large' }) : h('div', { className: 'bd-drop-icon' }, '⇧'),
            h('strong', null, busy || '拖入文件到这里，或点击选择文件'),
            h('span', null, uploadKind === 'auto' ? '支持一次选择多份；自动按文件名识别采购公告（含变更/澄清公告）、采购文件、技术规范书' : '多份文件会依次解析，并统一按上方资料类型入库'),
            h('input', {
              ref: fileRef, type: 'file', multiple: true, style: { display: 'none' },
              accept: '.doc,.docx,.pdf,.xlsx,.xlsm,.xls,.txt,.md,.markdown,.csv,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff',
              onChange: (event) => { const chosen = event.target.files; handleFiles(chosen); },
            }),
          ),
          h('div', { className: 'bd-upload-note' }, '扫描版文档与图片在本机文字识别后入库；空白页或识别失败会如实标记，不会伪装成成功解析。资料类型可以随时更正并补传。'),
        ),
        h(BaselineCard, {
          project, baseline, notify,
          onChanged: async () => { await reload(true); await refreshSide(); },
        }),
        h('section', { className: 'bd-card' },
          h('div', { className: 'bd-card-head' },
            h('div', null, h('h3', null, '来源文件'), h('p', null, '原件只读；同一项目内按文件内容指纹去重。点击“查看块”阅读带页码与条款号的原文块。')),
            h('button', { type: 'button', className: 'bd-link', onClick: () => reload(), disabled: !loaded }, '刷新'),
          ),
          !loaded ? h(Loading, { label: '正在读取来源文件…' })
            : sources.length === 0 ? h(Empty, { compact: true, title: '还没有来源文件', text: '至少上传一份技术规范书或采购文件，系统才能建立可追溯的事实底册。' })
              : h('div', { className: 'bd-source-list' }, sources.map((source) => h('article', { key: source.id, className: cls('bd-source-row', source.status === 'failed' && 'bd-source-failed') },
                h('div', { className: 'bd-file-icon' }, (source.original_name || '').split('.').pop().slice(0, 4).toUpperCase()),
                h('div', { className: 'bd-source-main' },
                  h('div', { className: 'bd-source-title' }, h('strong', null, source.original_name),
                    h(Badge, { tone: 'neutral' }, KIND_LABEL[source.kind] || '其他资料'),
                    source.status === 'parsed' ? h(Badge, { tone: 'teal' }, '已解析') : source.status === 'failed' ? h(Badge, { tone: 'red' }, '解析失败') : h(Badge, { tone: 'amber' }, '待处理'),
                  ),
                  h('div', { className: 'bd-source-meta' },
                    h('span', null, `${source.block_count || 0} 个只读块`), h('span', null, formatBytes(source.size_bytes)),
                    h('span', null, formatTime(source.created_at) + '上传'),
                    source.extract_meta && source.extract_meta.page_count ? h('span', null, `${source.extract_meta.page_count} 页`) : null,
                  ),
                  source.parse_error ? h('div', { className: 'bd-source-error' }, source.parse_error) : null,
                ),
                h('div', { className: 'bd-source-actions' },
                  h(Btn, { kind: 'ghost', onClick: () => openBlocks(source), disabled: source.status !== 'parsed' }, '查看块'),
                  h(Btn, {
                    kind: 'ghost', disabled: sourceBusy !== null || Boolean(busy),
                    title: '按当前文件重新抽取只读块、条款、事实和底册候选；失败时保留原有结果',
                    onClick: () => reparseSource(source),
                  }, sourceBusy && sourceBusy.id === source.id && sourceBusy.action === 'reparse' ? '解析中…' : '重新解析'),
                  h(Btn, {
                    kind: 'ghost', className: 'bd-btn-danger', disabled: sourceBusy !== null || Boolean(busy),
                    title: source.status === 'parsed' ? '删除后清除该来源的派生数据，并使旧底册失效' : '删除失败文件后可重新上传',
                    onClick: () => removeSource(source),
                  }, sourceBusy && sourceBusy.id === source.id && sourceBusy.action === 'delete' ? '删除中…' : '删除'),
                ),
              ))),
        ),
        h('section', { className: 'bd-card bd-ledger-card' },
          h('div', { className: 'bd-card-head bd-card-head-wrap' },
            h('div', null, h('h3', null, '要求底册'), h('p', null, '技术条款按条应答；否决 / 资格条必须逐条核对。抽取是候选，仍需人工确认。')),
            h('div', { className: 'bd-filter-row' },
              h('button', { type: 'button', className: cls('bd-chip', category === 'all' && 'bd-chip-active'), onClick: () => { setCategory('all'); setReqPage(1); } }, '全部 ' + reqs.length),
              cats.map((cat) => h('button', { key: cat, type: 'button', className: cls('bd-chip', category === cat && 'bd-chip-active'), onClick: () => { setCategory(cat); setReqPage(1); } }, (CATEGORY_LABEL[cat] || cat) + ' ' + reqs.filter((req) => req.category === cat).length)),
            ),
          ),
          reqs.length ? h('div', { className: 'bd-list-tools' },
            h('input', { className: 'bd-input bd-search', placeholder: '搜索条款编号、标题、正文或来源文件…', value: reqQuery, onChange: (event) => { setReqQuery(event.target.value); setReqPage(1); } }),
          ) : null,
          !loaded ? h(Loading, { label: '正在读取条款底册…' })
            : filtered.length === 0 ? h(Empty, { compact: true, title: reqs.length ? '没有匹配的条款' : '尚未抽取到条款', text: reqs.length ? '请调整关键词或切换分类。' : '上传并成功解析来源文件后，引擎会抽取候选条款；看不到时请先处理解析失败文件。' })
              : h('div', { className: 'bd-req-list' }, visibleReqs.map((req) => {
                const isOpen = expanded === req.id;
                return h('article', { key: req.id, className: cls('bd-req', isOpen && 'bd-req-open') },
                  h('button', { type: 'button', className: 'bd-req-head', onClick: () => toggleReq(req) },
                    h('span', { className: 'bd-req-caret' }, isOpen ? '▾' : '▸'),
                    h('span', { className: 'bd-req-id' }, req.code || '#' + req.id),
                    h('span', { className: 'bd-req-cat' }, CATEGORY_LABEL[req.category] || req.category),
                    h('span', { className: 'bd-req-title' }, req.title),
                    h('span', { className: 'bd-req-status' },
                      req.status === 'verified' ? h(Badge, { tone: 'teal' }, '已核对') : req.status === 'dismissed' ? h(Badge, { tone: 'neutral' }, '已排除') : h(Badge, { tone: 'amber' }, '待核对'),
                    ),
                  ),
                  h('div', { className: 'bd-req-sub' },
                    h('span', null, `来源：${req.original_name || '未记录文件'}${req.page_no ? ' · 第 ' + req.page_no + ' 页' : ''}${req.clause_no ? ' · 条款 ' + req.clause_no : ''}`),
                    req.mandatory ? h('span', { className: 'bd-req-mandatory' }, '强制') : null,
                  ),
                  req.status === 'draft' && req.reviewGuide
                    ? h('div', { className: 'bd-req-review-brief' }, '待核对：' + req.reviewGuide.what)
                    : null,
                  isOpen && draft ? h('div', { className: 'bd-req-editor' },
                    req.reviewGuide ? h('div', { className: 'bd-review-guide' },
                      h('div', { className: 'bd-review-guide-head' }, h('strong', null, '这条待核对，请按下面三步核对'), h('span', null, '系统只给指引，不会替你确认或自动判为已核对')),
                      h('div', null, h('b', null, '核对什么：'), req.reviewGuide.what),
                      h('div', null, h('b', null, '怎么核对：'), req.reviewGuide.how),
                      h('div', null, h('b', null, '怎么操作：'), req.reviewGuide.action),
                    ) : null,
                    h('div', { className: 'bd-quote-box' },
                      h('div', { className: 'bd-quote-label' }, '原文引文'), h('div', { className: 'bd-quote' }, req.source_quote || '（来源未提供引文）')),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '审核后的条目标题'),
                      h('input', { className: 'bd-input', value: draft.title, onChange: (event) => setDraft({ ...draft, title: event.target.value }), maxLength: 500 }),
                    ),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '审核后的要求正文'),
                      h('textarea', { className: 'bd-textarea bd-textarea-req', value: draft.body, onChange: (event) => setDraft({ ...draft, body: event.target.value }), rows: 5 }),
                    ),
                    h('div', { className: 'bd-req-editor-foot' },
                      h('label', { className: 'bd-inline-field' }, h('span', null, '核对状态'),
                        h('select', { className: 'bd-input bd-input-small', value: draft.status, onChange: (event) => setDraft({ ...draft, status: event.target.value }) },
                          h('option', { value: 'draft' }, '待核对'), h('option', { value: 'verified' }, '已核对'), h('option', { value: 'dismissed' }, '排除（不进入目录）'),
                        ),
                      ),
                      h('div', { className: 'bd-actions-right' },
                        h(Btn, { kind: 'ghost', onClick: () => { setExpanded(null); setDraft(null); }, disabled: savingReq }, '收起'),
                        h(Btn, { kind: 'primary', onClick: () => saveReq(req), busy: savingReq, disabled: !draft.title.trim() }, '保存修订'),
                      ),
                    ),
                  ) : null,
                );
              })),
          h(Pager, {
            page: reqSafePage, pageCount: reqPageCount, total: filtered.length, onChange: setReqPage,
            pageSize: reqPageSize, onPageSizeChange: (size) => { setReqPageSize(size); setReqPage(1); },
          }),
        ),
        blocksModal ? h(SourceBlocksModal, { data: blocksModal, onClose: () => setBlocksModal(null) }) : null,
      );
    }

    const MEDIA_KIND_LABEL = {
      auto: '自动识别', qualification: '企业资质', credential: '资格/证照', performance: '业绩证明',
      invoice: '发票', acceptance: '验收证明', personnel: '人员证明', award: '获奖/知识产权',
      patent: '专利',
      case: '项目案例', diagram: '方案图示', other: '其他图片',
    };
    const OCR_STATUS_LABEL = { done: '文字识别已完成', empty: '未识别到文字', failed: '文字识别失败', skipped: '未执行文字识别' };
    const mediaWordBase = (row) => String(row.originalName || '').replace(/ · 内嵌图片 \d+(?:\.[^.]+)?$/i, '');
    const mediaGroupDescriptor = (row) => {
      const scopeKey = row.isGlobal ? '全局' : '本项目';
      const wordBase = mediaWordBase(row);
      if (row.groupKey) {
        return { key: scopeKey + '|chapter|' + row.groupKey, label: row.groupTitle || wordBase || row.title || '未命名材料', grouping: 'chapter' };
      }
      if (row.sourceType === 'word-image' && wordBase) {
        return { key: scopeKey + '|word|' + wordBase, label: wordBase, grouping: 'original' };
      }
      if (row.pageNo) {
        return { key: scopeKey + '|pages|' + String(row.originalName || row.title || row.id), label: String(row.originalName || row.title || '未命名原件'), grouping: 'original' };
      }
      return { key: 'single|' + row.id, label: row.title || row.originalName || '未命名影像', grouping: 'single' };
    };

    function MediaThumb({ row }) {
      const [url, setUrl] = useState(null);
      const [failed, setFailed] = useState(false);
      useEffect(() => {
        let active = true;
        let created = null;
        setUrl(null); setFailed(false);
        fetch(downloadEndpoint + '?media=' + encodeURIComponent(row.id), { credentials: 'same-origin', headers: { Accept: row.mimeType || 'image/*' } })
          .then((response) => { if (!response.ok) throw new Error('影像载入失败'); return response.blob(); })
          .then((blob) => { if (!active) return; created = URL.createObjectURL(blob); setUrl(created); })
          .catch(() => { if (active) setFailed(true); });
        return () => { active = false; if (created) URL.revokeObjectURL(created); };
      }, [row.id, row.sha256, row.mimeType]);
      return h('div', { className: 'bd-media-thumb' },
        url ? h('img', { src: url, alt: row.title || row.originalName || '影像证据预览', loading: 'lazy' })
          : h('span', { className: 'bd-media-thumb-placeholder' }, failed ? '预览不可用，仍可下载原件' : '正在载入影像…') ,
      );
    }

    function MediaEvidence({ project, notify, refreshToken, refreshSide, runtime }) {
      const [items, setItems] = useState([]);
      const [stats, setStats] = useState({});
      const [loading, setLoading] = useState(true);
      const [busy, setBusy] = useState('');
      const [form, setForm] = useState({ title: '', kind: 'auto', caption: '', fullPage: false, darkAllowed: false, groupByChapter: true, file: null, shared: false });
      const [mediaQuery, setMediaQuery] = useState('');
      const [mediaKindFilter, setMediaKindFilter] = useState('all');
      const [mediaScopeFilter, setMediaScopeFilter] = useState('all');
      const [mediaPage, setMediaPage] = useState(1);
      const [mediaPageSize, setMediaPageSize] = useState(DEFAULT_PAGE_SIZE);
      const [expandedMedia, setExpandedMedia] = useState({});
      const [selectedMedia, setSelectedMedia] = useState([]);
      const mounted = useRef(true);
      useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

      const load = useCallback(async (quiet = false) => {
        if (!quiet) setLoading(true);
        try {
          const data = await api('/projects/' + project.id + '/media');
          if (!mounted.current) return;
          setItems(Array.isArray(data.items) ? data.items : []);
          setStats(data.stats || {});
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
        finally { if (mounted.current && !quiet) setLoading(false); }
      }, [project.id, notify]);
      useEffect(() => { load(); }, [load, refreshToken]);

      const setField = (patch) => setForm((old) => ({ ...old, ...patch }));
      const upload = async (event) => {
        if (event) event.preventDefault();
        if (!form.file) { notify('请选择图片或扫描版文档凭证', 'error'); return; }
        const limitMB = uploadLimitMB(runtime);
        if (Number(form.file.size) > limitMB * 1024 * 1024) {
          notify(`文件「${form.file.name}」超过全局上传上限 ${limitMB} MB`, 'error');
          return;
        }
        setBusy('upload');
        try {
          const payload = new FormData();
          payload.append('file', form.file);
          payload.append('title', form.title || '');
          payload.append('kind', form.kind || 'auto');
          payload.append('caption', form.caption || '');
          payload.append('fullPage', form.fullPage ? '1' : '0');
          payload.append('darkAllowed', form.darkAllowed ? '1' : '0');
          payload.append('groupByChapter', form.groupByChapter ? '1' : '0');
          payload.append('scope', form.shared ? 'global' : 'project');
          payload.append('background', '1');
          const result = await api('/projects/' + project.id + '/media', { method: 'POST', form: payload });
          if (result && result.background) {
            notify('影像凭证已提交后台识别入库，可继续切换页面；完成后自动刷新影像证据库。', 'info');
            setForm({ title: '', kind: 'auto', caption: '', fullPage: false, darkAllowed: false, groupByChapter: true, file: null, shared: false });
            await load(true);
            if (refreshSide) await refreshSide();
            return;
          }
          const saved = result.media || {};
          const created = Array.isArray(result.created) ? result.created : [saved];
          if (result.duplicate) notify('相同原始凭证已存在，未重复登记。');
          else if (created.length > 1) {
            const totalChars = created.reduce((sum, row) => sum + Number(row.ocrChars || 0), 0);
            notify(`已从 Word 文档中提取并批量登记 ${created.length} 张影像凭证，并逐张完成本地文字识别：合计 ${formatNumber(totalChars)} 字。请逐张核对类型、整页、共享和暗标放行设置。`);
          } else {
            notify(`${saved.isGlobal ? '全局共享' : '本项目'}影像证据已登记${saved.sourceType === 'word-image' ? '（由 Word 内嵌图片提取）' : ''}并完成本地文字识别：${saved.ocrChars || 0} 字，${OCR_STATUS_LABEL[saved.ocrStatus] || '已完成'}。`);
          }
          setForm({ title: '', kind: 'auto', caption: '', fullPage: false, darkAllowed: false, groupByChapter: true, file: null, shared: false });
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const patch = async (row, body, message) => {
        setBusy('media:' + row.id);
        try {
          await api('/media/' + row.id, { method: 'PATCH', body });
          if (message) notify(message);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); await load(true); }
        finally { if (mounted.current) setBusy(''); }
      };

      const download = async (row) => {
        try {
          notify('正在准备下载：' + (row.originalName || '影像证据'));
          const response = await fetch(downloadEndpoint + '?media=' + encodeURIComponent(row.id) + '&download=1', { credentials: 'same-origin', headers: { Accept: row.mimeType || 'application/octet-stream' } });
          if (!response.ok) throw new Error('下载失败（状态码 ' + response.status + '）');
          const blob = await response.blob();
          const url = URL.createObjectURL(blob);
          const link = document.createElement('a');
          link.href = url; link.download = row.originalName || 'evidence'; link.style.display = 'none';
          document.body.appendChild(link); link.click(); link.remove();
          setTimeout(() => URL.revokeObjectURL(url), 60000);
          notify('已开始下载：' + (row.originalName || '影像证据'));
        } catch (error) { notify(errorText(error), 'error'); }
      };

      const removeMedia = async (row) => {
        const scope = row.isGlobal ? '全局共享影像证据' : '本项目影像证据';
        const extra = row.isGlobal ? '所有项目都将不再引用它。' : '';
        if (!window.confirm(`确定删除${scope}「${row.title || row.originalName}」吗？\n\n${extra}删除后原件和本地识别文本不可恢复；已生成的导出文件不受影响。如结构化证据引用了该影像，请同步修正。`)) return;
        setBusy('media-delete:' + row.id);
        try {
          await api('/media/' + row.id, { method: 'DELETE' });
          notify(`${scope}已删除：${row.title || row.originalName}`);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const removeMediaGroup = async (group) => {
        const rows = items.filter((row) => mediaGroupDescriptor(row).key === group.key);
        if (!rows.length) return;
        const sharedCount = rows.filter((row) => row.isGlobal).length;
        const extra = sharedCount ? `\n其中 ${sharedCount} 条为全局共享证据，删除后所有项目都将不再引用。` : '';
        if (!window.confirm(`确定删除整份原件「${group.label}」的全部 ${rows.length} 张影像和本地识别文本吗？\n\n${extra}\n删除后不可恢复；已生成的导出文件不受影响。如结构化证据引用了这些影像，请同步修正。`)) return;
        setBusy('media:delete-group');
        try {
          const result = await api('/projects/' + project.id + '/media/bulk-delete', {
            method: 'POST', body: { ids: rows.map((row) => row.id) },
          });
          setSelectedMedia((current) => current.filter((id) => !rows.some((row) => row.id === id)));
          setExpandedMedia((old) => { const next = { ...old }; delete next[group.key]; return next; });
          notify(`已删除整份原件的 ${result.deleted || rows.length} 张影像。`);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const deleteSelectedMedia = async () => {
        const rows = items.filter((row) => selectedMedia.includes(row.id));
        if (!rows.length) return;
        const sharedCount = rows.filter((row) => row.isGlobal).length;
        const extra = sharedCount ? `\n其中 ${sharedCount} 条为全局共享证据，删除后所有项目都将不再引用。` : '';
        if (!window.confirm(`确定批量删除选中的 ${rows.length} 条影像证据吗？\n\n${extra}\n删除后原件和本地识别文本不可恢复；已生成的导出文件不受影响，引用这些影像的结构化证据需要同步修正。`)) return;
        setBusy('media:bulk-delete');
        try {
          const result = await api('/projects/' + project.id + '/media/bulk-delete', {
            method: 'POST', body: { ids: rows.map((row) => row.id) },
          });
          setSelectedMedia([]);
          notify(`影像证据批量删除完成：已删除 ${result.deleted || rows.length} 条。`, 'info');
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const shareMediaRows = async (rows) => {
        const target = rows.filter((row) => !row.isGlobal);
        if (!target.length) { notify('所选影像已经是全局共享证据', 'info'); return; }
        if (!window.confirm(`确定将选中的 ${target.length} 张影像证据设为全局共享吗？\n\n设为全局后所有项目都可检索和引用；不会改变识别文本、导出设置或现有引用。`)) return;
        setBusy('media:bulk-share');
        try {
          const result = await api('/media/bulk-scope', { method: 'POST', body: { ids: target.map((row) => row.id), scope: 'global' } });
          setSelectedMedia([]);
          notify(`已设为全局共享影像证据 ${result.updated || 0} 张${result.unchanged ? `，其余 ${result.unchanged} 张原本已共享` : ''}。`);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const ocrTone = (status) => status === 'done' ? 'teal' : status === 'failed' ? 'red' : status === 'empty' ? 'amber' : 'neutral';
      const isBusy = Boolean(busy);
      const mediaQ = mediaQuery.trim().toLowerCase();
      const filteredMedia = items.filter((row) => {
        if (mediaKindFilter !== 'all' && row.kind !== mediaKindFilter) return false;
        if (mediaScopeFilter !== 'all' && row.scope !== mediaScopeFilter) return false;
        return !mediaQ || [row.title, row.originalName, row.caption, row.ocrText, row.kindLabel].some((value) => String(value || '').toLowerCase().includes(mediaQ));
      });
      const groupedMedia = [];
      const mediaGroupMap = new Map();
      filteredMedia.forEach((row) => {
        const { key, label, grouping } = mediaGroupDescriptor(row);
        let group = mediaGroupMap.get(key);
        if (!group) {
          group = { key, label, grouping, rows: [] };
          mediaGroupMap.set(key, group);
          groupedMedia.push(group);
        }
        group.rows.push(row);
      });
      const mediaPageCount = Math.max(1, Math.ceil(groupedMedia.length / mediaPageSize));
      const mediaSafePage = Math.min(mediaPage, mediaPageCount);
      const visibleMediaGroups = groupedMedia.slice((mediaSafePage - 1) * mediaPageSize, mediaSafePage * mediaPageSize);
      const visibleMediaRows = visibleMediaGroups.flatMap((group) => group.rows);
      return h('section', { className: 'bd-card bd-media-card' },
        h('div', { className: 'bd-card-head' },
          h('div', null,
            h('h3', null, '影像凭证与本地文字识别'),
            h('p', null, '登记图片和扫描版文档的只读原件，逐页在本机识别文字；整页凭证可按比例纳入导出，暗标默认只纳入明确放行的非证据图示。'),
          ),
          h(Badge, { tone: (stats.evidence || 0) ? 'teal' : 'neutral' }, `${stats.active || 0} 份启用 · ${stats.exportable || 0} 份纳入`),
        ),
        h('div', { className: 'bd-media-metrics' },
          h('div', { className: 'bd-media-metric' }, h('strong', null, String(stats.active || 0)), h('span', null, '启用影像')),
          h('div', { className: 'bd-media-metric' }, h('strong', null, String(stats.evidence || 0)), h('span', null, '凭证 / 图示 ' + (stats.diagrams || 0))),
          h('div', { className: 'bd-media-metric' }, h('strong', null, String(stats.fullPages || 0)), h('span', null, '整页凭证')),
          h('div', { className: 'bd-media-metric' }, h('strong', null, `${Number(stats.ocrDone || 0)} / ${Number(stats.active || 0)}`), h('span', null, '识别成功 · ' + formatNumber(stats.ocrChars || 0) + ' 字')),
          h('div', { className: 'bd-media-metric' }, h('strong', null, Math.round((Number(stats.evidenceRatio) || 0) * 100) + '%'), h('span', null, '活跃凭证占比')),
        ),
        h(Notice, { tone: 'info' }, '本地文字识别是可追溯的文字辅助层，不等于对证照真实性、有效期或证明力的确认；扫描质量差、空白或识别失败会明确标出。原始凭证不写入安装目录。'),
        h('div', { className: 'bd-media-layout' },
          h('div', { className: 'bd-card bd-media-upload' },
            h('div', { className: 'bd-card-head' }, h('div', null, h('h3', null, '登记影像证据'), h('p', null, '支持常见图片、扫描版文档，以及从 Word 文档中提取内嵌图片批量登记（单份 PDF 最多 80 页）。'))),
            h('form', { onSubmit: upload },
              h('div', { className: 'bd-form-grid' },
                h('div', { className: 'bd-field' },
                  h('label', { className: 'bd-field-label', htmlFor: 'bd-media-title' }, '凭证标题（可选）'),
                  h('input', { id: 'bd-media-title', className: 'bd-input', value: form.title, placeholder: '留空使用文件名', disabled: isBusy, onChange: (event) => setField({ title: event.target.value }) }),
                ),
                h('div', { className: 'bd-field' },
                  h('label', { className: 'bd-field-label', htmlFor: 'bd-media-kind' }, '证据类型'),
                  h('select', { id: 'bd-media-kind', className: 'bd-input', value: form.kind, disabled: isBusy, onChange: (event) => setField({ kind: event.target.value }) },
                    Object.keys(MEDIA_KIND_LABEL).map((key) => h('option', { key, value: key }, MEDIA_KIND_LABEL[key])),
                  ),
                ),
              ),
              h('div', { className: 'bd-field' },
                h('div', { className: 'bd-field-label' }, '原始凭证文件'),
                h(FileDrop, {
                  id: 'bd-media-file', file: form.file,
                  onFile: (file) => setField({ file }),
                  onError: (message) => notify(message, 'error'),
                  accept: '.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff,.pdf,.docx,.doc',
                  disabled: isBusy, runtime, title: '拖入凭证图片、扫描文档或 Word 影像集合',
                  hint: `支持常见图片、便携文档及 Word 文档（.docx/.doc），单个不超过 ${uploadLimitMB(runtime)} MB；Word 中的每张位图会生成一条独立草稿记录，扫描页在本机识别，不会上传外部服务。`,
                }),
              ),
              h('div', { className: 'bd-field' },
                h('label', { className: 'bd-field-label', htmlFor: 'bd-media-caption' }, '图注 / 证明目的（可选）'),
                h('textarea', { id: 'bd-media-caption', className: 'bd-input bd-textarea', value: form.caption, disabled: isBusy, placeholder: '例如：证明某项目经理持有有效期内的高级项目管理证书；仅作对应凭证影像。', onChange: (event) => setField({ caption: event.target.value }) }),
              ),
              h('div', { className: 'bd-media-options' },
                h('label', null, h('input', { type: 'checkbox', checked: form.fullPage, disabled: isBusy, onChange: (event) => setField({ fullPage: event.target.checked }) }), '整页凭证（导出时另起一页，保留原始比例）'),
                h('label', null, h('input', { type: 'checkbox', checked: form.darkAllowed, disabled: isBusy, onChange: (event) => setField({ darkAllowed: event.target.checked }) }), '允许进入暗标组件（须先人工确认不含身份线索）'),
                h('label', null, h('input', { type: 'checkbox', checked: form.shared, disabled: isBusy, onChange: (event) => setField({ shared: event.target.checked }) }), '设为全局共享证据（所有项目可引用；停用或放行设置会影响全部项目）'),
                h('label', null, h('input', { type: 'checkbox', checked: form.groupByChapter, disabled: isBusy, onChange: (event) => setField({ groupByChapter: event.target.checked }) }), '按章节合并为一条（业绩、人员合集建议保持勾选；公司证照可取消后逐张登记）'),
              ),
              h('div', { className: 'bd-material-submit' },
                h(Btn, { type: 'submit', kind: 'primary', busy: busy === 'upload', disabled: isBusy }, '上传并执行本地文字识别'),
              ),
            ),
          ),
          h('div', { className: 'bd-media-library' },
            h('div', { className: 'bd-card-head' },
              h('div', null, h('h3', null, '影像证据库'), h('p', null, '预览只读原件；放行、纳入导出、整页和类型可由人工调整，暗标规则不放行普通凭证。')),
              h(Btn, { onClick: () => load(), busy: loading, disabled: isBusy }, '刷新'),
            ),
            items.length ? h('div', { className: 'bd-list-tools' },
              h('input', { className: 'bd-input bd-search', placeholder: '搜索标题、原件名、图注或识别文字…', value: mediaQuery, onChange: (event) => { setMediaQuery(event.target.value); setMediaPage(1); } }),
              h('select', { className: 'bd-input bd-filter', value: mediaKindFilter, onChange: (event) => { setMediaKindFilter(event.target.value); setMediaPage(1); } },
                h('option', { value: 'all' }, '全部分类'),
                Object.keys(MEDIA_KIND_LABEL).filter((key) => key !== 'auto').map((key) => h('option', { key, value: key }, MEDIA_KIND_LABEL[key])),
              ),
              h('select', { className: 'bd-input bd-filter', value: mediaScopeFilter, onChange: (event) => { setMediaScopeFilter(event.target.value); setMediaPage(1); } },
                h('option', { value: 'all' }, '全部来源'),
                h('option', { value: 'global' }, '全局共享'),
                h('option', { value: 'project' }, '本项目'),
              ),
              h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => setSelectedMedia(selectedMedia.length === visibleMediaRows.length && visibleMediaRows.every((row) => selectedMedia.includes(row.id)) ? [] : visibleMediaRows.map((row) => row.id)) }, selectedMedia.length && visibleMediaRows.every((row) => selectedMedia.includes(row.id)) ? '取消本页全选' : '全选本页影像'),
              selectedMedia.some((id) => (items.find((row) => row.id === id) || {}).isGlobal === false) ? h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => shareMediaRows(items.filter((row) => selectedMedia.includes(row.id))) }, busy === 'media:bulk-share' ? '设为全局中…' : '批量设为全局共享') : null,
              selectedMedia.length ? h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: isBusy, onClick: deleteSelectedMedia }, busy === 'media:bulk-delete' ? '批量删除中…' : `删除选中（${selectedMedia.length}）`) : null,
            ) : null,
            loading && !items.length ? h(Loading, { label: '正在读取影像证据…' })
              : items.length === 0 ? h(Empty, { compact: true, title: '尚未登记影像证据', text: '上传证书、发票、验收证明、人员资格或扫描文档，系统将保存原件并尝试本地识别文字。' })
              : filteredMedia.length === 0 ? h(Empty, { compact: true, title: '没有匹配的影像证据', text: '请调整关键词或筛选分类。' })
              : h('div', { className: 'bd-media-groups' }, visibleMediaGroups.map((group) => {
                const expanded = group.rows.length === 1 || Boolean(expandedMedia[group.key]);
                const activeCount = group.rows.filter((row) => row.status === 'active').length;
                const exportCount = group.rows.filter((row) => row.includeInExport).length;
                const groupingWords = group.grouping === 'chapter' ? '本章节' : '本原文件';
                return h('section', { key: group.key, className: 'bd-media-group' },
                  h('div', { className: 'bd-media-group-head' },
                    h('div', { className: 'bd-media-group-title' },
                      h('strong', null, group.label),
                      group.grouping === 'chapter' ? h(Badge, { tone: 'violet' }, '按章节合并') : null,
                      h(Badge, { tone: 'blue' }, `${groupingWords}含 ${group.rows.length} 张影像`),
                      h('span', { className: 'bd-media-group-meta' }, `启用 ${activeCount} 张 · 纳入导出 ${exportCount} 张`),
                    ),
                    h('div', { className: 'bd-actions-right' },
                      group.rows.length > 1 ? h('button', { type: 'button', className: 'bd-link-btn', 'aria-expanded': expanded ? 'true' : 'false', onClick: () => setExpandedMedia((old) => ({ ...old, [group.key]: !old[group.key] })) }, expanded ? `收起${groupingWords}` : `展开${groupingWords}（${group.rows.length} 张）`) : null,
                      group.grouping !== 'single' && group.rows.length > 1 ? h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: isBusy, onClick: () => removeMediaGroup(group) }, busy === 'media:delete-group' ? '删除原文件中…' : `删除本原文件（${items.filter((row) => mediaGroupDescriptor(row).key === group.key).length} 张）`) : null,
                    ),
                  ),
                  expanded ? h('div', { className: 'bd-media-grid' }, group.rows.map((row) => {
                const active = row.status === 'active';
                const rowBusy = busy === 'media:' + row.id;
                const confidence = row.ocrConfidence === null || row.ocrConfidence === undefined ? '' : ' · 置信度 ' + Math.round(Number(row.ocrConfidence) * 100) + '%';
                return h('article', { key: row.id, className: 'bd-media-item' + (active ? '' : ' bd-media-item-off') },
                  h(MediaThumb, { row }),
                  h('div', { className: 'bd-media-body' },
                    h('div', { className: 'bd-media-item-title' },
                      h('input', { type: 'checkbox', title: '选中该影像证据', 'aria-label': '选中影像证据 ' + row.title, checked: selectedMedia.includes(row.id), disabled: isBusy, onChange: () => setSelectedMedia((current) => current.includes(row.id) ? current.filter((value) => value !== row.id) : [...current, row.id]) }),
                      h('strong', null, row.title),
                      h(Badge, { tone: active ? 'teal' : 'neutral' }, active ? '启用' : '已停用'),
                      h(Badge, { tone: row.isEvidence ? 'blue' : 'violet' }, row.kindLabel || MEDIA_KIND_LABEL[row.kind] || '其他影像'),
                      row.isGlobal ? h(Badge, { tone: 'violet' }, '全局共享') : h(Badge, { tone: 'blue' }, '本项目'),
                    ),
                    h('div', { className: 'bd-media-meta' },
                      h('span', null, row.width + '×' + row.height + ' 像素'),
                      h('span', null, formatBytes(row.sizeBytes)),
                      row.pageNo ? h('span', null, '原件第 ' + row.pageNo + ' 页') : null,
                      h('span', { title: row.sha256 || '' }, '内容指纹 ' + String(row.sha256 || '').slice(0, 12) + '…'),
                    ),
                    h('div', { className: 'bd-media-meta' },
                      h(Badge, { tone: ocrTone(row.ocrStatus) }, OCR_STATUS_LABEL[row.ocrStatus] || '识别状态待确认'),
                      h('span', null, formatNumber(row.ocrChars || 0) + ' 字' + confidence),
                    ),
                    h('div', { className: 'bd-media-origin' }, '原件：' + row.originalName),
                    h('label', { className: 'bd-media-small-label' }, '标题'),
                    h('input', { key: 'm-title-' + row.id + '-' + row.title, className: 'bd-input bd-input-small', defaultValue: row.title, disabled: isBusy || !active, onBlur: (event) => { const value = event.target.value.trim(); if (value && value !== row.title) patch(row, { title: value }, '影像证据标题已更新。'); } }),
                    h('label', { className: 'bd-media-small-label' }, '图注 / 证明目的'),
                    h('textarea', { key: 'm-cap-' + row.id + '-' + (row.caption || ''), className: 'bd-input bd-textarea bd-media-caption', defaultValue: row.caption || '', placeholder: '未填写图注', disabled: isBusy || !active, onBlur: (event) => { if (event.target.value !== (row.caption || '')) patch(row, { caption: event.target.value }, '影像证据图注已更新。'); } }),
                    active ? h('div', { className: 'bd-media-select-row' },
                      h('label', null, '类型'),
                      h('select', { className: 'bd-input bd-input-small', value: row.kind, disabled: isBusy, onChange: (event) => patch(row, { kind: event.target.value }, '影像证据类型已更新。') },
                        Object.keys(MEDIA_KIND_LABEL).filter((key) => key !== 'auto').map((key) => h('option', { key, value: key }, MEDIA_KIND_LABEL[key])),
                      ),
                    ) : null,
                    active ? h('div', { className: 'bd-media-options' },
                      h('label', null, h('input', { type: 'checkbox', checked: Boolean(row.includeInExport), disabled: isBusy || rowBusy, onChange: (event) => patch(row, { includeInExport: event.target.checked }, event.target.checked ? '已纳入普通导出。' : '已从导出影像附件移除。') }), '纳入导出'),
                      h('label', null, h('input', { type: 'checkbox', checked: Boolean(row.fullPage), disabled: isBusy || rowBusy, onChange: (event) => patch(row, { fullPage: event.target.checked }, event.target.checked ? '已设为整页凭证。' : '已取消整页另起。') }), '整页另起'),
                      h('label', null, h('input', { type: 'checkbox', checked: Boolean(row.darkAllowed), disabled: isBusy || rowBusy, onChange: (event) => patch(row, { darkAllowed: event.target.checked }, event.target.checked ? '已人工放行进入暗标组件；请确认图示或脱敏影像不含身份线索。' : '已禁止进入暗标组件。') }), '允许暗标'),
                    ) : null,
                    h('div', { className: 'bd-media-actions' },
                      h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => download(row) }, '下载原件'),
                      !row.isGlobal ? h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => shareMediaRows([row]) }, '设为全局共享') : null,
                      h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => patch(row, { status: active ? 'disabled' : 'active' }, active ? '影像证据已停用，不再进入导出。' : '影像证据已启用。') }, active ? '停用' : '启用'),
                      h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: isBusy, onClick: () => removeMedia(row) }, busy === 'media-delete:' + row.id ? '删除中…' : '删除'),
                    ),
                    row.ocrText ? h('details', { className: 'bd-media-ocr' },
                      h('summary', null, '查看本地识别文本'),
                      h('pre', null, row.ocrText),
                    ) : row.ocrStatus === 'failed' ? h('div', { className: 'bd-media-ocr-error' }, '文字识别未完成；原件仍可预览和下载，系统不会据此声称已识别文字。') : null,
                  ),
                    );
                   })) : h('div', { className: 'bd-media-collapsed' }, `已按${groupingWords}合并折叠 ${group.rows.length} 张影像。展开后可逐张核对标题、类型、导出和暗标放行设置。`),
                );
              })),
            h(Pager, {
              page: mediaSafePage, pageCount: mediaPageCount, total: groupedMedia.length, onChange: setMediaPage,
              unit: '个章节或原件', pageSize: mediaPageSize,
              onPageSizeChange: (size) => { setMediaPageSize(size); setMediaPage(1); },
            }),
          ),
        ),
      );
    }

    const STRUCTURED_KIND_LABEL = {
      personnel: '人员证书', contract: '业绩合同', invoice: '结算发票', ip: '软件知识产权', product: '自主产品',
      patent: '专利', qualification: '企业资质证书', employee: '人员一览',
    };
    const STRUCTURED_FIELDS = {
      personnel: [
        { key: 'name', label: '姓名', required: true, placeholder: '与证书原件一致' },
        { key: 'certName', label: '证书名称', required: true, placeholder: '例如：信息系统项目管理师' },
        { key: 'certNo', label: '证书编号', required: true, placeholder: '须能在有效企业素材原文中回查到' },
        { key: 'level', label: '证书等级', required: true, placeholder: '例如：高级' },
        { key: 'major', label: '专业或方向', required: true, placeholder: '与证书载明内容一致' },
        { key: 'issuer', label: '发证机关', required: true, placeholder: '人工按原件核对' },
      ],
      contract: [
        { key: 'name', label: '业绩项目 / 合同名称', required: true, placeholder: '合同载明的项目名称' },
        { key: 'amount', label: '合同金额（元，可写“120万元”）', required: true, placeholder: '只填数字或带“万元”的金额' },
        { key: 'start', label: '开始日期', placeholder: '例如：2024-01-01' },
        { key: 'end', label: '完成日期', placeholder: '例如：2024-12-31' },
        { key: 'status', label: '履约状态', placeholder: '例如：已验收' },
        { key: 'direction', label: '投标对应方向', required: true, placeholder: '用于方向化对比，须人工确认归类' },
        { key: 'requirementCode', label: '对应规范书条款', required: true, placeholder: '例如：3.2.1' },
      ],
      invoice: [
        { key: 'contractKey', label: '对应合同标识', required: true, placeholder: '与已登记的“业绩合同”记录标识一致', contractSelect: true },
        { key: 'invoiceNo', label: '发票号码', required: true, placeholder: '按发票原件填写' },
        { key: 'date', label: '开票日期', required: true, placeholder: '例如：2024-06-30' },
        { key: 'amount', label: '发票金额（元）', required: true, placeholder: '不含税额或价税合计口径须人工保持一致' },
      ],
      ip: [
        { key: 'name', label: '软件 / 知识产权名称', required: true, placeholder: '与登记证书及正文命名章节一致' },
        { key: 'regNo', label: '登记号', required: true, placeholder: '与登记证书原件一致' },
        { key: 'type', label: '知识产权类型', required: true, placeholder: '例如：计算机软件著作权' },
        { key: 'mediaId', label: '关联证书影像', mediaSelect: true },
      ],
      patent: [
        { key: 'name', label: '专利名称', required: true, placeholder: '与专利证书原件一致' },
        { key: 'regNo', label: '专利号 / 申请号', required: true, placeholder: '与专利证书原件一致' },
        { key: 'type', label: '专利类型', placeholder: '例如：发明专利、实用新型、外观设计' },
        { key: 'mediaId', label: '关联证书影像', mediaSelect: true },
      ],
      product: [
        { key: 'name', label: '产品名称', required: true, placeholder: '与截图、检验报告及正文命名章节一致' },
        { key: 'category', label: '产品类别', required: true, placeholder: '例如：数据治理平台' },
        { key: 'overview', label: '产品概述', placeholder: '按产品材料中的产品概述填写，可留空' },
        { key: 'model', label: '型号 / 版本', placeholder: '按产品材料填写，可留空' },
        { key: 'mediaId', label: '关联产品截图 / 证书影像', mediaSelect: true },
      ],
      qualification: [
        { key: 'name', label: '资质 / 证书名称', required: true, placeholder: '例如：电力服务企业资质能力等级证书' },
        { key: 'certNo', label: '证书文件编号', required: true, placeholder: '证书载明的编号或统一社会信用代码' },
        { key: 'holder', label: '持证 / 获证主体', placeholder: '证书所载企业名称' },
        { key: 'qualificationType', label: '证书 / 材料类型', placeholder: '例如：证照正本、资质证书' },
        { key: 'level', label: '等级 / 依据标准', placeholder: '例如：一级、副本 1-1' },
        { key: 'scope', label: '认证业务范围', placeholder: '原文摘录，可留空；长文本请核对原件' },
        { key: 'issuer', label: '发证 / 颁证机构', placeholder: '按证书原件核对' },
        { key: 'issueDate', label: '发证日期', placeholder: '例如：2026-03-10' },
        { key: 'validUntil', label: '有效期至', placeholder: '例如：2029-03-09；可填写“长期”' },
        { key: 'status', label: '证书状态', placeholder: '例如：有效、注销、过期' },
        { key: 'queryUrl', label: '查询网址', placeholder: '证书所载官方查询链接' },
        { key: 'mediaId', label: '关联证书影像', mediaSelect: true },
      ],
      employee: [
        { key: 'name', label: '姓名', required: true, placeholder: '与人员名册或原件一致' },
        { key: 'gender', label: '性别', placeholder: '例如：男 / 女' },
        { key: 'age', label: '年龄', placeholder: '例如：37' },
        { key: 'education', label: '学历', placeholder: '例如：本科' },
        { key: 'degree', label: '学位', placeholder: '例如：学士' },
        { key: 'title', label: '职称', placeholder: '例如：高级工程师' },
        { key: 'certName', label: '资格证书', placeholder: '例如：系统分析师、信息系统项目管理师' },
        { key: 'certNo', label: '证书编号', placeholder: '按证书原件核对' },
        { key: 'workStart', label: '参加工作时间', placeholder: '例如：2011年' },
        { key: 'workYears', label: '工作年限', placeholder: '例如：15年' },
        { key: 'school', label: '毕业院校', placeholder: '按名册或学历证明填写' },
        { key: 'major', label: '所学专业', placeholder: '按名册或学历证明填写' },
        { key: 'graduationDate', label: '毕业时间', placeholder: '例如：2011-06' },
        { key: 'issuer', label: '发证机关', placeholder: '按证书原件核对；可留空' },
      ],
    };

    function blankStructuredFields(kind) {
      const fields = {};
      (STRUCTURED_FIELDS[kind] || []).forEach((field) => { fields[field.key] = ''; });
      return fields;
    }

    function StructuredEvidence({ project, notify, refreshToken, refreshSide, runtime }) {
      const [items, setItems] = useState([]);
      const [mediaItems, setMediaItems] = useState([]);
      const [kind, setKind] = useState('personnel');
      const [fields, setFields] = useState(() => blankStructuredFields('personnel'));
      const [recordKey, setRecordKey] = useState('');
      const [editingId, setEditingId] = useState(null);
      const [shared, setShared] = useState(false);
      const [parseFile, setParseFile] = useState(null);
      const [parseInfo, setParseInfo] = useState(null);
      const [batchRows, setBatchRows] = useState([]);
      const [draftRichToken, setDraftRichToken] = useState('');
      const [pastedHtml, setPastedHtml] = useState('');
      const [loading, setLoading] = useState(true);
      const [busy, setBusy] = useState('');
      const [evidenceQuery, setEvidenceQuery] = useState('');
      const [evidenceKindFilter, setEvidenceKindFilter] = useState('all');
      const [evidencePage, setEvidencePage] = useState(1);
      const [evidencePageSize, setEvidencePageSize] = useState(DEFAULT_PAGE_SIZE);
      const [selectedEvidence, setSelectedEvidence] = useState([]);
      const [bulkKind, setBulkKind] = useState('');
      const [richViewer, setRichViewer] = useState(null);
      const [richLoading, setRichLoading] = useState(null);
      const mounted = useRef(true);
      const pasteRef = useRef(null);
      useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
      useEffect(() => {
        if (!richViewer) return undefined;
        const onKey = (event) => { if (event.key === 'Escape') setRichViewer(null); };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
      }, [richViewer]);

      const load = useCallback(async (quiet = false) => {
        if (!quiet) setLoading(true);
        try {
          const [evidenceData, mediaData] = await Promise.all([
            api('/projects/' + project.id + '/evidence?includeInactive=1'),
            api('/projects/' + project.id + '/media'),
          ]);
          if (!mounted.current) return;
          setItems(Array.isArray(evidenceData.items) ? evidenceData.items : []);
          setMediaItems(Array.isArray(mediaData.items) ? mediaData.items : []);
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
        finally { if (mounted.current && !quiet) setLoading(false); }
      }, [project.id, notify]);
      useEffect(() => { load(); }, [load, refreshToken]);

      const specs = STRUCTURED_FIELDS[kind] || [];
      const activeContracts = items.filter((row) => row.kind === 'contract' && row.status === 'active');
      const resetForm = (nextKind) => {
        const targetKind = nextKind || kind;
        setKind(targetKind);
        setFields(blankStructuredFields(targetKind));
        setRecordKey('');
        setEditingId(null);
        setShared(false);
        setParseFile(null);
        setParseInfo(null);
        setBatchRows([]);
        setDraftRichToken('');
        setPastedHtml('');
        if (pasteRef.current) pasteRef.current.innerHTML = '';
        setRichViewer(null);
      };
      const changeKind = (nextKind) => {
        if (editingId) return;
        resetForm(nextKind);
      };
      const editRow = (row) => {
        setEditingId(row.id);
        setKind(row.kind);
        const next = blankStructuredFields(row.kind);
        const payload = row.payload || {};
        Object.keys(next).forEach((key) => {
          if (payload[key] !== undefined && payload[key] !== null) next[key] = String(payload[key]);
        });
        setFields(next);
        setRecordKey(row.recordKey || '');
        setShared(Boolean(row.isGlobal));
        setParseInfo(null);
      };
      const applyParsedEvidence = (parsed, displayName) => {
        const next = blankStructuredFields(kind);
        Object.keys(parsed.fields || {}).forEach((key) => {
          if (Object.prototype.hasOwnProperty.call(next, key) && parsed.fields[key] !== undefined && parsed.fields[key] !== null) {
            next[key] = String(parsed.fields[key]);
          }
        });
        setFields(next);
        if (parsed.recordKey) setRecordKey(parsed.recordKey);
        const rows = Array.isArray(parsed.rows) ? parsed.rows : [];
        setBatchRows(rows);
        setParseInfo(parsed);
        setDraftRichToken('');
        if (rows.length > 1) {
          notify(`已从「${parsed.originalName || displayName}」识别 ${rows.length} 条草稿，其中 ${parsed.readyCount || 0} 条必填字段完整。请核对后批量登记，或逐条载入表单修改。`);
        } else {
          notify(`已从「${parsed.originalName || displayName}」提取草稿字段，请逐项核对原件并补齐缺失项后再登记。`);
        }
      };
      const openRichViewer = async (row) => {
        if (!row.hasRich) { notify('该记录未保存原始材料富文本快照，请重新上传证明文件。', 'info'); return; }
        setRichLoading(row.id);
        try {
          const detail = await api('/projects/' + project.id + '/evidence/' + row.id);
          if (!mounted.current) return;
          if (!detail || !detail.richHtml) { notify('原始材料富文本快照为空，请重新上传证明文件。', 'error'); return; }
          setRichViewer({ id: row.id, recordKey: row.recordKey || '', name: detail.richName || '证明文件', html: detail.richHtml });
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
        finally { if (mounted.current) setRichLoading(null); }
      };
      const openDraftRich = async (row) => {
        if (!row.richToken) return;
        setRichLoading('draft:' + row.richToken);
        try {
          const detail = await api('/projects/' + project.id + '/evidence/draft-rich?token=' + encodeURIComponent(row.richToken));
          if (!mounted.current) return;
          if (!detail || !detail.richHtml) { notify('图文草稿为空，请重新解析该文件。', 'error'); return; }
          setRichViewer({ id: 'draft', recordKey: row.recordKey || '待登记草稿', name: row.richName || '证明文件', html: detail.richHtml });
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
        finally { if (mounted.current) setRichLoading(null); }
      };
      const pendingParseKey = 'bid-doc-pending-evidence-parse-' + project.id;
      useEffect(() => {
        if (!refreshToken) return;
        let pending = null;
        try { pending = JSON.parse(sessionStorage.getItem(pendingParseKey) || 'null'); } catch (error) { pending = null; }
        if (!pending || !pending.jobId) return;
        let active = true;
        (async () => {
          try {
            const jobs = await api('/projects/' + project.id + '/jobs');
            if (!active) return;
            const job = (jobs || []).find((item) => Number(item.id) === Number(pending.jobId));
            if (!job || job.status === 'queued' || job.status === 'running') return;
            try { sessionStorage.removeItem(pendingParseKey); } catch (error) { /* 会话存储不可用时仍继续显示结果 */ }
            // 列表不再内联数 MB 的解析草稿：结果单独按需加载。
            const result = job.status === 'succeeded' && (job.hasResult || job.result)
              ? (job.result || ((await api('/jobs/' + job.id + '/result')).result))
              : null;
            if (!active) return;
            if (job.status === 'succeeded' && result) {
              applyParsedEvidence(result, pending.fileName || '证明文件');
              setBusy('');
            } else if (job.status === 'failed') {
              notify('后台解析失败：' + localizeMessage(job.error_text || '请核对文件格式或重新上传'), 'error');
              setBusy('');
            }
          } catch (error) {
            if (active) notify(errorText(error), 'error');
          }
        })();
        return () => { active = false; };
      }, [refreshToken]);
      const parseEvidenceFile = async () => {
        if (!parseFile) { notify('请先拖入或选择用于提取结构化字段的证明文件', 'error'); return; }
        const limitMB = uploadLimitMB(runtime);
        if (Number(parseFile.size) > limitMB * 1024 * 1024) {
          notify(`文件「${parseFile.name}」超过全局上传上限 ${limitMB} MB`, 'error');
          return;
        }
        setBusy('parse');
        try {
          const form = new FormData();
          form.append('file', parseFile);
          form.append('kind', kind);
          form.append('background', '1');
          const parsed = await api('/projects/' + project.id + '/evidence/parse', { method: 'POST', form });
          if (parsed && parsed.background) {
            try { sessionStorage.setItem(pendingParseKey, JSON.stringify({ jobId: parsed.id, fileName: parseFile.name })); } catch (error) { /* 仅影响结果自动回填 */ }
            notify(`「${parseFile.name}」已提交后台解析，可继续切换页面；完成后自动填入草稿。`, 'info');
            if (refreshSide) await refreshSide();
          } else {
            applyParsedEvidence(parsed, parseFile.name);
          }
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const parsePastedEvidence = async () => {
        const html = String(pastedHtml || '').trim();
        const visible = pasteRef.current ? String(pasteRef.current.innerText || '').trim() : '';
        if (!html || !visible) { notify('请先粘贴或录入带文字或表格的图文内容', 'error'); return; }
        setBusy('paste');
        try {
          const parsed = await api('/projects/' + project.id + '/evidence/parse-rich', {
            method: 'POST', body: { kind, html, name: '粘贴的图文材料' },
          });
          applyParsedEvidence(parsed, '粘贴的图文材料');
          if (pasteRef.current) pasteRef.current.innerHTML = '';
          setPastedHtml('');
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const loadBatchRow = (row) => {
        const next = blankStructuredFields(kind);
        Object.keys(row.fields || {}).forEach((key) => {
          if (Object.prototype.hasOwnProperty.call(next, key) && row.fields[key] !== undefined && row.fields[key] !== null) {
            next[key] = String(row.fields[key]);
          }
        });
        setFields(next);
        setRecordKey(row.recordKey || '');
        setEditingId(null);
        setDraftRichToken(row.richToken || '');
        setBatchRows((rows) => rows.map((item) => ({ ...item, selected: item === row })));
        notify(`已将第 ${row.rowNo || '—'} 行的草稿载入左侧表单，请补齐缺失项后单独登记；其余草稿仍保留在批量列表中。`);
      };
      const saveBatch = async () => {
        const readyRows = batchRows.filter((row) => row.ready);
        if (!readyRows.length) { notify('当前没有必填字段完整的草稿。请先逐条载入表单核对并补齐。', 'error'); return; }
        const scopeLabel = shared ? '全局共享' : '本项目';
        if (!window.confirm(`将把必填字段完整的 ${readyRows.length} 条草稿批量登记为${scopeLabel}结构化证据。\n\n系统不会为缺失必填字段的行编造数据；未通过字段完整性的草稿会继续保留在列表中。请确认已对照原件核对。`)) return;
        setBusy('batch');
        let done = 0;
        const failed = [];
        for (const row of readyRows) {
          try {
            await api('/projects/' + project.id + '/evidence', { method: 'POST', body: {
              kind, recordKey: row.recordKey || '', payload: row.fields || {},
              status: 'active', scope: shared ? 'global' : 'project',
              ...(row.richToken ? { richToken: row.richToken, richName: row.richName || parseInfo.originalName || '证明文件' } :
                (readyRows.length === 1 && parseInfo && parseInfo.richHtml ? {
                richHtml: parseInfo.richHtml,
                richName: parseInfo.richName || parseInfo.originalName || '证明文件',
                richSha: parseInfo.richSha || '',
              } : {})),
            } });
            done += 1;
          } catch (error) {
            failed.push(`第 ${row.rowNo || '—'} 行：${errorText(error)}`);
          }
        }
        if (mounted.current) {
          setBatchRows((rows) => rows.filter((row) => !row.ready || failed.some((item) => item.startsWith(`第 ${row.rowNo || '—'} 行`))));
          setBusy('');
        }
        if (done) {
          setDraftRichToken('');
          notify(`已批量登记 ${done} 条${scopeLabel}结构化证据${failed.length ? `；${failed.length} 条失败` : ''}。仍须重新运行机检，真实性不由系统认证。`, failed.length ? 'error' : undefined);
          await load(true);
          if (refreshSide) await refreshSide();
        }
        if (failed.length) notify(failed.slice(0, 3).join('；'), 'error');
      };
      const submit = async (event) => {
        if (event) event.preventDefault();
        const missing = specs.filter((field) => field.required && !String(fields[field.key] || '').trim());
        if (missing.length) { notify('请填写：' + missing.map((field) => field.label).join('、'), 'error'); return; }
        const payload = {};
        specs.forEach((field) => {
          const value = String(fields[field.key] || '').trim();
          if (value) payload[field.key] = field.mediaSelect ? Number(value) : value;
        });
        const body = { kind, recordKey: recordKey.trim(), payload, status: 'active' };
        if (editingId) body.id = editingId;
        else {
          body.scope = shared ? 'global' : 'project';
          if (draftRichToken) {
            body.richToken = draftRichToken;
            body.richName = (parseInfo && parseInfo.richName) || parseInfo && parseInfo.originalName || '证明文件';
          } else if (parseInfo && parseInfo.richHtml) {
            body.richHtml = parseInfo.richHtml;
            body.richName = parseInfo.richName || parseInfo.originalName || '证明文件';
            body.richSha = parseInfo.richSha || '';
          }
        }
        setBusy('save');
        try {
          await api('/projects/' + project.id + '/evidence', { method: 'POST', body });
          notify(editingId ? '结构化证据已更新；请重新检查以刷新规则结果。' : `${shared ? '全局共享' : '本项目'}结构化证据已登记；系统只在字面与算术范围内进行确定性核对，证照、合同和发票真实性仍须人工核验。`);
          if (batchRows.length) {
            setFields(blankStructuredFields(kind));
            setRecordKey('');
            setEditingId(null);
            setDraftRichToken('');
          } else resetForm(kind);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const toggleRow = async (row) => {
        setBusy('toggle:' + row.id);
        try {
          await api('/projects/' + project.id + '/evidence', { method: 'POST', body: {
            id: row.id, kind: row.kind, recordKey: row.recordKey, payload: row.payload,
            status: row.status === 'active' ? 'rejected' : 'active',
          } });
          notify(row.status === 'active' ? '该条结构化证据已停用，不再进入规则计算。' : '该条结构化证据已重新启用。');
          await load(true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const deleteEvidenceRows = async (rows) => {
        if (!rows.length) return;
        const sharedCount = rows.filter((row) => row.isGlobal).length;
        const extra = sharedCount ? `\n其中 ${sharedCount} 条为全局共享记录，删除后所有项目都将不再引用。` : '';
        if (!window.confirm(`确定删除选中的 ${rows.length} 条结构化证据吗？\n\n${extra}\n删除后不可恢复；历史检查记录保留原快照，下次机检将不再计算这些记录。`)) return;
        setBusy('evidence:bulk-delete');
        try {
          const result = await api('/projects/' + project.id + '/evidence/bulk-delete', {
            method: 'POST', body: { ids: rows.map((row) => row.id) },
          });
          setSelectedEvidence([]); setBulkKind('');
          notify(`已批量删除结构化证据 ${result.deleted || rows.length} 条。请重新运行机检。`, 'info');
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const rekindEvidenceRows = async () => {
        const rows = items.filter((row) => selectedEvidence.includes(row.id));
        if (!rows.length) { notify('请先选择要修改分类的结构化证据', 'error'); return; }
        if (!bulkKind) { notify('请选择要改成的证据分类', 'error'); return; }
        const sharedCount = rows.filter((row) => row.isGlobal).length;
        const extra = sharedCount ? `\n其中 ${sharedCount} 条为全局共享记录，修改后所有项目都将按新分类使用。` : '';
        if (!window.confirm(`确定把选中的 ${rows.length} 条记录改为“${STRUCTURED_KIND_LABEL[bulkKind]}”吗？\n\n${extra}\n只修改分类和记录标识，不改变字段内容；如新分类缺少生成标识的字段或与已有记录重名，系统会取消整批操作。`)) return;
        setBusy('evidence:bulk-kind');
        try {
          const result = await api('/projects/' + project.id + '/evidence/bulk-kind', {
            method: 'POST', body: { ids: rows.map((row) => row.id), kind: bulkKind },
          });
          setSelectedEvidence([]); setBulkKind('');
          notify(`批量改分类完成：已改 ${result.updated || 0} 条，${result.updated ? `其余 ${result.unchanged || 0} 条原本就是该类` : `未改变（原本均为该类）`}。请重新运行机检。`, 'info');
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const shareEvidenceRows = async (rows) => {
        const target = rows.filter((row) => !row.isGlobal);
        if (!target.length) { notify('所选结构化记录已是全局共享', 'info'); return; }
        if (!window.confirm(`确定将选中的 ${target.length} 条结构化证据设为全局共享吗？\n\n设为全局后所有项目都可用于规则核验与证据检索；不会改变字段、分类或原始材料。`)) return;
        setBusy('evidence:bulk-share');
        try {
          const result = await api('/projects/' + project.id + '/evidence/bulk-scope', {
            method: 'POST', body: { ids: target.map((row) => row.id), scope: 'global' },
          });
          setSelectedEvidence([]);
          notify(`已设为全局共享结构化证据 ${result.updated || 0} 条${result.unchanged ? `，其余 ${result.unchanged} 条原本已共享` : ''}。`);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const keyHint = {
        personnel: '留空按“姓名｜证书编号”生成', contract: '留空使用合同名称；发票将按此标识归属',
        invoice: '留空使用发票号码', ip: '留空使用登记号或软件名称', patent: '留空使用专利号或专利名称', product: '留空使用产品名称',
        qualification: '留空按“证书文件编号｜证书名称”生成', employee: '留空使用姓名；同名人员请人工补充区分标识',
      }[kind];
      const isBusy = Boolean(busy);
      const activeCount = items.filter((row) => row.status === 'active').length;
      const evidenceQ = evidenceQuery.trim().toLowerCase();
      const filteredEvidence = items.filter((row) => {
        if (evidenceKindFilter !== 'all' && row.kind !== evidenceKindFilter) return false;
        const payload = row.payload || {};
        return !evidenceQ || [row.recordKey, STRUCTURED_KIND_LABEL[row.kind], ...Object.values(payload)].some((value) => String(Array.isArray(value) ? value.join(' ') : (value ?? '')).toLowerCase().includes(evidenceQ));
      });
      const evidencePageCount = Math.max(1, Math.ceil(filteredEvidence.length / evidencePageSize));
      const evidenceSafePage = Math.min(evidencePage, evidencePageCount);
      const visibleEvidence = filteredEvidence.slice((evidenceSafePage - 1) * evidencePageSize, evidenceSafePage * evidencePageSize);
      return h('section', { className: 'bd-card bd-material-card', id: 'bd-structured-evidence' },
        h('div', { className: 'bd-card-head' },
          h('div', null,
            h('h3', null, '结构化证据核验'),
            h('p', null, '人工登记人员证书、人员一览、业绩合同与逐票发票、企业资质证书、软件知识产权和自主产品；系统核对字段完整性、逐票金额、方向化对比字段、素材原文与影像关联。'),
          ),
          h(Badge, { tone: activeCount ? 'teal' : 'neutral' }, `${activeCount} 条启用 · 共 ${items.length} 条`),
        ),
        h(Notice, { tone: 'info' }, '结构化记录是投标人声明，不是真实性认证。系统不会自动认定证书有效、合同真实、发票已付款或软件权属；相关结论必须回查原件并由责任人确认。'),
        h('div', { className: 'bd-media-layout' },
          h('div', { className: 'bd-card bd-material-card' },
            h('div', { className: 'bd-card-head' }, h('div', null,
              h('h3', null, editingId ? '编辑结构化记录' : '登记结构化记录'),
              h('p', null, '按证据类型填写。标有“必填”的字段用于规则确定性核对；留空的可选项不会参与对应检查。'),
            )),
            h('div', { className: 'bd-structured-parse' },
              h('div', null,
                h('h4', null, '从证明文件提取草稿'),
                h('p', null, '当前按“' + (STRUCTURED_KIND_LABEL[kind] || kind) + '”字段提取草稿。支持 Word、Excel（多工作表人员名册自动合并）、便携文档、文本和图片；扫描件在本机识别，不会上传外部服务。'),
              ),
              h(FileDrop, {
                id: 'bd-struct-parse-file', file: parseFile,
                onFile: (file) => { setParseFile(file); setParseInfo(null); },
                onError: (message) => notify(message, 'error'),
                accept: '.doc,.docx,.pdf,.xlsx,.xlsm,.xls,.txt,.md,.markdown,.csv,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff',
                disabled: isBusy || Boolean(editingId), runtime,
                title: editingId ? '保存或取消当前编辑后可解析新文件' : '拖入证明文件提取结构化字段',
                hint: `拖入合同、证书、发票或产品材料，系统只预填表单，不自动保存或认定真实性；单个不超过 ${uploadLimitMB(runtime)} MB。`,
              }),
              h('div', { style: { display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap', marginTop: '8px' } },
                h(Btn, { kind: 'secondary', onClick: parseEvidenceFile, busy: Boolean(busy) && busy === 'parse', disabled: isBusy || !parseFile || Boolean(editingId) }, '解析并填入表单草稿'),
                parseInfo ? h('span', { className: 'bd-muted-text' }, `已提取 ${parseInfo.extracted ? parseInfo.extracted.length : 0} 个字段，仍须人工核对`) : null,
              ),
              h('div', { className: 'bd-structured-paste', style: { marginTop: '14px', paddingTop: '12px', borderTop: '1px dashed #d5deea' } },
                h('h4', { style: { margin: '0 0 4px' } }, '或粘贴／直接录入图文表格'),
                h('p', { style: { margin: '0 0 8px', color: '#61708a', fontSize: '12px', lineHeight: 1.6 } }, '可从 Word、网页或表格复制带格式的文字、表格和图片后直接粘贴；系统保留原始图文快照，只从可见文字和表格中预填字段，不自动保存。'),
                h('div', {
                  key: 'paste-' + kind + '-' + (editingId || 'new'),
                  ref: pasteRef,
                  contentEditable: !isBusy && !editingId,
                  suppressContentEditableWarning: true,
                  role: 'textbox',
                  'aria-label': '粘贴或录入图文表格',
                  'data-placeholder': '在此粘贴或录入文字、表格、图片…',
                  className: 'bd-rich-content bd-structured-paste-box',
                  style: { minHeight: '96px', maxHeight: '260px', overflow: 'auto', padding: '10px 12px', background: '#fff', border: '1px solid #cad6e6', borderRadius: '8px', outline: 'none' },
                  onInput: (event) => setPastedHtml(event.currentTarget.innerHTML),
                }),
                h('div', { style: { display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap', marginTop: '8px' } },
                  h(Btn, { kind: 'secondary', onClick: parsePastedEvidence, busy: Boolean(busy) && busy === 'paste', disabled: isBusy || !pastedHtml.trim() || Boolean(editingId) }, '解析粘贴内容并预填表单'),
                  h('span', { className: 'bd-muted-text' }, '仅在本机解析；图片随原始快照保存，登记后仍可打开查看。'),
                ),
              ),
              parseInfo ? h('div', { className: 'bd-structured-parse-warn' },
                (parseInfo.warnings || []).map((warning, index) => h('div', { key: index }, warning)),
              ) : null,
              parseInfo && parseInfo.richHtml ? h('details', { className: 'bd-evidence-rich-draft', open: false },
                h('summary', null, `查看本次原始材料富文本：${parseInfo.richName || parseInfo.originalName || '证明文件'}`),
                h('div', { className: 'bd-field-hint', style: { margin: '8px 0' } }, '以下为上传时的原文快照，用于核对字段来源，不会自动修改字段；登记记录后可再次查看。'),
                h('div', {
                  className: 'bd-rich-content',
                  style: { maxHeight: '460px', overflow: 'auto', padding: '12px', background: '#fff', border: '1px solid #e5eaf2', borderRadius: '8px' },
                  dangerouslySetInnerHTML: { __html: parseInfo.richHtml },
                }),
              ) : null,
              batchRows.length > 1 || (parseInfo && Number(parseInfo.rowCount || 0) > 1) ? h('div', { className: 'bd-structured-batch' },
                h('div', { className: 'bd-structured-batch-head' },
                  h('div', null,
                    h('strong', null, `批量解析草稿：共 ${batchRows.length} 条`),
                    h('p', null, `必填字段完整、可直接登记 ${batchRows.filter((row) => row.ready).length} 条；其余请逐条载入表单补齐。Word 表格按行或纵向表单拆分，Excel 人员名册自动合并各分支机构工作表。`),
                  ),
                  h('div', { className: 'bd-actions-right' },
                    h(Btn, { kind: 'ghost', disabled: isBusy, onClick: () => setBatchRows([]) }, '清空草稿'),
                    h(Btn, { kind: 'primary', onClick: saveBatch, busy: busy === 'batch', disabled: isBusy || !batchRows.some((row) => row.ready) }, `批量登记 ${batchRows.filter((row) => row.ready).length} 条`),
                  ),
                ),
                h('div', { className: 'bd-structured-batch-list' }, batchRows.map((row, index) => {
                  const primary = row.fields.name || row.fields.contractKey || row.fields.invoiceNo || row.recordKey || `第 ${row.rowNo || index + 1} 行`;
                  const details = specs.filter((field) => row.fields[field.key]).slice(0, 4).map((field) => `${field.label.split('（')[0]}：${row.fields[field.key]}`);
                  const missingLabels = (row.missing || []).map((key) => {
                    const field = specs.find((item) => item.key === key);
                    return field ? field.label.replace(' *', '').split('（')[0] : key;
                  });
                  return h('article', { key: `${row.sheet || 'doc'}-${row.rowNo || index}-${index}`, className: cls('bd-structured-batch-row', row.selected && 'bd-structured-batch-selected', !row.ready && 'bd-structured-batch-invalid') },
                    h('div', { className: 'bd-structured-batch-title' },
                      h('strong', null, primary),
                      h(Badge, { tone: row.ready ? 'teal' : 'amber' }, row.ready ? '必填完整' : '待补齐'),
                      row.sheet ? h('span', { className: 'bd-muted-text' }, `${row.sheet} · 第 ${row.rowNo || '—'} 行`) : null,
                    ),
                    details.length ? h('div', { className: 'bd-structured-batch-detail' }, details.join(' ｜ ')) : null,
                    missingLabels.length ? h('div', { className: 'bd-structured-batch-missing' }, '缺少：' + missingLabels.join('、')) : null,
                    h('div', { className: 'bd-structured-batch-actions' },
                      row.richToken ? h(Btn, { kind: 'ghost', busy: richLoading === 'draft:' + row.richToken, disabled: isBusy, onClick: () => openDraftRich(row) }, `查看图文原件${row.richImageCount ? `（${row.richImageCount}图）` : ''}`) : null,
                      h(Btn, { kind: 'ghost', disabled: isBusy, onClick: () => loadBatchRow(row) }, row.selected ? '已在表单中' : '载入表单核对'),
                    ),
                  );
                })),
              ) : null,
            ),
            h('form', { className: 'bd-material-form', onSubmit: submit },
              h('div', { className: 'bd-form-grid' },
                h('div', { className: 'bd-field' },
                  h('label', { className: 'bd-field-label', htmlFor: 'bd-struct-kind' }, '证据类型'),
                  h('select', { id: 'bd-struct-kind', className: 'bd-input', value: kind, disabled: isBusy || Boolean(editingId), onChange: (event) => changeKind(event.target.value) },
                    Object.keys(STRUCTURED_KIND_LABEL).map((key) => h('option', { key, value: key }, STRUCTURED_KIND_LABEL[key])),
                  ),
                  editingId ? h('div', { className: 'bd-field-hint' }, '编辑已有记录时不能更改类型；如需更换类型请新登记一条。') : null,
                ),
                h('div', { className: 'bd-field' },
                  h('label', { className: 'bd-field-label', htmlFor: 'bd-struct-key' }, '记录标识（可选）'),
                  h('input', { id: 'bd-struct-key', className: 'bd-input', value: recordKey, disabled: isBusy, maxLength: 240, placeholder: keyHint, onChange: (event) => setRecordKey(event.target.value) }),
                  h('div', { className: 'bd-field-hint' }, keyHint),
                ),
              ),
              h('div', { className: 'bd-form-grid' }, specs.map((field) => {
                const inputId = 'bd-struct-' + field.key;
                let control;
                if (field.mediaSelect) {
                  control = h('select', { id: inputId, className: 'bd-input', value: fields[field.key] || '', disabled: isBusy, onChange: (event) => setFields({ ...fields, [field.key]: event.target.value }) },
                    h('option', { value: '' }, mediaItems.length ? '暂不关联（核验时可能缺配图）' : '尚未登记影像证据'),
                    mediaItems.map((media) => h('option', { key: media.id, value: String(media.id) }, `#${media.id} ${media.title || media.originalName || '影像证据'}${media.status === 'active' ? '' : '（已停用）'}`)),
                  );
                } else if (field.contractSelect && activeContracts.length) {
                  control = h('select', { id: inputId, className: 'bd-input', value: fields[field.key] || '', disabled: isBusy, onChange: (event) => setFields({ ...fields, [field.key]: event.target.value }) },
                    h('option', { value: '' }, '请选择已登记的业绩合同'),
                    activeContracts.map((contract) => h('option', { key: contract.id, value: contract.recordKey }, `${contract.recordKey} · ${(contract.payload && contract.payload.name) || '业绩合同'}`)),
                  );
                } else {
                  control = h('input', { id: inputId, className: 'bd-input', value: fields[field.key] || '', disabled: isBusy, placeholder: field.placeholder || '', onChange: (event) => setFields({ ...fields, [field.key]: event.target.value }) });
                }
                return h('div', { key: field.key, className: 'bd-field' },
                  h('label', { className: 'bd-field-label', htmlFor: inputId }, field.label + (field.required ? ' *' : '')),
                  control,
                  field.contractSelect && activeContracts.length ? h('div', { className: 'bd-field-hint' }, '发票必须归属到已登记合同；若尚无合同，请先登记业绩合同。') : null,
                );
              })),
              h('div', { className: 'bd-form-hint' }, kind === 'personnel' ? '系统会用证书编号回查有效企业素材原文和已采纳正文的字面回填；只有上传并提取出含该编号的素材，才能通过该字面检查。' : kind === 'ip' || kind === 'product' ? '系统会用名称或登记号在有效企业素材及已采纳章节标题中匹配；请同步上传原始素材并登记含名称、登记号的证书或截图影像。' : kind === 'contract' ? '合同金额用于与逐票发票合计做算术核对；“方向”和“对应规范书条款”用于生成方向化业绩对比，须按采购文件人工确认。' : '发票按“对应合同标识”逐票归属；系统只汇总发票金额和日期完整性，不查验发票真伪、付款事实或税额口径。'),
              h('label', { style: { display: 'flex', alignItems: 'flex-start', gap: '8px', fontSize: '12px', color: '#51627a', marginTop: '8px' } },
                h('input', { type: 'checkbox', checked: shared, disabled: isBusy || Boolean(editingId), onChange: (event) => setShared(event.target.checked) }),
                h('span', null, editingId ? '共享范围在登记后不可切换；如需改变共享范围，请新登记一条记录。' : '设为全局共享结构化证据（所有项目可用于规则核验与证据检索；停用后全部项目不再引用）'),
              ),
              h('div', { className: 'bd-material-submit' },
                editingId ? h(Btn, { kind: 'ghost', disabled: isBusy, onClick: () => resetForm(kind) }, '取消编辑') : null,
                h(Btn, { type: 'submit', kind: 'primary', busy: busy === 'save', disabled: isBusy }, editingId ? '保存结构化记录' : '登记结构化记录'),
              ),
            ),
          ),
          h('div', { className: 'bd-material-card' },
            h('div', { className: 'bd-card-head' },
              h('div', null, h('h3', null, '结构化证据台账'), h('p', null, '记录保存后须重新运行机检；规则结果会显示在“检查与签认”的风险与阻断中。')),
              h(Btn, { onClick: () => load(), busy: loading, disabled: isBusy }, '刷新'),
            ),
            items.length ? h('div', { className: 'bd-list-tools' },
              h('input', { className: 'bd-input bd-search', placeholder: '搜索记录标识、类型或字段内容…', value: evidenceQuery, onChange: (event) => { setEvidenceQuery(event.target.value); setEvidencePage(1); } }),
              h('select', { className: 'bd-input bd-filter', value: evidenceKindFilter, onChange: (event) => { setEvidenceKindFilter(event.target.value); setEvidencePage(1); } },
                h('option', { value: 'all' }, '全部分类'),
                Object.keys(STRUCTURED_KIND_LABEL).map((key) => h('option', { key, value: key }, STRUCTURED_KIND_LABEL[key])),
              ),
              h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => setSelectedEvidence(selectedEvidence.length === visibleEvidence.length && visibleEvidence.every((row) => selectedEvidence.includes(row.id)) ? [] : visibleEvidence.map((row) => row.id)) }, selectedEvidence.length && visibleEvidence.every((row) => selectedEvidence.includes(row.id)) ? '取消本页全选' : '全选本页'),
              selectedEvidence.length ? h('select', { className: 'bd-input bd-filter', value: bulkKind, disabled: isBusy, 'aria-label': '批量修改证据分类', onChange: (event) => setBulkKind(event.target.value) },
                h('option', { value: '' }, '批量改为…'),
                Object.keys(STRUCTURED_KIND_LABEL).map((key) => h('option', { key, value: key }, STRUCTURED_KIND_LABEL[key])),
              ) : null,
              selectedEvidence.length && bulkKind ? h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: rekindEvidenceRows }, busy === 'evidence:bulk-kind' ? '改分类中…' : `改为${STRUCTURED_KIND_LABEL[bulkKind]}`) : null,
              selectedEvidence.some((id) => (items.find((row) => row.id === id) || {}).isGlobal === false) ? h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => shareEvidenceRows(items.filter((row) => selectedEvidence.includes(row.id))) }, busy === 'evidence:bulk-share' ? '设为全局中…' : '批量设为全局共享') : null,
              selectedEvidence.length ? h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: isBusy, onClick: () => deleteEvidenceRows(items.filter((row) => selectedEvidence.includes(row.id))) }, busy === 'evidence:bulk-delete' ? '批量删除中…' : `删除选中（${selectedEvidence.length}）`) : null,
            ) : null,
            loading && !items.length ? h(Loading, { label: '正在读取结构化证据…' })
              : items.length === 0 ? h(Empty, { compact: true, title: '尚未登记结构化证据', text: '登记人员证书、合同与发票、软件知识产权或产品后，系统才能进行字段、逐票金额、方向化对比与关联素材核对。' })
                : filteredEvidence.length === 0 ? h(Empty, { compact: true, title: '没有匹配的结构化记录', text: '请调整关键词或筛选分类。' })
                : h('div', { className: 'bd-material-list' }, visibleEvidence.map((row) => {
                  const rowSpecs = STRUCTURED_FIELDS[row.kind] || [];
                  const rowPayload = row.payload || {};
                  const pieces = rowSpecs.filter((field) => rowPayload[field.key] !== undefined && rowPayload[field.key] !== '' && rowPayload[field.key] !== null && !field.mediaSelect)
                    .slice(0, 4).map((field) => `${field.label.split('（')[0]}：${Array.isArray(rowPayload[field.key]) ? rowPayload[field.key].join('、') : rowPayload[field.key]}`);
                  return h('article', { key: row.id, className: 'bd-material-item' },
                    h('div', { className: 'bd-material-item-head' },
                      h('div', { className: 'bd-material-item-title' },
                        h('input', { type: 'checkbox', title: '选中该结构化记录', 'aria-label': '选中结构化记录 ' + row.recordKey, checked: selectedEvidence.includes(row.id), disabled: isBusy, onChange: () => setSelectedEvidence((current) => current.includes(row.id) ? current.filter((value) => value !== row.id) : [...current, row.id]) }),
                        h('strong', null, row.recordKey),
                        h(Badge, { tone: row.status === 'active' ? 'teal' : 'neutral' }, row.status === 'active' ? '启用' : '已停用'),
                        h(Badge, { tone: 'blue' }, STRUCTURED_KIND_LABEL[row.kind] || '其他记录'),
                        row.isGlobal ? h(Badge, { tone: 'violet' }, '全局共享') : null,
                      ),
                      h('div', { className: 'bd-actions-right' },
                        !row.isGlobal ? h('button', { type: 'button', className: 'bd-link-btn', disabled: isBusy, onClick: () => shareEvidenceRows([row]) }, '设为全局共享') : null,
                        row.hasRich ? h(Btn, { kind: 'ghost', busy: richLoading === row.id, disabled: isBusy, onClick: () => openRichViewer(row) }, '查看原始材料') : null,
                        h(Btn, { kind: 'ghost', disabled: isBusy, onClick: () => editRow(row) }, row.status === 'active' ? '编辑' : '查看并编辑'),
                        h(Btn, { kind: 'ghost', busy: busy === 'toggle:' + row.id, disabled: isBusy, onClick: () => toggleRow(row) }, row.status === 'active' ? '停用' : '启用'),
                        h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: isBusy, onClick: () => deleteEvidenceRows([row]) }, '删除'),
                      ),
                    ),
                    pieces.length ? h('p', { className: 'bd-material-summary' }, pieces.join('｜')) : null,
                    h('div', { className: 'bd-material-meta' }, h('span', null, '登记 ' + fullTime(row.updatedAt || row.createdAt))),
                  );
                })),
            h(Pager, {
              page: evidenceSafePage, pageCount: evidencePageCount, total: filteredEvidence.length, onChange: setEvidencePage,
              pageSize: evidencePageSize,
              onPageSizeChange: (size) => { setEvidencePageSize(size); setEvidencePage(1); },
            }),
          ),
        ),
        richViewer ? h('div', {
          className: 'bd-modal-back', role: 'dialog', 'aria-modal': 'true', 'aria-label': '结构化证据原始材料',
          onMouseDown: (event) => { if (event.target === event.currentTarget) setRichViewer(null); },
        },
          h('div', { className: 'bd-modal bd-modal-wide' },
            h('div', { className: 'bd-modal-head' },
              h('div', null,
                h('div', { className: 'bd-eyebrow' }, '证据原始材料'),
                h('h2', null, richViewer.name),
                h('p', { className: 'bd-modal-sub' }, `记录：${richViewer.recordKey} · 只读原文快照。含文字、表格与图片的富文本展示；如为截断快照，请以原文件为准。`),
              ),
              h('button', { type: 'button', className: 'bd-icon-btn', onClick: () => setRichViewer(null), title: '关闭' }, '×'),
            ),
            h('div', { className: 'bd-modal-body' },
              h('div', { className: 'bd-rich-content', style: { fontSize: '14px', lineHeight: 1.8 }, dangerouslySetInnerHTML: { __html: richViewer.html } }),
            ),
          ),
        ) : null,
      );
    }

    function DocumentViewer({ kind, item, notify, onClose, downloadEndpoint }) {
      const PAGE_SIZE = 6;
      const [page, setPage] = useState(1);
      const [data, setData] = useState(null);
      const [loading, setLoading] = useState(false);
      const [error, setError] = useState('');
      const bodyRef = useRef(null);
      const directImage = kind === 'asset' && (/^image\//i.test(String(item && item.mime_type || '')) || /\.(?:png|jpe?g|webp|bmp|tiff?)$/i.test(String(item && (item.originalName || item.original_name) || '')));
      const itemId = item ? item.id : null;
      useEffect(() => {
        setPage(1); setData(null); setError('');
      }, [kind, itemId]);
      useEffect(() => {
        if (!itemId || directImage) return undefined;
        let cancelled = false;
        setLoading(true);
        setError('');
        api('/' + (kind === 'template' ? 'templates' : 'assets') + '/' + itemId + '/preview?offset=' + ((page - 1) * PAGE_SIZE) + '&limit=' + PAGE_SIZE)
          .then((result) => { if (!cancelled) setData(result); })
          .catch((err) => { if (!cancelled) setError(errorText(err)); })
          .finally(() => { if (!cancelled) setLoading(false); });
        return () => { cancelled = true; };
      }, [kind, itemId, page, directImage]);
      useEffect(() => {
        if (bodyRef.current) bodyRef.current.scrollTop = 0;
      }, [data]);
      if (!item) return null;
      const title = item.title || item.originalName || item.original_name || '原文件';
      const isTemplate = kind === 'template';
      const total = data ? Number(data.total || 0) : 0;
      const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
      const imageCount = data ? Number(data.imageCount || 0) : 0;
      const subtitle = isTemplate
        ? `${formatBytes(item.sizeBytes)} · ${item.isGlobal ? '全局共享模板' : '本项目模板'} · 原文只读，可分段查看`
        : `${item.originalName || item.original_name || ''} · ${ASSET_KIND_LABEL[item.kind] || '企业材料'} · 原文只读，可分段查看`;
      const originalLink = downloadEndpoint + (isTemplate ? '?template=' : '?asset=') + item.id;
      return h('div', { className: 'bd-viewer-mask', onClick: (event) => { if (event.target === event.currentTarget) onClose(); } },
        h('div', { className: 'bd-viewer bd-doc-viewer' },
          h('div', { className: 'bd-viewer-head' },
            h('div', { className: 'bd-viewer-title' },
              h('strong', null, (isTemplate ? '参考模板原文 · ' : '企业素材原文 · ') + title),
              h('small', null, subtitle),
            ),
            h('button', { type: 'button', className: 'bd-link-btn', onClick: onClose }, '关闭'),
          ),
          h('div', { className: 'bd-viewer-body', ref: bodyRef },
            h(Notice, { tone: 'info' }, isTemplate
              ? '以下按原文展示该参考模板的段落、表格和嵌入图片，供核对版式与内容；生成正文仍只采纳本项目已确认的版本。'
              : '以下按原文展示该企业素材的段落、表格和嵌入图片，只读查看，不会修改原件或已采纳正文。'),
            directImage
              ? h('img', { src: originalLink, alt: title })
              : loading && !data ? h(Loading, { label: '正在读取原文段落与图片…' })
                : error ? h(Notice, { tone: 'red' }, '原文预览读取失败：' + error)
                  : data ? h('div', null,
                    h('div', { className: 'bd-material-meta' },
                      h('span', null, `共 ${total} 个原文段落 / 表格`),
                      imageCount ? h('span', null, `内嵌图片 ${imageCount} 张`) : null,
                      h('span', null, `每页 ${PAGE_SIZE} 个原文块`),
                    ),
                    total === 0 ? h(Empty, { compact: true, title: '没有可预览的原文块', text: '可打开或下载原件查看。' })
                      : h('div', { className: 'bd-doc-preview-list' }, (data.blocks || []).map((block) => h('article', { key: block.ordinal, className: 'bd-doc-preview-block' },
                        h('div', { className: 'bd-doc-preview-label' },
                          `第 ${block.ordinal} 个原文块`,
                          block.blockType === 'table' ? ' · 表格' : '',
                          block.headingLevel ? ` · 标题层级 ${block.headingLevel}` : '',
                          block.pageNo ? ` · 第 ${block.pageNo} 页` : '',
                          block.imageCount ? ` · 含图片 ${block.imageCount} 张` : '',
                        ),
                        h('div', { className: 'bd-rich-content', dangerouslySetInnerHTML: { __html: block.richHtml || '<p></p>' } }),
                      ))),
                    h(Pager, { page: Math.min(page, pageCount), pageCount, total, onChange: setPage, unit: '个原文块' }),
                  ) : null,
          ),
          h('div', { className: 'bd-viewer-foot' },
            h('a', { className: 'bd-link-btn', href: originalLink, target: '_blank', rel: 'noreferrer' }, '打开原件'),
            h('a', { className: 'bd-link-btn', href: originalLink + '&download=1', target: '_blank', rel: 'noreferrer' }, '下载原件'),
            h('button', { type: 'button', className: 'bd-link-btn', onClick: onClose }, '关闭'),
          ),
        ),
      );
    }

    function MaterialsTab({ project, notify, refreshSide, refreshToken, setTab, runtime }) {
      const [assets, setAssets] = useState([]);
      const [templates, setTemplates] = useState([]);
      const [ledger, setLedger] = useState({ items: [], total: 0, traced: 0, untraced: 0 });
      const [loading, setLoading] = useState(true);
      const [busy, setBusy] = useState('');
      const [assetForm, setAssetForm] = useState({ title: '', kind: 'qualification', validUntil: '', summary: '', file: null, shared: false });
      const [templateFile, setTemplateFile] = useState(null);
      const [templateShared, setTemplateShared] = useState(false);
      const [assetQuery, setAssetQuery] = useState('');
      const [assetKindFilter, setAssetKindFilter] = useState('all');
      const [assetScopeFilter, setAssetScopeFilter] = useState('all');
      const [assetPage, setAssetPage] = useState(1);
      const [assetPageSize, setAssetPageSize] = useState(DEFAULT_PAGE_SIZE);
      const [assetEditingId, setAssetEditingId] = useState(null);
      const [assetEditingKind, setAssetEditingKind] = useState('other');
      const [viewingAsset, setViewingAsset] = useState(null);
      const [viewingTemplate, setViewingTemplate] = useState(null);
      const [docViewer, setDocViewer] = useState(null);
      const [templateQuery, setTemplateQuery] = useState('');
      const [templateScopeFilter, setTemplateScopeFilter] = useState('all');
      const [templatePage, setTemplatePage] = useState(1);
      const [templatePageSize, setTemplatePageSize] = useState(DEFAULT_PAGE_SIZE);
      const [selectedAssets, setSelectedAssets] = useState([]);
      const [selectedTemplates, setSelectedTemplates] = useState([]);
      const mounted = useRef(true);
      useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

      const load = useCallback(async (quiet = false) => {
        if (!quiet) setLoading(true);
        try {
          const [assetData, templateData, ledgerData] = await Promise.all([
            api('/projects/' + project.id + '/assets'),
            api('/projects/' + project.id + '/templates'),
            api('/projects/' + project.id + '/commitments?refresh=1'),
          ]);
          if (!mounted.current) return;
          setAssets(Array.isArray(assetData.items) ? assetData.items : []);
          setTemplates(Array.isArray(templateData.items) ? templateData.items : []);
          setLedger({
            items: Array.isArray(ledgerData.items) ? ledgerData.items : [],
            total: Number(ledgerData.total) || 0,
            traced: Number(ledgerData.traced) || 0,
            untraced: Number(ledgerData.untraced) || 0,
          });
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
        finally { if (mounted.current && !quiet) setLoading(false); }
      }, [project.id, notify]);

      useEffect(() => { load(); }, [load, refreshToken]);
      const uploadAsset = async (event) => {
        if (event) event.preventDefault();
        if (!assetForm.file) { notify('请拖入或选择企业素材文件（支持文字文档、便携文档、电子表格、纯文本、图片及扫描件）', 'error'); return; }
        const limitMB = uploadLimitMB(runtime);
        if (Number(assetForm.file.size) > limitMB * 1024 * 1024) {
          notify(`文件「${assetForm.file.name}」超过全局上传上限 ${limitMB} MB`, 'error');
          return;
        }
        setBusy('asset:upload');
        try {
          const form = new FormData();
          form.append('file', assetForm.file);
          form.append('title', assetForm.title);
          form.append('kind', assetForm.kind);
          form.append('validUntil', assetForm.validUntil);
          form.append('summary', assetForm.summary);
          form.append('scope', assetForm.shared ? 'global' : 'project');
          form.append('background', '1');
          const result = await api('/projects/' + project.id + '/assets', { method: 'POST', form });
          if (result && result.background) {
            notify('企业素材已提交后台解析入库，可继续切换页面；完成后自动刷新素材库。', 'info');
            setAssetForm({ title: '', kind: 'qualification', validUntil: '', summary: '', file: null, shared: false });
            await load(true);
            if (refreshSide) await refreshSide();
            return;
          }
          const duplicate = Boolean(result && result.duplicate);
          const saved = duplicate ? result.asset : result;
          const scopeLabel = saved.isGlobal ? '全局素材已登记（所有项目可用）：' : '本项目企业素材已登记：';
          notify(duplicate ? '相同企业素材已存在，未重复入库。' : scopeLabel + (saved.title || assetForm.file.name) + '（已提取可检索文字，原文仍只读保存）');
          setAssetForm({ title: '', kind: 'qualification', validUntil: '', summary: '', file: null, shared: false });
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const toggleAsset = async (asset) => {
        const next = asset.status === 'active' ? 'disabled' : 'active';
        setBusy('asset:' + asset.id);
        try {
          await api('/assets/' + asset.id, { method: 'PATCH', body: { status: next } });
          const scope = asset.isGlobal ? '全局共享素材' : '本项目企业素材';
          notify(asset.status === 'active' ? `${scope}已停用，后续所有相关项目生成都不会引用它。` : `${scope}已启用；过期素材仍需先更新有效期。`);
          await load(true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const saveValidity = async (asset, value) => {
        const current = asset.validUntil ? String(asset.validUntil).slice(0, 10) : '';
        if (String(value || '') === current) return;
        setBusy('validity:' + asset.id);
        try {
          await api('/assets/' + asset.id, { method: 'PATCH', body: { validUntil: value || null } });
          notify('素材有效期已更新；请重新生成受影响的章节，系统会按新有效期重新校验数字与期限。');
          await load(true);
        } catch (error) { notify(errorText(error), 'error'); await load(true); }
        finally { if (mounted.current) setBusy(''); }
      };

      const deleteAsset = async (asset) => {
        const scope = asset.isGlobal ? '全局共享素材' : '本项目企业素材';
        const extra = asset.isGlobal
          ? '这是全局共享素材，删除后所有项目都不再能检索或引用它。'
          : '删除后该项目无法再引用该素材的原件和可检索文本。';
        if (!window.confirm(`确定删除${scope}「${asset.title || asset.originalName}」吗？\n\n${extra}\n已采纳的正文不会自动改写；如正文引用了该素材，请重新检查并人工复核证据链。`)) return;
        setBusy('asset:delete:' + asset.id);
        try {
          await api('/assets/' + asset.id, { method: 'DELETE' });
          notify(`${scope}「${asset.title || asset.originalName}」已删除；请重新检查以刷新证据链。`);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const openAsset = async (asset) => {
        setBusy('asset:view:' + asset.id);
        try {
          const detail = await api('/assets/' + asset.id);
          if (mounted.current) setViewingAsset(detail);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const saveAssetKind = async (asset) => {
        setBusy('asset:kind:' + asset.id);
        try {
          await api('/assets/' + asset.id, { method: 'PATCH', body: { kind: assetEditingKind } });
          notify(`企业素材《${asset.title || asset.originalName}》已调整为「${ASSET_KIND_LABEL[assetEditingKind] || '其他企业材料'}」；请重新检查受影响的引用。`);
          setAssetEditingId(null);
          await load(true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const uploadTemplate = async (event) => {
        if (event) event.preventDefault();
        if (!templateFile) { notify('请选择文字文档格式的参考模板', 'error'); return; }
        if (!/\.docx$/i.test(templateFile.name || '')) { notify('参考模板目前只支持 .docx 文字文档', 'error'); return; }
        const limitMB = uploadLimitMB(runtime);
        if (Number(templateFile.size) > limitMB * 1024 * 1024) {
          notify(`模板「${templateFile.name}」超过全局上传上限 ${limitMB} MB`, 'error');
          return;
        }
        setBusy('template:upload');
        try {
          const form = new FormData();
          form.append('file', templateFile);
          form.append('scope', templateShared ? 'global' : 'project');
          form.append('background', '1');
          const result = await api('/projects/' + project.id + '/templates', { method: 'POST', form });
          if (result && result.background) {
            notify('参考模板已提交后台解析，可继续切换页面；完成后自动刷新模板库。', 'info');
            setTemplateFile(null);
            setTemplateShared(false);
            await load(true);
            if (refreshSide) await refreshSide();
            return;
          }
          notify(result.duplicate ? '相同参考模板已存在，未重复入库。' : (result.isGlobal ? '全局参考模板已导入（所有项目可用）：' : '本项目参考模板已导入：') + (result.originalName || templateFile.name) + '（仅使用版式与页眉页脚，正文仍由当前标书生成）');
          setTemplateFile(null);
          setTemplateShared(false);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const toggleTemplate = async (template) => {
        const next = template.status === 'active' ? 'disabled' : 'active';
        setBusy('template:' + template.id);
        try {
          await api('/templates/' + template.id, { method: 'PATCH', body: { status: next } });
          const scope = template.isGlobal ? '全局共享模板' : '本项目模板';
          notify(next === 'active' ? `${scope}已启用，可在交付页选择后导出。` : `${scope}已停用，之后导出不会再使用它。`);
          await load(true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const deleteTemplate = async (template) => {
        const scope = template.isGlobal ? '全局共享模板' : '本项目模板';
        if (!window.confirm(`确定删除${scope}「${template.originalName}」吗？\n\n删除后原文件不可恢复；如果当前交付稿正在使用它，请在交付页重新选择模板后再导出。`)) return;
        setBusy('template:delete:' + template.id);
        try {
          await api('/templates/' + template.id, { method: 'DELETE' });
          notify(`${scope}「${template.originalName}」已删除`);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const toggleSelection = (setter, id) => setter((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);
      const deleteSelectedAssets = async () => {
        const rows = assets.filter((item) => selectedAssets.includes(item.id));
        if (!rows.length) return;
        const sharedCount = rows.filter((item) => item.isGlobal).length;
        const extra = sharedCount ? `\n其中 ${sharedCount} 份为全局共享素材，删除后所有项目都将不再引用。` : '';
        if (!window.confirm(`确定批量删除选中的 ${rows.length} 份企业素材吗？\n\n${extra}\n删除后原件和提取文本不可恢复；已采纳正文不会自动改写，请重新检查并核对证据链。`)) return;
        setBusy('assets:bulk-delete');
        let done = 0;
        let failed = 0;
        for (const row of rows) {
          try { await api('/assets/' + row.id, { method: 'DELETE' }); done += 1; }
          catch (error) { failed += 1; }
        }
        setSelectedAssets([]);
        notify(`企业素材批量删除完成：成功 ${done} 份${failed ? `，失败 ${failed} 份` : ''}。请重新检查证据链。`, failed ? 'error' : 'info');
        await load(true);
        if (refreshSide) await refreshSide();
        if (mounted.current) setBusy('');
      };
      const deleteSelectedTemplates = async () => {
        const rows = templates.filter((item) => selectedTemplates.includes(item.id));
        if (!rows.length) return;
        const sharedCount = rows.filter((item) => item.isGlobal).length;
        const extra = sharedCount ? `\n其中 ${sharedCount} 份为全局共享模板，删除后所有项目都将不再使用。` : '';
        if (!window.confirm(`确定批量删除选中的 ${rows.length} 份参考模板吗？\n\n${extra}\n删除后原文件不可恢复；如当前交付稿正在使用它们，请在交付页重新选择模板后再导出。`)) return;
        setBusy('templates:bulk-delete');
        let done = 0;
        let failed = 0;
        for (const row of rows) {
          try { await api('/templates/' + row.id, { method: 'DELETE' }); done += 1; }
          catch (error) { failed += 1; }
        }
        setSelectedTemplates([]);
        notify(`参考模板批量删除完成：成功 ${done} 份${failed ? `，失败 ${failed} 份` : ''}。`, failed ? 'error' : 'info');
        await load(true);
        if (refreshSide) await refreshSide();
        if (mounted.current) setBusy('');
      };
      const promoteMaterials = async (kind, rows) => {
        const target = rows.filter((item) => !item.isGlobal);
        if (!target.length) { notify('所选记录已经全部是全局共享', 'info'); return; }
        const label = kind === 'asset' ? '企业素材' : '参考模板';
        const ids = target.map((item) => item.id);
        if (!window.confirm(`确定将选中的 ${ids.length} 份${label}设为全局共享吗？\n\n设为全局后所有项目都可检索、引用并使用；不会复制文件，也不会删除现有项目关联。`)) return;
        setBusy(kind === 'asset' ? 'assets:bulk-share' : 'templates:bulk-share');
        try {
          const result = await api('/' + (kind === 'asset' ? 'assets' : 'templates') + '/bulk-scope', {
            method: 'POST', body: { ids, scope: 'global' },
          });
          if (kind === 'asset') setSelectedAssets([]); else setSelectedTemplates([]);
          notify(`已设为全局共享：新提升 ${result.updated || 0} 份${label}${result.unchanged ? `，其余 ${result.unchanged} 份原本已共享` : ''}。`);
          await load(true);
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const activeAssets = assets.filter((item) => item.effectiveStatus === 'active').length;
      const expiredAssets = assets.filter((item) => item.effectiveStatus === 'expired').length;
      const activeTemplates = templates.filter((item) => item.status === 'active').length;
      const assetStatusTone = (item) => item.effectiveStatus === 'active' ? 'teal' : item.effectiveStatus === 'expired' ? 'red' : 'neutral';
      const assetStatusText = (item) => item.effectiveStatus === 'active' ? '有效' : item.effectiveStatus === 'expired' ? '已过期' : '已停用';
      const assetQ = assetQuery.trim().toLowerCase();
      const filteredAssets = assets.filter((item) => {
        if (assetKindFilter !== 'all' && item.kind !== assetKindFilter) return false;
        if (assetScopeFilter !== 'all' && item.scope !== assetScopeFilter) return false;
        return !assetQ || [item.title, item.originalName, item.summary, ASSET_KIND_LABEL[item.kind]].some((value) => String(value || '').toLowerCase().includes(assetQ));
      });
      const assetPageCount = Math.max(1, Math.ceil(filteredAssets.length / assetPageSize));
      const assetSafePage = Math.min(assetPage, assetPageCount);
      const visibleAssets = filteredAssets.slice((assetSafePage - 1) * assetPageSize, assetSafePage * assetPageSize);
      const templateQ = templateQuery.trim().toLowerCase();
      const filteredTemplates = templates.filter((item) => {
        if (templateScopeFilter !== 'all' && item.scope !== templateScopeFilter) return false;
        const structure = item.structure || {};
        return !templateQ || [item.originalName, structure.header, structure.footer].some((value) => String(value || '').toLowerCase().includes(templateQ));
      });
      const templatePageCount = Math.max(1, Math.ceil(filteredTemplates.length / templatePageSize));
      const templateSafePage = Math.min(templatePage, templatePageCount);
      const visibleTemplates = filteredTemplates.slice((templateSafePage - 1) * templatePageSize, templateSafePage * templatePageSize);

      return h('div', { className: 'bd-page' },
        h('div', { className: 'bd-page-head' },
          h('div', null,
            h('div', { className: 'bd-eyebrow' }, '03 · 企业素材与证据'),
            h('h2', null, '素材与证据'),
            h('p', null, '企业素材是投标人的真实能力依据，不是本项目的承诺；参考模板只提供基础版式。写进正文的数字、日期必须回到来源或有效素材。'),
          ),
          h('div', { className: 'bd-head-actions' },
            h(Btn, { onClick: () => load(), busy: loading, disabled: Boolean(busy) }, '刷新'),
            h(Btn, { onClick: () => setTab('writing'), disabled: Boolean(busy) }, '去写作与采纳'),
          ),
        ),
        h(Notice, { tone: 'info' }, '企业素材不会自动变成项目承诺：模型可以引用其中已核实的数字和能力，但新增或改写内容仍须人工采纳并在写作页逐章复核。过期、停用的素材不参与生成证据。'),
        h('div', { className: 'bd-stat-grid' },
          h(Stat, { label: '企业素材', value: formatNumber(assets.length), note: `${activeAssets} 份有效 · ${expiredAssets} 份过期`, tone: activeAssets ? 'teal' : undefined }),
          h(Stat, { label: '参考模板', value: formatNumber(activeTemplates), note: `${templates.length} 份已导入，启用后可用于导出` }),
          h(Stat, { label: '证据台账', value: ledger.traced + ' / ' + ledger.total, note: '已追溯的数字与期限 / 全部候选主张', tone: ledger.untraced > 0 ? 'amber' : undefined }),
          h(Stat, { label: '待补来源', value: formatNumber(ledger.untraced), note: '无来源、已过期素材或未匹配指认', tone: ledger.untraced > 0 ? 'red' : 'teal' }),
        ),
        loading && !assets.length && !templates.length ? h(Loading, { label: '正在读取企业素材、参考模板与证据台账…' })
          : h('div', null,
            h('div', { className: 'bd-materials-grid' },
              h('div', { className: 'bd-materials-column' },
                h('section', { className: 'bd-card bd-material-card' },
                  h('div', { className: 'bd-card-head' },
                    h('div', null, h('h3', null, '登记企业素材'), h('p', null, '只读保存原文并提取可检索文本。标题、有效期和摘要可后续维护。')),
                    h(Badge, { tone: 'blue' }, '资质 · 案例 · 人员 · 业绩'),
                  ),
                  h('form', { className: 'bd-material-form', onSubmit: uploadAsset },
                    h('div', { className: 'bd-form-grid' },
                      h('div', { className: 'bd-field' },
                        h('label', { className: 'bd-field-label', htmlFor: 'bd-asset-title' }, '素材标题（可选）'),
                        h('input', { id: 'bd-asset-title', className: 'bd-input', value: assetForm.title, placeholder: '留空则使用文件名', onChange: (event) => setAssetForm({ ...assetForm, title: event.target.value }), disabled: Boolean(busy) }),
                      ),
                      h('div', { className: 'bd-field' },
                        h('label', { className: 'bd-field-label', htmlFor: 'bd-asset-kind' }, '素材类型'),
                        h('select', { id: 'bd-asset-kind', className: 'bd-input', value: assetForm.kind, onChange: (event) => setAssetForm({ ...assetForm, kind: event.target.value }), disabled: Boolean(busy) },
                          Object.keys(ASSET_KIND_LABEL).map((key) => h('option', { key, value: key }, ASSET_KIND_LABEL[key])),
                        ),
                      ),
                      h('div', { className: 'bd-field' },
                        h('label', { className: 'bd-field-label', htmlFor: 'bd-asset-valid' }, '有效期（可选）'),
                        h('input', { id: 'bd-asset-valid', type: 'date', className: 'bd-input', value: assetForm.validUntil, onChange: (event) => setAssetForm({ ...assetForm, validUntil: event.target.value }), disabled: Boolean(busy) }),
                        h('div', { className: 'bd-field-hint' }, '超过有效期后，系统会拒绝把该素材当作现有能力证据。'),
                      ),
                      h('div', { className: 'bd-field' },
                        h('div', { className: 'bd-field-label' }, '来源文件'),
                        h(FileDrop, {
                          id: 'bd-asset-file', file: assetForm.file,
                          onFile: (file) => setAssetForm({ ...assetForm, file }),
                          onError: (message) => notify(message, 'error'),
                          accept: '.doc,.docx,.pdf,.xlsx,.xlsm,.xls,.txt,.md,.markdown,.csv,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff',
                          disabled: Boolean(busy), runtime, title: '拖入企业素材或点击选择',
                          hint: `支持文档、表格、文本和图片（不超过 ${uploadLimitMB(runtime)} MB）；扫描件在本机识别。`,
                        }),
                      ),
                    ),
                    h('div', { className: 'bd-field' },
                      h('label', { className: 'bd-field-label', htmlFor: 'bd-asset-summary' }, '摘要与使用边界（可选）'),
                      h('textarea', { id: 'bd-asset-summary', className: 'bd-input bd-textarea', value: assetForm.summary, placeholder: '例如：仅证明公司具备某类资质或人员数量；不得写成针对本项目的额外承诺。', onChange: (event) => setAssetForm({ ...assetForm, summary: event.target.value }), disabled: Boolean(busy) }),
                    ),
                    h('label', { style: { display: 'flex', alignItems: 'flex-start', gap: '8px', fontSize: '12px', color: '#51627a', marginTop: '8px' } },
                      h('input', { type: 'checkbox', checked: assetForm.shared, disabled: Boolean(busy), onChange: (event) => setAssetForm({ ...assetForm, shared: event.target.checked }) }),
                      h('span', null, '设为全局共享素材（所有项目可检索引用；仍需满足有效期、只读原件和使用边界要求）'),
                    ),
                    h('div', { className: 'bd-material-submit' },
                      h(Btn, { type: 'submit', kind: 'primary', busy: busy === 'asset:upload', disabled: Boolean(busy) }, '上传并登记素材'),
                    ),
                  ),
                ),
                h('section', { className: 'bd-card' },
                  h('div', { className: 'bd-card-head' },
                    h('div', null, h('h3', null, '企业素材库'), h('p', null, '停用或过期素材仍保留历史记录，但不会进入后续写作证据。')),
                    h(Badge, { tone: filteredAssets.length ? 'teal' : 'neutral' }, filteredAssets.length === assets.length ? assets.length + ' 份' : filteredAssets.length + ' / ' + assets.length + ' 份'),
                  ),
                  assets.length ? h('div', { className: 'bd-list-tools' },
                    h('input', { className: 'bd-input bd-search', placeholder: '搜索标题、文件名、摘要…', value: assetQuery, onChange: (event) => { setAssetQuery(event.target.value); setAssetPage(1); } }),
                    h('select', { className: 'bd-input bd-filter', value: assetKindFilter, onChange: (event) => { setAssetKindFilter(event.target.value); setAssetPage(1); } },
                      h('option', { value: 'all' }, '全部分类'),
                      Object.keys(ASSET_KIND_LABEL).map((key) => h('option', { key, value: key }, ASSET_KIND_LABEL[key])),
                    ),
                    h('select', { className: 'bd-input bd-filter', value: assetScopeFilter, onChange: (event) => { setAssetScopeFilter(event.target.value); setAssetPage(1); } },
                      h('option', { value: 'all' }, '全部来源'),
                      h('option', { value: 'global' }, '全局共享'),
                      h('option', { value: 'project' }, '本项目'),
                    ),
                    h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => setSelectedAssets(selectedAssets.length === visibleAssets.length && visibleAssets.every((row) => selectedAssets.includes(row.id)) ? [] : visibleAssets.map((row) => row.id)) }, selectedAssets.length && visibleAssets.every((row) => selectedAssets.includes(row.id)) ? '取消本页全选' : '全选本页'),
                    selectedAssets.some((id) => (assets.find((row) => row.id === id) || {}).isGlobal === false) ? h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => promoteMaterials('asset', assets.filter((row) => selectedAssets.includes(row.id))) }, busy === 'assets:bulk-share' ? '设为全局中…' : '批量设为全局共享') : null,
                    selectedAssets.length ? h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: Boolean(busy), onClick: deleteSelectedAssets }, busy === 'assets:bulk-delete' ? '批量删除中…' : `删除选中（${selectedAssets.length}）`) : null,
                  ) : null,
                  assets.length === 0 ? h(Empty, { compact: true, title: '尚无企业素材', text: '上传资质证照、项目案例、人员团队或业绩证明，为数字和能力主张提供出处。' })
                    : filteredAssets.length === 0 ? h(Empty, { compact: true, title: '没有匹配的企业素材', text: '请调整关键词或筛选分类。' })
                    : h('div', { className: 'bd-material-list' }, visibleAssets.map((asset) => h('article', { key: asset.id, className: 'bd-material-item' },
                      h('div', { className: 'bd-material-item-head' },
                        h('div', { className: 'bd-material-item-title' },
                          h('input', { type: 'checkbox', title: '选中该素材', 'aria-label': '选中素材 ' + asset.title, checked: selectedAssets.includes(asset.id), disabled: Boolean(busy), onChange: () => toggleSelection(setSelectedAssets, asset.id) }),
                          h('strong', null, asset.title),
                          h(Badge, { tone: assetStatusTone(asset) }, assetStatusText(asset)),
                          h(Badge, { tone: 'neutral' }, ASSET_KIND_LABEL[asset.kind] || '其他企业材料'),
                          asset.isGlobal ? h(Badge, { tone: 'violet' }, '全局共享') : h(Badge, { tone: 'blue' }, '本项目'),
                        ),
                        h('div', { className: 'bd-actions-right' },
                          h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => setDocViewer({ kind: 'asset', item: asset }) }, '查看文件'),
                          h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => { setAssetEditingId(asset.id); setAssetEditingKind(asset.kind); } }, '编辑分类'),
                          !asset.isGlobal ? h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => promoteMaterials('asset', [asset]) }, '设为全局共享') : null,
                          h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => toggleAsset(asset) }, asset.status === 'active' ? '停用' : '启用'),
                          h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: Boolean(busy), onClick: () => deleteAsset(asset) }, busy === 'asset:delete:' + asset.id ? '删除中…' : '删除'),
                        ),
                      ),
                      h('div', { className: 'bd-material-meta' },
                        h('span', null, asset.originalName),
                        h('span', null, '提取 ' + formatNumber(asset.textChars) + ' 字'),
                        h('span', null, formatBytes(asset.sizeBytes)),
                        h('span', null, '登记 ' + fullTime(asset.createdAt)),
                      ),
                      asset.summary ? h('p', { className: 'bd-material-summary' }, asset.summary) : null,
                      assetEditingId === asset.id ? h('div', { className: 'bd-asset-edit' },
                        h('span', { className: 'bd-muted-text' }, '调整分类'),
                        h('select', { className: 'bd-input', value: assetEditingKind, disabled: Boolean(busy), onChange: (event) => setAssetEditingKind(event.target.value) },
                          Object.keys(ASSET_KIND_LABEL).map((key) => h('option', { key, value: key }, ASSET_KIND_LABEL[key])),
                        ),
                        h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => saveAssetKind(asset) }, busy === 'asset:kind:' + asset.id ? '保存中…' : '保存分类'),
                        h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => setAssetEditingId(null) }, '取消'),
                      ) : null,
                      h('div', { className: 'bd-material-validity' },
                        h('label', { htmlFor: 'bd-valid-' + asset.id }, '有效期'),
                        h('input', {
                          id: 'bd-valid-' + asset.id, type: 'date', className: 'bd-input bd-input-small',
                          defaultValue: asset.validUntil ? String(asset.validUntil).slice(0, 10) : '', disabled: Boolean(busy),
                          onBlur: (event) => saveValidity(asset, event.target.value),
                          onKeyDown: (event) => { if (event.key === 'Enter') event.currentTarget.blur(); },
                        }),
                        h('span', { className: 'bd-muted-text' }, '留空表示长期有效；修改后需重新生成章节。'),
                      ),
                    ))),
                  h(Pager, {
                    page: assetSafePage, pageCount: assetPageCount, total: filteredAssets.length, onChange: setAssetPage,
                    pageSize: assetPageSize,
                    onPageSizeChange: (size) => { setAssetPageSize(size); setAssetPage(1); },
                  }),
                  ),
                ),
              h('div', { className: 'bd-materials-column' },
                h('section', { className: 'bd-card bd-material-card' },
                  h('div', { className: 'bd-card-head' },
                    h('div', null, h('h3', null, '导入参考模板'), h('p', null, '当前只接收文字文档格式的参考模板；读取页面尺寸、页眉页脚、字体样式与标题结构。')),
                    h(Badge, { tone: 'violet' }, '版式参考 · 不搬正文'),
                  ),
                  h('form', { className: 'bd-template-form', onSubmit: uploadTemplate },
                    h('div', { className: 'bd-field' },
                      h('div', { className: 'bd-field-label' }, '参考模板文件'),
                      h(FileDrop, {
                        id: 'bd-template-file', file: templateFile,
                        onFile: (file) => {
                          if (!/\.docx$/i.test(file.name || '')) {
                            notify('参考模板目前只支持 .docx 文字文档', 'error');
                            return;
                          }
                          setTemplateFile(file);
                        },
                        onError: (message) => notify(message, 'error'),
                        accept: '.docx', disabled: Boolean(busy), runtime,
                        title: '拖入参考模板或点击选择',
                        hint: `仅支持含可读文字文档版式的 .docx，单个不超过 ${uploadLimitMB(runtime)} MB。`,
                      }),
                    ),
                    h('label', { style: { display: 'flex', alignItems: 'flex-start', gap: '8px', fontSize: '12px', color: '#51627a', marginTop: '8px' } },
                      h('input', { type: 'checkbox', checked: templateShared, disabled: Boolean(busy), onChange: (event) => setTemplateShared(event.target.checked) }),
                      h('span', null, '设为全局共享模板（所有项目可用；新增或删除会影响全部项目的模板列表）'),
                    ),
                    h('div', { className: 'bd-form-hint' }, '系统只复用模板的基础版式、页眉页脚和参考结构，模板中的占位正文不会进入本次标书；启用后在“预览与交付”选择导出。'),
                    h('div', { className: 'bd-material-submit' },
                      h(Btn, { type: 'submit', kind: 'primary', busy: busy === 'template:upload', disabled: Boolean(busy) }, '导入参考模板'),
                    ),
                  ),
                ),
                h('section', { className: 'bd-card' },
                  h('div', { className: 'bd-card-head' },
                    h('div', null, h('h3', null, '参考模板库'), h('p', null, '全局模板本项目共享，本项目模板仅当前项目可用；启用后方可用于新的导出，不需要的模板可删除。')),
                    h(Badge, { tone: activeTemplates ? 'violet' : 'neutral' }, filteredTemplates.length === templates.length ? activeTemplates + ' 份启用' : filteredTemplates.length + ' / ' + templates.length + ' 份'),
                  ),
                  templates.length ? h('div', { className: 'bd-list-tools' },
                    h('input', { className: 'bd-input bd-search', placeholder: '搜索模板文件名、页眉页脚…', value: templateQuery, onChange: (event) => { setTemplateQuery(event.target.value); setTemplatePage(1); } }),
                    h('select', { className: 'bd-input bd-filter', value: templateScopeFilter, onChange: (event) => { setTemplateScopeFilter(event.target.value); setTemplatePage(1); } },
                      h('option', { value: 'all' }, '全部来源'),
                      h('option', { value: 'global' }, '全局共享'),
                      h('option', { value: 'project' }, '本项目'),
                    ),
                    h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => setSelectedTemplates(selectedTemplates.length === visibleTemplates.length && visibleTemplates.every((row) => selectedTemplates.includes(row.id)) ? [] : visibleTemplates.map((row) => row.id)) }, selectedTemplates.length && visibleTemplates.every((row) => selectedTemplates.includes(row.id)) ? '取消本页全选' : '全选本页'),
                    selectedTemplates.some((id) => (templates.find((row) => row.id === id) || {}).isGlobal === false) ? h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => promoteMaterials('template', templates.filter((row) => selectedTemplates.includes(row.id))) }, busy === 'templates:bulk-share' ? '设为全局中…' : '批量设为全局共享') : null,
                    selectedTemplates.length ? h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: Boolean(busy), onClick: deleteSelectedTemplates }, busy === 'templates:bulk-delete' ? '批量删除中…' : `删除选中（${selectedTemplates.length}）`) : null,
                  ) : null,
                  templates.length === 0 ? h(Empty, { compact: true, title: '尚无参考模板', text: '可以上传采购方提供的格式模板；不导入时使用系统内置文档版式。' })
                    : filteredTemplates.length === 0 ? h(Empty, { compact: true, title: '没有匹配的参考模板', text: '请调整关键词或筛选来源。' })
                    : h('div', { className: 'bd-material-list' }, visibleTemplates.map((template) => {
                      const structure = template.structure || {};
                      const active = template.status === 'active';
                      return h('article', { key: template.id, className: 'bd-material-item' },
                        h('div', { className: 'bd-material-item-head' },
                          h('div', { className: 'bd-material-item-title' },
                            h('input', { type: 'checkbox', title: '选中该模板', 'aria-label': '选中模板 ' + template.originalName, checked: selectedTemplates.includes(template.id), disabled: Boolean(busy), onChange: () => toggleSelection(setSelectedTemplates, template.id) }),
                            h('strong', null, template.originalName),
                            h(Badge, { tone: active ? 'violet' : 'neutral' }, active ? '已启用' : '已停用'),
                            template.isGlobal ? h(Badge, { tone: 'violet' }, '全局共享') : h(Badge, { tone: 'blue' }, '本项目'),
                          ),
                          h('div', { style: { display: 'flex', gap: '10px', alignItems: 'center' } },
                            h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => setDocViewer({ kind: 'template', item: template }) }, '查看文件'),
                            !template.isGlobal ? h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => promoteMaterials('template', [template]) }, '设为全局共享') : null,
                            h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => toggleTemplate(template) }, active ? '停用' : '启用'),
                            h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => deleteTemplate(template), style: { color: '#c44747' } }, busy === 'template:delete:' + template.id ? '删除中…' : '删除'),
                          ),
                        ),
                        h('div', { className: 'bd-material-meta' },
                          h('span', null, (structure.pageWidthCm || '—') + ' × ' + (structure.pageHeightCm || '—') + ' 厘米'),
                          h('span', null, (structure.paragraphCount || 0) + ' 段 · ' + (structure.tableCount || 0) + ' 表'),
                          h('span', null, '标题结构 ' + ((structure.headings || []).length) + ' 条'),
                          h('span', null, formatBytes(template.sizeBytes)),
                        ),
                        structure.header ? h('p', { className: 'bd-material-summary' }, '页眉：' + structure.header) : null,
                        structure.footer ? h('p', { className: 'bd-material-summary' }, '页脚：' + structure.footer) : null,
                        h('div', { className: 'bd-material-meta' },
                          h('span', null, '样式参考：' + (((structure.styles || []).slice(0, 4)).join('、') || '未识别到命名样式')),
                          structure.hasPageField ? h('span', null, '含自动页码字段') : null,
                        ),
                      );
                    })),
                  h(Pager, {
                    page: templateSafePage, pageCount: templatePageCount, total: filteredTemplates.length, onChange: setTemplatePage,
                    pageSize: templatePageSize,
                    onPageSizeChange: (size) => { setTemplatePageSize(size); setTemplatePage(1); },
                  }),
                  ),
                ),
              ),
            ),
            h(MediaEvidence, { project, notify, refreshToken, refreshSide, runtime }),
            h(StructuredEvidence, { project, notify, refreshToken, refreshSide, runtime }),
            h('section', { className: 'bd-card bd-ledger-card' },
              h('div', { className: 'bd-card-head' },
                h('div', null, h('h3', null, '数字与期限证据台账'), h('p', null, '按已采纳和候选正文列出数字、期限与引文证据的对应关系；台账是校验记录，不替代投标人逐条核对。')),
                h('div', { className: 'bd-ledger-summary' },
                  h(Badge, { tone: ledger.untraced ? 'red' : 'teal' }, '已追溯 ' + ledger.traced + ' / ' + ledger.total),
                  ledger.untraced ? h(Badge, { tone: 'amber' }, ledger.untraced + ' 项待补来源') : null,
                ),
              ),
              ledger.items.length === 0 ? h(Empty, { compact: true, title: '尚无证据台账', text: '先到“写作与采纳”生成候选正文；系统会抽取数字与期限，并在此显示来源、素材或缺口。' })
                : h('div', { className: 'bd-ledger-list' }, ledger.items.map((item) => {
                  const traced = item.status === 'traced';
                  const evidence = (item.evidence || []).map((entry) => {
                    if (typeof entry === 'string') return entry;
                    if (!entry || typeof entry !== 'object') return String(entry);
                    return entry.title || entry.assetTitle || entry.name || entry.originalName || entry.label || JSON.stringify(entry);
                  }).filter(Boolean);
                  return h('article', { key: item.id, className: 'bd-ledger-row' + (traced ? '' : ' bd-ledger-row-warn') },
                    h('div', { className: 'bd-ledger-token' },
                      h('strong', null, item.token),
                      h('small', null, item.kind === 'date' ? '日期 / 期限' : item.kind === 'quantity' ? '数字 / 数量' : '业务数值'),
                    ),
                    h('div', { className: 'bd-ledger-body' },
                      h('div', { className: 'bd-ledger-location' }, (item.sectionCode || '—') + ' · ' + (item.sectionTitle || '未定位章节')),
                      h('p', null, item.quote || '（未记录引文）'),
                      evidence.length ? h('div', { className: 'bd-ledger-evidence' }, evidence.map((entry, index) => h('code', { key: index }, entry))) : h('div', { className: 'bd-ledger-missing' }, '没有找到来源或有效企业素材支持这个主张；请补充证据或回写作页修改。'),
                    ),
                    h(Badge, { tone: traced ? 'teal' : 'red' }, EVIDENCE_STATUS_LABEL[item.status] || '待核对'),
                  );
                })),
            ),
        viewingAsset ? h('div', { className: 'bd-viewer-mask', onClick: (event) => { if (event.target === event.currentTarget) setViewingAsset(null); } },
          h('div', { className: 'bd-viewer' },
            h('div', { className: 'bd-viewer-head' },
              h('div', { className: 'bd-viewer-title' },
                h('strong', null, viewingAsset.title || viewingAsset.originalName),
                h('small', null, `${viewingAsset.originalName} · ${ASSET_KIND_LABEL[viewingAsset.kind] || '其他企业材料'} · ${formatNumber(viewingAsset.textChars)} 字`),
              ),
              h('button', { type: 'button', className: 'bd-link-btn', onClick: () => setViewingAsset(null) }, '关闭'),
            ),
            h('div', { className: 'bd-viewer-body' },
              /^image\//i.test(viewingAsset.mime_type || '') ? h('img', { src: downloadEndpoint + '?asset=' + viewingAsset.id, alt: viewingAsset.title || viewingAsset.originalName })
                : viewingAsset.textContent ? h('pre', null, viewingAsset.textContent)
                : h(Empty, { compact: true, title: '没有可预览的文本', text: '可打开原件或下载后查看。' }),
            ),
            h('div', { className: 'bd-viewer-foot' },
              h('a', { className: 'bd-link-btn', href: downloadEndpoint + '?asset=' + viewingAsset.id, target: '_blank', rel: 'noreferrer' }, '打开原件'),
              h('a', { className: 'bd-link-btn', href: downloadEndpoint + '?asset=' + viewingAsset.id + '&download=1', target: '_blank', rel: 'noreferrer' }, '下载原件'),
              h('button', { type: 'button', className: 'bd-link-btn', onClick: () => setViewingAsset(null) }, '关闭'),
            ),
          ),
        ) : null,
        viewingTemplate ? h('div', { className: 'bd-viewer-mask', onClick: (event) => { if (event.target === event.currentTarget) setViewingTemplate(null); } },
          h('div', { className: 'bd-viewer' },
            h('div', { className: 'bd-viewer-head' },
              h('div', { className: 'bd-viewer-title' },
                h('strong', null, viewingTemplate.originalName),
                h('small', null, `${formatBytes(viewingTemplate.sizeBytes)} · ${viewingTemplate.isGlobal ? '全局共享模板' : '本项目模板'}`),
              ),
              h('button', { type: 'button', className: 'bd-link-btn', onClick: () => setViewingTemplate(null) }, '关闭'),
            ),
            h('div', { className: 'bd-viewer-body' },
              h('p', null, '系统仅读取该参考模板的版式、页眉页脚和标题结构，不会把模板正文移入本次投标文件。'),
              h('div', { className: 'bd-material-meta' },
                h('span', null, `${(viewingTemplate.structure || {}).pageWidthCm || '—'} × ${(viewingTemplate.structure || {}).pageHeightCm || '—'} 厘米`),
                h('span', null, `${(viewingTemplate.structure || {}).paragraphCount || 0} 段 · ${(viewingTemplate.structure || {}).tableCount || 0} 表 · 标题 ${((viewingTemplate.structure || {}).headings || []).length} 条`),
              ),
              (viewingTemplate.structure || {}).header ? h('p', null, '页眉：' + viewingTemplate.structure.header) : null,
              (viewingTemplate.structure || {}).footer ? h('p', null, '页脚：' + viewingTemplate.structure.footer) : null,
            ),
            h('div', { className: 'bd-viewer-foot' },
              h('a', { className: 'bd-link-btn', href: downloadEndpoint + '?template=' + viewingTemplate.id, target: '_blank', rel: 'noreferrer' }, '打开原件'),
              h('a', { className: 'bd-link-btn', href: downloadEndpoint + '?template=' + viewingTemplate.id + '&download=1', target: '_blank', rel: 'noreferrer' }, '下载原件'),
              h('button', { type: 'button', className: 'bd-link-btn', onClick: () => setViewingTemplate(null) }, '关闭'),
            ),
          ),
        ) : null,
        docViewer ? h(DocumentViewer, {
          kind: docViewer.kind, item: docViewer.item, notify, downloadEndpoint,
          onClose: () => setDocViewer(null),
        }) : null,
      );
    }

    // M17: every tab that renders the technical directory uses this one model.
    // Branches are real directory nodes from 计划与目录, not a flat leaf list.
    function outlineTreeIndex(items) {
      const list = Array.isArray(items) ? items : [];
      const byId = new Map(list.map((item) => [item.id, item]));
      const children = new Map();
      list.forEach((item) => {
        const key = item.parent_id == null ? 'root' : item.parent_id;
        if (!children.has(key)) children.set(key, []);
        children.get(key).push(item);
      });
      children.forEach((rows) => rows.sort((a, b) => (Number(a.order_index) || 0) - (Number(b.order_index) || 0) || Number(a.id) - Number(b.id)));
      const childrenOf = (id) => children.get(id == null ? 'root' : id) || [];
      const leaves = [];
      const walk = (rows) => {
        rows.forEach((item) => {
          const kids = childrenOf(item.id);
          if (Number(item.level) >= 2 && !kids.length) leaves.push(item);
          if (kids.length) walk(kids);
        });
      };
      walk(childrenOf(null));
      return { list, byId, childrenOf, leaves, roots: childrenOf(null) };
    }

    // M18: shared collapse toolbar.  "折叠二级" keeps roots and level-2 visible
    // and hides their children; "折叠三级" hides children of level-3 branches.
    function OutlineTreeControls({ items, index, collapsed, setCollapsed }) {
      const setLevel = (level) => new Set(items.filter((item) =>
        Number(item.level) === level && index.childrenOf(item.id).length).map((item) => item.id));
      const allBranches = () => new Set(items.filter((item) => index.childrenOf(item.id).length).map((item) => item.id));
      const modes = [
        ['expand', '全部展开'],
        ['collapse', '全部收起'],
        ['l2', '折叠二级'],
        ['l3', '折叠三级'],
      ];
      return h('div', { className: 'bd-tree-controls', role: 'toolbar', 'aria-label': '目录折叠控制' },
        h('span', { className: 'bd-tree-controls-label' }, '折叠查看'),
        modes.map(([value, label]) => h('button', {
          key: value, type: 'button', className: 'bd-tree-control-btn',
          onClick: () => {
            if (value === 'expand') setCollapsed(new Set());
            else if (value === 'collapse') setCollapsed(allBranches());
            else setCollapsed(setLevel(value === 'l2' ? 2 : 3));
          },
        }, label)),
      );
    }

    // M18: read-only directory model shared by Writing, Check and Delivery.
    // Branches follow the real plan tree and can be folded as a true tree.
    function OutlineReadOnlyTree({ items, selectedId, onSelect, visibleIds, meta, emptyText, collapsible = true }) {
      const index = outlineTreeIndex(items);
      const [collapsed, setCollapsed] = useState(() => new Set());
      const allowed = visibleIds == null ? null : new Set(visibleIds);
      const hasVisible = (item) => !allowed || allowed.has(item.id) || index.childrenOf(item.id).some(hasVisible);
      const renderNode = (item, depth) => {
        if (!hasVisible(item)) return null;
        const allKids = index.childrenOf(item.id);
        const isLeaf = !allKids.length && Number(item.level) >= 2;
        const isCollapsed = collapsed.has(item.id);
        const toggle = () => setCollapsed((previous) => {
          const next = new Set(previous);
          if (next.has(item.id)) next.delete(item.id); else next.add(item.id);
          return next;
        });
        const indent = depth * 15;
        if (isLeaf) {
          const clickable = typeof onSelect === 'function';
          const acceptedVersion = Number(item.accepted_version || 0);
          return h(clickable ? 'button' : 'div', {
            key: item.id, type: clickable ? 'button' : undefined,
            className: 'bd-tree-leaf' + (clickable ? ' bd-tree-clickable' : '') + (item.id === selectedId ? ' bd-tree-active' : ''),
            style: { paddingLeft: (indent + 8) + 'px' },
            title: `${item.code || '—'} ${item.title || ''}`,
            onClick: clickable ? () => onSelect(item) : undefined,
          },
            h('span', { className: 'bd-tree-leaf-main' },
              h('span', { className: 'bd-tree-code' }, item.code || '—'),
              h('span', { className: 'bd-tree-title' }, item.title || '未命名章节'),
            ),
            meta ? meta(item) : h('span', { className: 'bd-tree-leaf-status' },
              acceptedVersion > 0 ? h(Badge, { tone: 'teal' }, '已采纳第 ' + acceptedVersion + ' 稿') : (Number(item.latest_candidate_version) > 0 ? h(Badge, { tone: 'amber' }, '候选待采纳') : h(Badge, { tone: 'neutral' }, '待写作')),
            ),
          );
        }
        const kids = allKids.filter(hasVisible);
        return h('div', { key: item.id, className: 'bd-tree-branch', style: { marginLeft: indent ? indent + 'px' : undefined } },
          h('button', {
            type: 'button', className: 'bd-tree-branch-head',
            'aria-expanded': !isCollapsed, title: isCollapsed ? '展开本章节' : '折叠本章节',
            onClick: toggle,
          },
            h('span', { className: 'bd-tree-caret' }, isCollapsed ? '▸' : '▾'), h('span', { className: 'bd-tree-code' }, item.code || '—'),
            h('span', { className: 'bd-tree-branch-title' }, item.title || '未命名章节'),
            h('span', { className: 'bd-tree-count' }, kids.length + ' 项'),
          ),
          !isCollapsed && kids.length ? h('div', { className: 'bd-tree-children' }, kids.map((child) => renderNode(child, depth + 1))) : null,
        );
      };
      const shown = index.roots.filter(hasVisible);
      return shown.length ? h('div', { className: 'bd-tree-wrap' },
        collapsible ? h(OutlineTreeControls, { items, index, collapsed, setCollapsed }) : null,
        h('div', { className: 'bd-tree-view' }, shown.map((item) => renderNode(item, 0)))
      )
        : h('div', { className: 'bd-side-empty' }, emptyText || '当前筛选下没有目录节点');
    }

    function OutlineLinkEditor({ project, node, templates, assets, notify, onChanged }) {
      const [kind, setKind] = useState('template');
      const [resourceId, setResourceId] = useState('');
      const [busy, setBusy] = useState('');
      const [open, setOpen] = useState(false);
      if (![2, 3].includes(Number(node.level))) return null;
      const links = Array.isArray(node.links) ? node.links : [];
      const rows = (kind === 'template' ? templates : assets).filter((row) =>
        row.status === 'active' && !row.isExpired && row.effectiveStatus !== 'expired'
      );
      const add = async () => {
        if (!resourceId) { notify(kind === 'template' ? '请选择要关联的参考模板' : '请选择要关联的企业素材', 'error'); return; }
        setBusy('add');
        try {
          await api('/projects/' + project.id + '/outline/links', {
            method: 'POST',
            body: { outlineId: node.id, resourceKind: kind, resourceId: Number(resourceId) },
          });
          setResourceId('');
          notify(`已将${kind === 'template' ? '参考模板' : '企业素材'}关联到目录 ${node.code || ''} ${node.title || ''}；所属末级章节的后续提示词会自动引用该资料。`);
          await onChanged();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { setBusy(''); }
      };
      const remove = async (link) => {
        if (!window.confirm(`解除目录 ${node.code || ''} 与资料“${link.name}”的关联？不会停用或删除资料文件。`)) return;
        setBusy('del:' + link.id);
        try {
          await api('/outline/' + node.id + '/links/' + link.id, { method: 'DELETE' });
          notify('已解除目录资料关联；历史导出不会被改写。');
          await onChanged();
          if (links.length <= 1) setOpen(false);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { setBusy(''); }
      };
      if (!open) {
        return h('div', { className: 'bd-outline-link-collapsed' },
          h('button', {
            type: 'button', className: 'bd-link-btn bd-outline-link-toggle', onClick: () => setOpen(true),
            title: '点击展开模板/素材关联下拉框',
          }, links.length ? `关联资料（已关联 ${links.length} 项，点击展开）` : '＋ 关联资料'),
        );
      }
      return h('div', { className: 'bd-outline-link-box' },
        h('div', { className: 'bd-outline-link-head' },
          h('strong', null, '目录关联资料'),
          h('span', { className: 'bd-muted-text' }, '仅二/三级目录可关联；下级末级章节的写作提示词自动引用'),
          h('select', { className: 'bd-input bd-outline-link-kind', value: kind, disabled: Boolean(busy), onChange: (event) => { setKind(event.target.value); setResourceId(''); } },
            h('option', { value: 'template' }, '参考模板库'),
            h('option', { value: 'asset' }, '企业素材库'),
          ),
          h('select', { className: 'bd-input bd-outline-link-pick', value: resourceId, disabled: Boolean(busy) || !rows.length, onChange: (event) => setResourceId(event.target.value) },
            h('option', { value: '' }, rows.length ? (kind === 'template' ? '选择参考模板…' : '选择企业素材…') : '当前没有可用资料'),
            rows.map((row) => h('option', { key: row.id, value: row.id }, `${kind === 'template' ? row.originalName : row.title}${row.isGlobal ? '（全局）' : '（本项目）'}`)),
          ),
          h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy) || !resourceId, onClick: add }, busy === 'add' ? '关联中…' : '＋ 关联到本目录'),
          h('button', { type: 'button', className: 'bd-link-btn bd-outline-link-close', onClick: () => setOpen(false) }, '收起'),
        ),
        links.length ? h('div', { className: 'bd-outline-link-list' }, links.map((link) => h('span', {
          key: link.id, className: 'bd-outline-link-chip' + (link.usable ? '' : ' bd-outline-link-warn'),
          title: link.note || (link.usable ? '可用' : '资料不可用'),
        },
          h('span', null, `${link.categoryLabel} · ${link.name}${link.usable ? '' : '（' + link.note + '）'}`),
          h('button', { type: 'button', 'aria-label': '解除关联', title: '解除关联', disabled: Boolean(busy), onClick: () => remove(link) }, '×'),
        ))) : h('span', { className: 'bd-muted-text' }, '本目录尚未关联模板或素材。'),
      );
    }

    function OutlineTab({ project, setProject, notify, refreshSide, requirements, setTab, refreshToken }) {
      const [items, setItems] = useState([]);
      const [templates, setTemplates] = useState([]);
      const [assets, setAssets] = useState([]);
      const [stage, setStage] = useState(project.stage);
      const [loaded, setLoaded] = useState(false);
      const [busy, setBusy] = useState('');
      const [addOpen, setAddOpen] = useState(false);
      const [addParent, setAddParent] = useState(null);
      const [addTitle, setAddTitle] = useState('');
      const [buildTemplateId, setBuildTemplateId] = useState('');
      const [guideAssetId, setGuideAssetId] = useState('');
      const [collapsedOutline, setCollapsedOutline] = useState(() => new Set());
      const [draggedId, setDraggedId] = useState(null);
      const [dropHint, setDropHint] = useState('');
      const mounted = useRef(true);
      const reqById = useMemo(() => {
        const map = {};
        (requirements || []).forEach((req) => { map[req.id] = req; });
        return map;
      }, [requirements]);

      const reload = useCallback(async (quiet = false) => {
        if (!quiet) setLoaded(false);
        try {
          const [data, templateRows, assetRows] = await Promise.all([
            api('/projects/' + project.id + '/outline'),
            api('/projects/' + project.id + '/templates'),
            api('/projects/' + project.id + '/assets'),
          ]);
          if (!mounted.current) return;
          setItems(Array.isArray(data.items) ? data.items : []);
          setStage(data.stage || project.stage);
          setTemplates(Array.isArray(templateRows) ? templateRows : (templateRows.items || []));
          setAssets(Array.isArray(assetRows) ? assetRows : (assetRows.items || []));
        } catch (error) {
          if (mounted.current) notify(errorText(error), 'error');
        } finally {
          if (mounted.current) setLoaded(true);
        }
      }, [project.id, project.stage, notify]);

      useEffect(() => {
        mounted.current = true;
        reload(true);
        return () => { mounted.current = false; };
      }, [reload, refreshToken]);

      const buildTemplates = useMemo(() => (templates || []).filter((row) => row.status === 'active' && row.role === 'format'
        && (row.structure?.headings || []).some((heading) => Number(heading.level) === 2)), [templates]);
      const guideAssets = useMemo(() => (assets || []).filter((row) => (row.effectiveStatus || row.status) === 'active'
        && /\.docx$/i.test(String(row.originalName || row.title || ''))), [assets]);
      const preferredTemplateId = project.outline_format_template_id ? String(project.outline_format_template_id)
        : (buildTemplates.length ? String(buildTemplates[0].id) : '');
      const chosenTemplateId = buildTemplateId || preferredTemplateId;

      const accepted = Number(project.counts?.acceptedSections || 0);
      const locked = ['outline_confirmed', 'writing', 'review'].includes(stage) || accepted > 0;
      const childrenByParent = {};
      items.forEach((item) => {
        const key = item.parent_id == null ? 'root' : String(item.parent_id);
        if (!childrenByParent[key]) childrenByParent[key] = [];
        childrenByParent[key].push(item);
      });
      Object.values(childrenByParent).forEach((list) => list.sort((a, b) => (a.order_index || 0) - (b.order_index || 0)));
      const isLeaf = (item) => item.is_leaf != null ? Boolean(item.is_leaf) : (Number(item.level) >= 2 && !(childrenByParent[item.id] || []).length);
      const leaves = items.filter(isLeaf);
      const roots = items.filter((item) => Number(item.level) === 1).sort((a, b) => (a.order_index || 0) - (b.order_index || 0));
      const mapped = leaves.filter((item) => item.requirement_id).length;
      const outlineIndex = { childrenOf: (id) => childrenByParent[String(id)] || [] };
      const linkMarks = (item) => {
        const links = Array.isArray(item.links) ? item.links : [];
        const templateCount = links.filter((link) => link.resourceKind === 'template').length;
        const assetCount = links.filter((link) => link.resourceKind === 'asset').length;
        return h('span', { className: 'bd-link-marks' },
          templateCount ? h(Badge, { tone: 'blue' }, `已关联模板 ${templateCount}`) : null,
          assetCount ? h(Badge, { tone: 'neutral' }, `已关联素材 ${assetCount}`) : null,
        );
      };
      const toggleCollapsed = (id) => setCollapsedOutline((previous) => {
        const next = new Set(previous);
        if (next.has(id)) next.delete(id); else next.add(id);
        return next;
      });

      const build = async () => {
        if (!Number(project.counts?.parsedSources || 0)) {
          notify('请先上传并成功解析至少一份来源文件', 'error');
          setTab('sources');
          return;
        }
        if (locked) { notify('目录已确认，不能再重建，否则会失去版本锁定与已采纳稿', 'error'); return; }
        const selectedTemplate = buildTemplates.find((row) => String(row.id) === String(chosenTemplateId));
        const selectedGuide = guideAssets.find((row) => String(row.id) === String(guideAssetId));
        if (items.length && !window.confirm(`重建目录会替换当前目录草稿、已修改的标题和未采纳候选。${selectedTemplate ? `\n目录模板：${selectedTemplate.originalName || selectedTemplate.title}` : ''}${selectedGuide ? `\n往期目录参考：${selectedGuide.title || selectedGuide.originalName}` : ''}\n确定重新生成目录吗？`)) return;
        setBusy('build');
        try {
          const result = await api('/projects/' + project.id + '/outline/build', { method: 'POST', body: {
            templateId: chosenTemplateId ? Number(chosenTemplateId) : null,
            guideAssetId: guideAssetId ? Number(guideAssetId) : null,
            replace: items.length > 0,
          } });
          notify(items.length ? '目录草稿已按所选格式模板、往期完整技术文件和本包技术规范书重新生成' : '目录草稿已按所选格式模板、往期完整技术文件和本包技术规范书生成');
          await reload(true);
          await refreshSide();
        } catch (error) {
          notify(errorText(error), 'error');
        } finally { setBusy(''); }
      };

      const confirm = async () => {
        if (!leaves.length) { notify('目录为空，不能确认', 'error'); return; }
        if (!window.confirm(`将固定当前 ${roots.length} 个一级章节、${leaves.length} 个末级应答章节。固定后目录不能再重建或改标题，是否确认？`)) return;
        setBusy('confirm');
        try {
          const updated = await api('/projects/' + project.id + '/outline/confirm', { method: 'POST' });
          if (updated && updated.id) setProject(updated);
          setStage('outline_confirmed');
          notify('目录已由人工确认并固定，可以开始逐章生成候选');
          await reload(true);
          await refreshSide();
        } catch (error) {
          notify(errorText(error), 'error');
        } finally { setBusy(''); }
      };

      const reopen = async () => {
        if (!locked) return;
        const count = accepted;
        const message = count > 0
          ? `退回固定前状态后，当前 ${count} 节已采纳正文会被取消采纳，全部旧候选会被驳回，有效签认会被撤回；历史导出文件保留。目录将恢复可增删改查，修改后需重新确认目录、重新生成候选。确定退回编辑吗？`
          : '退回固定前状态后，目录可增删改查；修改后需重新确认固定。旧导出文件保留。确定退回编辑吗？';
        if (!window.confirm(message)) return;
        setBusy('reopen');
        try {
          await api('/projects/' + project.id + '/reset-for-rewrite', {
            method: 'POST', body: { regenerate: false, expectedAccepted: count },
          });
          setStage('outline_candidate');
          notify('已退回固定前状态；目录可编辑，确认固定后请重新生成、采纳、检查与签认');
          await reload(true);
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { setBusy(''); }
      };

      const saveTitle = async (item, value) => {
        const title = String(value || '').trim();
        if (!title || title === item.title) return;
        if (locked) { notify('目录已固定，标题不可再修改', 'error'); return; }
        try {
          await api('/outline/' + item.id, { method: 'PATCH', body: { title } });
          notify('章节标题已修改并记入人工修订');
          await reload(true);
        } catch (error) { notify(errorText(error), 'error'); }
      };

      const manageOutline = async (key, task, success) => {
        if (locked) { notify('当前仍有已采纳章节，请先否决全部已采纳章节，再修改目录结构', 'error'); return; }
        setBusy(key);
        try {
          await task();
          notify(success);
          await reload(true);
          await refreshSide();
          return true;
        } catch (error) { notify(errorText(error), 'error'); return false; }
        finally { setBusy(''); }
      };
      const addChild = (parent) => {
        if (locked) { notify('当前仍有已采纳章节，请先在“写作与采纳”否决已采纳章节，再修改目录结构', 'error'); return; }
        setAddParent(parent || null);
        setAddTitle('');
        setAddOpen(true);
      };
      const submitAdd = async (event) => {
        if (event) event.preventDefault();
        const title = String(addTitle || '').trim();
        if (!title) { notify('请输入新增章节标题', 'error'); return; }
        const parent = addParent;
        setBusy('add:' + (parent ? parent.id : 'root'));
        try {
          await api('/projects/' + project.id + '/outline/items', {
            method: 'POST', body: { parentId: parent ? parent.id : null, title },
          });
          notify('已新增目录并重新编号；请确认结构后再开始写作');
          setAddOpen(false);
          setAddParent(null);
          setAddTitle('');
          await reload(true);
          await refreshSide();
        } catch (error) {
          notify(errorText(error), 'error');
        } finally { setBusy(''); }
      };
      const removeItem = (item) => {
        if (!window.confirm(`确定删除「${item.code || ''} ${item.title}」及其所有未采纳的下级章节吗？已采纳章节必须先全部否决。`)) return;
        return manageOutline('del:' + item.id, () => api('/outline/' + item.id, { method: 'DELETE' }), '已删除未采纳目录并从其他章节移除关联；旧导出文件不受影响');
      };
      const moveItem = (item, direction) => manageOutline('move:' + item.id, () => api('/outline/' + item.id + '/move', {
        method: 'POST', body: { direction },
      }), direction === 'up' ? '已向上移动并同步章节编号' : '已向下移动并同步章节编号');
      const dropMode = (event, item) => {
        const rect = event.currentTarget.getBoundingClientRect();
        const ratio = (event.clientY - rect.top) / Math.max(1, rect.height || 1);
        if (Number(item.level) < 5 && ratio >= 0.28 && ratio <= 0.72) return 'inside';
        return ratio < 0.5 ? 'before' : 'after';
      };
      const dragOverItem = (event, item) => {
        if (locked || !draggedId || Number(draggedId) === Number(item.id)) return;
        event.preventDefault();
        event.stopPropagation();
        event.dataTransfer.dropEffect = 'move';
        setDropHint(item.id + ':' + dropMode(event, item));
      };
      const dropOnItem = (event, item) => {
        if (locked) return;
        event.preventDefault();
        event.stopPropagation();
        const sourceId = Number(event.dataTransfer.getData('text/plain') || draggedId || 0);
        if (!sourceId || sourceId === Number(item.id)) return;
        const mode = dropMode(event, item);
        const siblings = (childrenByParent[item.id] || []).concat([]);
        const targetSiblings = childrenByParent[item.parent_id == null ? 'root' : String(item.parent_id)] || [];
        const at = targetSiblings.findIndex((row) => Number(row.id) === Number(item.id));
        const parentId = mode === 'inside' ? item.id : (item.parent_id == null ? null : item.parent_id);
        const beforeId = mode === 'before' ? item.id : (mode === 'after' ? (targetSiblings[at + 1] ? targetSiblings[at + 1].id : null) : null);
        setDraggedId(null);
        setDropHint('');
        return manageOutline('drag:' + sourceId, () => api('/outline/' + sourceId + '/reparent', {
          method: 'POST', body: { parentId, beforeId },
        }), '目录已拖动调整并重新编号；请核对层级后重新确认固定');
      };
      const dragHandle = (item) => locked ? null : h('span', {
        className: 'bd-drag-handle', draggable: true, title: '拖动调整目录层级或顺序；落点前/后为同级插入，中间为下级（最多五级）',
        onDragStart: (event) => {
          event.stopPropagation();
          event.dataTransfer.effectAllowed = 'move';
          event.dataTransfer.setData('text/plain', String(item.id));
          setDraggedId(item.id);
        },
        onDragEnd: () => { setDraggedId(null); setDropHint(''); },
      }, '⋮⋮');
      const dropClass = (item, base) => base + (dropHint === item.id + ':before' ? ' bd-dnd-before' : dropHint === item.id + ':after' ? ' bd-dnd-after' : dropHint === item.id + ':inside' ? ' bd-dnd-inside' : '');
      const nodeTools = (item) => h('div', { className: 'bd-outline-manage', key: 'tools-' + item.id },
        h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy) || locked, title: '与上一个同级章节交换顺序，自动重算编号', onClick: () => moveItem(item, 'up') }, '↑ 上移'),
        h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy) || locked, title: '与下一个同级章节交换顺序，自动重算编号', onClick: () => moveItem(item, 'down') }, '↓ 下移'),
        Number(item.level) < 5 && !item.requirement_id ? h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy) || locked, title: '在本目录下新增子章节', onClick: () => addChild(item) }, '＋ 新增下级') : null,
        h('button', { type: 'button', className: 'bd-link-btn bd-link-danger', disabled: Boolean(busy) || locked, title: '删除本节点及未采纳的下级章节', onClick: () => removeItem(item) }, '删除'),
      );
      const linkEditor = (item) => [2, 3].includes(Number(item.level)) ? h(OutlineLinkEditor, {
        key: 'links:' + item.id, project, node: item, templates, assets, notify,
        onChanged: async () => { await reload(true); await refreshSide(); },
      }) : null;

      const renderLeaf = (item, depth = 0) => {
        const req = item.requirement_id ? reqById[item.requirement_id] : null;
        return h('div', { key: item.id, className: 'bd-outline-leaf', style: { display: 'block', ...(depth ? { marginLeft: (depth * 18) + 'px' } : {}) } },
          h('div', {
            className: dropClass(item, 'bd-outline-title-row'),
            onDragOver: (event) => dragOverItem(event, item), onDrop: (event) => dropOnItem(event, item),
          },
            dragHandle(item),
            h('div', { className: 'bd-outline-code' }, item.code || '—'),
            h('div', { className: 'bd-outline-title-wrap' },
              h('input', {
                className: 'bd-outline-title-input', defaultValue: item.title, disabled: !canEditTitles,
                title: canEditTitles ? '失去焦点即保存标题修订' : '目录已确认，标题已锁定',
                onBlur: (event) => saveTitle(item, event.target.value),
                onKeyDown: (event) => { if (event.key === 'Enter') event.currentTarget.blur(); },
              }),
              h('div', { className: 'bd-outline-leaf-meta' },
                req ? h('span', { className: 'bd-outline-req' }, '底册 ' + (req.code || '#' + req.id) + ' · ' + (CATEGORY_LABEL[req.category] || req.category)) : h('span', { className: 'bd-muted-text' }, '通用方案章节，无直接条款映射'),
                item.origin === 'human' ? h('span', { className: 'bd-tag' }, '人工标题') : null,
                Number(item.accepted_version) > 0 ? h(Badge, { tone: 'teal' }, '已采纳第 ' + item.accepted_version + ' 稿') : h(Badge, { tone: 'neutral' }, '待写作'),
                linkMarks(item),
              ),
            ),
            locked ? null : nodeTools(item),
          ),
          linkEditor(item),
        );
      };
      const renderBranch = (item, depth = 0) => {
        const children = childrenByParent[item.id] || [];
        if (isLeaf(item)) return renderLeaf(item, depth);
        const branchCollapsed = collapsedOutline.has(item.id);
        return h('div', { key: item.id, className: 'bd-outline-branch', style: { marginLeft: depth ? (depth * 18) + 'px' : '0' } },
          h('div', {
            className: dropClass(item, 'bd-outline-branch-head'),
            onDragOver: (event) => dragOverItem(event, item), onDrop: (event) => dropOnItem(event, item),
          },
            children.length ? h('button', {
              type: 'button', className: 'bd-outline-toggle', 'aria-expanded': !branchCollapsed,
              title: branchCollapsed ? '展开下级目录' : '折叠下级目录', onClick: () => toggleCollapsed(item.id),
            }, branchCollapsed ? '▸' : '▾') : null,
            dragHandle(item),
            h('span', { className: 'bd-outline-code' }, item.code || '—'),
            h('input', {
              className: 'bd-outline-title-input', defaultValue: item.title, disabled: !canEditTitles,
              title: canEditTitles ? '失去焦点即保存标题修订' : '目录已确认，标题已锁定',
              onBlur: (event) => saveTitle(item, event.target.value),
              onKeyDown: (event) => { if (event.key === 'Enter') event.currentTarget.blur(); },
            }),
            h('span', { className: 'bd-outline-count' }, Number(item.level) === 1 ? `${children.length} 个二级章节` : `${children.length} 项`),
            linkMarks(item),
            locked ? null : nodeTools(item),
          ),
          linkEditor(item),
          children.length && !branchCollapsed ? h('div', { className: 'bd-outline-children' }, children.map((child) => renderBranch(child, depth + 1))) : null,
        );
      };
      const canEditTitles = !locked;
      return h('div', { className: 'bd-page' },
        h('div', { className: 'bd-page-head' },
          h('div', null, h('div', { className: 'bd-eyebrow' }, '04 · 计划与目录'),
            h('h2', null, '计划与目录'), h('p', null, '技术规范书逐条对应到应答章节；评分办法和采购文件约束决定章节主责。确认目录后，本轮写作使用固定输入快照。')),
          h('div', { className: 'bd-head-actions' },
            !locked ? h(Btn, { onClick: () => addChild(null), disabled: Boolean(busy) || !loaded }, '＋ 新增一级章节') : null,
            h(Btn, { onClick: build, busy: busy === 'build', disabled: locked || !Number(project.counts?.parsedSources || 0) || Boolean(busy) }, items.length ? '重新生成目录草稿' : '生成应答目录'),
            leaves.length && !locked ? h(Btn, { kind: 'primary', onClick: confirm, busy: busy === 'confirm', disabled: Boolean(busy) }, '确认并固定目录') : null,
            locked ? h(Btn, { onClick: reopen, busy: busy === 'reopen', disabled: Boolean(busy), title: '取消采纳并撤回签认，目录恢复增删改查；历史导出保留' }, '退回固定前编辑') : null,
            locked ? h(Btn, { kind: 'primary', onClick: () => setTab('writing') }, '进入写作 →') : null,
          ),
        ),
        !locked ? h('div', { className: 'bd-outline-build-options' },
          h('label', { className: 'bd-outline-build-field' }, h('span', null, '技术文件格式模板（定一、二级标题）'),
            h('select', {
              className: 'bd-input bd-outline-build-select', value: chosenTemplateId, disabled: Boolean(busy) || !loaded || !buildTemplates.length,
              title: '本包目录模板来自模板库；优先选择含完整一、二级技术文件目录的格式模板',
              onChange: (event) => setBuildTemplateId(event.target.value),
            },
              buildTemplates.length ? buildTemplates.map((row) => h('option', { key: row.id, value: row.id },
                `${row.originalName || row.title}${row.scope === 'global' || row.isGlobal ? '（全局模板）' : '（本项目）'}`,
              )) : h('option', { value: '' }, '未找到启用的格式模板，将回退内置骨架'),
            ),
          ),
          h('label', { className: 'bd-outline-build-field' }, h('span', null, '往期完整技术文件（参考三、四级目录）'),
            h('select', {
              className: 'bd-input bd-outline-build-select', value: guideAssetId, disabled: Boolean(busy) || !loaded,
              title: '可选：从素材库选择往期完整技术文件，只参考其目录结构，不复制往期正文',
              onChange: (event) => setGuideAssetId(event.target.value),
            },
              h('option', { value: '' }, '不使用往期文件（按内置规则展开三四级）'),
              guideAssets.map((row) => h('option', { key: row.id, value: row.id },
                `${row.title || row.originalName}${row.isGlobal ? '（全局素材）' : '（本项目素材）'}`,
              )),
            ),
          ),
          h('p', null, '生成规则：模板提供一、二级标题；往期完整技术文件提供三、四级目录参考；技术章同时结合本包技术规范书逐条生成。往期文件只提供结构参考，不会把旧单位名称和旧项目正文复制进新稿。'),
        ) : null,
        locked ? h(Notice, { tone: 'teal' }, '目录已固定为本次投标的技术方案结构。可折叠查看或拖动调整；若要增删改章节，请先点“退回固定前编辑”——系统会取消已采纳正文并撤回签认，但保留历史导出文件。') : null,
        h('div', { className: 'bd-outline-summary' },
          h(Stat, { label: '一级章节', value: roots.length || '—', note: '总体方案与实施保障骨架', tone: 'blue' }),
          h(Stat, { label: '末级应答章节', value: leaves.length || '—', note: '三四级目录由系统自动展开', tone: 'purple' }),
          h(Stat, { label: '已映射条款末级节', value: mapped ? `${mapped} / ${leaves.length || 0}` : '—', note: '每个技术条款组都有承载节', tone: mapped ? 'teal' : 'neutral' }),
          h(Stat, { label: '固定状态', value: locked ? '已固定' : '草稿可编辑', note: locked ? '标题锁定 · 写入快照' : '可修改标题后确认', tone: locked ? 'teal' : 'amber' }),
        ),
        !loaded ? h(Loading, { label: '正在读取投标目录…' })
          : items.length === 0 ? h('section', { className: 'bd-card' }, h(Empty, {
            title: '目录尚未生成', text: '默认采用所选技术文件格式模板的一、二级目录，并结合所选往期完整技术文件和本包技术规范书展三四级条目；没有完整模板时使用内置方案骨架。',
          }, h(Btn, { kind: 'primary', onClick: build, busy: busy === 'build', disabled: !Number(project.counts?.parsedSources || 0) }, '按底册生成目录')))
            : h('section', { className: 'bd-card bd-outline-card' },
              h('div', { className: 'bd-card-head' },
                h('div', null, h('h3', null, '技术文件目录'), h('p', null, locked ? '已锁定。可折叠或拖动查看；如需增删改，请点上方“退回固定前编辑”。' : '可在标题框中修订，拖动 ⋮⋮ 调整层级或顺序，也可增删、折叠章节；修改后请重新确认固定。')),
                h('div', { className: 'bd-legend' }, h('span', null, h('i', { className: 'bd-dot bd-dot-blue' }), '一级章节'), h('span', null, h('i', { className: 'bd-dot bd-dot-teal' }), '已采纳章节')),
              ),
              h(OutlineTreeControls, { items, index: outlineIndex, collapsed: collapsedOutline, setCollapsed: setCollapsedOutline }),
              !locked ? h('div', { className: 'bd-outline-dnd-hint' }, '拖动 ⋮⋮ 调整目录：落在节点上/下边缘为同级前/后插入，落在中间为放入其下级（最多五级）；仅二、三级可关联资料。') : null,
              h('div', { className: 'bd-outline-list' }, roots.map((root) => {
                const rootChildren = childrenByParent[root.id] || [];
                const rootCollapsed = collapsedOutline.has(root.id);
                return h('section', { key: root.id, className: 'bd-outline-root' },
                  h('div', {
                    className: dropClass(root, 'bd-outline-root-head'),
                    onDragOver: (event) => dragOverItem(event, root), onDrop: (event) => dropOnItem(event, root),
                  },
                    rootChildren.length ? h('button', {
                      type: 'button', className: 'bd-outline-toggle', 'aria-expanded': !rootCollapsed,
                      title: rootCollapsed ? '展开二级目录' : '折叠二级目录', onClick: () => toggleCollapsed(root.id),
                    }, rootCollapsed ? '▸' : '▾') : null,
                    dragHandle(root),
                    h('span', { className: 'bd-outline-root-code' }, root.code || '—'),
                    h('input', {
                      className: 'bd-outline-root-input', defaultValue: root.title, disabled: !canEditTitles,
                      onBlur: (event) => saveTitle(root, event.target.value),
                      onKeyDown: (event) => { if (event.key === 'Enter') event.currentTarget.blur(); },
                    }),
                    h('span', { className: 'bd-outline-count' }, rootChildren.length + ' 个二级章节'),
                    linkMarks(root),
                    locked ? null : nodeTools(root),
                  ),
                  linkEditor(root),
                  rootChildren.length && !rootCollapsed
                    ? h('div', { className: 'bd-outline-children' }, rootChildren.map((child) => renderBranch(child, 0)))
                    : rootChildren.length ? null : h('div', { className: 'bd-outline-empty-child' }, '本章暂无下级条目'),
                );
              })),
            ),
        h('div', { className: 'bd-footnote' }, '一级、二级标题来自启用的技术文件格式模板，三四级目录由系统规则展开。目录结构可新增、改名、删除和上移下移；仅二级、三级目录可关联参考模板或企业素材，关联资料会进入所属末级章节的有效写作提示词。已采纳章节需先在“写作与采纳”逐章否决或全部否决，才会解锁目录增删改；已采纳状态仍可维护资料关联。覆盖按已映射的末级应答节显示，不等同于技术应答全覆盖结论。'),
        addOpen ? h('div', { className: 'bd-modal-layer', onMouseDown: (event) => { if (event.target === event.currentTarget && !busy) setAddOpen(false); } },
          h('form', {
            className: 'bd-modal bd-modal-md', role: 'dialog', 'aria-modal': 'true', 'aria-label': '新增目录章节',
            onSubmit: submitAdd, onKeyDown: (event) => { if (event.key === 'Escape' && !busy) setAddOpen(false); },
          },
            h('div', { className: 'bd-modal-head' },
              h('div', null,
                h('h3', null, addParent ? `新增下级章节` : '新增一级章节'),
                h('p', null, addParent ? `上级目录：${addParent.code || ''} ${addParent.title}。新增后系统自动重排整本目录编号。`
                  : '新增的一级章节位于目录最后，随后可继续添加下级目录并调整顺序。'),
              ),
              h('button', { className: 'bd-icon-btn', type: 'button', disabled: Boolean(busy), onClick: () => setAddOpen(false) }, '✕'),
            ),
            h('div', { className: 'bd-modal-body' },
              h('label', { className: 'bd-field-label', htmlFor: 'bd-outline-add-title' }, '章节标题'),
              h('input', {
                id: 'bd-outline-add-title', className: 'bd-input', autoFocus: true, value: addTitle,
                maxLength: 500, placeholder: '请输入目录中显示的章节标题', disabled: Boolean(busy),
                onChange: (event) => setAddTitle(event.target.value),
              }),
              h('p', { className: 'bd-muted-text bd-outline-add-help' }, '标题仅代表目录中的章节名称；修改或新增目录不会改变已固定的技术底册和规范书条款。'),
            ),
            h('div', { className: 'bd-modal-foot' },
              h(Btn, { onClick: () => setAddOpen(false), disabled: Boolean(busy) }, '取消'),
              h(Btn, { kind: 'primary', type: 'submit', busy: busy === 'add:' + (addParent ? addParent.id : 'root'), disabled: Boolean(busy) || !addTitle.trim() }, '确认新增'),
            ),
          ),
        ) : null,
      );
    }

    function PromptAudit({ audit, loading, onRefresh, onJump, onAppend, onUpload, canAppend, dirtyPrompt }) {
      const [open, setOpen] = useState(true);
      const summary = audit?.summary || {};
      const missing = audit?.missing || [];
      const warnings = audit?.warnings || [];
      const unused = audit?.unused || [];
      const sectionLinks = (item) => (item.sections || []).map((section) => h('button', {
        key: section.id, type: 'button', className: 'bd-ref-jump', title: `转到 ${section.code} ${section.title}`,
        onClick: () => onJump(section.id),
      }, section.code));
      const refGroup = (title, rows, tone, detail) => rows.length ? h('div', { className: 'bd-audit-group' },
        h('strong', null, `${title}（${rows.length}）`),
        h('div', { className: 'bd-audit-list' }, rows.map((item, index) => h('div', { key: item.key || index, className: 'bd-audit-item' },
          h(Badge, { tone }, item.categoryLabel || '引用'),
          h('span', { className: 'bd-audit-name', title: item.note || '' }, item.name),
          detail && detail(item),
          item.sections && item.sections.length ? h('span', { className: 'bd-ref-jumps' }, h('small', null, '引用章节'), sectionLinks(item)) : null,
        ))),
      ) : null;
      return h('section', { className: 'bd-card bd-audit-card' },
        h('div', { className: 'bd-card-head' }, h('div', null,
          h('h3', null, '素材与证据引用检查'),
          h('p', null, '按已保存的章节提示词检查。支持 @素材[名称]、@模板[文件名]、@证据[记录名]、@影像[来源名]，也可直接写材料名称。'),
        ), h('div', { className: 'bd-head-actions' },
          h(Btn, { onClick: onRefresh, busy: loading, disabled: Boolean(loading) }, '重新检查全部章节'),
          h(Btn, { kind: 'ghost', onClick: () => setOpen((value) => !value) }, open ? '收起检查结果' : '展开检查结果'),
        )),
        loading && !audit ? h(Loading, { label: '正在检查提示词引用的素材、模板和证据…' })
          : !audit ? h(Notice, { tone: 'warn' }, '还没有检查结果，请点击“重新检查全部章节”。')
            : h('div', null,
              dirtyPrompt ? h(Notice, { tone: 'amber' }, '当前章节提示词有未保存修改；下方引用检查仍对应上次保存版本，保存后会重新检查。') : null,
              h('div', { className: 'bd-audit-kpis' },
                h('div', { className: 'bd-audit-kpi' }, h('strong', null, summary.sections || 0), h('span', null, '检查末级章节')),
                h('div', { className: 'bd-audit-kpi' }, h('strong', null, summary.customPrompts || 0), h('span', null, '自定义提示词')),
                h('div', { className: 'bd-audit-kpi' }, h('strong', null, summary.machineReadableRefs || 0), h('span', null, '可校验引用')),
                h('div', { className: 'bd-audit-kpi' + (summary.missingRefs ? ' bd-audit-kpi-bad' : '') }, h('strong', null, summary.missingRefs || 0), h('span', null, '缺失引用')),
                h('div', { className: 'bd-audit-kpi' + (summary.warnings ? ' bd-audit-kpi-warn' : '') }, h('strong', null, summary.warnings || 0), h('span', null, '失效或需确认')),
                h('div', { className: 'bd-audit-kpi' + (summary.unused ? ' bd-audit-kpi-warn' : '') }, h('strong', null, summary.unused || 0), h('span', null, '未被引用的可用材料')),
              ),
              open ? h('div', { className: 'bd-audit-body' },
                (!missing.length && !warnings.length && !unused.length) ? h(Notice, { tone: 'teal' }, '已保存提示词的引用均存在且可用；当前可用素材、模板、证据与影像也都被至少一个章节引用。')
                  : null,
                missing.length ? h(Notice, { tone: 'red' },
                  `有 ${missing.length} 类被章节提示词引用的材料在素材库中不存在，请到“素材与证据”上传对应证据文件，或修改提示词里的材料名称。`,
                  h(Btn, { kind: 'ghost', onClick: onUpload }, '去上传 / 补传材料 →')) : null,
                refGroup('引用了不存在的材料', missing, 'red', (item) => item.note ? h('small', { className: 'bd-audit-note' }, item.note) : null),
                refGroup('引用了已过期或已停用的材料', warnings, 'amber', (item) => item.note ? h('small', { className: 'bd-audit-note' }, item.note) : null),
                refGroup('当前可用、但未被任何章节提示词引用的材料', unused, 'neutral', (item) => h('button', {
                  type: 'button', className: 'bd-link-btn', disabled: !canAppend,
                  title: canAppend ? '把引用标记追加到当前章节的提示词输入框（尚未保存）' : '请先等待当前章节提示词读取完成',
                  onClick: () => onAppend(item),
                }, '加入当前章节提示词')),
                audit.syntax ? h('p', { className: 'bd-muted-text bd-audit-syntax' }, audit.syntax + ' 点击缺失引用的章节编号可直接定位；修改提示词并保存后请重新检查。') : null,
              ) : null,
            ),
      );
    }

    function WritingTab({ project, jobs = [], refreshSide, refreshToken, notify, models, setTab, requirements = [] }) {
      const [outline, setOutline] = useState({ items: [], stage: project.stage });
      const [outlineLoading, setOutlineLoading] = useState(true);
      const [selectedId, setSelectedId] = useState(null);
      const [candidates, setCandidates] = useState([]);
      const [candLoading, setCandLoading] = useState(false);
      const [activeCandId, setActiveCandId] = useState(null);
      const [draft, setDraft] = useState('');
      const [filter, setFilter] = useState('all');
      const [search, setSearch] = useState('');
      const [regenOpen, setRegenOpen] = useState(false);
      const [instruction, setInstruction] = useState('');
      const [richPreview, setRichPreview] = useState(true);
      const [busy, setBusy] = useState('');
      const [promptInfo, setPromptInfo] = useState(null);
      const [promptText, setPromptText] = useState('');
      const [promptLoading, setPromptLoading] = useState(false);
      const [promptBusy, setPromptBusy] = useState('');
      const [audit, setAudit] = useState(null);
      const [auditLoading, setAuditLoading] = useState(false);
      const [resetOpen, setResetOpen] = useState(false);
      const [resetRegenerate, setResetRegenerate] = useState(() => {
        try {
          const saved = window.sessionStorage.getItem('bid-doc:reset-regenerate:' + project.id);
          return saved == null ? true : saved === '1';
        } catch (error) { return true; }
      });
      const [resetInstruction, setResetInstruction] = useState('');
      const [resetBusy, setResetBusy] = useState(false);
      const [roster, setRoster] = useState(null);
      const [rosterActor, setRosterActor] = useState('');
      const [rosterBusy, setRosterBusy] = useState('');
      const [rosterDirty, setRosterDirty] = useState(false);
      const mounted = useRef(true);
      const selectedIdRef = useRef(null);
      const activeIdRef = useRef(null);
      const observedTopRef = useRef(null);

      useEffect(() => {
        mounted.current = true;
        return () => { mounted.current = false; };
      }, []);

      const loadAudit = useCallback(async (quiet = false) => {
        if (!quiet) setAuditLoading(true);
        try {
          const data = await api('/projects/' + project.id + '/prompt-audit');
          if (mounted.current) setAudit(data);
        } catch (error) {
          if (mounted.current) notify(errorText(error), 'error');
        } finally {
          if (mounted.current && !quiet) setAuditLoading(false);
        }
      }, [project.id, notify]);

      useEffect(() => { loadAudit(); }, [loadAudit]);
      const loadRoster = useCallback(async () => {
        try {
          const data = await api('/projects/' + project.id + '/writing-roster');
          if (!mounted.current) return;
          setRoster(data);
          setRosterActor(data.confirmedBy || '');
          setRosterDirty(false);
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
      }, [project.id, notify]);
      useEffect(() => { loadRoster(); }, [loadRoster]);
      const toggleRosterItem = (kind, id) => {
        setRoster((current) => {
          const selection = { ...((current && current.selection) || {}) };
          const ids = Array.isArray(selection[kind]) ? selection[kind] : [];
          selection[kind] = ids.includes(id) ? ids.filter((value) => value !== id) : ids.concat([id]);
          return { ...(current || {}), selection, confirmed: false, status: 'draft' };
        });
        setRosterDirty(true);
      };
      const setRosterKind = (kind, ids) => {
        setRoster((current) => ({ ...(current || {}), selection: { ...((current && current.selection) || {}), [kind]: ids }, confirmed: false, status: 'draft' }));
        setRosterDirty(true);
      };
      const saveRoster = async (confirm) => {
        if (!roster) return;
        if (confirm && !rosterActor.trim()) { notify('请填写确认人姓名后再确认写作名单', 'error'); return; }
        setRosterBusy(confirm ? 'confirm' : 'save');
        try {
          const data = await api('/projects/' + project.id + '/writing-roster', {
            method: 'POST', body: { selection: roster.selection || {}, confirm: Boolean(confirm), actor: rosterActor.trim() },
          });
          setRoster(data); setRosterDirty(false);
          notify(confirm ? `已确认本轮写作名单：共 ${Object.values(data.selection || {}).reduce((n, ids) => n + ids.length, 0)} 条，后续全稿写作共享使用。` : '写作名单草稿已保存；尚未确认前不会用于生成。');
          if (refreshSide) await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setRosterBusy(''); }
      };

      const loadPrompt = useCallback(async (sectionId, quiet = false) => {
        if (!quiet) setPromptLoading(true);
        try {
          const data = await api('/sections/' + sectionId + '/prompt');
          if (!mounted.current || selectedIdRef.current !== sectionId) return;
          setPromptInfo(data);
          setPromptText(data.editableText != null ? data.editableText : (data.promptText || ''));
        } catch (error) {
          if (mounted.current) notify(errorText(error), 'error');
        } finally {
          if (mounted.current && selectedIdRef.current === sectionId && !quiet) setPromptLoading(false);
        }
      }, [notify]);

      const loadOutline = useCallback(async (quiet = false) => {
        if (!quiet) setOutlineLoading(true);
        try {
          const data = await api('/projects/' + project.id + '/outline');
          if (!mounted.current) return;
          const items = Array.isArray(data.items) ? data.items : [];
          setOutline({ items, stage: data.stage || project.stage });
          const writableIds = outlineTreeIndex(items).leaves.map((item) => item.id);
          setSelectedId((current) => {
            if (writableIds.includes(current)) return current;
            return writableIds.length ? writableIds[0] : null;
          });
        } catch (error) {
          if (mounted.current) notify(errorText(error), 'error');
        } finally {
          if (mounted.current && !quiet) setOutlineLoading(false);
        }
      }, [project.id, notify]);

      useEffect(() => { loadOutline(); }, [loadOutline]);

      const loadCandidates = useCallback(async (sectionId, quiet = false) => {
        if (!sectionId) return;
        if (!quiet) setCandLoading(true);
        try {
          const data = await api('/sections/' + sectionId + '/candidates');
          if (!mounted.current || selectedIdRef.current !== sectionId) return;
          const rows = Array.isArray(data.candidates) ? data.candidates : [];
          setCandidates(rows);
          if (data.section) {
            setOutline((current) => ({
              ...current,
              items: current.items.map((item) => item.id === data.section.id ? { ...item, ...data.section } : item),
            }));
          }
          const visible = rows.filter((item) => item.status !== 'rejected');
          const top = visible[0];
          if (top && observedTopRef.current !== top.id) {
            observedTopRef.current = top.id;
            activeIdRef.current = top.id;
            setActiveCandId(top.id);
            setDraft(top.content || '');
          } else if (!top) {
            observedTopRef.current = null;
            activeIdRef.current = null;
            setActiveCandId(null);
            setDraft('');
          } else if (!visible.some((item) => item.id === activeIdRef.current)) {
            activeIdRef.current = top.id;
            setActiveCandId(top.id);
            setDraft(top.content || '');
          }
        } catch (error) {
          if (mounted.current) notify(errorText(error), 'error');
        } finally {
          if (mounted.current && selectedIdRef.current === sectionId) setCandLoading(false);
        }
      }, [project.id, notify]);

      useEffect(() => {
        selectedIdRef.current = selectedId;
        activeIdRef.current = null;
        observedTopRef.current = null;
        setCandidates([]);
        setActiveCandId(null);
        setDraft('');
        setRegenOpen(false);
        setInstruction('');
        setPromptInfo(null);
        setPromptText('');
        if (selectedId) {
          loadCandidates(selectedId, false);
          loadPrompt(selectedId);
        } else {
          setCandLoading(false);
          setPromptLoading(false);
        }
      }, [selectedId, loadCandidates, loadPrompt]);

      useEffect(() => {
        if (!refreshToken) return;
        loadOutline(true);
        if (selectedIdRef.current) loadCandidates(selectedIdRef.current, true);
        loadAudit(true);
      }, [refreshToken]);

      const outlineIndex = useMemo(() => outlineTreeIndex(outline.items), [outline.items]);
      const leaves = outlineIndex.leaves;
      const roots = outlineIndex.roots;
      const itemsById = outlineIndex.byId;
      const section = leaves.find((item) => item.id === selectedId) || null;
      const ancestors = useMemo(() => {
        const path = [];
        let parentId = section?.parent_id;
        while (parentId != null && path.length < 8) {
          const ancestor = itemsById.get(parentId);
          if (!ancestor) break;
          path.unshift(ancestor);
          parentId = ancestor.parent_id;
        }
        return path;
      }, [section, itemsById]);
      const requirement = section && section.requirement_id ? requirements.find((item) => item.id === section.requirement_id) : null;
      const visibleCandidates = useMemo(() => candidates.filter((item) => item.status !== 'rejected'), [candidates]);
      const selectedCandidate = visibleCandidates.find((item) => item.id === activeCandId) || null;
      const dirty = Boolean(selectedCandidate) && draft.trim() !== String(selectedCandidate.content || '').trim();
      const acceptedVersion = Number(section?.accepted_version || 0);
      const modelReady = modelRoutes(models).some((route) => route.provider === project.model_provider && route.model === project.model_id);
      const currentAccepted = selectedCandidate && acceptedVersion === Number(selectedCandidate.version) && selectedCandidate.status === 'adopted' && !dirty;
      const writingAllowed = ['outline_confirmed', 'writing', 'review'].includes(outline.stage || project.stage);
      const activeJob = (jobs || []).find((job) => ['queued', 'running'].includes(job.status));
      const filteredLeaves = leaves.filter((item) => {
        if (filter === 'adopted' && !Number(item.accepted_version)) return false;
        if (filter === 'todo' && Number(item.accepted_version)) return false;
        const term = search.trim().toLowerCase();
        if (!term) return true;
        return `${item.code || ''} ${item.title || ''}`.toLowerCase().includes(term);
      });
      const acceptedCount = leaves.filter((item) => Number(item.accepted_version) > 0).length;
      const pendingCount = leaves.length - acceptedCount;
      const promptDirty = Boolean(promptInfo) && promptText.trim() !== String(promptInfo.editableText != null ? promptInfo.editableText : (promptInfo.promptText || '')).trim();
      const currentAuditSection = selectedId ? (audit?.sections || []).find((item) => Number(item.sectionId) === Number(selectedId)) : null;
      const currentPromptRefs = currentAuditSection?.refs || [];

      useEffect(() => {
        const onKeyDown = (event) => {
          if (regenOpen || resetOpen || !['ArrowDown', 'ArrowUp'].includes(event.key)) return;
          if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
          const target = event.target;
          if (target && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable)) return;
          if (!filteredLeaves.length) return;
          const currentIndex = filteredLeaves.findIndex((item) => item.id === selectedId);
          const step = event.key === 'ArrowDown' ? 1 : -1;
          const nextIndex = Math.max(0, Math.min(filteredLeaves.length - 1, (currentIndex < 0 ? 0 : currentIndex) + step));
          if (nextIndex === currentIndex) return;
          event.preventDefault();
          const next = filteredLeaves[nextIndex];
          setSelectedId(next.id);
          if (typeof window.requestAnimationFrame === 'function') {
            window.requestAnimationFrame(() => {
              const node = window.document.querySelector('.bd-tree-leaf.bd-tree-active');
              if (node && typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
            });
          }
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
      }, [filteredLeaves, selectedId, regenOpen, resetOpen]);

      const chooseCandidate = (candidate) => {
        activeIdRef.current = candidate.id;
        setActiveCandId(candidate.id);
        setDraft(candidate.content || '');
      };

      const adopt = async () => {
        if (!section || !selectedCandidate) return;
        if (!draft.trim()) { notify('采纳正文不能为空', 'error'); return; }
        if (currentAccepted) return;
        setBusy('adopt');
        try {
          const body = { expectedAcceptedVersion: acceptedVersion };
          if (dirty) body.content = draft;
          const adopted = await api('/sections/' + section.id + '/candidates/' + selectedCandidate.id + '/adopt', { method: 'POST', body });
          const chosen = adopted?.candidate;
          if (chosen) {
            observedTopRef.current = chosen.id;
            activeIdRef.current = chosen.id;
            setActiveCandId(chosen.id);
            setDraft(chosen.content || '');
          } else {
            observedTopRef.current = null;
          }
          notify(dirty ? '人工修订已另存为新版本并采纳；原候选与旧稿仍可追溯' : `已采纳第 ${chosen?.version || selectedCandidate.version} 稿为当前章节正文`);
          await refreshSide();
          await loadOutline(true);
          await loadCandidates(section.id, true);
        } catch (error) {
          notify(errorText(error), 'error');
          if (error.status === 409) { await loadOutline(true); await loadCandidates(section.id, true); }
        } finally { if (mounted.current) setBusy(''); }
      };

      const reject = async (candidate) => {
        if (!section) return;
        if (!window.confirm(`确定标记第 ${candidate.version} 稿为不采用吗？驳回后不能直接采纳，但版本仍保留可追溯。`)) return;
        setBusy('reject');
        try {
          await api('/candidates/' + candidate.id + '/reject', { method: 'POST' });
          observedTopRef.current = null;
          notify(`候选第 ${candidate.version} 稿已标记为不采用`);
          await loadCandidates(section.id, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const unadoptSection = async () => {
        if (!section || !acceptedVersion) return;
        if (!window.confirm(`确定否决「${section.code || ''} ${section.title || ''}」的已采纳版本吗？\n\n采纳正文将被清空，原被采纳版本标记为“不采用”，所有有效签认将撤回。旧稿仍保留在历史中，但不会进入批量采纳；请重新生成或选择其他候选。若这是最后一节已采纳正文，目录将解锁，可修改后重新确认目录。`)) return;
        setBusy('unadopt');
        try {
          const result = await api('/sections/' + section.id + '/unadopt', { method: 'POST', body: {} });
          notify(`已否决本节已采纳版本，剩余已采纳 ${result.remainingAccepted} 节；请核对目录后重新确认并批量采纳`);
          await refreshSide();
          await loadOutline(true);
          await loadCandidates(section.id, true);
          await loadAudit(true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const generate = async () => {
        if (!section) return;
        if (!modelReady) { notify('请先在项目设置中选择宿主平台已配置的可用模型', 'error'); return; }
        setBusy('generate');
        try {
          await api('/sections/' + section.id + '/generate', {
            method: 'POST',
            body: { instruction: instruction.trim(), expectedAcceptedVersion: acceptedVersion },
          });
          setRegenOpen(false);
          setInstruction('');
          notify('章节重写任务已入队；可离开本页，完成后回来查看候选（不会覆盖已采纳正文）');
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const generateWhole = async () => {
        if (!modelReady) { notify('请先在项目设置中选择宿主平台已配置的可用模型', 'error'); return; }
        if (activeJob) { notify('项目已有正在运行的任务，请等待完成或先取消', 'error'); return; }
        if (!pendingCount) { notify('全部末级应答章节都已有采纳正文，无需再生成整篇草案', 'error'); return; }
        const message = `将为尚未采纳的 ${pendingCount} 个末级应答章节依次生成候选（已采纳的 ${acceptedCount} 节保持原样，不会被重写或覆盖）。这会按章调用模型并消耗相应额度，是否开始？`;
        if (!window.confirm(message)) return;
        setBusy('generateAll');
        try {
          await api('/projects/' + project.id + '/generate-all', { method: 'POST', body: {} });
          notify(`整篇草案生成已入队：待生成 ${pendingCount} 节，可离开本页，完成后回来查看候选`);
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const savePrompt = async () => {
        if (!section || !promptInfo) return;
        if (activeJob) { notify('项目有后台生成任务正在运行，请等待完成后保存，避免同一任务混用两套提示词', 'error'); return; }
        setPromptBusy('save');
        try {
          const saved = await api('/sections/' + section.id + '/prompt', { method: 'PUT', body: { promptText: promptText } });
          if (!mounted.current) return;
          setPromptInfo(saved);
          setPromptText(saved.editableText != null ? saved.editableText : (saved.promptText || ''));
          notify('本章节写作提示词已保存；所属二/三级目录关联的模板和素材也会自动附加到有效提示词，后续重写会实际使用');
          await loadAudit(true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setPromptBusy(''); }
      };

      const restoreDefaultPrompt = async () => {
        if (!section || !promptInfo || !promptInfo.custom) return;
        if (!window.confirm('恢复系统默认提示词会删除本章已保存的自定义提示词。已生成候选不会被改动。是否继续？')) return;
        setPromptBusy('resetPrompt');
        try {
          const data = await api('/sections/' + section.id + '/prompt', { method: 'PUT', body: { reset: true } });
          if (!mounted.current) return;
          setPromptInfo(data);
          setPromptText(data.editableText != null ? data.editableText : (data.promptText || ''));
          notify('已恢复系统默认提示词；后续重写将使用默认逻辑');
          await loadAudit(true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setPromptBusy(''); }
      };

      const appendPromptRef = (entry) => {
        if (!promptInfo) return;
        const category = entry.category === 'asset' ? '素材' : entry.category === 'template' ? '模板' : entry.category === 'evidence' ? '证据' : '影像';
        const safeName = String(entry.name || '').replace(/[\[\]\r\n]/g, ' ').trim();
        const token = `@${category}[${safeName}]`;
        if (promptText.includes(token)) { notify('当前章节提示词已经包含这个引用'); return; }
        setPromptText((current) => {
          const base = String(current || '').trimEnd();
          return base + (base ? '\n\n' : '') + '引用材料：' + token;
        });
        notify('已把引用标记追加到当前章节提示词输入框（尚未保存；保存后请重新检查）');
      };

      const rejectAndRewrite = async () => {
        if (activeJob) { notify('项目已有正在运行的任务，请等待完成或先取消', 'error'); return; }
        setResetBusy(true);
        try {
          const result = await api('/projects/' + project.id + '/reset-for-rewrite', {
            method: 'POST', body: { regenerate: resetRegenerate, expectedAccepted: acceptedCount, instruction: resetInstruction.trim() },
          });
          if (!mounted.current) return;
          setResetOpen(false);
          setResetInstruction('');
          setFilter('all');
          setSearch('');
          notify(resetRegenerate
            ? `已全部否决并清空当前采纳（原采纳 ${Number(result.previouslyAccepted || 0)} 节，否决 ${Number(result.rejectedCandidates || 0)} 份候选）；第 ${result.jobId} 号重写任务已入队，后台将重新生成全部 ${leaves.length} 节`
            : `已全部否决并清空当前采纳（原采纳 ${Number(result.previouslyAccepted || 0)} 节，否决 ${Number(result.rejectedCandidates || 0)} 份候选）；可修改各章提示词后再重新生成`);
          await refreshSide();
          await loadOutline(true);
          if (selectedIdRef.current) await loadCandidates(selectedIdRef.current, true);
          await loadAudit(true);
        } catch (error) {
          notify(errorText(error), 'error');
          await refreshSide();
          await loadOutline(true);
        } finally { if (mounted.current) setResetBusy(false); }
      };

      const adoptAllReady = async () => {
        if (activeJob) { notify('项目已有正在运行的任务，请等待完成或先取消后再批量采纳', 'error'); return; }
        if (!pendingCount) { notify('全部末级应答章节都已有采纳正文，无需批量采纳', 'error'); return; }
        if (dirty) { notify('当前章节有未采纳的本地修改。请先采纳修改或放弃修改，再执行批量采纳，避免本地编辑被覆盖。', 'error'); return; }
        const message = `将把尚未采纳的 ${pendingCount} 个末级章节中，各自最新的未驳回候选稿批量采纳为当前正文。\n\n已采纳章节保持不变；没有候选稿、只有已驳回稿或候选正文为空的章节会跳过。请确认这些稿件已人工核对。`;
        if (!window.confirm(message)) return;
        setBusy('adoptAll');
        try {
          const result = await api('/projects/' + project.id + '/adopt-ready', { method: 'POST', body: {} });
          const skipped = Number(result.skipped || 0);
          notify(`已批量采纳 ${Number(result.adopted || 0)} 个章节${skipped ? `，另有 ${skipped} 个章节没有可采纳候选稿` : ''}；请按需复核后再进入检查。`, skipped ? 'error' : undefined);
          await refreshSide();
          await loadOutline(true);
          if (selectedIdRef.current) await loadCandidates(selectedIdRef.current, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const reuseAccepted = () => {
        if (!section) return;
        const acceptedCandidate = candidates.find((item) => Number(item.version) === acceptedVersion && item.status === 'adopted');
        if (acceptedCandidate) chooseCandidate(acceptedCandidate);
        else setDraft(section.accepted_content || '');
      };

      if (outlineLoading) return h('div', { className: 'bd-page' }, h(Loading, { label: '正在读取写作目录与已采纳稿…' }));
      if (!writingAllowed) {
        return h('div', { className: 'bd-page' },
          h('div', { className: 'bd-page-head' }, h('div', null, h('div', { className: 'bd-eyebrow' }, '04 · 写作与采纳'), h('h2', null, '写作'), h('p', null, '每一章按固定输入快照生成候选，经校验后再由人工采纳。'))),
          h('section', { className: 'bd-card' }, h(Empty, { title: '请先确认底册与目录', text: '目录正式确认前不能生成章节正文，避免写作任务引用未固定版本。' }, h(Btn, { kind: 'primary', onClick: () => setTab('outline') }, '去计划与目录 →'))),
        );
      }
      if (!leaves.length) {
        return h('div', { className: 'bd-page' },
          h('div', { className: 'bd-page-head' }, h('div', null, h('div', { className: 'bd-eyebrow' }, '04 · 写作与采纳'), h('h2', null, '写作'), h('p', null, '生成并人工把关每一个应答章节。'))),
          h('section', { className: 'bd-card' }, h(Empty, { title: '还没有可写作的末级应答章节', text: '返回目录生成章节草稿并由人工确认。' }, h(Btn, { kind: 'primary', onClick: () => setTab('outline') }, '去计划与目录 →'))),
        );
      }
      const rosterCategories = roster
        ? (roster.categories || []).map((cat) => ({ ...cat, activeItems: (cat.items || []).filter((item) => item.status === 'active') })).filter((cat) => cat.activeItems.length)
        : [];
      const rosterSelectedCount = roster ? Object.values(roster.selection || {}).reduce((n, ids) => n + (Array.isArray(ids) ? ids.length : 0), 0) : 0;
      const rosterFilled = rosterCategories.length > 0;

      return h('div', { className: 'bd-page bd-writing-page' },
        h('div', { className: 'bd-page-head' },
          h('div', null, h('div', { className: 'bd-eyebrow' }, '05 · 写作与采纳'),
            h('h2', null, '写作'), h('p', null, '先看候选与校验，再采纳为本章当前正文。人工修订会另存新版本，旧稿不被覆盖。')),
          h('div', { className: 'bd-head-actions' },
            h(Btn, {
              kind: 'danger', onClick: () => {
                if (!modelReady) setResetRegenerate(false);
                setResetOpen(true);
              },
              disabled: Boolean(busy) || Boolean(activeJob) || Boolean(resetBusy),
              title: activeJob ? '任务运行期间不能否决当前轮次' : '否决全部章节的所有候选（包括已采纳稿），并可立即重新生成全部章节',
            }, '全部否决 / 重写'),
            h(Btn, {
              onClick: generateWhole, busy: busy === 'generateAll',
              disabled: busy === 'generateAll' || Boolean(activeJob) || !modelReady || !pendingCount,
              title: !modelReady ? '请先在项目设置选择模型' : activeJob ? '已有任务执行中' : !pendingCount ? '全部章节已有采纳正文' : '',
            }, '生成整篇草案'),
            h(Btn, {
              onClick: adoptAllReady, busy: busy === 'adoptAll',
              disabled: Boolean(busy) || Boolean(activeJob) || !pendingCount,
              title: activeJob ? '任务运行期间不能批量采纳' : !pendingCount ? '全部章节已有采纳正文' : '把各章最新未驳回候选稿批量设为当前正文',
            }, '批量采纳候选'),
            h('div', { className: 'bd-progress-pill' }, h('span', null, '已采纳'), h('strong', null, `${acceptedCount} / ${leaves.length}`)),
            activeJob ? h(Badge, { tone: 'amber' }, `${activeJob.kind === 'generate_all' ? '整篇草案' : '章节任务'}${activeJob.status === 'queued' ? '排队中' : ' ' + (activeJob.progress || 0) + '%'}，可离开本页`) : null,
          ),
        ),
        h(PromptAudit, {
          audit, loading: auditLoading, dirtyPrompt: promptDirty,
          onRefresh: () => loadAudit(false), onJump: (id) => { setFilter('all'); setSearch(''); setSelectedId(id); },
          onUpload: () => setTab('materials'),
          onAppend: appendPromptRef, canAppend: Boolean(promptInfo) && !activeJob && ['outline_confirmed', 'writing', 'review'].includes(outline.stage || project.stage),
        }),
        h('section', { className: 'bd-card', style: { marginBottom: '14px' }, id: 'bd-writing-roster' },
          h('div', { className: 'bd-card-head' },
            h('div', null,
              h('h3', null, '本轮写作名单确认'),
              h('p', null, '从结构化证据中选择本轮实际使用的人员、业绩、合同、发票、知识产权和资质；确认后整篇及各章生成统一引用这些真实记录，不把未选记录混入。'),
            ),
            roster ? h(Badge, { tone: roster.confirmed && !rosterDirty ? 'teal' : rosterSelectedCount ? 'amber' : 'neutral' },
              roster.confirmed && !rosterDirty ? `已确认 · ${rosterSelectedCount} 条` : rosterSelectedCount ? `待确认 · ${rosterSelectedCount} 条` : '尚未选择') : null,
          ),
          !roster ? h(Loading, { label: '正在读取本轮写作名单…' })
            : !rosterFilled ? h(Notice, { tone: 'info' }, '本项目暂无已启用的结构化证据，因此无需另选名单即可生成；上传并启用人员、业绩等记录后，须在填写提示词前先在此选择并确认。')
            : h('div', { className: 'bd-roster-panel' },
              roster.confirmed && !rosterDirty
                ? h(Notice, { tone: 'teal' }, `当前写作名单已由 ${roster.confirmedBy || '人工'} 确认，共 ${rosterSelectedCount} 条；全稿生成、单章生成、整篇重写和全部否决重写均会使用本名单。`)
                : h(Notice, { tone: 'amber' }, '写作前必须确认名单：请在下方勾选本轮要用的人员与业绩等真实记录，填写确认人后点击“确认写作名单”。草稿、修改后未确认或相关证据已变更时，系统会阻止生成。'),
              roster.missingIds && roster.missingIds.length ? h(Notice, { tone: 'red' }, `名单中有 ${roster.missingIds.length} 条记录已被删除或停用，请重新勾选后再确认。`) : null,
              rosterCategories.map((cat) => {
                const selected = ((roster.selection || {})[cat.kind] || []).filter((id) => cat.activeItems.some((item) => item.id === id));
                return h('details', { key: cat.kind, open: selected.length > 0, style: { marginBottom: '8px' } },
                  h('summary', null, h('strong', null, cat.label), `  已选 ${selected.length} / ${cat.activeItems.length}`,
                    h('span', { style: { marginLeft: '10px' } },
                      h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(rosterBusy), onClick: (event) => { event.preventDefault(); setRosterKind(cat.kind, cat.activeItems.map((item) => item.id)); } }, '全选本类'), ' ',
                      h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(rosterBusy), onClick: (event) => { event.preventDefault(); setRosterKind(cat.kind, []); } }, '清空本类'),
                    ),
                  ),
                  h('div', { className: 'bd-roster-items', style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(260px,1fr))', gap: '6px', marginTop: '8px' } },
                    cat.activeItems.map((item) => {
                      const label = (item.payload && (item.payload.name || item.payload.projectName || item.payload.invoiceNo || item.payload.certName)) || item.recordKey;
                      return h('label', { key: item.id, style: { display: 'flex', gap: '6px', alignItems: 'flex-start', fontSize: '13px', lineHeight: 1.4 } },
                        h('input', { type: 'checkbox', checked: selected.includes(item.id), disabled: Boolean(rosterBusy), onChange: () => toggleRosterItem(cat.kind, item.id) }),
                        h('span', null, h('strong', null, label), item.isGlobal ? h(Badge, { tone: 'violet' }, '全局共享') : null, h('br'), h('span', { className: 'bd-muted-text' }, item.recordKey !== label ? item.recordKey : '')),
                      );
                    }),
                  ),
                );
              }),
              h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '10px', alignItems: 'center', marginTop: '10px' } },
                h('input', { className: 'bd-input', style: { maxWidth: '260px' }, placeholder: '确认人姓名（确认时必填）', value: rosterActor, disabled: Boolean(rosterBusy), onChange: (event) => setRosterActor(event.target.value) }),
                h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(rosterBusy), onClick: () => saveRoster(false) }, rosterBusy === 'save' ? '保存中…' : '保存名单草稿'),
                h(Btn, { kind: 'primary', onClick: () => saveRoster(true), busy: rosterBusy === 'confirm', disabled: Boolean(rosterBusy) || !rosterSelectedCount }, '确认写作名单'),
                h('span', { className: 'bd-muted-text' }, '确认只代表人工选定本轮引用范围；系统不会把选择视为真实性、有效期或履约证明。'),
              ),
            ),
        ),
        h('div', { className: 'bd-writing-layout' },
          h('aside', { className: 'bd-section-side' },
            h('div', { className: 'bd-section-side-head' },
              h('div', null, h('strong', null, '目录树'), h('span', { className: 'bd-muted-text' }, `  ${leaves.length} 个末级章节`)),
              h('div', { className: 'bd-segmented bd-segmented-sm' },
                [['all', '全部'], ['todo', '未采纳'], ['adopted', '已采纳']].map(([value, label]) => h('button', {
                  key: value, type: 'button', className: 'bd-seg-btn' + (filter === value ? ' bd-seg-active' : ''),
                  onClick: () => setFilter(value),
                }, label)),
              ),
              h('input', { className: 'bd-input bd-side-search', placeholder: '搜索章节编号或标题…', value: search, onChange: (event) => setSearch(event.target.value) }),
              h('div', { className: 'bd-side-keyhint' }, '选中章节后可用键盘 ↑ / ↓ 切换查看'),
            ),
            h('div', { className: 'bd-section-list' },
              h(OutlineReadOnlyTree, {
                items: outline.items, visibleIds: filteredLeaves.map((item) => item.id), selectedId,
                onSelect: (item) => { if (item.id !== selectedId) setSelectedId(item.id); },
                emptyText: search ? '没有匹配的章节' : filter === 'adopted' ? '还没有已采纳的章节' : '所有章节都已采纳',
                meta: (item) => h('span', { className: 'bd-tree-leaf-status' },
                  h('span', { className: 'bd-tree-leaf-note' }, item.requirement_id ? '底册条款' : '通用章节'),
                  Number(item.accepted_version) > 0 ? h(Badge, { tone: 'teal' }, '已采纳第 ' + item.accepted_version + ' 稿') : h(Badge, { tone: 'neutral' }, '待采纳'),
                  activeJob && item.id === selectedId ? h('span', { className: 'bd-live-dot' }, '处理中') : null,
                ),
              }),
            ),
          ),
          h('main', { className: 'bd-writing-main' },
            h('section', { className: 'bd-card bd-editor-card' },
              h('div', { className: 'bd-editor-head' },
                h('div', null, h('div', { className: 'bd-breadcrumb' }, ancestors.length ? ancestors.map((ancestor) => `${ancestor.code || ''} ${ancestor.title || ''}`).join(' / ') : '章节'),
                  h('h3', null, `${section?.code || ''} ${section?.title || ''}`),
                  h('div', { className: 'bd-editor-tags' },
                    requirement ? h(Badge, { tone: 'blue' }, '底册 ' + (requirement.code || '#' + requirement.id)) : h(Badge, { tone: 'neutral' }, '通用章节'),
                    acceptedVersion ? h(Badge, { tone: 'teal' }, '当前采纳第 ' + acceptedVersion + ' 稿') : h(Badge, { tone: 'amber' }, '尚无已采纳正文'),
                  activeJob ? h(Badge, { tone: 'amber' }, '后台生成中') : null,
                  ),
                ),
                h('div', { className: 'bd-editor-actions' },
                  acceptedVersion ? h(Btn, { onClick: unadoptSection, busy: busy === 'unadopt', disabled: Boolean(activeJob) || Boolean(busy), title: activeJob ? '后台任务运行期间请稍候' : '否决本节已采纳版本，撤回签认并禁止旧稿再次批量采纳' }, '否决本章') : null,
                  h(Btn, { onClick: () => setRegenOpen(true), disabled: Boolean(activeJob) || !modelReady, title: !modelReady ? '请先在项目设置选择模型' : activeJob ? '已有任务执行中' : '' }, acceptedVersion ? '重写本章' : '生成候选'),
                ),
              ),
              requirement ? h('details', { className: 'bd-requirement-brief' },
                h('summary', null, '本章对应的底册要求 · ' + (CATEGORY_LABEL[requirement.category] || requirement.category)),
                h('p', null, requirement.title),
                requirement.body ? h('blockquote', null, requirement.body) : null,
                requirement.source_quote ? h('small', null, `来源：${requirement.original_name || '采购文件'}${requirement.page_no ? ' · 第' + requirement.page_no + '页' : ''}${requirement.clause_no ? ' · ' + requirement.clause_no : ''}`) : null,
              ) : null,
              h('details', { className: 'bd-prompt-box', open: true },
                h('summary', { className: 'bd-prompt-summary' },
                  h('div', null, h('strong', null, '本章写作提示词'), h('span', { className: 'bd-muted-text' }, ' 保存后成为后续重写本章或整篇重写的真实指令，并记录提示词指纹。')),
                  h('div', { className: 'bd-prompt-badges' },
                    promptInfo ? h(Badge, { tone: promptInfo.custom ? 'blue' : 'neutral' }, promptInfo.custom ? '自定义 · 已保存' : '系统默认') : null,
                    promptDirty ? h(Badge, { tone: 'amber' }, '有未保存修改') : null,
                  ),
                ),
                h('div', { className: 'bd-prompt-body' },
                  promptLoading && !promptInfo ? h(Loading, { label: '正在读取本章写作提示词…' })
                    : promptInfo ? h('div', null,
                      h('textarea', {
                        className: 'bd-input bd-textarea bd-prompt-textarea', rows: 8, spellCheck: false,
                        value: promptText, maxLength: promptInfo.maxChars || 12000, disabled: Boolean(promptBusy),
                        placeholder: '本章写作逻辑与限制…可使用 @素材[名称]、@模板[文件名]、@证据[记录名]、@影像[来源名] 明确引用材料。',
                        onChange: (event) => setPromptText(event.target.value),
                      }),
                      h('div', { className: 'bd-prompt-meta' },
                        h('span', null, `${promptText.length} / ${promptInfo.maxChars || 12000} 字符`),
                        h('span', null, promptInfo.updatedAt ? `上次保存 ${formatTime(promptInfo.updatedAt)}` : '当前显示系统默认提示词，尚未写入自定义配置'),
                        promptDirty ? h('span', { className: 'bd-prompt-dirty' }, '修改尚未保存：保存后只影响之后发起的生成任务') : null,
                      ),
                      promptInfo.directoryLinks && promptInfo.directoryLinks.length ? h('div', { className: 'bd-prompt-directory' },
                        h('div', { className: 'bd-prompt-directory-head' },
                          h('strong', null, '目录关联资料（自动追加，只读）'),
                          h('span', { className: 'bd-muted-text' }, '在“计划与目录”中，为二级 / 三级目录关联参考模板与素材。'),
                        ),
                        h('div', { className: 'bd-prompt-directory-links' }, promptInfo.directoryLinks.map((link) => h('span', {
                          key: String(link.id || '') + ':' + link.resourceKind + ':' + link.resourceId, className: 'bd-prompt-ref', title: link.usable ? '已关联并在生成时参考' : (link.note || '关联资料当前不可用'),
                        }, h(Badge, { tone: link.usable ? 'teal' : 'red' }, link.categoryLabel || (link.resourceKind === 'template' ? '模板' : '素材')), link.name || ('#' + link.resourceId), link.usable ? null : ' · 不可用'))),
                        promptInfo.directoryBlock ? h('pre', { className: 'bd-prompt-directory-block' }, promptInfo.directoryBlock) : null,
                      ) : h('p', { className: 'bd-muted-text bd-prompt-hint' }, '本章尚未继承目录关联资料；可在“计划与目录”为二级 / 三级目录关联模板或素材。'),
                      currentPromptRefs.length ? h('div', { className: 'bd-prompt-refs' },
                        h('strong', null, '已保存版本的引用检查'),
                        currentPromptRefs.map((item) => h('span', {
                          key: item.key || (item.category + ':' + item.name), className: 'bd-prompt-ref',
                          title: item.note || (item.exists ? '材料已存在' : '提示词引用了不存在的材料'),
                        },
                          h(Badge, { tone: item.exists ? (item.usable ? 'teal' : 'amber') : 'red' }, item.exists ? (item.usable ? '可用' : '失效/停用') : '缺失'),
                          `${item.categoryLabel || '材料'} · ${item.name}`,
                        )),
                      ) : h('p', { className: 'bd-muted-text bd-prompt-hint' }, promptDirty ? '保存后将按新提示词重新检查引用。' : '当前提示词未显式引用材料；可在逻辑中写 @素材[名称] 等引用标记。'),
                      h('div', { className: 'bd-prompt-actions' },
                        h(Btn, {
                          onClick: restoreDefaultPrompt, disabled: !promptInfo.custom || Boolean(activeJob) || Boolean(promptBusy),
                          busy: promptBusy === 'resetPrompt', title: activeJob ? '任务运行期间不能修改提示词配置' : '删除本章自定义提示词，恢复系统默认版本',
                        }, '恢复默认提示词'),
                        h(Btn, {
                          kind: 'primary', onClick: savePrompt, disabled: !promptDirty || Boolean(activeJob) || Boolean(promptBusy),
                          busy: promptBusy === 'save', title: activeJob ? '任务运行期间不能保存提示词，请等待或取消当前任务' : !promptDirty ? '当前没有未保存修改' : '保存后用于后续生成任务',
                        }, promptInfo.custom ? '保存本章提示词' : '保存为自定义提示词'),
                      ),
                    ) : h('div', { className: 'bd-muted-text' }, '正在读取本章提示词…'),
                ),
              ),
              h('div', { className: 'bd-candidate-bar' },
                h('div', { className: 'bd-candidate-tabs' },
                  visibleCandidates.length === 0 ? h('span', { className: 'bd-muted-text' }, '还没有候选稿') : visibleCandidates.map((item) => h('button', {
                    key: item.id, type: 'button', className: 'bd-cand-chip' + (item.id === activeCandId ? ' bd-cand-chip-active' : ''),
                    onClick: () => chooseCandidate(item),
                  }, `第 ${item.version} 稿`, item.status === 'adopted' ? h('i', { className: 'bd-chip-mark' }, '已采纳') : item.status === 'superseded' ? h('i', { className: 'bd-chip-mark bd-chip-mark-muted' }, '历史') : null)),
                ),
                selectedCandidate ? h('div', { className: 'bd-candidate-meta' },
                  h('span', null, `${(draft || '').replace(/\s/g, '').length} 字`),
                  h('span', null, selectedCandidate.updated_at ? formatTime(selectedCandidate.updated_at) : ''),
                  selectedCandidate.status === 'adopted' && Number(selectedCandidate.version) === acceptedVersion ? h(Badge, { tone: 'teal' }, '当前采纳版本') : selectedCandidate.status === 'adopted' ? h(Badge, { tone: 'neutral' }, '曾被采纳，现已更新') : h(Badge, { tone: 'amber' }, '候选 · 尚未采纳'),
                ) : null,
              ),
              h('div', { className: 'bd-editor-area' },
                candLoading && !selectedCandidate ? h(Loading, { label: '正在读取候选正文…' })
                  : !selectedCandidate ? h('div', { className: 'bd-editor-empty' }, h(Empty, {
                    title: acceptedVersion ? '已有采纳版本，但候选记录未找到' : '这一章还没有候选正文',
                    text: modelReady ? '生成候选后，请核对内容、引用与校验结果，再由你决定是否采纳。' : '请先在项目设置中确认已选择宿主平台已配置的模型。',
                  }, acceptedVersion ? h('div', { className: 'bd-accepted-preview' }, h('pre', null, section?.accepted_content || '请刷新查看当前正文')) : null))
                  : h('div', { className: 'bd-rich-editor' },
                    h('div', { className: 'bd-rich-editor-bar' },
                      h('span', null, richPreview ? '富文本预览（标题、段落、列表、粗体、表格见排版）' : '原文编辑（Markdown 文本）'),
                      h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => setRichPreview((value) => !value) }, richPreview ? '编辑原文' : '返回富文本预览'),
                    ),
                    richPreview
                      ? (draft.trim()
                        ? h('div', { className: 'bd-draft-rich', dangerouslySetInnerHTML: { __html: renderDraftHtml(draft) } })
                        : h('div', { className: 'bd-editor-empty' }, '候选正文为空。请切换到“编辑原文”填写，或重新生成候选。'))
                      : h('textarea', {
                        className: 'bd-editor-textarea', value: draft, spellCheck: false,
                        placeholder: '候选正文为空，可重新生成或在此写入后再采纳',
                        onChange: (event) => setDraft(event.target.value),
                      }),
                  ),
                selectedCandidate ? h('div', { className: 'bd-editor-foot' },
                  h('div', { className: 'bd-edit-state' },
                    dirty ? h(Badge, { tone: 'amber' }, '有未采纳修改') : h('span', { className: 'bd-muted-text' }, selectedCandidate.source === 'human' ? '人工修订版本' : `由 ${selectedCandidate.source === 'ai' ? '模型' : '系统'} 生成`),
                    dirty ? h('button', { type: 'button', className: 'bd-link-btn', onClick: () => setDraft(selectedCandidate.content || '') }, '放弃修改，恢复本候选原文') : null,
                  ),
                  h('div', { className: 'bd-editor-buttons' },
                    selectedCandidate.status === 'adopted' && Number(selectedCandidate.version) !== acceptedVersion ? h('span', { className: 'bd-muted-text' }, '旧采纳版本；采纳它可回退') : null,
                    h(Btn, { onClick: () => reject(selectedCandidate), disabled: Boolean(busy) || !selectedCandidate || selectedCandidate.status === 'adopted' }, '不采用'),
                    h(Btn, { kind: 'primary', onClick: adopt, busy: busy === 'adopt', disabled: Boolean(busy) || !selectedCandidate || !draft.trim() || currentAccepted }, currentAccepted ? '已是当前采纳版本' : dirty ? '采纳修改并另存新版本' : '采纳为本章正文'),
                  ),
                ) : null,
              ),
              selectedCandidate && selectedCandidate.validation ? h('div', { className: 'bd-validation-line' },
                h('strong', null, '机检记录'),
                h('span', null, `结构/引用问题 ${selectedCandidate.validation.issues?.length || 0} 项`),
                h('span', null, `提示 ${selectedCandidate.validation.warnings?.length || 0} 项`),
                h('span', { className: 'bd-muted-text' }, '校验不阻断人工修订采纳，但会保留问题记录。'),
              ) : null,
            ),
            h('section', { className: 'bd-card bd-candidate-note' },
              h('div', null, h('strong', null, '版本规则'), h('p', null, '生成只追加候选；采纳才改变“当前正文”。重写时把已采纳版本和修改意见交给下一轮，不回写旧稿。')),
              h('div', null, h('strong', null, '人工负责'), h('p', null, '核对事实、承诺、引用与数字。系统校验是辅助，不替代投标评审人的判断。')),
            ),
          ),
        ),
        regenOpen ? h('div', { className: 'bd-modal-layer', onMouseDown: (event) => { if (event.target === event.currentTarget) setRegenOpen(false); } },
          h('div', { className: 'bd-modal bd-modal-md', role: 'dialog', 'aria-modal': 'true' },
            h('div', { className: 'bd-modal-head' }, h('div', null, h('h3', null, acceptedVersion ? '重写本章' : '生成章节候选'), h('p', null, '只读取本章任务上下文，不把整份文件或整篇标书发给模型。')), h('button', { className: 'bd-icon-btn', type: 'button', onClick: () => setRegenOpen(false) }, '✕')),
            h('div', { className: 'bd-modal-body' },
              h(Notice, { tone: 'teal' }, acceptedVersion ? `当前已采纳的第 ${acceptedVersion} 稿保持不变。重写完成后会新增一个候选版本，只有你点击“采纳”才会替换当前正文。` : '这是本章第一个候选。它不会自动成为已采纳正文。'),
              h('label', { className: 'bd-form-label' }, '给本轮写作的修改意见（可选）'),
              h('textarea', { className: 'bd-input bd-textarea', rows: 4, maxLength: 4000, placeholder: '例如：补强季度恢复演练的次数承诺；压缩空泛表述；不得承诺技术规范书没有要求的交付物…', value: instruction, onChange: (event) => setInstruction(event.target.value) }),
              h('div', { className: 'bd-form-hint' }, '不要在这里填供应商名称、品牌或其他本轮允许范围外的信息。'),
            ),
            h('div', { className: 'bd-modal-foot' }, h(Btn, { onClick: () => setRegenOpen(false) }, '取消'), h(Btn, { kind: 'primary', onClick: generate, busy: busy === 'generate', disabled: Boolean(busy) || !modelReady }, acceptedVersion ? '确认重写（不覆盖已采纳稿）' : '生成候选')),
          )) : null,
        resetOpen ? h('div', { className: 'bd-modal-layer', onMouseDown: (event) => { if (event.target === event.currentTarget && !resetBusy) setResetOpen(false); } },
          h('div', { className: 'bd-modal bd-modal-md', role: 'dialog', 'aria-modal': 'true' },
            h('div', { className: 'bd-modal-head' }, h('div', null, h('h3', null, '全部否决并重新开始本轮'), h('p', null, '这不是只驳回某一章，而是把本项目当前全部应答章节退回重写起点。')), h('button', { className: 'bd-icon-btn', type: 'button', disabled: resetBusy, onClick: () => setResetOpen(false) }, '✕')),
            h('div', { className: 'bd-modal-body' },
              h(Notice, { tone: 'amber' }, `将否决全部 ${leaves.length} 个末级章节的全部候选（含当前已采纳的 ${acceptedCount} 节），清空当前采纳正文并撤销有效签认。旧候选、检查、签认和导出记录仍留在历史中，不会删除旧文件；之后必须在新的检查与签认轮次重新完成检查、签认和候选导出。`),
              h('label', { className: 'bd-reset-check' },
                h('input', { type: 'checkbox', checked: resetRegenerate, disabled: resetBusy || Boolean(activeJob) || !modelReady, onChange: (event) => {
                  setResetRegenerate(event.target.checked);
                  try { window.sessionStorage.setItem('bid-doc:reset-regenerate:' + project.id, event.target.checked ? '1' : '0'); } catch (error) { /* private mode */ }
                } }),
                h('span', null, `确认后立即在后台重新生成全部 ${leaves.length} 个末级章节`),
              ),
              !modelReady ? h(Notice, { tone: 'warn' }, '当前项目缺少可用的写作模型。仅否决会清空本轮采纳内容，重新生成前请在项目设置中选择模型。') : null,
              resetRegenerate ? h('div', null,
                h('label', { className: 'bd-form-label' }, '本轮全局重写要求（可选，会与各章节提示词一起生效）'),
                h('textarea', { className: 'bd-input bd-textarea', rows: 4, maxLength: 4000, disabled: resetBusy, placeholder: '例如：本轮全部章节严格按模板逐项响应，不使用“待补充”，引用素材时必须写到可核对的文件与原句；涉及事实数据不得推造…', value: resetInstruction, onChange: (event) => setResetInstruction(event.target.value) }),
                h('div', { className: 'bd-form-hint' }, `任务入队后可在本页离开，后台继续执行。每个新候选都会记录实际使用的提示词版本；不会覆盖或删除上一轮的最后导出文件。`),
              ) : h('p', { className: 'bd-form-hint' }, '只清空当前轮，不自动调用模型。你可以先逐章修改并保存提示词，再在准备好后手动重新生成全部章节。'),
            ),
            h('div', { className: 'bd-modal-foot' },
              h(Btn, { onClick: () => setResetOpen(false), disabled: resetBusy }, '取消'),
              h(Btn, { kind: 'danger', className: 'bd-reset-confirm', onClick: rejectAndRewrite, busy: resetBusy, disabled: resetBusy || Boolean(activeJob) || (resetRegenerate && !modelReady) }, resetRegenerate ? '否决全部并立即重写' : '仅否决全部当前轮'),
            ),
          )) : null,
      );
    }

    function CheckTab({ project, refreshSide, refreshToken, notify, setTab }) {
      const [data, setData] = useState(null);
      const [signoffs, setSignoffs] = useState([]);
      const [freshProject, setFreshProject] = useState(project);
      const [loading, setLoading] = useState(true);
      const [busy, setBusy] = useState('');
      const [reviewer, setReviewer] = useState(() => {
        try { return window.localStorage.getItem('bd-reviewer') || ''; } catch { return ''; }
      });
      const [reviewNote, setReviewNote] = useState('');
      const [signMode, setSignMode] = useState('self_review');
      const [attest, setAttest] = useState(false);
      const [policyData, setPolicyData] = useState(null);
      const [policyText, setPolicyText] = useState('');
      const [policyNote, setPolicyNote] = useState('');
      const [policyTemplates, setPolicyTemplates] = useState([]);
      const [selectedPolicyTemplate, setSelectedPolicyTemplate] = useState('');
      const [templateEditor, setTemplateEditor] = useState(null);
      const [policyManagerOpen, setPolicyManagerOpen] = useState(false);
      const [outlineItems, setOutlineItems] = useState([]);
      const policyTouched = useRef(false);
      const [ackSelection, setAckSelection] = useState([]);
      const [reloadedAt, setReloadedAt] = useState(null);
      const mounted = useRef(true);
      useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

      const load = useCallback(async (refresh = false, quiet = false) => {
        if (!quiet) setLoading(true);
        try {
          const suffix = refresh ? '?refresh=1' : '';
          const [checkData, signoffData, projectData, savedPolicy, outlineData, templateData] = await Promise.all([
            api('/projects/' + project.id + '/checks' + suffix),
            api('/projects/' + project.id + '/signoffs'),
            api('/projects/' + project.id),
            api('/projects/' + project.id + '/policy'),
            api('/projects/' + project.id + '/outline?summary=1'),
            api('/projects/' + project.id + '/policy-templates'),
          ]);
          if (!mounted.current) return;
          setData(checkData);
          setSignoffs(Array.isArray(signoffData.items) ? signoffData.items : []);
          setFreshProject(projectData);
          setPolicyData(savedPolicy);
          setOutlineItems(Array.isArray(outlineData.items) ? outlineData.items : []);
          const loadedTemplates = Array.isArray(templateData.items) ? templateData.items : [];
          setPolicyTemplates(loadedTemplates);
          setSelectedPolicyTemplate((previous) => loadedTemplates.some((item) => String(item.id) === String(previous))
            ? previous
            : (loadedTemplates.find((item) => item.enabled) ? String(loadedTemplates.find((item) => item.enabled).id) : ''));
          if (!policyTouched.current) {
            const loadedPolicy = savedPolicy.policy || {};
            const hasRules = Object.keys(loadedPolicy).some((key) => key !== 'version');
            setPolicyText(JSON.stringify(savedPolicy.configured && hasRules ? loadedPolicy : REVIEW_POLICY_TEMPLATE, null, 2));
            setPolicyNote(savedPolicy.sourceNote || '');
          }
          setReloadedAt(new Date());
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
        finally { if (mounted.current && !quiet) setLoading(false); }
      }, [project.id, notify]);

      useEffect(() => { load(false); }, [load, refreshToken]);
      useEffect(() => {
        if (!data || !data.run) return;
        const openKeys = new Set((data.run.issues || [])
          .filter((item) => item.severity !== 'blocker' && item.status !== 'acknowledged')
          .map((item) => item.key));
        setAckSelection((previous) => previous.filter((key) => openKeys.has(key)));
      }, [data && data.run ? data.run.id : null]);

      const updateReviewer = (value) => {
        setReviewer(value);
        try { window.localStorage.setItem('bd-reviewer', value); } catch { /* storage unavailable */ }
      };
      const run = data && data.run ? data.run : null;
      const currentSignoff = data ? data.currentSignoff : null;
      const issues = run ? run.issues || [] : [];
      const blockers = issues.filter((item) => item.severity === 'blocker');
      const cautions = issues.filter((item) => item.severity === 'confirm');
      const warnings = issues.filter((item) => item.severity === 'warning');
      const openCautions = cautions.filter((item) => item.status !== 'acknowledged');
      const openWarnings = warnings.filter((item) => item.status !== 'acknowledged');
      const confirmable = cautions.concat(warnings).filter((item) => item.status !== 'acknowledged');
      const confirmableKeys = confirmable.map((item) => item.key);
      const selectedSet = new Set(ackSelection);
      const selectedCount = confirmable.filter((item) => selectedSet.has(item.key)).length;
      const allSelected = confirmable.length > 0 && selectedCount === confirmable.length;
      const metrics = run ? run.metrics || {} : {};
      const ruleResults = Array.isArray(metrics.ruleResults) ? metrics.ruleResults : [];
      const ruleCount = (status) => ruleResults.filter((item) => item.status === status).length;
      const ruleStatusLabel = { pass: '自动通过', fail: '未通过', needs_human: '待人工', not_applicable: '不适用', error: '未执行' };
      const ruleStatusTone = { pass: 'teal', fail: 'red', needs_human: 'amber', not_applicable: 'neutral', error: 'neutral' };
      const ready = Boolean(run && run.blockerCount === 0 && openCautions.length === 0);
      const reviewerReady = reviewer.trim().length >= 2;
      const hasOldSignoff = signoffs.some((item) => !item.revokedAt) && !currentSignoff;
      const shortHash = (value) => String(value || '').slice(0, 18) + (String(value || '').length > 18 ? '…' : '');
      const severityLabel = { blocker: '阻断', confirm: '需人工确认', warning: '提醒' };

      const acknowledge = async (issue) => {
        if (!reviewerReady) { notify('请先填写确认人姓名（至少 2 个字符）', 'error'); return; }
        setBusy('ack:' + issue.key);
        try {
          const result = await api('/check-runs/' + run.id + '/issues/' + encodeURIComponent(issue.key) + '/acknowledge', {
            method: 'POST', body: { actor: reviewer.trim(), note: reviewNote },
          });
          if (mounted.current) setData((previous) => ({ ...previous, run: result.run }));
          notify('已记录人工确认；该记录只说明已复核，不改变机检事实或正文。');
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const toggleAckSelection = (key) => {
        setAckSelection((previous) => previous.includes(key) ? previous.filter((item) => item !== key) : previous.concat(key));
      };
      const toggleAllAckSelection = () => {
        setAckSelection(allSelected ? [] : confirmableKeys);
      };
      const acknowledgeIssues = async (keys = null) => {
        if (!reviewerReady) { notify('请先填写确认人姓名（至少 2 个字符）', 'error'); return; }
        if (!run) return;
        const targets = keys === null ? confirmableKeys : confirmableKeys.filter((key) => keys.includes(key));
        if (!targets.length) { notify('当前没有勾选或待确认的非阻断问题', 'error'); return; }
        if (keys === null && !window.confirm(`确定一次性确认全部 ${targets.length} 项需人工判断与提醒吗？\n\n系统会逐项记录确认人、时间和说明，不改变机检事实或正文。`)) return;
        setBusy(keys === null ? 'ack:all' : 'ack:selected');
        try {
          const result = await api('/check-runs/' + run.id + '/acknowledge', {
            method: 'POST',
            body: { keys, actor: reviewer.trim(), note: reviewNote },
          });
          if (mounted.current) {
            setData((previous) => ({ ...previous, run: result.run }));
            setAckSelection((previous) => previous.filter((key) => !targets.includes(key)));
          }
          notify(`已登记 ${targets.length} 项人工确认；每项均留痕，不改变机检事实或正文。`);
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const signOff = async () => {
        if (!ready) { notify(openCautions.length ? '仍有需人工确认项，请逐项确认后再签认' : '当前仍有阻断项，不能签认', 'error'); return; }
        if (!reviewerReady) { notify('请填写签认人姓名（至少 2 个字符）', 'error'); return; }
        if (!attest) { notify('请先勾选并确认签认声明', 'error'); return; }
        setBusy('sign');
        try {
          const created = await api('/projects/' + project.id + '/signoffs', {
            method: 'POST',
            body: { signer: reviewer.trim(), mode: signMode, attest: true, note: reviewNote.trim() },
          });
          notify('已记录对当前检查指纹的签认；这是系统签认，不是电子签章。');
          setAttest(false);
          if (mounted.current) {
            setData((previous) => ({ ...previous, currentSignoff: created }));
            setSignoffs((previous) => [created].concat(previous.filter((item) => item.id !== created.id)));
          }
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const revoke = async (signoff) => {
        if (!window.confirm('撤回这条签认记录？记录会保留为已撤回，但不再允许导出签认候选稿。')) return;
        setBusy('revoke');
        try {
          await api('/signoffs/' + signoff.id + '/revoke', { method: 'POST' });
          notify('签认记录已撤回；历史记录保留。');
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const saveReviewPolicy = async () => {
        let parsed;
        try { parsed = JSON.parse(policyText || '{}'); }
        catch (error) { notify('策略配置格式不正确，请检查括号、引号和逗号。', 'error'); return; }
        if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
          notify('策略配置必须是一个结构化对象。', 'error'); return;
        }
        setBusy('policy');
        try {
          const saved = await api('/projects/' + project.id + '/policy', {
            method: 'PATCH',
            body: { policy: parsed, sourceNote: policyNote.trim(), updatedBy: reviewer.trim() || '项目复核人' },
          });
          policyTouched.current = false;
          setPolicyData(saved);
          setPolicyText(JSON.stringify(saved.policy || {}, null, 2));
          setPolicyNote(saved.sourceNote || '');
          notify('项目评审策略已保存；重新检查后以新规则指纹计算。', 'success');
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const parsePolicyJson = (text, label) => {
        let parsed;
        try { parsed = JSON.parse(text || '{}'); }
        catch (error) { notify(label + '的格式不正确，请检查括号、引号和逗号。', 'error'); return null; }
        if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
          notify(label + '必须是一个结构化对象。', 'error'); return null;
        }
        return parsed;
      };
      const selectedPolicy = policyTemplates.find((item) => String(item.id) === String(selectedPolicyTemplate));
      const applyPolicyTemplate = async () => {
        if (!selectedPolicy) { notify('请先选择一份策略模板', 'error'); return; }
        if (!selectedPolicy.enabled) { notify('该模板已停用，请先启用后再应用', 'error'); return; }
        if ((policyData && policyData.configured) && !window.confirm('应用模板「' + selectedPolicy.name + '」会替换本项目当前评审策略快照，现有签认可能失效。是否继续？')) return;
        setBusy('policy-template-apply');
        try {
          const saved = await api('/projects/' + project.id + '/policy-templates/' + selectedPolicy.id + '/apply', {
            method: 'POST', body: { updatedBy: reviewer.trim() || '项目复核人' },
          });
          policyTouched.current = false;
          setPolicyData(saved);
          setPolicyText(JSON.stringify(saved.policy || {}, null, 2));
          setPolicyNote(saved.sourceNote || '');
          notify('已应用模板「' + selectedPolicy.name + '」；请按本项目采购文件复核阈值、名单和依据，保存后重新检查。', 'success');
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const openNewPolicyTemplate = () => {
        setTemplateEditor({
          id: null, name: '', description: '', sourceNote: policyNote,
          scope: 'project', enabled: true,
          policyText: policyText || JSON.stringify(REVIEW_POLICY_TEMPLATE, null, 2),
        });
      };
      const openEditPolicyTemplate = (item) => {
        setTemplateEditor({
          id: item.id, name: item.name, description: item.description,
          sourceNote: item.sourceNote, scope: item.scope,
          enabled: item.enabled, policyText: JSON.stringify(item.policy || {}, null, 2),
        });
      };
      const savePolicyTemplate = async () => {
        if (!templateEditor) return;
        const name = String(templateEditor.name || '').trim();
        if (!name) { notify('请填写模板名称', 'error'); return; }
        const parsed = parsePolicyJson(templateEditor.policyText, '模板策略配置');
        if (!parsed) return;
        setBusy('policy-template-save');
        try {
          const payload = {
            name, description: templateEditor.description || '', sourceNote: templateEditor.sourceNote || '',
            policy: parsed, scope: templateEditor.scope, enabled: Boolean(templateEditor.enabled),
          };
          const saved = templateEditor.id
            ? await api('/projects/' + project.id + '/policy-templates/' + templateEditor.id, { method: 'PATCH', body: payload })
            : await api('/projects/' + project.id + '/policy-templates', { method: 'POST', body: payload });
          setSelectedPolicyTemplate(String(saved.id));
          setPolicyManagerOpen(true);
          setTemplateEditor(null);
          notify('策略模板已保存；模板内容与已应用到项目的策略快照相互独立。', 'success');
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const togglePolicyTemplate = async (item) => {
        setBusy('policy-template-toggle-' + item.id);
        try {
          await api('/projects/' + project.id + '/policy-templates/' + item.id, { method: 'PATCH', body: { enabled: !item.enabled } });
          notify(item.enabled ? '模板已停用，不会再被应用；已保存的项目策略不受影响。' : '模板已启用，可以应用到项目。', 'success');
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const deletePolicyTemplate = async (item) => {
        if (!window.confirm('删除策略模板「' + item.name + '」？已应用到项目的策略快照不会回滚。')) return;
        setBusy('policy-template-delete-' + item.id);
        try {
          await api('/projects/' + project.id + '/policy-templates/' + item.id, { method: 'DELETE' });
          if (String(selectedPolicyTemplate) === String(item.id)) setSelectedPolicyTemplate('');
          if (templateEditor && String(templateEditor.id) === String(item.id)) setTemplateEditor(null);
          notify('策略模板已删除；项目当前策略和历史检查记录保留。', 'success');
          await load(false, true);
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };
      const revealPolicyEditor = () => {
        const details = document.getElementById('bd-policy-details');
        if (details) details.open = true;
        if (details && details.scrollIntoView) details.scrollIntoView({ block: 'nearest' });
      };
      const ruleGuide = (rule) => {
        if (rule.status === 'pass') return { text: '已按当前规则自动检查通过；如改动正文、目录或来源，请重新检查。', action: '', tab: '' };
        if (rule.status === 'fail') {
          return { text: '按定位项修改后可重新检查；涉及目录/结构去“计划与目录”，涉及正文/应答去“写作与采纳”，涉及来源或证据去“素材与证据”。', action: '去修正并复查', tab: (rule.id === 'G1' || rule.id === 'G12' || rule.id === 'G25') ? 'outline' : 'writing' };
        }
        if (rule.status === 'needs_human') {
          const editable = ['G5', 'G6', 'G14', 'G17', 'G19', 'G20', 'G23', 'G24', 'G26', 'G29', 'G31', 'G32', 'G33', 'G34', 'G35'].includes(rule.id);
          if (editable) return { text: '这是人工判断或可配置项。请按本项目采购文件核对阈值、评分要素、词表并补全依据；修改后重新检查，未配置前系统不会算通过。', action: '编辑项目策略', policy: true };
          if (['G13', 'G18', 'G22'].includes(rule.id)) return { text: '请到“素材与证据”核对证照/业绩/人员等影像材料及纳入导出的范围，再由复核人确认；系统只清点不认证真实性。', action: '去素材与证据', tab: 'materials' };
          if (rule.id === 'G4') return { text: '暗标身份词与允许保留的附件按规则处理；签章、平台上传、扫描件上的可视标志仍须人工复核。', action: '去预览与交付', tab: 'delivery' };
          return { text: '需要人工判断，不属于自动通过。请在“写作与采纳”逐项复核相关章节并留存确认说明。', action: '去人工复核', tab: 'writing' };
        }
        if (rule.status === 'error') return { text: '本轮未执行或缺少判定条件，不能视为通过。请补充对应资料或重新检查；仍无法执行的保留为人工复核项。', action: '补充后重新检查', recheck: true };
        return { text: '规则不适用于本项目；无需操作。', action: '' };
      };

      const goIssue = (issue) => { setTab(issue.tab || 'writing'); if (refreshSide) refreshSide(); };
      const issueCard = (issue, index) => {
        const acknowledged = issue.status === 'acknowledged';
        const canAck = issue.severity !== 'blocker' && !acknowledged;
        const tone = issue.severity === 'blocker' ? 'red' : issue.severity === 'confirm' ? 'amber' : 'neutral';
        return h('article', { key: issue.key, className: 'bd-issue-card bd-issue-' + issue.severity },
          h('div', { className: 'bd-issue-no' }, issue.severity === 'blocker' ? '!' : String(index + 1).padStart(2, '0')),
          h('div', { className: 'bd-issue-body' },
            h('div', { className: 'bd-issue-title-row' },
              h('h4', null, issue.title),
              h(Badge, { tone: acknowledged ? 'teal' : tone }, acknowledged ? '已人工确认' : severityLabel[issue.severity] || '需人工判断'),
              issue.location ? h('code', null, issue.location) : null,
            ),
            h('p', null, issue.detail),
            issue.evidence ? h('pre', { className: 'bd-evidence' }, issue.evidence) : null,
            h('div', { className: 'bd-issue-meta' },
              h('div', { className: 'bd-issue-tags' }, h('code', null, issueCodeLabel(issue.code)), issue.status === 'acknowledged' ? h('span', null, '已留痕') : null),
              h('div', { className: 'bd-issue-actions' },
                canAck ? h('label', { className: 'bd-link-btn', style: { display: 'inline-flex', alignItems: 'center', gap: '5px', cursor: 'pointer' } },
                  h('input', { type: 'checkbox', checked: selectedSet.has(issue.key), onChange: () => toggleAckSelection(issue.key), disabled: Boolean(busy) }),
                  '选择确认',
                ) : null,
                canAck ? h(Btn, {
                  kind: 'ghost', busy: busy === 'ack:' + issue.key, disabled: !reviewerReady || Boolean(busy),
                  title: reviewerReady ? '以当前确认人身份登记人工确认' : '请先填写确认人姓名',
                  onClick: () => acknowledge(issue),
                }, '登记人工确认') : null,
                h('button', { type: 'button', className: 'bd-link-btn', onClick: () => goIssue(issue) }, (issue.action || '前往处理') + ' →'),
              ),
            ),
          ),
        );
      };

      return h('div', { className: 'bd-page' },
        h('div', { className: 'bd-page-head' },
          h('div', null,
            h('div', { className: 'bd-eyebrow' }, '06 · 可校验检查与签认'),
            h('h2', null, '检查与签认'),
            h('p', null, '规则引擎按当前版本重算阻断、待确认和提醒；通过只代表这些确定性检查没有阻断，不证明技术语义已经满足。'),
          ),
          h('div', { className: 'bd-head-actions' },
            h(Btn, { onClick: () => load(true), busy: loading, disabled: Boolean(busy) }, '重新检查'),
          ),
        ),
        loading && !data ? h(Loading, { label: '正在按当前正文、来源和确认事实重新计算检查…' })
          : !run ? h(Notice, { tone: 'error' }, '当前检查结果未能载入，请点击“重新检查”后再签认。')
          : h('div', { className: 'bd-check-layout' },
            h('div', { className: 'bd-check-main' },
              h('details', { className: 'bd-card bd-check-outline', open: true },
                h('summary', { className: 'bd-check-outline-head' },
                  h('div', null, h('h3', null, '检查目录'), h('p', null, '与计划与目录、写作使用同一份目录树；这里只读展示章节层级，不另造检查口径。')),
                  h(Badge, { tone: 'neutral' }, outlineTreeIndex(outlineItems).leaves.length + ' 个末级章节'),
                ),
                h(OutlineReadOnlyTree, {
                  items: outlineItems, emptyText: '尚未生成目录，无法按章节展示检查结果',
                  meta: (item) => {
                    const code = String(item.code || '').trim();
                    const found = code ? issues.filter((issue) => String(issue.location || '').trim() === code || String(issue.location || '').trim().startsWith(code + ' ')) : [];
                    const openBlocker = found.filter((issue) => issue.severity === 'blocker' && issue.status !== 'acknowledged').length;
                    const acceptedVersion = Number(item.accepted_version || 0);
                    return h('span', { className: 'bd-tree-leaf-status' },
                      openBlocker ? h(Badge, { tone: 'red' }, '阻断 ' + openBlocker) : null,
                      found.length && !openBlocker ? h(Badge, { tone: 'amber' }, '待看 ' + found.length) : null,
                      acceptedVersion ? h(Badge, { tone: 'teal' }, '已采纳第 ' + acceptedVersion + ' 稿') : h(Badge, { tone: 'neutral' }, '无已采纳稿'),
                    );
                  },
                }),
              ),
              h('div', { className: 'bd-readiness ' + (ready ? 'bd-readiness-good' : 'bd-readiness-warn') },
                h('div', { className: 'bd-readiness-icon' }, ready ? '✓' : '!'),
                h('div', { className: 'bd-readiness-copy' },
                  h('div', { className: 'bd-eyebrow' }, ready ? '机器检查通过' : '尚不能签认'),
                  h('h3', null, ready ? '当前版本没有阻断项，可进行人工复核并记录签认' : run.blockerCount > 0 ? '当前还不能签认：' + run.blockerCount + ' 项阻断' : '当前还不能签认：' + openCautions.length + ' 项需人工确认'),
                  h('p', null, ready
                    ? '请人工核对技术响应、废标红线、数字依据与最终文件。系统签认只绑定下列指纹，不是电子签章，也不替代投标人的实质审查。'
                    : '逐项关闭下面的阻断并完成需人工确认项。未清零时，签认和签认候选稿导出都会被后端拒绝；系统不会自动改正文来“清零”。'),
                ),
                h('div', { className: 'bd-readiness-score' },
                  h('strong', null, ready ? (currentSignoff ? '当前已签认' : '可签认') : '待处理'),
                  h('span', null, run ? rulesetLabel(run.rulesetVersion) : ''),
                ),
              ),
              h('div', { className: 'bd-check-summary-grid' },
                h(Stat, { label: '技术要求映射', value: (metrics.requirementsMapped ?? 0) + ' / ' + (metrics.requirements ?? 0), note: '已归属章节 / 有效技术要求', tone: metrics.requirements > 0 && metrics.requirementsMapped === metrics.requirements ? 'teal' : 'amber' }),
                h(Stat, { label: '末级节全部采纳', value: (metrics.sectionsAccepted ?? 0) + ' / ' + (metrics.sections ?? 0), note: '人工采纳版本 / 末级应答节', tone: metrics.sections > 0 && metrics.sectionsAccepted === metrics.sections ? 'teal' : 'amber' }),
                h(Stat, { label: '字面数字核对', value: String(metrics.numbersChecked ?? 0), note: (metrics.numbersFlagged ?? 0) + ' 个值待回查', tone: (metrics.numbersFlagged ?? 0) ? 'red' : 'teal' }),
                h(Stat, { label: '当前内容指纹', value: shortHash(run && run.contentHash), note: '内容指纹前 18 位（含规则版本）', tone: 'blue' }),
              ),
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-card-head' },
                  h('div', null, h('h3', null, '阻断问题'), h('p', null, '必须处理并重新检查。问题给出章节、数值或码位；点击“前往处理”返回对应工作区。')),
                  h(Badge, { tone: blockers.length ? 'red' : 'teal' }, blockers.length + ' 项'),
                ),
                blockers.length === 0 ? h('div', { className: 'bd-all-clear' },
                  h('span', { className: 'bd-clear-mark' }, '✓'),
                  h('div', null, h('strong', null, '没有确定性阻断'), h('p', null, '这仍不等于技术标合格：请继续核对待确认项、提醒和最终导出的真实版式。')),
                ) : h('div', { className: 'bd-issue-list' }, blockers.map(issueCard)),
              ),
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-card-head' },
                  h('div', null, h('h3', null, '需人工判断与确认'), h('p', null, '例如废标红线。登记确认会写明谁、何时、针对哪个检查指纹；确认不会删除原问题或伪造满足证明。')),
                  h(Badge, { tone: openCautions.length ? 'amber' : 'teal' }, openCautions.length + ' 项待确认'),
                ),
                h('div', { className: 'bd-review-tools' },
                  h('label', { className: 'bd-field' },
                    h('span', { className: 'bd-field-label' }, '确认 / 签认人 '),
                    h('input', { className: 'bd-input', value: reviewer, onChange: (event) => updateReviewer(event.target.value), placeholder: '真实姓名，至少 2 个字符', maxLength: 120 }),
                  ),
                  h('label', { className: 'bd-field bd-review-note' },
                    h('span', { className: 'bd-field-label' }, '本次确认或签认说明'),
                    h('textarea', { className: 'bd-input bd-textarea', rows: 2, value: reviewNote, onChange: (event) => setReviewNote(event.target.value), placeholder: '例如：已逐条核对废标条款及对应材料（选填）', maxLength: 4000 }),
                  ),
                ),
                confirmable.length ? h('div', { className: 'bd-review-tools', style: { alignItems: 'center', flexWrap: 'wrap' } },
                  h('label', { style: { display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12px', color: '#51627a', cursor: 'pointer' } },
                    h('input', { type: 'checkbox', checked: allSelected, onChange: toggleAllAckSelection, disabled: Boolean(busy) }),
                    '全选本轮可确认项（' + confirmable.length + '）',
                  ),
                  h(Btn, {
                    kind: 'primary', busy: busy === 'ack:selected', disabled: !reviewerReady || !selectedCount || Boolean(busy),
                    onClick: () => acknowledgeIssues(ackSelection),
                    title: reviewerReady ? '确认已勾选的需人工判断与提醒' : '请先填写确认人姓名',
                  }, '确认所选（' + selectedCount + '）'),
                  h(Btn, {
                    kind: 'ghost', busy: busy === 'ack:all', disabled: !reviewerReady || Boolean(busy),
                    onClick: () => acknowledgeIssues(null),
                    title: reviewerReady ? '一次性确认当前全部非阻断问题' : '请先填写确认人姓名',
                  }, '全部确认（' + confirmable.length + '）'),
                ) : null,
                cautions.length === 0 ? h('div', { className: 'bd-warning-empty' }, '当前没有需人工确认的问题。')
                  : h('div', { className: 'bd-issue-list' }, cautions.map(issueCard)),
              ),
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-card-head' },
                  h('div', null, h('h3', null, '提醒（不阻断）'), h('p', null, '提醒不是合格结论，也不能替代人工审阅。')),
                  h(Badge, { tone: warnings.length ? 'amber' : 'neutral' }, warnings.length + ' 项'),
                ),
                warnings.length === 0 ? h('div', { className: 'bd-warning-empty' }, '当前没有额外提醒。')
                  : h('div', { className: 'bd-issue-list' }, warnings.map(issueCard)),
              ),
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-card-head' },
                  h('div', null, h('h3', null, '签认记录'), h('p', null, '记录不会被删除。撤回或内容变化后，旧记录保留但不再对应当前版本。')),
                  h(Badge, { tone: currentSignoff ? 'teal' : 'neutral' }, signoffs.length + ' 条'),
                ),
                hasOldSignoff ? h(Notice, { tone: 'amber' }, '历史签认与当前检查指纹不一致：正文、来源、确认事实或规则发生变化的，需要重新复核并签认。') : null,
                signoffs.length === 0 ? h('div', { className: 'bd-warning-empty' }, '尚无签认记录。')
                  : h('div', { className: 'bd-signoff-list' }, signoffs.map((row) => {
                    const isCurrent = currentSignoff && currentSignoff.id === row.id;
                    return h('div', { key: row.id, className: 'bd-signoff-row' + (isCurrent ? ' bd-signoff-current' : '') },
                      h('div', { className: 'bd-signoff-main' },
                        h('div', null, h('strong', null, row.signer), h(Badge, { tone: isCurrent ? 'teal' : row.revokedAt ? 'red' : 'neutral' }, isCurrent ? '当前有效' : row.revokedAt ? '已撤回' : '非当前版本')),
                        h('small', null, row.modeLabel + ' · ' + formatTime(row.signedAt) + ' · 指纹 ' + shortHash(row.contentHash)),
                        row.note ? h('p', null, '说明：' + row.note) : null,
                      ),
                      h('button', { type: 'button', className: 'bd-link-btn', disabled: Boolean(busy), onClick: () => revoke(row) }, row.revokedAt ? '再次撤回' : '撤回'),
                    );
                  })),
              ),
            ),
            h('aside', { className: 'bd-check-aside' },
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-eyebrow' }, '项目评审策略'),
                h('h3', null, '项目评审策略'),
                h('p', { className: 'bd-muted-text' }, '阈值、标准节、词表和评分要素必须由人工按本项目采购文件配置并注明出处。未配置的规则保持“待人工”，绝不自动算通过。'),
                h('details', { id: 'bd-policy-details', className: 'bd-rules-details' },
                h('summary', null, policyData && policyData.configured ? '已配置 · 编辑策略配置与依据' : '尚未保存 · 使用默认模板或编辑配置'),
                  h('div', { className: 'bd-policy-editor' },
                    !(policyData && policyData.configured) ? h(Notice, { tone: 'amber' }, '此项目还没有保存过评审策略，所以原配置为空。系统不会替您猜采购标准；下方已载入可编辑的参考骨架，请按采购文件补充实际阈值/词表，并填写依据后保存。') : null,
                    h('div', { className: 'bd-policy-library' },
                      h('div', { className: 'bd-policy-library-head' },
                        h('strong', null, '策略模板库'),
                        h(Badge, { tone: policyTemplates.length ? 'teal' : 'neutral' }, policyTemplates.length + ' 份可用'),
                      ),
                      h('p', { className: 'bd-muted-text' }, '系统预置模板来自 bid-doc-writer 技能的推荐口径，只作起点，不会自动应用。可保存为本项目专用，或设为全局供所有项目复用；应用只复制快照，不改正文。'),
                      policyTemplates.length ? h('div', { className: 'bd-policy-template-row' },
                        h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '选择策略模板'),
                          h('select', { className: 'bd-input', value: selectedPolicyTemplate, disabled: Boolean(busy) || Boolean(templateEditor), 'aria-label': '选择策略模板',
                            onChange: (event) => setSelectedPolicyTemplate(event.target.value) },
                            h('option', { value: '' }, '请选择模板'),
                            policyTemplates.map((item) => h('option', { key: item.id, value: String(item.id) }, item.name + ' · ' + (item.global ? '全局' : '本项目') + (item.enabled ? '' : '（已停用）'))),
                          ),
                        ),
                        h(Btn, { kind: 'primary', busy: busy === 'policy-template-apply', disabled: Boolean(busy) || !selectedPolicy || !selectedPolicy.enabled, onClick: applyPolicyTemplate }, '应用模板到项目'),
                        h(Btn, { kind: 'ghost', disabled: Boolean(busy), onClick: openNewPolicyTemplate }, '新建模板'),
                        h(Btn, { kind: 'ghost', disabled: Boolean(busy), onClick: () => setPolicyManagerOpen((open) => !open) }, policyManagerOpen ? '收起模板管理' : '管理模板'),
                      ) : h('p', { className: 'bd-muted-text' }, '当前没有可用模板，可点击“新建模板”。'),
                      policyManagerOpen && policyTemplates.length ? h('div', { className: 'bd-policy-template-list' },
                        policyTemplates.map((item) => h('div', { key: item.id, className: 'bd-policy-template-item' },
                          h('div', null,
                            h('strong', null, item.name), ' ',
                            h(Badge, { tone: item.global ? 'blue' : 'neutral' }, item.global ? '全局共用' : '本项目专用'),
                            h(Badge, { tone: item.enabled ? 'teal' : 'neutral' }, item.enabled ? '已启用' : '已停用'),
                            item.builtin ? h(Badge, { tone: 'amber' }, '系统预置') : null,
                            item.description ? h('p', { className: 'bd-muted-text' }, item.description) : null,
                          ),
                          h('div', { className: 'bd-policy-template-actions' },
                            h(Btn, { kind: 'ghost', onClick: () => openEditPolicyTemplate(item), disabled: Boolean(busy) }, '编辑'),
                            h(Btn, { kind: 'ghost', busy: busy === 'policy-template-toggle-' + item.id, disabled: Boolean(busy), onClick: () => togglePolicyTemplate(item) }, item.enabled ? '停用' : '启用'),
                            h(Btn, { kind: 'ghost', busy: busy === 'policy-template-delete-' + item.id, disabled: Boolean(busy), onClick: () => deletePolicyTemplate(item) }, '删除'),
                          ),
                        )),
                      ) : null,
                      templateEditor ? h('div', { className: 'bd-policy-template-editor' },
                        h('h4', null, templateEditor.id ? '编辑策略模板' : '新建策略模板'),
                        h('p', { className: 'bd-muted-text' }, '本项目策略与模板相互独立。全局模板修改会影响后续可选择的内容，但不会自动改写已保存到各项目的策略快照。'),
                        h('div', { className: 'bd-policy-template-fields' },
                          h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '模板名称 *'),
                            h('input', { className: 'bd-input', value: templateEditor.name, maxLength: 200, 'aria-label': '模板名称', onChange: (event) => setTemplateEditor((previous) => ({ ...previous, name: event.target.value })) }),
                          ),
                          h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '适用范围'),
                            h('select', { className: 'bd-input', value: templateEditor.scope, 'aria-label': '模板适用范围', onChange: (event) => setTemplateEditor((previous) => ({ ...previous, scope: event.target.value })) },
                              h('option', { value: 'project' }, '本项目专用'),
                              h('option', { value: 'global' }, '全局共用（所有项目可见可用）'),
                            ),
                          ),
                        ),
                        h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '模板说明'),
                          h('input', { className: 'bd-input', value: templateEditor.description, maxLength: 2000, 'aria-label': '模板说明', onChange: (event) => setTemplateEditor((previous) => ({ ...previous, description: event.target.value })) }),
                        ),
                        h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '依据出处'),
                          h('input', { className: 'bd-input', value: templateEditor.sourceNote, maxLength: 800, 'aria-label': '模板依据出处', placeholder: '例如：采购文件评分表 / 公司投标制度', onChange: (event) => setTemplateEditor((previous) => ({ ...previous, sourceNote: event.target.value })) }),
                        ),
                        h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '模板策略配置（结构化对象）'),
                          h('textarea', { className: 'bd-input bd-textarea', rows: 10, value: templateEditor.policyText, spellCheck: false, 'aria-label': '模板策略配置', onChange: (event) => setTemplateEditor((previous) => ({ ...previous, policyText: event.target.value })) }),
                        ),
                        h('div', { className: 'bd-sign-actions' },
                          h(Btn, { kind: 'primary', busy: busy === 'policy-template-save', disabled: Boolean(busy), onClick: savePolicyTemplate }, templateEditor.id ? '保存模板修改' : '保存为新模板'),
                          h(Btn, { kind: 'ghost', disabled: Boolean(busy), onClick: () => setTemplateEditor(null) }, '取消'),
                        ),
                      ) : null,
                    ),
                    h('p', { className: 'bd-muted-text' }, '可配置必含词与禁用词、标准节名、评分要素、线索与篇幅、表格数量、字数上限、目录白名单、来源和数量等。结构化字段保留机器可读名称，保存前请按项目采购文件核对。'),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '策略配置'),
                      h('textarea', { className: 'bd-input bd-textarea', rows: 8, value: policyText, disabled: Boolean(busy), spellCheck: false,
                        onChange: (event) => { policyTouched.current = true; setPolicyText(event.target.value); },
                        placeholder: '请按项目评审策略说明填写结构化配置' }),
                    ),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '依据出处（配置任意规则时必填）'),
                      h('input', { className: 'bd-input', value: policyNote, disabled: Boolean(busy), maxLength: 800,
                        onChange: (event) => { policyTouched.current = true; setPolicyNote(event.target.value); },
                        placeholder: '例如：采购文件第某页评分表 / 公司投标制度第某条' }),
                    ),
                    h('div', { className: 'bd-sign-actions' },
                      h(Btn, { kind: 'primary', busy: busy === 'policy', disabled: Boolean(busy), onClick: saveReviewPolicy }, '保存项目策略'),
                      h('span', { className: 'bd-muted-text' }, '保存后策略进入检查指纹；修改策略本身不修改正文。'),
                    ),
                  ),
                ),
              ),
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-eyebrow' }, '机器检查快照'),
                h('h3', null, '规则检查快照'),
                h('p', { className: 'bd-muted-text' }, rulesetLabel(run.rulesetVersion) + '。可重算、可定位、可追溯；不含模型评分与法律结论。'),
                h('p', { className: 'bd-rule-caveat' }, '下面是系统签认门，不是服务类规则集编号。机器未实现或未定义的规则不计通过。'),
                h('dl', { className: 'bd-gate-list' },
                  [
                    ['系统门一 · 确定性阻断为零', ready],
                    ['系统门二 · 当前指纹已记录签认', Boolean(currentSignoff)],
                  ].map(([label, ok]) => h('div', { key: label, className: 'bd-gate-row' },
                    h('span', { className: 'bd-gate-dot ' + (ok ? 'bd-gate-ok' : '') }), h('dt', null, label), h('dd', null, ok ? '通过' : '待完成'),
                  )),
                ),
                Number(metrics.sections || 0) === 0 ? h('p', { className: 'bd-muted-text' }, '尚无目录，无法计算第 22 版规则结果。') : null,
                ruleResults.length ? h('div', { className: 'bd-rule-rollup' },
                  h('div', { className: 'bd-rule-rollup-title' }, '第 22 版规则登记 ' + ruleResults.length + ' 项 · 可执行范围如实显示'),
                  h('div', { className: 'bd-rule-counts' },
                    h('span', { className: 'bd-rule-count bd-rule-count-pass' }, '自动通过 ' + ruleCount('pass')),
                    h('span', { className: 'bd-rule-count bd-rule-count-fail' }, '未通过 ' + ruleCount('fail')),
                    h('span', { className: 'bd-rule-count bd-rule-count-human' }, '待人工 ' + ruleCount('needs_human')),
                    h('span', { className: 'bd-rule-count' }, '未执行 ' + ruleCount('error')),
                    h('span', { className: 'bd-rule-count' }, '不适用 ' + ruleCount('not_applicable')),
                  ),
                  h('details', { className: 'bd-rules-details' },
                    h('summary', null, '查看逐项规则结果与未实现范围'),
                    h('div', { className: 'bd-rules-list' }, ruleResults.map((rule) => {
                      const guide = ruleGuide(rule);
                      return h('div', { key: rule.id, className: 'bd-rule-item bd-rule-' + rule.status },
                        h('div', { className: 'bd-rule-item-head' },
                          h('strong', null, rule.title),
                          h(Badge, { tone: ruleStatusTone[rule.status] || 'neutral' }, ruleStatusLabel[rule.status] || '状态待确认'),
                        ),
                        h('p', null, localizeMessage(rule.summary)),
                        Array.isArray(rule.findings) && rule.findings.length ? h('small', null,
                          rule.findings.slice(0, 3).map((item) => localizeMessage((item.location || '') + (item.message ? ' ' + item.message : ''))).join('；')
                          + (rule.findings.length > 3 ? ' 等 ' + rule.findings.length + ' 处' : '')
                        ) : null,
                        h('div', { className: 'bd-rule-next' },
                          h('span', null, guide.text),
                          guide.action ? h('button', { type: 'button', className: 'bd-link-btn', onClick: () => {
                            if (guide.policy) revealPolicyEditor();
                            else if (guide.recheck) load(true);
                            else if (guide.tab) { setTab(guide.tab); if (refreshSide) refreshSide(); }
                          } }, guide.action + ' →') : null,
                        ),
                      );
                    })),
                  ),
                ) : h('p', { className: 'bd-muted-text bd-rule-stale' }, '当前检查结果来自旧规则版本，重新检查后会按第 22 版规则逐项列出。'),
                h('div', { className: 'bd-check-time' }, reloadedAt ? '最近计算：' + formatTime(reloadedAt.toISOString()) : ''),
              ),
              h('section', { className: 'bd-card bd-sign-card' },
                h('div', { className: 'bd-eyebrow' }, '当前签认'),
                currentSignoff ? h('div', null,
                  h('div', { className: 'bd-sign-current-head' }, h('h3', null, ready ? '当前版本已签认' : '签认待复核'), h(Badge, { tone: ready ? 'teal' : 'amber' }, ready ? '有效' : '有未确认项')),
                  h('dl', { className: 'bd-sign-meta' },
                    h('div', null, h('dt', null, '签认人'), h('dd', null, currentSignoff.signer)),
                    h('div', null, h('dt', null, '方式'), h('dd', null, currentSignoff.modeLabel)),
                    h('div', null, h('dt', null, '时间'), h('dd', null, formatTime(currentSignoff.signedAt))),
                    h('div', null, h('dt', null, '绑定指纹'), h('dd', null, h('code', null, shortHash(currentSignoff.contentHash)))),
                  ),
                  h('p', { className: 'bd-sign-statement' }, currentSignoff.statement),
                  !ready ? h(Notice, { tone: 'amber' }, '当前仍有 ' + (blockers.length ? blockers.length + ' 项阻断' : openCautions.length + ' 项需人工确认') + '。请先逐项处理；未清零前不能生成签认候选稿。') : null,
                  ready ? h(Notice, { tone: 'amber' }, '此签认可导出“签认候选稿”，但本系统签认不是电子签章；真实盖章、授权与提交责任仍由投标人承担。') : null,
                  h('div', { className: 'bd-sign-actions' },
                    h(Btn, { kind: 'primary', onClick: () => setTab('delivery'), disabled: !ready, title: ready ? '' : '请先清零阻断并完成需人工确认项' }, '去生成签认候选稿 →'),
                    h(Btn, { kind: 'ghost', onClick: () => revoke(currentSignoff), busy: busy === 'revoke', disabled: Boolean(busy) }, '撤回签认'),
                  ),
                ) : h('div', null,
                  h('h3', null, ready ? '记录人工签认' : '先完成阻断修复和人工确认，再签认'),
                  h('p', { className: 'bd-muted-text' }, ready
                    ? '签认将写入检查编号、签认人、方式、说明和当前内容指纹；任何相关变化都会使旧签认失效。'
                    : run.blockerCount > 0 ? '当前仍有 ' + run.blockerCount + ' 项阻断。阻断不归零时后端不允许签认。' : '当前仍有 ' + openCautions.length + ' 项需人工确认。未逐项确认时后端不允许签认。'),
                  h('div', { className: 'bd-sign-form' },
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '签认人姓名 *'),
                      h('input', { className: 'bd-input', value: reviewer, onChange: (event) => updateReviewer(event.target.value), placeholder: '真实姓名，至少 2 个字符', maxLength: 120, disabled: !ready }),
                    ),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '签认方式'),
                      h('select', { className: 'bd-input', value: signMode, onChange: (event) => setSignMode(event.target.value), disabled: !ready },
                        h('option', { value: 'self_review' }, '自审（本人复核）'),
                        h('option', { value: 'independent' }, '独立复核（另一人复核）'),
                      ),
                    ),
                    h('label', { className: 'bd-field' }, h('span', { className: 'bd-field-label' }, '签认说明'),
                      h('textarea', { className: 'bd-input bd-textarea', rows: 3, value: reviewNote, onChange: (event) => setReviewNote(event.target.value), placeholder: '记录人工复核范围、保留意见或复核依据（选填）', maxLength: 4000, disabled: !ready }),
                    ),
                    h('label', { className: 'bd-attest-row' },
                      h('input', { type: 'checkbox', checked: attest, onChange: (event) => setAttest(event.target.checked), disabled: !ready }),
                      h('span', null, '我确认已人工核对当前技术响应正文、来源和机检未关闭项；知悉这是系统签认，不是电子签章，也不代表对真实性、资格或中标的保证。'),
                    ),
                    h(Btn, { kind: 'primary', onClick: signOff, busy: busy === 'sign', disabled: Boolean(busy) || !ready || !reviewerReady || !attest }, '记录当前版本签认'),
                  ),
                ),
              ),
              h('section', { className: 'bd-card bd-next-card' },
                h('div', { className: 'bd-eyebrow' }, '检查范围与边界'),
                h('h3', null, '这套检查能证明什么'),
                h('p', null, '证明当前实现检查了来源有效性、底册冻结、目录映射、章节采纳、字面数字/日期/数量是否有素材依据，并把问题绑定到检查记录。'),
                h('p', null, '不能证明技术方案在语义上满足规范书、废标条款已实质响应、暗标合规、报价与商务资格合规。最终版式、页眉页脚和页码仍须以实际模板导出件人工复核。'),
                h(Btn, { onClick: () => setTab('sources') }, '回查来源与底册 →'),
              ),
              h('div', { className: 'bd-footnote bd-footnote-inside' }, '检查是版本化的：同一内容与规则复用时返回同一指纹；规则或依据变化会生成新指纹。'),
            ),
          ),
      );
    }

    function DeliveryTab({ project, refreshSide, refreshToken, notify, setTab, activeJob }) {
      const [outline, setOutline] = useState({ items: [], stage: project.stage });
      const [exports, setExports] = useState([]);
      const [checks, setChecks] = useState(null);
      const [signoffs, setSignoffs] = useState([]);
      const [templates, setTemplates] = useState([]);
      const [templateId, setTemplateId] = useState('');
      const [loading, setLoading] = useState(true);
      const [busy, setBusy] = useState('');
      const [freshProject, setFreshProject] = useState(project);
      const [lastExportId, setLastExportId] = useState(null);
      const [renderEngine, setRenderEngine] = useState('auto');
      const [mediaStats, setMediaStats] = useState({});
      const [includeMedia, setIncludeMedia] = useState(true);
      const [includeToc, setIncludeToc] = useState(true);
      const [preserveTemplate, setPreserveTemplate] = useState(true);
      const [darkMode, setDarkMode] = useState(false);
      const checklistKey = 'bd-delivery-checklist-' + project.id;
      const [manualChecks, setManualChecks] = useState(() => {
        try {
          const saved = JSON.parse(window.localStorage.getItem(checklistKey) || '[]');
          return Array.isArray(saved) ? saved.filter((item) => Number.isInteger(item) && item >= 0 && item < DELIVERY_CHECKLIST.length) : [];
        } catch { return []; }
      });
      const mounted = useRef(true);
      useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
      useEffect(() => {
        try { window.localStorage.setItem(checklistKey, JSON.stringify(manualChecks)); } catch { /* storage unavailable */ }
      }, [checklistKey, manualChecks]);
      const toggleManualCheck = (index) => {
        setManualChecks((previous) => previous.includes(index) ? previous.filter((item) => item !== index) : previous.concat(index));
      };

      const load = useCallback(async (quiet = false, recomputeChecks = false) => {
        if (!quiet) setLoading(true);
        try {
          const [projectData, outlineData, exportData, checkData, signoffData, templateData, mediaData] = await Promise.all([
            api('/projects/' + project.id),
            api('/projects/' + project.id + '/outline?summary=1'),
            api('/projects/' + project.id + '/exports'),
            api('/projects/' + project.id + '/checks' + (recomputeChecks ? '?refresh=1' : '')),
            api('/projects/' + project.id + '/signoffs'),
            api('/projects/' + project.id + '/templates'),
            api('/projects/' + project.id + '/media-stats'),
          ]);
          if (!mounted.current) return;
          setFreshProject(projectData);
          setOutline({ items: outlineData.items || [], stage: outlineData.stage || projectData.stage });
          setExports(Array.isArray(exportData) ? exportData : []);
          setChecks(checkData);
          setSignoffs(Array.isArray(signoffData.items) ? signoffData.items : []);
          setTemplates(Array.isArray(templateData.items) ? templateData.items : []);
          setMediaStats(mediaData.stats || {});
        } catch (error) { if (mounted.current) notify(errorText(error), 'error'); }
        finally { if (mounted.current && !quiet) setLoading(false); }
      }, [project.id, notify]);

      useEffect(() => { load(); }, [load, refreshToken]);
      const knownExportIds = useRef(null);
      useEffect(() => {
        const ids = exports.map((row) => Number(row.id));
        if (knownExportIds.current) {
          const fresh = ids.filter((id) => !knownExportIds.current.has(id));
          if (fresh.length) setLastExportId(Math.max(...fresh));
        }
        knownExportIds.current = new Set(ids);
      }, [exports]);

      const activeTemplates = templates.filter((item) => item.status === 'active');
      const selectedTemplate = activeTemplates.find((item) => String(item.id) === String(templateId)) || null;
      useEffect(() => {
        if (templateId && !activeTemplates.some((item) => String(item.id) === String(templateId))) setTemplateId('');
      }, [templates, templateId]);

      const outlineView = outlineTreeIndex(outline.items);
      const leaves = outlineView.leaves;
      const accepted = leaves.filter((item) => Number(item.accepted_version) > 0);
      const remaining = leaves.length - accepted.length;
      const candidateOnly = leaves.filter((item) => !Number(item.accepted_version) && Number(item.latest_candidate_version) > 0).length;
      const missing = remaining - candidateOnly;
      const candidateReady = accepted.length + candidateOnly;
      const run = checks ? checks.run : null;
      const currentSignoff = checks ? checks.currentSignoff : null;
      const blockers = run ? run.blockerCount : 0;
      const openConfirmations = run ? (run.issues || []).filter((item) => item.severity === 'confirm' && item.status !== 'acknowledged').length : 0;
      const readyForSigned = Boolean(currentSignoff) && blockers === 0 && openConfirmations === 0;
      const hasOldSignoff = signoffs.some((item) => !item.revokedAt) && !currentSignoff;
      const exportOptions = { darkMode, includeMedia, includeToc, preserveTemplate };
      const shortHash = (value) => String(value || '').slice(0, 18) + (String(value || '').length > 18 ? '…' : '');
      const layoutText = (row) => {
        let layout = row.layout || row.layout_json || null;
        if (typeof layout === 'string') { try { layout = JSON.parse(layout); } catch { layout = null; } }
        if (!layout || typeof layout !== 'object') return '';
        const media = layout.media || {};
        return `目录域 ${layout.toc ? '启用' : '关闭'} · 影像 ${Number(media.placed ?? layout.mediaCount ?? 0)} 张（整页 ${Number(media.fullPages ?? 0)}）· 模板格式 ${layout.templateMode ? '保留' : '内置'}${layout.redactions ? ` · 暗标词替换 ${layout.redactions} 处` : ''}`;
      };

      const generateAccepted = async () => {
        if (!accepted.length) { notify('还没有人工采纳的章节，不能生成已采纳草案', 'error'); return; }
        if (activeJob) { notify('项目已有正在运行的任务，请等待完成或先取消', 'error'); return; }
        const message = remaining
          ? `当前还有 ${remaining} 个末级应答章节未采纳。本次只导出已采纳的 ${accepted.length} 节，缺失章节不会补齐。仍要生成已采纳草案吗？`
          : `将把当前已采纳的 ${accepted.length} 节汇总为文字文档草案，文件名标注“草案”。是否生成？`;
        if (!window.confirm(message)) return;
        setBusy('accepted');
        try {
          const result = await api('/projects/' + project.id + '/export-jobs', { method: 'POST', body: { mode: 'accepted', templateId: templateId ? Number(templateId) : null, ...exportOptions } });
          notify(`已提交后台任务 #${result.jobId}：生成已采纳草案。可切换菜单继续操作，完成后自动刷新。`);
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const generateFullDraft = async () => {
        if (!candidateReady) { notify('还没有任何可汇总的候选正文，请先回写作页生成整篇草案', 'error'); return; }
        if (activeJob) { notify('项目已有正在运行的任务，请等待完成或先取消', 'error'); return; }
        const message = `将汇总 ${accepted.length} 节已采纳正文、${candidateOnly} 节未采纳候选和 ${missing} 个待生成缺口。未采纳内容会明确标注“未签认 / 仅供审阅”。是否生成完整草案？`;
        if (!window.confirm(message)) return;
        setBusy('draft');
        try {
          const result = await api('/projects/' + project.id + '/export-jobs', { method: 'POST', body: { mode: 'draft', templateId: templateId ? Number(templateId) : null, ...exportOptions } });
          notify(`已提交后台任务 #${result.jobId}：生成完整草案（未签认）。可切换菜单继续操作，完成后自动刷新。`);
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const generateSigned = async () => {
        if (!currentSignoff) { notify('请先在“检查与签认”完成当前版本签认', 'error'); return; }
        if (blockers) { notify('当前检查仍有阻断项，不能生成签认候选稿', 'error'); return; }
        if (openConfirmations) { notify(`当前仍有 ${openConfirmations} 项需人工确认，请先在“检查与签认”逐项确认`, 'error'); return; }
        if (activeJob) { notify('项目已有正在运行的任务，请等待完成或先取消', 'error'); return; }
        setBusy('signed');
        try {
          const result = await api('/projects/' + project.id + '/export-jobs', { method: 'POST', body: { mode: 'signed', signoffId: currentSignoff.id, templateId: templateId ? Number(templateId) : null, ...exportOptions } });
          notify(`已提交后台任务 #${result.jobId}：生成签认候选稿并自动渲染回读。可切换菜单继续操作。`);
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const renderDocument = async (row) => {
        if (activeJob) { notify('项目已有正在运行的任务，请等待完成或先取消', 'error'); return; }
        setBusy('render:' + row.id);
        try {
          const result = await api('/exports/' + row.id + '/render-jobs', { method: 'POST', body: { renderer: renderEngine === 'word' ? 'word' : '' } });
          notify(`已提交后台任务 #${result.jobId}：渲染回读《${row.filename}》。可切换菜单继续操作。`);
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const deleteExport = async (row) => {
        if (activeJob) { notify('项目仍有后台任务，请等待完成或先取消，再删除文件', 'error'); return; }
        const message = `确定删除导出文件《${row.filename}》吗？\n\n将同时删除它的便携文档回读文件，删除后无法恢复或下载。已采纳正文、签认记录和检查记录不会被删除。`;
        if (!window.confirm(message)) return;
        setBusy('delete:' + row.id);
        try {
          await api('/exports/' + row.id, { method: 'DELETE' });
          if (mounted.current) {
            setExports((previous) => previous.filter((item) => Number(item.id) !== Number(row.id)));
            if (lastExportId === row.id) setLastExportId(null);
            notify(`已删除导出文件《${row.filename}》及其便携文档回读文件。`);
          }
          await refreshSide();
        } catch (error) { notify(errorText(error), 'error'); }
        finally { if (mounted.current) setBusy(''); }
      };

      const statusText = (row) => `${row.mode === 'signed' ? '签认候选稿·非电子签章' : row.mode === 'draft' ? '完整草案·未签认' : '已采纳草案'} · ${row.section_count ?? row.sectionCount ?? 0} 节`;
      const downloadDocument = async (row, kind = 'docx') => {
        const isPdf = kind === 'render';
        const filename = isPdf ? String(row.filename || '标书文档').replace(/\.docx$/i, '') + '.pdf' : (row.filename || '标书文档.docx');
        try {
          notify('正在准备下载：' + filename);
          const response = await fetch(downloadEndpoint + '?export=' + encodeURIComponent(row.id) + '&kind=' + (isPdf ? 'render' : 'docx'), {
            headers: { Accept: isPdf ? 'application/pdf' : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' },
            credentials: 'same-origin',
          });
          if (!response.ok) {
            const text = await response.text().catch(() => '');
            let message = '';
            try { message = JSON.parse(text)?.error || ''; } catch { /* not JSON */ }
            throw new Error(localizeMessage(message) || `下载失败（状态码 ${response.status}）`);
          }
          const blob = await response.blob();
          const objectUrl = URL.createObjectURL(blob);
          const link = document.createElement('a');
          link.href = objectUrl;
          link.download = filename;
          link.style.display = 'none';
          document.body.appendChild(link);
          link.click();
          link.remove();
          setTimeout(() => URL.revokeObjectURL(objectUrl), 60000);
          notify('已开始下载：' + filename);
        } catch (error) { notify(errorText(error), 'error'); }
      };
      const bytesText = (value) => {
        const bytes = Number(value || 0);
        return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + ' 兆字节' : bytes >= 1024 ? Math.round(bytes / 1024) + ' 千字节' : bytes + ' 字节';
      };
      const renderPanel = (row) => {
        const render = row.render || null;
        const readback = render && render.readback ? render.readback : {};
        const missingTitles = render ? (render.missingTitles || readback.missingTitles || []) : [];
        const isBusy = busy === 'render:' + row.id;
        return h('div', { className: 'bd-render-panel' },
          h('div', { className: 'bd-render-head' },
            h('div', null,
              h('strong', null, '便携文档渲染回读'),
              h('small', null, render && render.status === 'completed'
                ? `${localizeMessage(String(render.renderer || '本机办公引擎').toLowerCase() === 'word' ? '文字处理软件' : String(render.renderer || '本机办公引擎').toLowerCase() === 'libreoffice' ? '本机办公套件' : '本机办公引擎')} ${localizeMessage(render.engineVersion || '')} · ${render.pageCount} 页 · 提取 ${Number(render.textChars || 0).toLocaleString('zh-CN')} 字`
                : '用于核对生成件的页数、可提取文本与已采纳章节是否仍在便携文档中；仅作审阅，不锁定最终版式。'),
            ),
            h('div', { className: 'bd-render-actions' },
              render && render.status === 'completed' ? h('button', { type: 'button', className: 'bd-btn bd-btn-secondary bd-download-btn', onClick: () => downloadDocument(row, 'render') }, '下载便携文档') : null,
              h(Btn, { kind: 'ghost', busy: isBusy, disabled: Boolean(busy) || Boolean(activeJob), onClick: () => renderDocument(row) }, render && render.status === 'completed' ? '重新回读' : render && render.status === 'failed' ? '重试渲染' : '渲染并回读'),
            ),
          ),
          render && render.status === 'completed' ? h('div', { className: 'bd-render-result' },
            h('span', null, h(Badge, { tone: missingTitles.length ? 'amber' : readback.docxHashUnchanged === false ? 'red' : 'teal' }, missingTitles.length ? '需复查章节定位' : readback.docxHashUnchanged === false ? '文字文档指纹发生变化' : '便携文档回读通过')),
            h('span', null, '已检查 ' + (readback.checkedSections || 0) + ' 节'),
            h('span', null, missingTitles.length ? '未定位：' + missingTitles.slice(0, 3).join('、') + (missingTitles.length > 3 ? ' 等' : '') : '已采纳章节定位完整'),
            h('code', { title: '便携文档内容指纹' }, '便携文档指纹 ' + shortHash(render.pdfSha256)),
          ) : render && render.status === 'failed' ? h('div', { className: 'bd-render-error' }, '未生成便携文档：' + localizeMessage(render.error || '本机办公引擎不可用')) : null,
        );
      };

      return h('div', { className: 'bd-page' },
        h('div', { className: 'bd-page-head' },
          h('div', null, h('div', { className: 'bd-eyebrow' }, '07 · 复核、签认与渲染回读'), h('h2', null, '预览与交付'),
            h('p', null, '草稿与签认候选稿分开导出；签认候选稿只汇总签认指纹对应的已采纳版本，并由本机办公引擎真实渲染、回读页数与章节定位。')),
          h('div', { className: 'bd-head-actions' },
            h('label', { className: 'bd-template-picker' },
              h('span', null, '参考模板'),
              h('select', {
                className: 'bd-input bd-input-small', value: templateId, disabled: Boolean(busy) || Boolean(activeJob) || !activeTemplates.length,
                title: activeTemplates.length ? '选择导出使用的参考模板；仅参照版式与页眉页脚，正文仍来自当前项目' : '先在“素材与证据”页启用参考模板',
                onChange: (event) => setTemplateId(event.target.value),
              },
                h('option', { value: '' }, activeTemplates.length ? '内置版式' : '无已启用模板'),
                activeTemplates.map((item) => h('option', { key: item.id, value: String(item.id) }, item.originalName)),
              ),
            ),
            h(Btn, { onClick: () => load(false, true), busy: loading, disabled: Boolean(busy), title: '重新计算最新检查并刷新导出清单' }, '刷新'),
            h(Btn, { onClick: generateAccepted, busy: busy === 'accepted', disabled: Boolean(busy) || Boolean(activeJob) || !accepted.length, title: activeJob ? '后台任务运行期间请稍候' : !accepted.length ? '先至少采纳一章' : '只包含人工已采纳正文' }, '已采纳草案'),
            h(Btn, { onClick: generateFullDraft, busy: busy === 'draft', disabled: Boolean(busy) || Boolean(activeJob) || !candidateReady, title: activeJob ? '后台任务运行期间请稍候' : !candidateReady ? '先生成至少一章候选' : '汇总已采纳、未采纳候选和缺口，标为未签认' }, '完整草案（未签认）'),
            h(Btn, { kind: 'primary', onClick: generateSigned, busy: busy === 'signed', disabled: Boolean(busy) || Boolean(activeJob) || !readyForSigned, title: !currentSignoff ? '请先在“检查与签认”签认当前版本' : blockers ? '仍有阻断项，请先处理' : openConfirmations ? `仍有 ${openConfirmations} 项需人工确认，请先逐项确认` : activeJob ? '已有后台任务执行中，请稍候' : '导出当前签认指纹对应的已采纳正文并自动渲染回读' }, '生成签认候选稿'),
          ),
        ),
        selectedTemplate ? h(Notice, { tone: 'info' }, '本次导出将复用参考模板《' + selectedTemplate.originalName + '》的基础版式、页眉页脚和参考结构；正文与证据仍来自当前项目，模板中的示例正文不会写入成品。') : null,
        loading && !checks ? h(Loading, { label: '正在读取已采纳版本、当前签认和渲染记录…' })
          : h('div', { className: 'bd-delivery-layout' },
            h('div', { className: 'bd-delivery-main' },
              h('section', { className: 'bd-card bd-export-options' },
                h('div', { className: 'bd-card-head' },
                  h('div', null, h('h3', null, '成稿与版式选项'), h('p', null, '生成时嵌入图片证据、目录域与模板格式；暗标模式会清除项目与主体名称并按允许清单筛选影像。') ),
                  h('div', { className: 'bd-export-option-badges' },
                    h(Badge, { tone: (mediaStats.exportable || 0) ? 'teal' : 'neutral' }, `影像库存 ${mediaStats.exportable || 0} 份可导出`),
                    darkMode ? h(Badge, { tone: 'red' }, '暗标模式已启用') : h(Badge, { tone: 'neutral' }, '普通稿模式'),
                  ),
                ),
                h('div', { className: 'bd-media-options' },
                  h('label', null, h('input', { type: 'checkbox', checked: includeMedia, disabled: Boolean(busy) || Boolean(activeJob), onChange: (event) => setIncludeMedia(event.target.checked) }), '附加影像证据（整页凭证另起一页；无序影像按登记顺序进入附件）'),
                  h('label', null, h('input', { type: 'checkbox', checked: includeToc, disabled: Boolean(busy) || Boolean(activeJob), onChange: (event) => setIncludeToc(event.target.checked) }), '插入自动目录域（1–6 级，打开时更新域）'),
                  h('label', null, h('input', { type: 'checkbox', checked: preserveTemplate, disabled: Boolean(busy) || Boolean(activeJob) || !selectedTemplate, onChange: (event) => setPreserveTemplate(event.target.checked) }), '保留模板格式（标题/正文/表格/列表样式与页面设置）'),
                  h('label', null, h('input', { type: 'checkbox', checked: darkMode, disabled: Boolean(busy) || Boolean(activeJob), onChange: (event) => setDarkMode(event.target.checked) }), '暗标模式（清除项目/投标人/采购人名称、文档属性与页眉页脚身份信息；仅纳入人工放行图示）'),
                ),
                darkMode ? h(Notice, { tone: 'amber' }, '暗标是自动脱敏初稿，不是形式审查通过证明：正文、扫描原件或图像中的可识别标志仍需逐页人工确认；普通凭证和未人工放行的图示不会进入暗标附件。') : null,
              ),
              blockers > 0 || openConfirmations > 0 || hasOldSignoff ? h(Notice, { tone: 'amber', action: h(Btn, { kind: 'ghost', onClick: () => setTab('check') }, '去检查与签认') },
                blockers > 0 ? `当前检查还有 ${blockers} 个阻断，不能生成签认候选稿；可导出内部草案，但不得把它当作已签认候选。`
                  : openConfirmations > 0 ? `当前检查仍有 ${openConfirmations} 项需人工确认，请逐项确认后再生成签认候选稿；仍可在后台生成内部草案。`
                    : '历史签认不再对应当前版本，请重新检查并签认。',
              ) : null,
              h('div', { className: 'bd-delivery-hero' },
                h('div', { className: 'bd-delivery-cover' },
                  h('span', { className: 'bd-cover-kicker' }, readyForSigned ? '签认候选稿 · 非电子签章' : '草案 · 仅供内部审阅'),
                  h('h3', null, freshProject.name || project.name),
                  h('p', null, '技术响应文件', h('br'), currentSignoff ? '已采纳正文 · 系统签认候选稿' : '已采纳正文 / 未签认完整草案'),
                  h('div', { className: 'bd-cover-meta' }, h('span', null, '投标人：' + (freshProject.owner_name || '待补充')), h('span', null, '招标编号：' + (freshProject.tender_no || '待补充')), h('span', null, '生成方式：内置文档版式草案')),
                ),
                h('div', { className: 'bd-delivery-info' },
                  h('div', { className: 'bd-eyebrow' }, '交付快照'),
                  h('h3', null, readyForSigned ? '当前版本已有有效签认，可生成签认候选稿' : blockers ? '当前版本尚不能签认' : openConfirmations ? '仍有需人工确认项，暂不能生成签认候选稿' : '已采纳章节可以进入人工签认'),
                  h('p', null, remaining
                    ? `已采纳 ${accepted.length} 节，未采纳候选 ${candidateOnly} 节，待生成缺口 ${missing} 节。签认候选稿只包含已采纳正文；完整草案会纳入未采纳候选与缺口并显式标注。`
                    : !currentSignoff ? '全部末级应答章节已采纳，但尚未签认。签认候选稿必须由人签认后生成；系统不会自动签认。'
                      : !readyForSigned ? `当前仍有 ${openConfirmations || blockers} 项检查待处理。既有签认指纹绑定 ${shortHash(currentSignoff.contentHash)}，但未清零前不能生成签认候选稿；请先到“检查与签认”逐项确认。`
                        : `全部末级应答章节已采纳。签认人为 ${currentSignoff.signer}，绑定指纹 ${shortHash(currentSignoff.contentHash)}；导出前仍须人工复核真实文件。`),
                  h('div', { className: 'bd-delivery-metrics' },
                    h(Stat, { label: '已采纳章节', value: `${accepted.length} / ${leaves.length}`, note: '签认候选稿的范围', tone: accepted.length ? 'teal' : 'neutral' }),
                    h(Stat, { label: '规则阻断', value: String(blockers), note: '需在检查页关闭', tone: blockers ? 'red' : 'teal' }),
                    h(Stat, { label: '当前签认', value: readyForSigned ? currentSignoff.signer : currentSignoff ? '待复核' : '未签认', note: currentSignoff ? (readyForSigned ? currentSignoff.modeLabel + ' · ' + formatTime(currentSignoff.signedAt) : '仍有未关闭的检查项') : hasOldSignoff ? '旧签认已失效' : '需人工签认', tone: readyForSigned ? 'teal' : 'amber' }),
                    h(Stat, { label: '导出记录', value: String(exports.length), note: '每次生成新文件，不覆盖旧版', tone: exports.length ? 'blue' : 'neutral' }),
                  ),
                  blockers > 0 ? h(Notice, { tone: 'red' }, '阻断存在时后端禁止签认与签认候选稿导出；草稿仅供内部审阅。') : null,
                ),
              ),
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-card-head' }, h('div', null, h('h3', null, '成稿章节清单（与计划与目录同一结构）'), h('p', null, '这里只读展示导出范围，结构、层级和标题全部以“计划与目录”唯一来源为准，不再另设目录口径。层级直接沿用大纲级别（例如第4级章节的正文子标题落为第5级），不在这里增删或改写章节。签认候选稿只含签认指纹对应的已采纳正文；完整草案还会收入未采纳候选，并把缺口明确写为待补充。')), 
                  h(Btn, { onClick: () => setTab('writing') }, '回写作页 →')),
                leaves.length === 0 ? h(Empty, { title: '目录中还没有应答章节', text: '请先在计划与目录确认结构，再生成草案。' })
                  : h('div', { className: 'bd-delivery-tree' }, h(OutlineReadOnlyTree, {
                    items: outline.items,
                    meta: (item) => h('span', { className: 'bd-tree-leaf-status' },
                      Number(item.accepted_version) > 0 ? h(Badge, { tone: 'teal' }, '已采纳第 ' + item.accepted_version + ' 稿 · 纳入')
                        : Number(item.latest_candidate_version) > 0 ? h(Badge, { tone: 'amber' }, '候选第 ' + item.latest_candidate_version + ' 稿 · 仅完整草案')
                          : h(Badge, { tone: 'neutral' }, '缺口 · 仅完整草案'),
                      Number(item.accepted_version) > 0 ? h('span', { className: 'bd-tree-leaf-note' }, Number(item.accepted_chars ?? String(item.accepted_content || '').replace(/\s/g, '').length).toLocaleString('zh-CN') + ' 字') : null,
                    ),
                  })),
              ),
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-card-head' }, h('div', null, h('h3', null, '导出与真实回读记录'), h('p', null, '每次导出都是新文件，不覆盖旧版。渲染回读显示真实页数、可提取字数、缺失章节标题以及文字文档与便携文档的内容指纹。全部否决并重写后，上一轮导出仍保留并标为“历史留存”；要生成当前轮的结果，需重新检查、签认后再导出新文件。')), h(Badge, { tone: 'neutral' }, exports.length + ' 个')),
                exports.length === 0 ? h(Empty, { title: '还没有导出包', text: candidateReady ? '可以先生成已采纳草案或完整草案；要生成签认候选稿，请先完成检查与签认。' : '先在写作页生成候选正文。' })
                  : h('div', { className: 'bd-export-list' }, exports.map((row) => h('div', { key: row.id, className: 'bd-export-item' },
                    h('article', { className: 'bd-export-row' + (row.id === lastExportId ? ' bd-export-new' : '') },
                      h('div', { className: 'bd-export-file' }, h('span', { className: 'bd-file-icon' }, '文'), h('div', null,
                        h('strong', null, row.filename),
                        h('small', null, `${statusText(row)}${row.dark_mode ? ' · 暗标模式' : ''} · ${bytesText(row.size_bytes ?? row.sizeBytes)} · ${formatTime(row.created_at)}${row.template_name ? ' · 参考模板 ' + row.template_name : ' · 内置版式'}`),
                        layoutText(row) ? h('small', { className: 'bd-export-layout' }, layoutText(row)) : null,
                        h('code', { title: '文字文档内容指纹' }, '文字文档指纹  ' + String(row.sha256 || '').slice(0, 24) + '…'),
                      )),
                      h('div', { className: 'bd-export-actions' },
                        row.isHistorical ? h(Badge, { tone: 'amber' }, '历史留存 · 非当前轮') : row.id === lastExportId ? h(Badge, { tone: 'teal' }, '本次新生成') : null,
                        h('button', { type: 'button', className: 'bd-btn bd-btn-primary bd-download-btn', onClick: () => downloadDocument(row, 'docx') }, '下载文字文档'),
                        h(Btn, { kind: 'ghost', className: 'bd-btn-danger', busy: busy === 'delete:' + row.id, disabled: Boolean(busy) || Boolean(activeJob), title: activeJob ? '后台任务执行中，请稍后再删除' : '删除这个导出文件及其渲染回读文件；正文与审计记录不受影响', onClick: () => deleteExport(row) }, '删除文件'),
                      ),
                    ),
                    renderPanel(row),
                  ))),
              ),
            ),
            h('aside', { className: 'bd-delivery-aside' },
              h('section', { className: 'bd-card' },
                h('div', { className: 'bd-eyebrow' }, '渲染引擎'),
                h('h3', null, '便携文档回读设置'),
                h('label', { className: 'bd-field' },
                  h('span', { className: 'bd-field-label' }, '优先引擎'),
                  h('select', { className: 'bd-input', value: renderEngine, onChange: (event) => setRenderEngine(event.target.value), disabled: Boolean(busy) },
                    h('option', { value: 'auto' }, '自动：先使用本机办公套件，失败后再尝试本机文字处理软件'),
                    h('option', { value: 'word' }, '优先使用本机文字处理软件（真实分页，较慢）'),
                  ),
                ),
                h('p', { className: 'bd-muted-text' }, '回读会检查：便携文档可打开、总页数、文本可提取、每个已采纳章节的编码与标题能定位、渲染前后文字文档内容指纹不变。'),
                h(Notice, { tone: 'warn' }, '这是审阅渲染，不等于采购方模板的最终文字文档版式；分页、页眉页脚、目录域与暗标仍须以最终文件人工复核。'),
              ),
              h('section', { className: 'bd-card bd-delivery-warning' },
                h('div', { className: 'bd-eyebrow' }, '重要提示 · 请先读我'), h('h3', null, '交付包的边界'),
                h('ul', null,
                  h('li', null, '“签认候选稿”只包含签认指纹对应的已采纳正文，并带有签认人、方式、时间和声明；它是系统签认，不是电子签章。'),
                  h('li', null, '“已采纳草案”和“完整草案（未签认）”均不是已签认候选；未采纳候选只是工作稿，不得当作投标承诺。'),
                  h('li', null, '可选用参考模板的基础版式（页面、页眉页脚、样式）；不保证还原采购方模板的目录域、页码域、暗标等全部最终格式要求。'),
                  h('li', null, '便携文档回读由本机文字处理软件或办公套件真实渲染；引擎不可用或章节未定位时，系统会明确显示失败或需复查，不会伪造通过。'),
                  h('li', null, '系统不会生成报价、商务偏离或资格业绩证明；封面与正文中的“待补充”须由投标人填全并逐页校对。'),
                ),
              ),
              h('section', { className: 'bd-card' }, h('div', { className: 'bd-card-head' }, h('h3', null, '提交前人工清单'), h(Badge, { tone: manualChecks.length === DELIVERY_CHECKLIST.length ? 'teal' : 'neutral' }, `已完成 ${manualChecks.length} / ${DELIVERY_CHECKLIST.length}`)),
                h('div', { className: 'bd-checklist-static' },
                  DELIVERY_CHECKLIST.map((text, index) => h('label', { key: text, htmlFor: `bd-delivery-check-${index}` },
                    h('input', { id: `bd-delivery-check-${index}`, type: 'checkbox', checked: manualChecks.includes(index), onChange: () => toggleManualCheck(index) }),
                    h('p', null, text),
                  )),
                ),
              ),
              h('div', { className: 'bd-footnote bd-footnote-inside' }, '下载文件建议使用桌面工作台，确认系统保存对话框后保存。'),
            ),
          ),
      );
    }

    function Icon() {
      return h('svg', {
        viewBox: '0 0 24 24', width: 18, height: 18, fill: 'none',
        stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round',
      },
        h('path', { d: 'M7 3h7l4 4v14a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z' }),
        h('path', { d: 'M14 3v4h4' }),
        h('path', { d: 'M9 12h6M9 16h6M9 8h2' }),
      );
    }

    const CSS = `
      .bd-app {
        --ink:#172033; --muted:#667085; --faint:#98a2b3; --line:#e4eaf2; --line-strong:#d5deeb;
        --blue:#225bd7; --blue-deep:#183f9e; --blue-soft:#eef4ff; --teal:#087f73; --teal-soft:#e9f8f4;
        --amber:#a55b07; --amber-soft:#fff5e5; --red:#b82d36; --red-soft:#fff0f1; --violet:#6241c5; --violet-soft:#f2edff;
        --paper:#ffffff; --canvas:#f4f7fb; --shadow:0 1px 2px rgba(18,38,73,.04),0 8px 28px rgba(29,52,93,.045);
        height:100vh; width:100%; overflow:hidden; color:var(--ink); background:var(--canvas);
        font-family:"Segoe UI","Microsoft YaHei UI","Microsoft YaHei","PingFang SC",sans-serif;
        font-size:14px; line-height:1.55; text-align:left; letter-spacing:0;
      }
      .bd-app *, .bd-app *::before, .bd-app *::after { box-sizing:border-box; }
      .bd-app :where(button, input, select, textarea) { font:inherit; color:inherit; letter-spacing:0; }
      .bd-app button { cursor:pointer; }
      .bd-app button:disabled { cursor:not-allowed; }
      .bd-app h1, .bd-app h2, .bd-app h3, .bd-app h4, .bd-app p { margin:0; }
      .bd-app a { color:inherit; text-decoration:none; }
      .bd-app svg { display:block; }
      .bd-frame { display:grid; grid-template-columns:224px minmax(0,1fr); height:100%; width:100%; }
      .bd-rail {
        position:relative; z-index:2; display:flex; flex-direction:column; min-height:0; overflow:hidden;
        color:#dbe6ff; background:linear-gradient(178deg,#12213f 0%,#0d1a33 58%,#0a172d 100%);
        box-shadow:inset -1px 0 rgba(255,255,255,.06);
      }
      .bd-brand { display:flex; align-items:center; gap:11px; padding:24px 20px 22px; }
      .bd-brand-mark {
        width:38px; height:38px; border-radius:11px; display:flex; align-items:center; justify-content:center; flex:0 0 auto;
        background:linear-gradient(145deg,#4d8bff,#225bd7); color:#fff; font-size:20px; font-weight:800; box-shadow:0 7px 18px rgba(33,91,215,.35);
      }
      .bd-brand-mark-light { width:46px; height:46px; font-size:24px; background:rgba(255,255,255,.95); color:#1e50c0; box-shadow:none; }
      .bd-brand-text { display:flex; flex-direction:column; min-width:0; }
      .bd-brand-text strong { color:#fff; font-size:15px; letter-spacing:.5px; }
      .bd-brand-text span { color:#8299c4; font-size:9px; letter-spacing:1.25px; margin-top:2px; }
      .bd-rail-section { color:#7389b2; font-size:10px; letter-spacing:1.4px; padding:10px 20px 8px; }
      .bd-nav { display:flex; flex-direction:column; gap:3px; padding:0 10px; }
      .bd-nav-item {
        display:flex; align-items:center; gap:10px; width:100%; border:0; background:transparent; color:#acbddd;
        border-radius:9px; padding:10px 11px; text-align:left; transition:background .16s,color .16s;
      }
      .bd-nav-item:hover { background:rgba(255,255,255,.07); color:#f4f8ff; }
      .bd-nav-active { background:linear-gradient(95deg,#2862db,#2255c5); color:#fff; box-shadow:0 7px 18px rgba(5,16,48,.28); }
      .bd-nav-no { font-family:Consolas,monospace; font-size:10px; opacity:.66; width:20px; }
      .bd-nav-label { font-size:13px; flex:1; }
      .bd-nav-warn { background:#f0a44e; color:#3b260c; border-radius:20px; font-size:10px; font-weight:700; min-width:18px; text-align:center; padding:1px 5px; }
      .bd-rail-foot {
        margin-top:auto; padding:18px 18px 20px; border-top:1px solid rgba(255,255,255,.08);
        display:flex; flex-direction:column; gap:9px; font-size:11.5px; color:#92a6ca;
      }
      .bd-rail-project { color:#eef4ff; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
      .bd-rail-stage { align-self:flex-start; padding:2px 8px; border-radius:5px; background:rgba(79,126,233,.18); color:#b9d0ff; }
      .bd-rail-health { display:flex; align-items:center; gap:6px; }
      .bd-rail-health::before { content:""; width:6px; height:6px; border-radius:50%; background:#36d3ae; box-shadow:0 0 0 3px rgba(54,211,174,.12); }
      .bd-main { position:relative; display:flex; flex-direction:column; min-width:0; min-height:0; background:radial-gradient(1200px 420px at 68% -120px,#eaf1ff 0%,transparent 70%),var(--canvas); }
      .bd-head { height:72px; flex:0 0 auto; display:flex; align-items:center; justify-content:space-between; gap:18px; padding:0 28px; background:rgba(255,255,255,.88); border-bottom:1px solid var(--line); backdrop-filter:blur(14px); z-index:5; }
      .bd-head-title-wrap { display:flex; align-items:center; gap:16px; min-width:0; }
      .bd-back { border:0; background:transparent; color:#52627b; padding:6px 0; font-size:12px; white-space:nowrap; }
      .bd-back:hover { color:var(--blue); }
      .bd-head-titles { min-width:0; }
      .bd-head-titles h1 { font-size:17px; line-height:1.25; font-weight:700; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:48vw; }
      .bd-head-sub { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin-top:3px; font-size:10.5px; color:var(--muted); }
      .bd-head-actions { display:flex; align-items:center; justify-content:flex-end; gap:9px; flex-wrap:wrap; }
      .bd-template-picker { display:flex; align-items:center; gap:5px; color:#6f8098; font-size:10px; }
      .bd-template-picker select { width:auto; max-width:190px; background:#f9fbff; }
      .bd-model-pill { display:flex; align-items:center; gap:7px; padding:5px 10px; border:1px solid var(--line); background:#f9fbff; border-radius:9px; max-width:240px; }
      .bd-model-pill-dot { width:7px; height:7px; border-radius:50%; background:#12a594; flex:0 0 auto; }
      .bd-model-pill-warn .bd-model-pill-dot { background:#e69a32; }
      .bd-model-pill small { display:block; font-size:9px; line-height:1.2; color:var(--muted); }
      .bd-model-pill strong { display:block; font-size:10.5px; line-height:1.3; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:190px; }
      .bd-scroll { flex:1; min-height:0; overflow:auto; padding:24px 28px 84px; scrollbar-color:#c6d2e3 transparent; scrollbar-width:thin; }
      .bd-page { width:100%; max-width:1480px; margin:0 auto; }
      .bd-page-head { display:flex; justify-content:space-between; align-items:flex-start; gap:22px; margin-bottom:17px; }
      .bd-page-head h2 { font-size:26px; line-height:1.25; letter-spacing:-.5px; margin-top:4px; }
      .bd-page-head p { color:var(--muted); font-size:12.5px; max-width:760px; margin-top:6px; }
      .bd-eyebrow { font-size:10px; line-height:1.4; letter-spacing:1.25px; text-transform:uppercase; font-weight:700; color:var(--blue); }
      .bd-head-actions { flex:0 0 auto; }
      .bd-card { background:var(--paper); border:1px solid var(--line); border-radius:14px; padding:20px; box-shadow:var(--shadow); margin-bottom:16px; }
      .bd-card-head { display:flex; align-items:flex-start; justify-content:space-between; gap:16px; margin-bottom:14px; }
      .bd-card-head-wrap { flex-wrap:wrap; }
      .bd-card-head h3, .bd-card > h3 { font-size:15px; line-height:1.4; }
      .bd-card-head p { font-size:11.5px; color:var(--muted); margin-top:3px; }
      .bd-card > h3 + p { margin-top:5px; }
      .bd-legend { display:flex; gap:14px; font-size:10.5px; color:var(--muted); padding-top:4px; white-space:nowrap; }
      .bd-legend span { display:flex; align-items:center; gap:5px; }
      .bd-dot { width:6px; height:6px; border-radius:50%; display:inline-block; }
      .bd-dot-blue { background:#4e84ec; } .bd-dot-teal { background:#20a898; }
      .bd-muted-text { color:var(--muted); font-size:11px; font-weight:400; }
      .bd-tag { display:inline-flex; align-items:center; padding:1px 6px; border-radius:4px; background:#eaf1ff; color:#315da9; font-size:9.5px; }
      .bd-badge { display:inline-flex; align-items:center; justify-content:center; align-self:flex-start; white-space:nowrap; padding:2px 7px; border-radius:5px; font-size:10px; line-height:1.5; font-weight:600; border:1px solid transparent; }
      .bd-badge-neutral { background:#f2f4f7; color:#5d6b82; border-color:#e6eaf0; }
      .bd-badge-blue { background:#ecf3ff; color:#235ab8; border-color:#d8e5ff; }
      .bd-badge-teal { background:#eaf8f4; color:#08796e; border-color:#d1f0e8; }
      .bd-badge-amber { background:#fff5e4; color:#9c5a10; border-color:#f8e3bd; }
      .bd-badge-red, .bd-badge-error { background:#fff0f1; color:#b3313a; border-color:#f8d9dc; }
      .bd-badge-violet, .bd-badge-purple { background:#f0edff; color:#5d47b2; border-color:#e3dcfb; }
      .bd-btn { display:inline-flex; align-items:center; justify-content:center; gap:6px; border-radius:8px; padding:8px 13px; border:1px solid var(--line-strong); background:#fff; color:#34435b; font-size:12px; font-weight:600; line-height:1.35; white-space:nowrap; transition:background .15s,border-color .15s,box-shadow .15s,transform .1s; }
      .bd-btn:hover:not(:disabled) { border-color:#b8c9e4; background:#f8faff; }
      .bd-btn:active:not(:disabled) { transform:translateY(1px); }
      .bd-btn:disabled { opacity:.52; }
      .bd-btn-primary { color:#fff; border-color:#225bd7; background:linear-gradient(135deg,#2c6be4,#2253c4); box-shadow:0 5px 13px rgba(34,88,208,.2); }
      .bd-btn-primary:hover:not(:disabled) { color:#fff; border-color:#1d52c5; background:linear-gradient(135deg,#245fd2,#1a48af); }
      .bd-btn-ghost { background:transparent; border-color:transparent; color:#3d5f96; padding-left:8px; padding-right:8px; }
      .bd-btn-ghost:hover:not(:disabled) { background:#edf3ff; border-color:transparent; }
      .bd-btn-danger { color:#b33440; }
      .bd-btn-danger:hover:not(:disabled) { background:#fff0f1; color:#9f2632; }
      .bd-btn-hero { background:#fff; color:#1c4ab1; border-color:#fff; padding:11px 18px; border-radius:9px; box-shadow:0 10px 30px rgba(0,10,40,.18); font-size:13px; }
      .bd-btn-hero:hover:not(:disabled) { background:#eff5ff; border-color:#fff; }
      .bd-link, .bd-link-btn { border:0; background:transparent; padding:0; color:var(--blue); font-size:11.5px; font-weight:600; }
      .bd-link:hover, .bd-link-btn:hover { color:#1644a7; text-decoration:underline; }
      .bd-link-btn { font-size:11px; white-space:nowrap; }
      .bd-icon-btn { width:30px; height:30px; border:0; border-radius:8px; background:#f1f5fa; color:#60708a; display:inline-flex; align-items:center; justify-content:center; font-size:17px; }
      .bd-icon-btn:hover { background:#e7eefb; color:#264d8f; }
      .bd-notice { display:flex; align-items:flex-start; gap:9px; padding:10px 12px; border-radius:9px; border:1px solid #dce8fb; background:#f1f6ff; color:#31517f; font-size:11.5px; margin-bottom:12px; }
      .bd-notice-dot { width:6px; height:6px; margin-top:5px; border-radius:50%; background:#4c86ef; flex:0 0 auto; }
      .bd-notice-body { flex:1; min-width:0; }
      .bd-notice-teal { border-color:#cdebe4; background:#edf9f6; color:#236156; } .bd-notice-teal .bd-notice-dot { background:#16a08d; }
      .bd-notice-warn, .bd-notice-amber { border-color:#f2dfb8; background:#fff9ed; color:#7a5418; } .bd-notice-warn .bd-notice-dot, .bd-notice-amber .bd-notice-dot { background:#d9952f; }
      .bd-notice-error, .bd-notice-red { border-color:#f3d5d8; background:#fff3f4; color:#97343d; } .bd-notice-error .bd-notice-dot, .bd-notice-red .bd-notice-dot { background:#d55761; }
      .bd-empty { display:flex; flex-direction:column; align-items:center; justify-content:center; text-align:center; padding:42px 22px; }
      .bd-empty-compact { padding:24px 18px; }
      .bd-empty-mark { width:38px; height:38px; border-radius:12px; display:flex; align-items:center; justify-content:center; background:#edf3ff; color:#5580d6; font-size:19px; margin-bottom:10px; }
      .bd-empty-title { font-size:13px; font-weight:700; color:#35435b; }
      .bd-empty-text { max-width:520px; margin-top:4px; font-size:11.5px; color:var(--muted); }
      .bd-empty-actions { display:flex; align-items:center; justify-content:center; gap:8px; flex-wrap:wrap; margin-top:13px; }
      .bd-loading { min-height:170px; display:flex; align-items:center; justify-content:center; gap:9px; color:var(--muted); font-size:12px; }
      .bd-spinner { width:12px; height:12px; display:inline-block; border-radius:50%; border:1.6px solid rgba(255,255,255,.4); border-top-color:currentColor; animation:bd-spin .8s linear infinite; flex:0 0 auto; }
      .bd-spinner-large { width:18px; height:18px; border-width:2px; color:#4c7ede; border-color:#d7e3f7; border-top-color:#3f74db; }
      @keyframes bd-spin { to { transform:rotate(360deg); } }
      .bd-toast { position:fixed; right:24px; top:84px; z-index:3000; display:flex; align-items:center; gap:9px; max-width:min(520px,calc(100vw - 36px)); padding:11px 13px; background:#16233c; color:#f2f6fd; border-radius:10px; box-shadow:0 16px 48px rgba(10,24,48,.28); font-size:12px; }
      .bd-toast-info { background:#182943; } .bd-toast-success { background:#0c665c; } .bd-toast-error { background:#9a323b; } .bd-toast-warn { background:#855614; }
      .bd-toast-icon { width:18px; height:18px; border-radius:50%; background:rgba(255,255,255,.15); display:inline-flex; align-items:center; justify-content:center; font-size:11px; flex:0 0 auto; }
      .bd-toast-text { flex:1; } .bd-toast-close { border:0; background:transparent; color:#dce8fa; font-size:18px; line-height:1; padding:0 2px; }
      .bd-footnote { color:#8a97aa; font-size:10.5px; margin-top:16px; }
      .bd-footnote-inside { margin-top:0; padding:2px 3px; line-height:1.7; }
      .bd-home { height:100%; overflow:auto; background:radial-gradient(1100px 350px at 78% -10%,#e3edff 0%,transparent 70%),var(--canvas); scrollbar-color:#c6d2e3 transparent; scrollbar-width:thin; }
      .bd-home-hero { position:relative; overflow:hidden; max-width:1500px; margin:0 auto; padding:36px 36px 33px; display:flex; align-items:center; justify-content:space-between; gap:24px; color:#fff; background:linear-gradient(120deg,#0f2141 0%,#153568 54%,#1d4c92 100%); border-radius:0 0 26px 26px; }
      .bd-home-hero::after { content:""; position:absolute; right:-80px; top:-150px; width:420px; height:420px; border-radius:50%; border:80px solid rgba(105,157,255,.12); pointer-events:none; }
      .bd-home-hero::before { content:""; position:absolute; right:230px; bottom:-180px; width:380px; height:380px; border-radius:50%; border:60px solid rgba(67,192,196,.07); pointer-events:none; }
      .bd-home-brand { position:relative; z-index:1; display:flex; align-items:center; gap:17px; }
      .bd-home-brand h1 { font-size:29px; line-height:1.3; letter-spacing:-.5px; margin-top:3px; }
      .bd-home-brand p { max-width:680px; margin-top:7px; color:#bfd0ec; font-size:12.5px; }
      .bd-home-kicker { color:#8eb1ea; font-size:10px; letter-spacing:1.8px; font-weight:700; }
      .bd-home-hero-actions { position:relative; z-index:1; flex:0 0 auto; }
      .bd-home-body { max-width:1500px; margin:0 auto; padding:24px 36px 40px; }
      .bd-home-section-head { display:flex; align-items:center; justify-content:space-between; gap:16px; margin-bottom:14px; }
      .bd-home-section-head h2 { font-size:18px; }
      .bd-home-section-head p { color:var(--muted); font-size:11.5px; margin-top:2px; }
      .bd-home-empty { background:#fff; border:1px dashed #cfdaea; border-radius:14px; padding:22px; }
      .bd-project-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:15px; }
      .bd-project-card { display:block; width:100%; text-align:left; background:#fff; border:1px solid var(--line); border-radius:14px; padding:17px 18px 15px; box-shadow:var(--shadow); transition:transform .16s,border-color .16s,box-shadow .16s; }
      .bd-project-card:hover { transform:translateY(-2px); border-color:#bdd0ef; box-shadow:0 12px 34px rgba(34,70,130,.11); }
      .bd-project-card-top { display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:11px; }
      .bd-project-model { color:#8a98ad; font-family:Consolas,monospace; font-size:9.5px; max-width:180px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
      .bd-project-card h3 { font-size:16px; line-height:1.45; margin-bottom:4px; }
      .bd-project-meta { display:flex; flex-wrap:wrap; gap:5px 12px; min-height:18px; color:var(--muted); font-size:10.5px; }
      .bd-project-progress-row { display:flex; align-items:center; gap:7px; margin-top:15px; font-size:10.5px; color:var(--muted); }
      .bd-project-progress-row strong { color:#2f405b; font-size:12px; }
      .bd-project-percent { margin-left:auto; font-weight:600; color:#315b9f; }
      .bd-progress { height:5px; background:#edf1f7; border-radius:99px; overflow:hidden; margin-top:9px; }
      .bd-progress i { display:block; height:100%; background:linear-gradient(90deg,#3a7dea,#13a89a); border-radius:inherit; transition:width .35s ease; }
      .bd-progress-wide { height:7px; margin-top:17px; }
      .bd-progress-caption { display:flex; justify-content:space-between; align-items:center; margin-top:6px; color:var(--muted); font-size:10.5px; }
      .bd-progress-caption strong { color:#264e95; }
      .bd-project-card-foot { display:flex; flex-wrap:wrap; gap:5px 12px; margin-top:12px; color:#8794a8; font-size:10px; }
      .bd-home-trust { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:14px; margin-top:25px; }
      .bd-home-trust > div { display:flex; flex-direction:column; gap:4px; padding:2px 0; }
      .bd-home-trust strong { font-size:11.5px; color:#42526d; }
      .bd-home-trust span { color:var(--muted); font-size:10.5px; }
      .bd-modal-layer, .bd-modal-back { position:fixed; inset:0; z-index:2200; display:flex; align-items:center; justify-content:center; padding:24px; background:rgba(13,25,49,.5); backdrop-filter:blur(4px); }
      .bd-modal { width:min(690px,96vw); max-height:90vh; display:flex; flex-direction:column; overflow:hidden; background:#fff; border:1px solid rgba(255,255,255,.6); border-radius:16px; box-shadow:0 28px 90px rgba(6,20,48,.33); }
      .bd-modal-md { width:min(650px,96vw); } .bd-modal-wide { width:min(1010px,96vw); }
      .bd-modal-head { display:flex; align-items:flex-start; justify-content:space-between; gap:18px; padding:21px 22px 15px; border-bottom:1px solid #edf1f6; }
      .bd-modal-head h2 { font-size:20px; margin-top:2px; } .bd-modal-head h3 { font-size:17px; margin-top:2px; }
      .bd-modal-head p { color:var(--muted); font-size:11.5px; margin-top:4px; }
      .bd-modal-body { flex:1; min-height:0; overflow:auto; padding:19px 22px; }
      .bd-modal-foot { display:flex; justify-content:flex-end; align-items:center; gap:8px; padding:14px 22px; border-top:1px solid #edf1f6; background:#fbfcfe; }
      .bd-model-pill-button { appearance:none; color:inherit; font:inherit; cursor:pointer; text-align:left; transition:border-color .15s ease,box-shadow .15s ease,background .15s ease; }
      .bd-model-pill-button:hover { border-color:#a8bde3; background:#fff; box-shadow:0 3px 10px rgba(39,76,143,.08); }
      .bd-model-pill-button:focus-visible { outline:2px solid #6b96eb; outline-offset:2px; }
      .bd-model-config-modal { width:min(900px,96vw); }
      .bd-model-config-current { display:flex; align-items:center; justify-content:space-between; gap:16px; padding:14px 16px; margin-bottom:12px; border:1px solid #d9e5f7; border-radius:12px; background:linear-gradient(115deg,#f3f8ff,#f8fbff); }
      .bd-model-config-current > div:first-child { display:flex; flex-direction:column; gap:3px; min-width:0; }
      .bd-model-config-current-label { color:var(--blue); font-size:10px; font-weight:700; letter-spacing:.8px; }
      .bd-model-config-current strong { font-size:14px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
      .bd-model-config-current-route { color:var(--muted); font-size:11px; }
      .bd-model-config-note { display:flex; flex-direction:column; gap:3px; margin-bottom:13px; color:#75849a; font-size:10.5px; line-height:1.6; }
      .bd-model-config-editor { padding:16px 16px 4px; margin:4px 0 16px; border:1px solid #b8cef0; border-radius:12px; background:#f7faff; }
      .bd-model-config-editor-head { display:flex; align-items:flex-start; justify-content:space-between; gap:14px; margin-bottom:14px; }
      .bd-model-config-editor-head h3 { font-size:15px; }
      .bd-model-config-editor-head span { color:var(--muted); font-size:10.5px; line-height:1.55; max-width:420px; text-align:right; }
      .bd-model-config-grid { grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; align-items:start; }
      .bd-model-config-check { display:inline-flex; align-items:center; gap:7px; margin:2px 0 13px; color:#3f4f69; font-size:11.5px; cursor:pointer; }
      .bd-model-config-editor-actions { display:flex; justify-content:flex-end; gap:8px; padding-top:12px; border-top:1px solid #dce8f8; }
      .bd-model-config-list { display:flex; flex-direction:column; gap:11px; }
      .bd-model-config-item { display:flex; justify-content:space-between; gap:18px; align-items:flex-start; padding:15px 16px; border:1px solid var(--line); border-radius:12px; background:#fff; box-shadow:var(--shadow); }
      .bd-model-config-item-active { border-color:#8fcfc0; background:linear-gradient(112deg,#fbfffd,#f5fcfa); box-shadow:0 5px 16px rgba(20,129,112,.07); }
      .bd-model-config-main { min-width:0; }
      .bd-model-config-title { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
      .bd-model-config-title strong { font-size:14.5px; color:#1e304b; }
      .bd-model-config-route { margin-top:5px; color:#31558e; font-size:11px; font-weight:600; overflow-wrap:anywhere; }
      .bd-model-config-params { display:flex; flex-wrap:wrap; gap:5px 15px; margin-top:6px; color:#78879e; font-size:10.5px; }
      .bd-model-config-hint { margin-top:7px; color:#718397; font-size:10.5px; line-height:1.5; }
      .bd-model-config-actions { display:flex; flex-wrap:wrap; justify-content:flex-end; align-items:center; gap:6px; flex:0 0 auto; }
      .bd-model-config-confirm { display:flex; flex-direction:column; align-items:flex-end; gap:6px; max-width:230px; padding:8px 9px; border:1px solid #f0c9cf; border-radius:8px; background:#fff8f9; color:#8e4b56; font-size:10px; line-height:1.5; text-align:right; }
      .bd-model-config-confirm > :not(span) { margin-left:2px; }
      .bd-model-config-foot-note { margin-right:auto; color:#8794a8; font-size:10.5px; line-height:1.5; }
      @media (max-width:780px) { .bd-model-config-grid { grid-template-columns:1fr; } .bd-model-config-current, .bd-model-config-item { flex-direction:column; align-items:stretch; } .bd-model-config-actions { justify-content:flex-start; } .bd-model-config-editor-head { flex-direction:column; } .bd-model-config-editor-head span { text-align:left; } }
      .bd-modal-sub { line-height:1.6; }
      .bd-form-grid { display:grid; grid-template-columns:1fr 1fr; gap:13px 14px; }
      .bd-field { display:flex; flex-direction:column; gap:5px; margin-bottom:13px; }
      .bd-form-grid .bd-field { margin-bottom:0; }
      .bd-field-label, .bd-form-label { font-size:11.5px; font-weight:600; color:#3f4f69; }
      .bd-form-label { display:block; margin-bottom:6px; margin-top:15px; }
      .bd-field-hint, .bd-form-hint { color:var(--muted); font-size:10.5px; line-height:1.55; margin-top:5px; }
      .bd-input { width:100%; border:1px solid #d5dfed; border-radius:8px; background:#fff; padding:8px 10px; font-size:12px; line-height:1.5; color:#26354d; outline:none; transition:border-color .15s,box-shadow .15s; }
      .bd-input:focus { border-color:#85a8e9; box-shadow:0 0 0 3px rgba(52,108,222,.1); }
      .bd-input::placeholder { color:#a5b0c1; }
      .bd-textarea { resize:vertical; min-height:94px; line-height:1.75; }
      .bd-textarea-req { min-height:180px; font-family:"Microsoft YaHei",sans-serif; line-height:1.85; }
      .bd-input-small { padding:5px 8px; font-size:11px; }
      .bd-form-hint { margin-bottom:4px; }
      .bd-tone-neutral { border-color:#dce4ef; } .bd-tone-teal { border-top:2px solid #22a390; } .bd-tone-blue { border-top:2px solid #4c82e8; } .bd-tone-purple { border-top:2px solid #8064d8; } .bd-tone-amber { border-top:2px solid #e0a04e; } .bd-tone-red { border-top:2px solid #df6b75; }
      .bd-stat-grid, .bd-outline-summary, .bd-check-summary-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:12px; margin-bottom:16px; }
      .bd-stat { min-width:0; background:#fff; border:1px solid var(--line); border-radius:12px; padding:13px 15px; box-shadow:0 1px 2px rgba(18,38,73,.025); }
      .bd-stat-label { color:var(--muted); font-size:10.5px; }
      .bd-stat-value { font-size:23px; line-height:1.35; font-weight:720; color:#1d2e49; margin-top:2px; letter-spacing:-.4px; }
      .bd-stat-note { color:#8794a8; font-size:10px; line-height:1.45; margin-top:2px; }
      .bd-hero-card { display:flex; align-items:center; justify-content:space-between; gap:20px; position:relative; overflow:hidden; padding:22px 24px; margin-bottom:15px; border-radius:14px; color:#fff; background:linear-gradient(112deg,#15294b 0%,#1d4585 60%,#2761b2 100%); box-shadow:0 12px 32px rgba(26,56,108,.16); }
      .bd-hero-card::after { content:""; position:absolute; width:230px; height:230px; right:70px; top:-150px; border-radius:50%; border:42px solid rgba(122,175,255,.13); }
      .bd-hero-card .bd-eyebrow { color:#8fb9ff; }
      .bd-hero-card h2 { font-size:21px; line-height:1.4; margin-top:4px; }
      .bd-hero-card p { color:#c3d4ee; font-size:11.5px; max-width:700px; margin-top:5px; }
      .bd-hero-actions { position:relative; z-index:1; display:flex; align-items:center; gap:8px; flex-wrap:wrap; justify-content:flex-end; }
      .bd-overview-grid { display:grid; grid-template-columns:minmax(0,1.2fr) minmax(300px,.8fr); gap:16px; align-items:start; }
      .bd-overview-grid-even { grid-template-columns:1fr 1fr; }
      .bd-overview-grid .bd-card { height:100%; }
      .bd-steps { display:grid; grid-template-columns:repeat(4,1fr); gap:8px; }
      .bd-step { position:relative; display:flex; flex-direction:column; align-items:flex-start; gap:7px; padding:10px 9px; border:1px solid #e5ecf6; border-radius:9px; background:#f9fbfe; text-align:left; min-width:0; }
      .bd-step:hover { background:#f1f6ff; border-color:#c7d8f0; }
      .bd-step-done { background:#f1faf7; border-color:#cdece4; }
      .bd-step-no { display:inline-flex; width:22px; height:22px; align-items:center; justify-content:center; border-radius:6px; background:#e7eef9; color:#55719e; font-family:Consolas,monospace; font-size:9.5px; font-weight:700; }
      .bd-step-done .bd-step-no { background:#19a18d; color:#fff; }
      .bd-step-text { display:flex; flex-direction:column; gap:2px; min-width:0; }
      .bd-step-text strong { font-size:11.5px; } .bd-step-text span { font-size:10px; color:var(--muted); line-height:1.45; }
      .bd-step-arrow { display:none; }
      .bd-gate-list { display:flex; flex-direction:column; gap:0; }
      .bd-gate-row { display:flex; align-items:flex-start; gap:9px; padding:9px 0; border-bottom:1px solid #eff3f8; }
      .bd-gate-row:last-child { border-bottom:0; }
      .bd-gate-icon, .bd-gate-dot { flex:0 0 auto; width:20px; height:20px; display:inline-flex; align-items:center; justify-content:center; border-radius:6px; background:#f0f3f8; color:#8390a4; font-size:11px; font-weight:700; margin-top:1px; }
      .bd-gate-icon.ok, .bd-gate-dot.bd-gate-ok { background:#e5f7f2; color:#0c8a79; }
      .bd-gate-icon.warn { background:#fff3df; color:#b77a18; }
      .bd-gate-row strong { display:block; font-size:11.5px; } .bd-gate-row small { display:block; color:var(--muted); font-size:10px; line-height:1.5; margin-top:1px; }
      .bd-rule-caveat { margin:5px 0 2px; color:#8a6a2d; background:#fff8e8; border:1px solid #f6e3b8; border-radius:7px; padding:7px 9px; font-size:10px; line-height:1.6; }
      .bd-rule-rollup { margin-top:10px; padding-top:10px; border-top:1px solid #eff3f8; }
      .bd-rule-rollup-title { color:#42536d; font-size:10.5px; font-weight:650; }
      .bd-rule-counts { display:flex; flex-wrap:wrap; gap:5px; margin-top:7px; }
      .bd-rule-count { display:inline-flex; padding:2px 6px; border-radius:5px; background:#f1f4f8; color:#637287; font-size:9.5px; }
      .bd-rule-count-pass { background:#e9f7f2; color:#08796e; } .bd-rule-count-fail { background:#fff0f0; color:#b63b3b; } .bd-rule-count-human { background:#fff4df; color:#9b6a19; }
      .bd-rules-details { margin-top:9px; } .bd-rules-details summary { cursor:pointer; color:#4269b5; font-size:10px; line-height:1.6; }
      .bd-rules-list { max-height:360px; overflow:auto; margin-top:7px; padding-right:3px; display:flex; flex-direction:column; gap:6px; }
      .bd-rule-item { padding:7px 8px; border:1px solid #edf1f6; border-radius:7px; background:#fcfdff; }
      .bd-rule-item-head { display:flex; align-items:flex-start; justify-content:space-between; gap:6px; }
      .bd-rule-item-head strong { font-size:10px; line-height:1.5; color:#344760; }
      .bd-rule-item p { margin:3px 0 0; color:#7a899e; font-size:9.5px; line-height:1.55; }
      .bd-rule-item small { display:block; margin-top:3px; color:#8e6d38; font-size:9px; line-height:1.5; }
      .bd-rule-fail { border-color:#f3d4d4; background:#fffafa; } .bd-rule-error { background:#f8f9fc; }
      .bd-rule-next { display:flex; align-items:flex-start; justify-content:space-between; gap:7px; margin-top:6px; padding-top:6px; border-top:1px dashed #e1e9f3; color:#526984; font-size:9.5px; line-height:1.55; }
      .bd-rule-next .bd-link-btn { flex:0 0 auto; white-space:nowrap; font-size:9.5px; }
      .bd-policy-library { margin:7px 0 10px; padding:9px 10px; border:1px solid #dbe7f6; border-radius:9px; background:#f7faff; }
      .bd-policy-library-head { display:flex; align-items:center; justify-content:space-between; gap:7px; margin-bottom:3px; font-size:11px; }
      .bd-policy-library .bd-muted-text { font-size:9.5px; line-height:1.6; margin:2px 0 6px; }
      .bd-policy-template-row { display:flex; align-items:flex-end; gap:6px; flex-wrap:wrap; }
      .bd-policy-template-row .bd-field { flex:1 1 230px; margin:0; min-width:190px; }
      .bd-policy-template-list { display:flex; flex-direction:column; gap:5px; margin-top:7px; }
      .bd-policy-template-item { display:flex; align-items:flex-start; justify-content:space-between; gap:8px; padding:7px 8px; border:1px solid #e4edf8; border-radius:7px; background:#fff; }
      .bd-policy-template-item strong { font-size:10.5px; color:#314a68; }
      .bd-policy-template-item .bd-muted-text { font-size:9.5px; line-height:1.5; margin:3px 0 0; }
      .bd-policy-template-actions { display:flex; align-items:center; justify-content:flex-end; gap:4px; flex:0 0 auto; flex-wrap:wrap; }
      .bd-policy-template-actions .bd-btn { padding:3px 6px; font-size:9.5px; }
      .bd-policy-template-editor { margin-top:8px; padding:9px 10px; border:1px solid #d6e4f7; border-radius:8px; background:#fff; }
      .bd-policy-template-editor h4 { margin:0 0 3px; color:#2d496b; font-size:11px; }
      .bd-policy-template-fields { display:flex; gap:7px; flex-wrap:wrap; }
      .bd-policy-template-fields .bd-field { flex:1 1 150px; margin-bottom:6px; }
      .bd-policy-template-editor .bd-field { margin-bottom:6px; }
      .bd-rule-stale { margin-top:8px; font-size:10px; }
      .bd-gate-foot, .bd-check-time { display:flex; justify-content:space-between; align-items:center; gap:10px; border-top:1px solid #eff3f8; padding-top:10px; margin-top:2px; color:#8a98ac; font-size:10px; }
      .bd-timeline { display:flex; flex-direction:column; gap:0; }
      .bd-timeline-row { position:relative; display:flex; align-items:flex-start; gap:10px; padding:0 0 13px 4px; }
      .bd-timeline-row::before { content:""; position:absolute; left:7px; top:8px; bottom:-1px; width:1px; background:#e9eef6; }
      .bd-timeline-row:last-child::before { display:none; }
      .bd-timeline-dot { position:relative; z-index:1; width:7px; height:7px; border-radius:50%; background:#6492ea; box-shadow:0 0 0 3px #edf3ff; margin-top:5px; flex:0 0 auto; }
      .bd-timeline-text { display:flex; flex-direction:column; gap:1px; font-size:11px; color:#40506a; } .bd-timeline-text small { color:#8d9aad; font-size:9.5px; }
      .bd-job-list { display:flex; flex-direction:column; gap:7px; }
      .bd-job-row { display:flex; align-items:flex-start; gap:9px; padding:8px 9px; border:1px solid #edf1f7; background:#fbfcfe; border-radius:8px; }
      .bd-job-state { width:20px; height:20px; flex:0 0 auto; display:inline-flex; align-items:center; justify-content:center; border-radius:50%; background:#eef2f8; color:#7c8ba2; font-size:10px; font-weight:700; }
      .bd-job-state.is-succeeded { background:#e3f7f1; color:#0f8a77; } .bd-job-state.is-failed { background:#ffecf0; color:#b33844; } .bd-job-state.is-cancelled { background:#f1f2f5; color:#7b8493; }
      .bd-job-text { min-width:0; } .bd-job-text strong { display:block; font-size:11px; } .bd-job-text small { display:block; color:var(--muted); font-size:10px; overflow-wrap:anywhere; }
      .bd-jobdock { position:absolute; z-index:8; left:20px; right:20px; bottom:14px; display:flex; align-items:center; justify-content:space-between; gap:14px; padding:10px 13px; border:1px solid #d8e4f7; border-radius:11px; background:rgba(250,252,255,.96); box-shadow:0 8px 30px rgba(32,62,112,.14); backdrop-filter:blur(12px); }
      .bd-jobdock-main { display:flex; align-items:center; gap:9px; min-width:0; flex:1; }
      .bd-jobdock-text { display:flex; flex-direction:column; min-width:0; gap:1px; font-size:11px; color:#40506a; } .bd-jobdock-text small { color:var(--muted); font-size:10px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
      .bd-jobdock-progress { width:90px; height:4px; border-radius:99px; background:#e7eef8; overflow:hidden; flex:0 0 auto; } .bd-jobdock-progress i { display:block; height:100%; background:#4280e8; }
      .bd-jobdock-actions { display:flex; align-items:center; justify-content:flex-end; gap:5px; flex-wrap:wrap; flex:0 0 auto; }
      .bd-jobdock-paused { width:19px; height:19px; display:inline-flex; align-items:center; justify-content:center; border-radius:50%; background:#fff1d8; color:#996116; font-size:11px; font-weight:700; flex:0 0 auto; }
      .bd-task-entry { display:inline-flex; align-items:center; gap:5px; flex-wrap:wrap; }
      .bd-task-count { display:inline-flex; align-items:center; padding:1px 6px; border-radius:99px; background:#eef1f6; color:#596b84; font-size:9.5px; font-weight:650; line-height:1.7; white-space:nowrap; }
      .bd-task-count-active { background:#e5efff; color:#235ab8; }
      .bd-task-count-paused { background:#fff1d8; color:#986017; }
      .bd-task-count-failed { background:#ffeaec; color:#b53a43; }
      .bd-btn-hero .bd-task-count { background:rgba(255,255,255,.16); color:#f3f8ff; }
      .bd-task-modal { width:min(980px,96vw); max-height:92vh; }
      .bd-task-body { display:flex; flex-direction:column; gap:12px; background:#f8fafd; }
      .bd-task-toolbar { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
      .bd-task-worker { display:flex; align-items:center; gap:9px; }
      .bd-task-worker strong { display:block; font-size:12px; color:#273b58; }
      .bd-task-worker small { display:block; margin-top:2px; color:var(--muted); font-size:10px; }
      .bd-task-worker-dot { width:9px; height:9px; border-radius:50%; background:#9ba8b9; flex:0 0 auto; }
      .bd-task-worker-dot.is-online { background:#18a391; box-shadow:0 0 0 3px rgba(24,163,145,.13); }
      .bd-task-stats { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:9px; }
      .bd-task-stat { display:flex; flex-direction:column; gap:2px; padding:10px 12px; border:1px solid #e2eaf5; border-radius:10px; background:#fff; }
      .bd-task-stat strong { font-size:20px; line-height:1.2; color:#253956; }
      .bd-task-stat-label { font-size:10.5px; color:#5d6d85; }
      .bd-task-stat small { font-size:9.5px; color:#8996a8; }
      .bd-task-stat-blue { border-top:2px solid #4c82e8; }
      .bd-task-stat-amber { border-top:2px solid #e0a04e; }
      .bd-task-stat-red { border-top:2px solid #df6b75; }
      .bd-task-stat-neutral { border-top:2px solid #a9b5c6; }
      .bd-task-filters { display:flex; align-items:flex-end; gap:10px; flex-wrap:wrap; }
      .bd-task-filters label { display:flex; flex-direction:column; gap:4px; font-size:10px; color:#728197; }
      .bd-task-filters .bd-select { min-width:190px; }
      .bd-task-scope-note { display:flex; flex-direction:column; gap:4px; font-size:10px; color:#728197; }
      .bd-task-scope-note strong { display:inline-flex; align-items:center; min-height:34px; padding:0 12px; border:1px solid #cfe1f6; border-radius:8px; background:#f4f9ff; color:#315987; font-size:11px; font-weight:600; }
      .bd-task-filter-note { margin-left:auto; padding-bottom:7px; color:#8b98aa; font-size:10px; }
      .bd-task-list { display:flex; flex-direction:column; gap:9px; }
      .bd-task-row { display:flex; flex-wrap:wrap; align-items:flex-start; justify-content:space-between; gap:12px 14px; padding:12px 13px; border:1px solid #e1e9f3; border-radius:11px; background:#fff; }
      .bd-task-row-stale { border-color:#f1c7cc; background:#fff9f9; }
      .bd-task-row-main { min-width:0; flex:1; }
      .bd-task-row-title { display:flex; align-items:center; gap:7px; flex-wrap:wrap; }
      .bd-task-row-title strong { font-size:12.5px; color:#213754; }
      .bd-task-id { font-family:Consolas,monospace; font-size:10px; color:#6e7e94; }
      .bd-task-project { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-top:5px; color:#405878; font-size:11px; }
      .bd-task-project small { color:#8a98ac; font-size:9.5px; }
      .bd-task-progress { display:flex; align-items:center; gap:8px; margin-top:8px; }
      .bd-task-progress .bd-progress { flex:1; margin-top:0; }
      .bd-task-progress > span { width:34px; text-align:right; color:#61728a; font-size:10px; }
      .bd-task-detail { margin:7px 0 0; color:#5b6d86; font-size:11px; line-height:1.65; overflow-wrap:anywhere; }
      .bd-task-detail.is-error { color:#aa3741; }
      .bd-task-meta { display:flex; align-items:center; gap:5px 11px; flex-wrap:wrap; margin-top:6px; color:#8996a8; font-size:9.5px; }
      .bd-task-row-actions { display:flex; flex-direction:column; align-items:stretch; gap:5px; flex:0 0 auto; min-width:88px; }
      .bd-task-row-actions .bd-btn { justify-content:center; }
      .bd-task-foot { justify-content:space-between; gap:14px; }
      .bd-task-foot > span { color:#7a899c; font-size:10px; line-height:1.6; }
      .bd-task-units { display:flex; align-items:flex-start; gap:8px 18px; flex-wrap:wrap; margin-top:6px; }
      .bd-task-units strong { font-size:10.5px; color:#334c6c; font-weight:600; }
      .bd-task-units span { font-size:10px; color:#986017; background:#fff5e3; border:1px solid #f2dfbb; border-radius:5px; padding:1px 6px; }
      .bd-job-detail { flex:1 0 100%; min-width:0; padding:14px; border:1px solid #cbd9ee; border-radius:11px; background:#f6f9fe; color:#283d5b; }
      .bd-job-detail-loading { display:flex; align-items:center; gap:9px; padding:16px 4px; color:#5d708d; font-size:11px; }
      .bd-job-detail-head { display:flex; align-items:flex-start; justify-content:space-between; flex-wrap:wrap; gap:10px; }
      .bd-job-detail-head h3 { margin:3px 0 4px; font-size:16px; color:#203958; }
      .bd-job-detail-head p { margin:0; color:#4a627f; font-size:11px; line-height:1.65; }
      .bd-job-detail-head p strong { display:block; margin-top:4px; color:#285d9a; font-size:11px; }
      .bd-job-detail-actions { display:flex; gap:6px; flex-wrap:wrap; align-items:center; justify-content:flex-end; }
      .bd-job-diagnosis { margin-top:12px; padding:11px 12px; border:1px solid #eccfd1; border-radius:9px; background:#fff7f7; }
      .bd-job-diagnosis.is-error { border-left:3px solid #d95d67; }
      .bd-job-diagnosis-title { display:flex; align-items:center; flex-wrap:wrap; gap:7px; }
      .bd-job-diagnosis-title strong { font-size:12px; color:#a33640; }
      .bd-job-code { font-family:Consolas,monospace; color:#9c6f75; background:#f9eaeb; border-radius:4px; padding:1px 5px; font-size:9px; }
      .bd-job-diagnosis p { margin:5px 0 0; color:#7c5056; font-size:10.5px; line-height:1.7; }
      .bd-job-where { margin-top:7px; padding:5px 8px; border-radius:6px; background:#fff; color:#355a8a; font-size:11px; font-weight:650; }
      .bd-job-advice { margin:7px 0 0; padding-left:20px; color:#735050; font-size:10px; line-height:1.75; }
      .bd-job-block, .bd-job-context { margin-top:12px; padding:11px 12px; border:1px solid #dbe6f3; border-radius:9px; background:#fff; min-width:0; }
      .bd-job-block-head { display:flex; align-items:flex-start; justify-content:space-between; gap:10px; flex-wrap:wrap; }
      .bd-job-block-head strong, .bd-job-block-head h3 { font-size:12px; color:#283f61; margin:0; }
      .bd-job-block-head > span { color:#667c99; font-size:10px; line-height:1.6; }
      .bd-job-block-head .bd-eyebrow { margin-bottom:3px; }
      .bd-unit-strip { display:flex; gap:2px; align-items:stretch; height:18px; margin-top:10px; width:100%; background:#edf2f8; border-radius:4px; overflow:hidden; padding:2px; box-sizing:border-box; }
      .bd-unit-seg { display:block; flex:1 1 0; min-width:2px; border-radius:2px; background:#c8d2df; }
      .bd-unit-seg.is-done, .bd-unit-legend .is-done { background:#20a48e; }
      .bd-unit-seg.is-running, .bd-unit-legend .is-running { background:#3d79dd; }
      .bd-unit-seg.is-failed, .bd-unit-legend .is-failed { background:#d94e59; }
      .bd-unit-seg.is-pending, .bd-unit-legend .is-pending { background:#c1cedd; }
      .bd-unit-seg.is-cancelled, .bd-unit-legend .is-cancelled { background:#e6a23c; }
      .bd-unit-seg.is-skipped, .bd-unit-legend .is-skipped { background:#78899e; }
      .bd-unit-seg.is-missing, .bd-unit-legend .is-missing { background:#b17a9a; }
      .bd-unit-legend { display:flex; flex-wrap:wrap; gap:4px 12px; margin-top:7px; color:#64758d; font-size:10px; }
      .bd-unit-legend span { display:inline-flex; align-items:center; gap:4px; }
      .bd-unit-legend .bd-unit-seg { flex:0 0 auto; width:9px; height:9px; min-width:9px; border-radius:2px; }
      .bd-unit-resume { margin-top:7px; color:#285d9a; font-size:11px; font-weight:650; }
      .bd-job-fold { margin-top:10px; }
      .bd-job-fold > summary { cursor:pointer; color:#3f63a4; font-size:10.5px; line-height:1.6; }
      .bd-job-raw { margin:6px 0 0; padding:8px; border-radius:5px; background:#fff; color:#8b4247; white-space:pre-wrap; font-size:10px; line-height:1.6; }
      .bd-unit-list { max-height:280px; overflow:auto; margin-top:7px; border:1px solid #e7edf5; border-radius:7px; background:#fcfdff; padding:4px 8px; }
      .bd-unit-row { display:grid; grid-template-columns:58px 68px minmax(80px,1fr) auto auto; align-items:center; gap:4px 7px; padding:6px 2px; border-bottom:1px solid #eff3f8; font-size:10px; }
      .bd-unit-row:last-child { border-bottom:0; }
      .bd-unit-row.is-next { background:#f4f8ff; box-shadow:inset 3px 0 0 #3e7ade; padding-left:8px; }
      .bd-unit-ord { color:#8895a8; font-size:9px; }
      .bd-unit-code { font-family:Consolas,monospace; color:#315b93; }
      .bd-unit-title { color:#334b69; }
      .bd-unit-state { border-radius:4px; padding:1px 5px; font-size:9px; white-space:nowrap; background:#eef2f7; color:#637389; }
      .bd-unit-state.is-done { background:#e6f7f2; color:#0e8a78; }
      .bd-unit-state.is-failed { background:#ffebed; color:#b13f48; }
      .bd-unit-state.is-running { background:#e8f0ff; color:#2b62bf; }
      .bd-unit-state.is-cancelled { background:#fff3df; color:#9b6a19; }
      .bd-unit-extra { color:#946c2a; font-size:9px; }
      .bd-unit-next { color:#2e68be; font-size:9px; white-space:nowrap; }
      .bd-unit-error { grid-column:2 / -1; color:#a24b53; font-size:9.5px; }
      .bd-job-context-head { margin-bottom:8px; }
      .bd-job-context-empty { margin-top:12px; padding:12px; border:1px dashed #c5d3e5; border-radius:8px; color:#60748f; font-size:11px; }
      .bd-job-context-empty strong { display:block; margin-bottom:3px; color:#354f72; }
      .bd-job-context-empty p { margin:0; line-height:1.65; }
      .bd-ctx-stats { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:7px; margin-top:9px; }
      .bd-ctx-stats > div { display:flex; flex-direction:column; gap:2px; padding:8px 9px; background:#f7faff; border:1px solid #e0e9f4; border-radius:7px; }
      .bd-ctx-stats span { color:#697d98; font-size:9.5px; }
      .bd-ctx-stats strong { color:#243e61; font-size:15px; line-height:1.3; }
      .bd-ctx-stats small { color:#8796aa; font-size:8.5px; line-height:1.5; }
      .bd-ctx-route { display:flex; gap:4px 14px; flex-wrap:wrap; margin-top:7px; color:#7b8ca3; font-size:9.5px; line-height:1.6; }
      .bd-ctx-stacked { display:flex; height:13px; margin-top:9px; border-radius:4px; overflow:hidden; background:#eef2f7; }
      .bd-ctx-part { display:block; height:100%; min-width:1px; }
      .bd-ctx-part.is-system { background:#596e8d; } .bd-ctx-part.is-project { background:#8ca3c3; }
      .bd-ctx-part.is-instruction { background:#5a9d8e; } .bd-ctx-part.is-sources { background:#4b79d4; }
      .bd-ctx-part.is-template { background:#d69a43; } .bd-ctx-part.is-task { background:#af8bbc; }
      .bd-ctx-segments { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:4px 12px; margin-top:7px; }
      .bd-ctx-segment > summary { cursor:pointer; display:flex; align-items:center; gap:5px; padding:3px 0; font-size:10px; }
      .bd-ctx-segment > summary strong { color:#334b68; font-weight:600; }
      .bd-ctx-dot { width:7px; height:7px; border-radius:50%; flex:0 0 auto; background:#8999ad; }
      .bd-ctx-dot.is-system { background:#596e8d; } .bd-ctx-dot.is-project { background:#8ca3c3; }
      .bd-ctx-dot.is-instruction { background:#5a9d8e; } .bd-ctx-dot.is-sources { background:#4b79d4; }
      .bd-ctx-dot.is-template { background:#d69a43; } .bd-ctx-dot.is-task { background:#af8bbc; }
      .bd-ctx-chars { color:#8191a5; font-size:9px; margin-left:auto; white-space:nowrap; }
      .bd-ctx-preview { grid-column:1 / -1; margin:2px 0 4px; padding:9px; background:#f8fafd; border:1px solid #e5edf6; border-radius:6px; white-space:pre-wrap; overflow:auto; max-height:190px; color:#5a6b80; font-size:10px; line-height:1.7; font-family:inherit; }
      .bd-prompt-fold > .bd-prompt-note { margin:5px 0; color:#77899f; font-size:9.5px; line-height:1.6; }
      .bd-prompt-pane { margin-top:8px; }
      .bd-prompt-pane > strong { display:block; margin-bottom:4px; color:#405b7f; font-size:10.5px; }
      .bd-prompt-pre { margin:0; padding:10px; max-height:280px; overflow:auto; border-radius:6px; background:#f4f7fb; border:1px solid #dde8f4; white-space:pre-wrap; overflow-wrap:anywhere; font-family:inherit; color:#344b66; font-size:10px; line-height:1.75; }
      .bd-compaction-box { margin-top:10px; padding:9px 11px; border:1px solid #c6dcf0; border-radius:7px; background:#f3f8ff; font-size:10px; color:#4a6788; line-height:1.65; }
      .bd-compaction-box.is-hint { border-color:#e5d8be; background:#fffaf2; color:#806d4d; }
      .bd-compaction-box strong { display:block; color:#285a8e; font-size:10.5px; }
      .bd-compaction-box.is-hint strong { color:#88683a; }
      .bd-compaction-box p { margin:3px 0 0; }
      .bd-compaction-box small { display:block; margin-top:3px; color:#72839a; }
      .bd-compaction-history { margin-top:5px; color:#7c8fa7; font-size:9.5px; }
      .bd-call-list { margin-top:6px; border:1px solid #e5edf6; border-radius:7px; background:#fbfdff; padding:3px 8px; }
      .bd-call-row { padding:6px 0; border-bottom:1px solid #edf2f8; }
      .bd-call-row:last-child { border-bottom:0; }
      .bd-call-head { display:flex; flex-wrap:wrap; gap:4px 8px; align-items:center; font-size:9.5px; color:#7689a1; }
      .bd-call-head strong { color:#365478; font-size:10px; }
      .bd-call-state { border-radius:4px; padding:1px 5px; background:#eef2f7; }
      .bd-call-state.is-succeeded { background:#e6f7f2; color:#0e8a78; }
      .bd-call-state.is-failed { background:#ffebed; color:#b13f48; }
      .bd-call-meta { margin-top:3px; color:#77899f; font-size:9px; line-height:1.55; }
      .bd-call-error { margin-top:3px; color:#a43f47; font-size:9.5px; line-height:1.55; }
      .bd-upload-card { padding:0; overflow:hidden; }
      .bd-upload-head { display:flex; align-items:center; gap:15px; padding:19px 20px; }
      .bd-upload-head h3 { font-size:14px; } .bd-upload-head p { color:var(--muted); font-size:11px; margin-top:2px; }
      .bd-upload-note { display:flex; align-items:flex-start; gap:6px; background:#f8fafc; border-top:1px solid #edf1f6; padding:8px 20px; color:#7d8da4; font-size:10px; }
      .bd-dropzone, .bd-upload-zone { display:flex; flex:1; min-height:100px; align-items:center; justify-content:center; gap:15px; border:1.5px dashed #b9cbe7; border-radius:10px; background:linear-gradient(120deg,#f6f9ff,#f4fbfb); padding:14px 18px; text-align:left; color:#50617d; transition:border-color .15s,background .15s; }
      .bd-dropzone:hover, .bd-dropzone-over, .bd-upload-zone:hover { border-color:#6691df; background:#eef5ff; }
      .bd-dropzone-busy { opacity:.65; }
      .bd-drop-icon { width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; border-radius:9px; background:#e9f1ff; color:#3d73d9; font-size:19px; flex:0 0 auto; }
      .bd-upload-zone { min-height:84px; padding:12px 15px; cursor:pointer; outline:none; }
      .bd-upload-zone:focus-visible { border-color:#4c82e8; box-shadow:0 0 0 3px rgba(76,130,232,.16); }
      .bd-drop-copy { display:flex; flex-direction:column; gap:5px; min-width:0; }
      .bd-drop-copy strong { overflow-wrap:anywhere; }
      .bd-structured-parse { margin:8px 0 14px; padding:12px 13px; border:1px solid #e1eaf6; border-radius:10px; background:#f6f9fe; }
      .bd-structured-parse h4 { margin:0 0 4px; font-size:13px; color:#263b5a; }
      .bd-structured-parse p { margin:0 0 8px; font-size:12px; line-height:1.65; color:#61728a; }
.bd-structured-parse-warn { margin-top:8px; padding:8px 10px; border-radius:7px; background:#fff6e8; border:1px solid #f1d6a5; color:#7a5513; font-size:12px; line-height:1.65; }
.bd-structured-paste-box:empty::before { content:attr(data-placeholder); color:#9aa8bd; pointer-events:none; }
.bd-structured-paste-box img { max-width:100%; height:auto; }
.bd-structured-paste-box table { border-collapse:collapse; max-width:100%; }
.bd-structured-paste-box td, .bd-structured-paste-box th { border:1px solid #cbd5e1; padding:4px 6px; }
      .bd-source-list { display:flex; flex-direction:column; gap:8px; }
      .bd-source-row { display:flex; align-items:flex-start; gap:10px; padding:11px 12px; border:1px solid #e8edf5; border-radius:9px; background:#fcfdff; }
      .bd-source-failed { border-color:#f3dadd; background:#fffafa; }
      .bd-file-icon { display:inline-flex; align-items:center; justify-content:center; flex:0 0 auto; min-width:31px; height:34px; padding:0 5px; border-radius:6px; background:#eaf2ff; color:#3968b7; font-family:Consolas,monospace; font-size:8px; font-weight:700; letter-spacing:.2px; }
      .bd-source-main { min-width:0; flex:1; }
      .bd-source-title { display:flex; flex-wrap:wrap; align-items:center; gap:6px; } .bd-source-title strong { font-size:11.5px; overflow-wrap:anywhere; }
      .bd-source-meta { display:flex; flex-wrap:wrap; gap:4px 11px; margin-top:3px; color:var(--muted); font-size:10px; }
      .bd-source-actions { display:flex; align-items:center; gap:5px; flex-wrap:wrap; }
      .bd-source-error { color:#aa3a44; background:#fff1f2; border:1px solid #f2d5d8; border-radius:6px; padding:5px 7px; margin-top:5px; font-size:10px; overflow-wrap:anywhere; }
      .bd-filter-row { display:flex; flex-wrap:wrap; gap:6px; }
      .bd-chip { padding:4px 9px; border:1px solid #dfe7f1; border-radius:20px; background:#f9fbfd; color:#65748b; font-size:10.5px; white-space:nowrap; }
      .bd-chip:hover { border-color:#b7cbea; color:#2a5aaa; }
      .bd-chip-active { border-color:#b7ccef; background:#edf4ff; color:#2456b0; font-weight:600; }
      .bd-req-list { display:flex; flex-direction:column; gap:6px; }
      .bd-req { border:1px solid #e6ecf4; border-radius:9px; overflow:hidden; background:#fcfdff; }
      .bd-req-open { border-color:#b9cdeb; box-shadow:0 4px 18px rgba(47,88,152,.07); background:#fff; }
      .bd-req-head { display:flex; align-items:flex-start; gap:8px; width:100%; padding:9px 10px; border:0; background:transparent; text-align:left; }
      .bd-req-head:hover { background:#f5f9ff; }
      .bd-req-caret { color:#7e93b3; font-size:11px; width:10px; flex:0 0 auto; margin-top:1px; }
      .bd-req-id { font-family:Consolas,monospace; font-size:9.5px; color:#365c9e; background:#eef4ff; padding:2px 5px; border-radius:4px; flex:0 0 auto; max-width:110px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
      .bd-req-cat { font-size:9.5px; color:#6f7f97; background:#f2f5f9; padding:2px 5px; border-radius:4px; flex:0 0 auto; }
      .bd-req-title { flex:1; font-size:11.5px; color:#34445f; min-width:0; }
      .bd-req-status { flex:0 0 auto; }
      .bd-req-sub { padding:0 11px 9px 29px; display:flex; flex-wrap:wrap; align-items:center; gap:6px; color:var(--muted); font-size:10px; }
      .bd-req-mandatory { display:inline-flex; padding:1px 5px; border-radius:4px; background:#fff2e3; color:#a05e0e; font-size:9.5px; }
      .bd-req-review-brief { padding:0 11px 9px 29px; color:#8a662f; font-size:9.5px; line-height:1.65; }
      .bd-req-editor { padding:2px 11px 12px 29px; }
      .bd-review-guide { margin-bottom:11px; padding:10px 12px; border:1px solid #f0d8aa; border-radius:8px; background:#fffaf0; color:#65583d; font-size:10.5px; line-height:1.7; }
      .bd-review-guide > div + div { margin-top:4px; }
      .bd-review-guide b { color:#655027; }
      .bd-review-guide-head { display:flex; align-items:baseline; flex-wrap:wrap; justify-content:space-between; gap:6px 12px; }
      .bd-review-guide-head strong { color:#704b14; font-size:11px; }
      .bd-review-guide-head span { color:#9b8866; font-size:9.5px; }
      .bd-quote-box { margin-bottom:11px; padding:9px 10px; border-left:2px solid #77a3ec; border-radius:0 6px 6px 0; background:#f5f8fd; }
      .bd-quote-label { font-size:9.5px; color:#6f87ac; font-weight:600; margin-bottom:3px; }
      .bd-quote { color:#52627c; font-size:10.5px; line-height:1.7; white-space:pre-wrap; }
      .bd-req-editor .bd-input { margin-bottom:4px; }
      .bd-req-editor-foot { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; margin-top:10px; }
      .bd-actions-right { display:flex; align-items:center; justify-content:flex-end; gap:7px; flex-wrap:wrap; }
      .bd-inline-field { display:flex; align-items:center; gap:6px; color:var(--muted); font-size:10.5px; }
      .bd-blocks-body { background:#f8fafc; }
      .bd-block { background:#fff; border:1px solid #e6ecf4; border-radius:9px; padding:12px 14px; margin-bottom:8px; }
      .bd-block-meta { display:flex; flex-wrap:wrap; gap:6px 10px; margin-bottom:5px; color:#7687a0; font-family:Consolas,"Microsoft YaHei",monospace; font-size:9.5px; }
      .bd-block h4 { font-size:12px; margin-bottom:5px; }
      .bd-block-content { white-space:pre-wrap; overflow-wrap:anywhere; color:#42526b; font-size:11.5px; line-height:1.8; }
      .bd-rich-content { white-space:normal; }
      .bd-rich-content p { margin:0 0 8px; }
      .bd-rich-content p:last-child { margin-bottom:0; }
      .bd-rich-content strong { color:#20344b; font-weight:700; }
      .bd-rich-content table { width:100%; border-collapse:collapse; margin:8px 0; background:#fff; }
      .bd-rich-content td, .bd-rich-content th { border:1px solid #dbe4ef; padding:6px 8px; vertical-align:top; white-space:pre-wrap; }
      .bd-rich-content img { display:block; max-width:100%; height:auto; margin:8px auto; border:1px solid #e4eaf2; border-radius:6px; }
      .bd-outline-card { padding:0; overflow:hidden; }
      .bd-outline-card .bd-card-head { padding:18px 20px 13px; margin-bottom:0; }
      .bd-outline-list { padding:0 16px 16px; }
      .bd-outline-root { border:1px solid #e6ecf5; border-radius:10px; margin-top:9px; overflow:hidden; background:#fff; }
      .bd-outline-root-head { display:flex; align-items:center; gap:9px; padding:9px 11px; background:#f5f8fd; border-bottom:1px solid #e9eef6; }
      .bd-outline-root-code { min-width:28px; font-family:Consolas,monospace; font-size:10px; font-weight:700; color:#3c64a7; background:#e7f0ff; padding:2px 5px; border-radius:4px; text-align:center; }
      .bd-outline-root-input { flex:1; min-width:0; border:0; background:transparent; color:#243752; font-size:12.5px; font-weight:700; outline:none; padding:3px 4px; border-radius:4px; }
      .bd-outline-root-input:focus, .bd-outline-title-input:focus { background:#fff; box-shadow:0 0 0 2px #b9d0f5; }
      .bd-outline-count { color:#8593a8; font-size:10px; white-space:nowrap; }
      .bd-outline-toggle { flex:0 0 auto; display:inline-flex; align-items:center; justify-content:center; width:23px; height:23px; padding:0; border:1px solid #d9e4f0; border-radius:6px; background:#fff; color:#506a8b; cursor:pointer; font-size:12px; line-height:1; }
      .bd-outline-toggle:hover { border-color:#91b3e2; color:#1f5ec5; background:#f2f8ff; }
      .bd-drag-handle { flex:0 0 auto; display:inline-flex; align-items:center; justify-content:center; min-width:18px; padding:2px 2px; border-radius:4px; color:#8ca0b8; font-family:Consolas,monospace; font-size:14px; line-height:1; cursor:grab; user-select:none; }
      .bd-drag-handle:hover { color:#2664cb; background:#eaf2ff; }
      .bd-drag-handle:active { cursor:grabbing; }
      .bd-outline-title-row { display:flex; align-items:flex-start; gap:9px; border-radius:6px; }
      .bd-dnd-before { box-shadow:inset 0 3px 0 #2d6cdf; }
      .bd-dnd-after { box-shadow:inset 0 -3px 0 #2d6cdf; }
      .bd-dnd-inside { outline:2px dashed #2d6cdf; outline-offset:-2px; background:#edf5ff; }
      .bd-outline-link-collapsed { margin:4px 0 5px; }
      .bd-outline-link-toggle { border:1px dashed #c4d5e8; border-radius:7px; background:#f7faff; padding:4px 9px; font-size:12px; }
      .bd-outline-link-toggle:hover { border-color:#7fa9e6; color:#1756b6; background:#eef6ff; }
      .bd-outline-link-close { margin-left:auto; }
      .bd-outline-dnd-hint { margin:8px 16px 0; padding:6px 10px; border-radius:7px; background:#f2f7fd; color:#607591; font-size:11px; line-height:1.6; }
      .bd-link-marks { display:inline-flex; flex-wrap:wrap; align-items:center; gap:4px; }
      .bd-outline-link-box { margin-left:0; margin-right:0; }
      .bd-outline-branch-head > .bd-link-marks, .bd-outline-root-head > .bd-link-marks { flex:0 0 auto; }
      .bd-outline-children { padding:2px 8px 4px; }
      .bd-outline-branch { border-left:2px solid #e6edf7; margin:2px 0 2px 10px; padding-left:7px; }
      .bd-outline-branch-head { display:flex; align-items:center; gap:8px; padding:6px 4px 3px; }
      .bd-outline-branch-head .bd-outline-title-input { font-size:11.5px; font-weight:600; color:#314967; }
      .bd-outline-leaf { display:flex; align-items:flex-start; gap:9px; padding:8px 4px; border-bottom:1px solid #f0f3f8; }
      .bd-outline-leaf:last-child { border-bottom:0; }
      .bd-outline-code { flex:0 0 auto; min-width:57px; color:#6d7f9d; font-family:Consolas,monospace; font-size:9.5px; padding-top:5px; }
      .bd-outline-title-wrap { flex:1; min-width:0; }
      .bd-outline-title-input { width:100%; border:1px solid transparent; border-radius:5px; background:transparent; padding:3px 5px; font-size:11.5px; color:#2f405b; outline:none; }
      .bd-outline-title-input:hover:not(:disabled) { border-color:#d9e4f2; background:#fbfdff; }
      .bd-outline-title-input:disabled { color:#3d4f69; cursor:default; }
      .bd-outline-leaf-meta { display:flex; align-items:center; flex-wrap:wrap; gap:5px 7px; padding:0 5px 0 5px; margin-top:1px; }
      .bd-outline-req { font-size:9.5px; color:#6381ad; }
      .bd-outline-empty-child { padding:10px 14px; color:#8c9aaf; font-size:10.5px; }
      .bd-writing-layout { display:grid; grid-template-columns:277px minmax(0,1fr); gap:15px; align-items:start; }
      .bd-progress-pill { display:flex; align-items:center; gap:7px; padding:5px 10px; border:1px solid #cce8e1; background:#f0faf7; border-radius:8px; color:#3f6f66; font-size:10px; }
      .bd-progress-pill strong { color:#087f73; font-size:12px; }
      .bd-section-side { display:flex; flex-direction:column; position:sticky; top:0; max-height:calc(100vh - 156px); overflow:hidden; background:#fff; border:1px solid var(--line); border-radius:14px; box-shadow:var(--shadow); }
      .bd-section-side-head { padding:13px 12px 9px; border-bottom:1px solid #eef2f7; display:flex; flex-direction:column; gap:8px; }
      .bd-section-side-head > div:first-child { display:flex; justify-content:space-between; align-items:center; gap:7px; font-size:12px; }
      .bd-segmented { display:inline-flex; align-items:center; padding:2px; background:#f0f4f9; border:1px solid #e7edf5; border-radius:7px; gap:2px; }
      .bd-seg-btn { border:0; background:transparent; border-radius:5px; padding:4px 8px; color:#74839a; font-size:10px; }
      .bd-seg-btn:hover { color:#315da3; } .bd-seg-active { background:#fff; color:#28569e; font-weight:600; box-shadow:0 1px 3px rgba(30,56,95,.1); }
      .bd-segmented-sm { display:flex; } .bd-segmented-sm .bd-seg-btn { flex:1; text-align:center; }
      .bd-side-search { padding:6px 9px; font-size:10.5px; }
      .bd-section-list { overflow:auto; padding:6px; min-height:55px; }
      .bd-section-item { display:flex; flex-direction:column; align-items:stretch; gap:5px; width:100%; border:1px solid transparent; border-radius:8px; background:transparent; padding:8px 8px 7px; text-align:left; margin-bottom:2px; }
      .bd-section-item:hover { background:#f6f9fe; border-color:#e7eef8; }
      .bd-section-active { background:#ebf3ff; border-color:#cddef8; box-shadow:inset 2px 0 0 #2c67d9; }
      .bd-section-item-top { display:flex; align-items:center; justify-content:space-between; gap:5px; }
      .bd-section-code { font-family:Consolas,"Microsoft YaHei",monospace; font-size:9.5px; color:#55749e; font-weight:600; }
      .bd-section-item-title { font-size:11px; line-height:1.5; color:#30425e; }
      .bd-section-item-bottom { display:flex; align-items:center; justify-content:space-between; gap:5px; font-size:9px; color:#8a98ac; }
      .bd-live-dot { color:#b2690d; }
      .bd-live-dot::before { content:""; display:inline-block; width:5px; height:5px; border-radius:50%; background:#dc8e24; margin-right:4px; vertical-align:1px; animation:bd-pulse 1.2s ease-in-out infinite; }
      @keyframes bd-pulse { 50% { opacity:.35; transform:scale(.8); } }
      .bd-side-empty { padding:25px 12px; text-align:center; color:#8b98ab; font-size:10.5px; }
      .bd-writing-main { min-width:0; }
      .bd-editor-card { padding:0; overflow:hidden; }
      .bd-editor-head { display:flex; justify-content:space-between; align-items:flex-start; gap:15px; padding:18px 20px 13px; }
      .bd-breadcrumb { font-size:10px; color:#8b99ad; }
      .bd-editor-head h3 { font-size:20px; line-height:1.4; margin-top:3px; letter-spacing:-.25px; }
      .bd-editor-tags { display:flex; flex-wrap:wrap; gap:5px; margin-top:8px; }
      .bd-editor-actions { flex:0 0 auto; display:flex; align-items:center; gap:7px; }
      .bd-requirement-brief { margin:0 20px 13px; border:1px solid #e5edf8; border-radius:8px; background:#f7faff; padding:8px 11px; }
      .bd-requirement-brief summary { cursor:pointer; color:#3a629e; font-size:11px; font-weight:600; }
      .bd-requirement-brief p { font-size:11.5px; font-weight:600; margin-top:8px; }
      .bd-requirement-brief blockquote { margin:6px 0 0; padding-left:10px; border-left:2px solid #93b5eb; color:#566a88; font-size:10.5px; line-height:1.8; white-space:pre-wrap; }
      .bd-requirement-brief small { display:block; margin-top:6px; color:#8c9ab0; font-size:9.5px; }
      .bd-candidate-bar { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; padding:9px 20px; border-top:1px solid #eef2f8; border-bottom:1px solid #eef2f8; background:#fbfcfe; }
      .bd-candidate-tabs { display:flex; align-items:center; gap:5px; flex-wrap:wrap; }
      .bd-cand-chip { display:inline-flex; align-items:center; gap:4px; border:1px solid #dfe7f2; border-radius:6px; background:#fff; padding:3px 7px; color:#60718b; font-size:10px; font-family:Consolas,"Microsoft YaHei",monospace; }
      .bd-cand-chip:hover { border-color:#aec8ed; } .bd-cand-chip-active { border-color:#77a3eb; background:#edf4ff; color:#2657ac; font-weight:600; }
      .bd-chip-mark { font-style:normal; font-family:"Microsoft YaHei",sans-serif; font-size:8px; color:#078275; background:#dcf5ee; padding:0 3px; border-radius:3px; } .bd-chip-mark-muted { color:#7c899d; background:#eef1f5; }
      .bd-candidate-meta { display:flex; align-items:center; gap:9px; flex-wrap:wrap; color:#8491a5; font-size:10px; }
      .bd-editor-area { padding:14px 20px 12px; }
      .bd-editor-textarea { display:block; width:100%; height:clamp(290px,42vh,520px); resize:vertical; border:1px solid #dfe7f1; border-radius:9px; background:#fff; padding:14px 15px; font-family:"Microsoft YaHei","PingFang SC",sans-serif; font-size:12.5px; line-height:1.9; color:#26364e; outline:none; }
      .bd-editor-textarea:focus { border-color:#88a9e5; box-shadow:0 0 0 3px rgba(58,112,220,.08); }
      .bd-editor-empty { min-height:250px; display:flex; align-items:center; justify-content:center; border:1px dashed #cfdbeb; border-radius:9px; background:#fbfdff; }
      .bd-accepted-preview { width:min(680px,100%); max-height:250px; overflow:auto; text-align:left; margin-top:12px; padding:10px 12px; background:#f8fafc; border:1px solid #e5ecf5; border-radius:8px; }
      .bd-accepted-preview pre { margin:0; white-space:pre-wrap; font-family:"Microsoft YaHei",sans-serif; font-size:11px; line-height:1.8; color:#4b5d78; }
      .bd-editor-foot { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; margin-top:11px; }
      .bd-edit-state { display:flex; flex-direction:column; align-items:flex-start; gap:4px; }
      .bd-editor-buttons { display:flex; align-items:center; justify-content:flex-end; gap:7px; flex-wrap:wrap; flex:1; }
      .bd-validation-line { display:flex; flex-wrap:wrap; gap:5px 14px; align-items:center; padding:9px 20px; border-top:1px solid #eef2f8; background:#fcfdff; font-size:10px; color:#6c7c94; }
      .bd-validation-line strong { color:#405574; }
      .bd-candidate-note { display:grid; grid-template-columns:1fr 1fr; gap:22px; padding:15px 18px; background:#fbfcfe; }
      .bd-candidate-note strong { font-size:11.5px; } .bd-candidate-note p { font-size:10.5px; color:var(--muted); line-height:1.7; margin-top:3px; }
      .bd-check-layout, .bd-delivery-layout { display:grid; grid-template-columns:minmax(0,1fr) 315px; gap:16px; align-items:start; }
      .bd-readiness { display:flex; align-items:center; gap:15px; padding:19px 20px; border-radius:14px; margin-bottom:14px; border:1px solid #cfe8e1; background:linear-gradient(115deg,#f0faf7,#f8fcff); box-shadow:var(--shadow); }
      .bd-readiness-warn { border-color:#f2dfbb; background:linear-gradient(115deg,#fff8ed,#fffdf9); }
      .bd-readiness-icon { width:47px; height:47px; flex:0 0 auto; display:flex; align-items:center; justify-content:center; border-radius:13px; background:#19a38f; color:#fff; font-size:24px; font-weight:700; box-shadow:0 6px 15px rgba(18,138,122,.2); }
      .bd-readiness-warn .bd-readiness-icon { background:#dd8e23; box-shadow:0 6px 15px rgba(200,128,30,.17); }
      .bd-readiness-copy { flex:1; min-width:0; } .bd-readiness-copy h3 { font-size:18px; line-height:1.45; margin-top:2px; } .bd-readiness-copy p { color:#617086; font-size:11px; line-height:1.65; margin-top:3px; }
      .bd-readiness-warn .bd-readiness-copy .bd-eyebrow { color:#b16c12; }
      .bd-readiness-score { display:flex; flex-direction:column; align-items:flex-end; gap:3px; flex:0 0 auto; } .bd-readiness-score strong { color:#1f6c62; font-size:13px; } .bd-readiness-warn .bd-readiness-score strong { color:#a15e0c; } .bd-readiness-score span { font-size:9.5px; color:#8492a5; white-space:nowrap; }
      .bd-check-main .bd-card, .bd-delivery-main .bd-card { margin-bottom:14px; }
      .bd-issue-list { display:flex; flex-direction:column; gap:8px; }
      .bd-issue-card { display:flex; align-items:flex-start; gap:11px; padding:12px 12px; border:1px solid #e8ecf3; border-radius:9px; background:#fcfdff; }
      .bd-issue-no { width:29px; height:29px; flex:0 0 auto; display:inline-flex; align-items:center; justify-content:center; border-radius:8px; background:#fff1f2; color:#b33a42; font-family:Consolas,monospace; font-size:10px; font-weight:700; }
      .bd-issue-body { min-width:0; flex:1; } .bd-issue-title-row { display:flex; align-items:center; gap:7px; flex-wrap:wrap; } .bd-issue-title-row h4 { font-size:12px; } .bd-issue-body p { color:#65748a; font-size:10.5px; line-height:1.65; margin-top:3px; }
      .bd-issue-meta { display:flex; justify-content:space-between; align-items:center; gap:10px; margin-top:7px; } .bd-issue-meta code { color:#8a97ac; font-family:Consolas,monospace; font-size:9px; }
      .bd-all-clear { display:flex; align-items:flex-start; gap:12px; padding:11px 12px; border:1px solid #d2ebe4; border-radius:9px; background:#f4fbf9; }
      .bd-clear-mark { width:28px; height:28px; display:inline-flex; align-items:center; justify-content:center; border-radius:50%; background:#18a18d; color:#fff; flex:0 0 auto; font-size:15px; }
      .bd-all-clear strong { font-size:12px; } .bd-all-clear p { color:#64768e; font-size:10.5px; line-height:1.7; margin:2px 0 6px; }
      .bd-warning-list { display:flex; flex-direction:column; gap:8px; }
      .bd-warning-row { display:flex; align-items:flex-start; gap:8px; padding:8px 0; border-bottom:1px solid #eff2f7; } .bd-warning-row:last-child { border-bottom:0; }
      .bd-warning-dot { width:6px; height:6px; border-radius:50%; background:#d9942d; margin-top:5px; flex:0 0 auto; } .bd-warning-row strong { font-size:11px; } .bd-warning-row p { color:var(--muted); font-size:10px; line-height:1.6; margin-top:2px; }
      .bd-warning-empty { color:#8795a9; background:#fafcfe; border:1px dashed #dce5f0; border-radius:8px; padding:17px; text-align:center; font-size:11px; }
      .bd-check-aside .bd-card, .bd-delivery-aside .bd-card { padding:16px 17px; margin-bottom:14px; }
      .bd-check-aside h3, .bd-delivery-aside h3 { font-size:13px; margin-bottom:5px; }
      .bd-gate-row dt { flex:1; font-size:11px; color:#40516c; padding-top:1px; } .bd-gate-row dd { margin:0; color:#8a97aa; font-size:10px; white-space:nowrap; }
      .bd-next-card { background:linear-gradient(130deg,#f5f9ff,#fcfdff); border-color:#d7e4f8; } .bd-next-card p { color:#64748a; font-size:10.5px; line-height:1.7; margin:5px 0 12px; }
      .bd-delivery-hero { display:grid; grid-template-columns:minmax(185px,240px) minmax(0,1fr); gap:20px; margin-bottom:14px; padding:18px; border:1px solid var(--line); border-radius:14px; background:#fff; box-shadow:var(--shadow); }
      .bd-delivery-cover { display:flex; flex-direction:column; min-height:174px; padding:17px 17px 13px; border-radius:8px; color:#fff; background:linear-gradient(145deg,#142a4d 0%,#1b427d 68%,#245aa5 100%); box-shadow:0 9px 24px rgba(24,53,99,.17); }
      .bd-cover-kicker { align-self:flex-start; padding:2px 6px; border:1px solid rgba(255,255,255,.22); border-radius:4px; color:#b9d2fb; font-size:8.5px; letter-spacing:.7px; }
      .bd-delivery-cover h3 { margin-top:14px; font-size:16px; line-height:1.45; } .bd-delivery-cover > p { color:#c4d5ee; font-size:11px; line-height:1.7; margin-top:4px; }
      .bd-cover-meta { display:flex; flex-direction:column; gap:3px; margin-top:auto; padding-top:16px; color:#afc5e5; font-size:9px; }
      .bd-delivery-info { padding:5px 0; display:flex; flex-direction:column; min-width:0; } .bd-delivery-info h3 { font-size:18px; margin-top:3px; } .bd-delivery-info > p { color:var(--muted); font-size:11px; line-height:1.7; margin-top:5px; }
      .bd-delivery-metrics { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px; margin-top:15px; }
      .bd-delivery-metrics .bd-stat { box-shadow:none; background:#fbfcfe; padding:9px 10px; } .bd-delivery-metrics .bd-stat-value { font-size:18px; } .bd-delivery-metrics .bd-stat-note { font-size:9.5px; }
      .bd-delivery-info .bd-notice { margin:12px 0 0; }
      .bd-scope-table { display:flex; flex-direction:column; }
      .bd-scope-row { display:grid; grid-template-columns:minmax(0,1fr) 72px 66px 112px; gap:12px; align-items:center; padding:8px 5px; border-bottom:1px solid #eef2f8; font-size:10.5px; color:#62728a; }
      .bd-scope-row:last-child { border-bottom:0; } .bd-scope-head { color:#8b98ac; font-size:9.5px; border-bottom:1px solid #e4ebf4; padding-bottom:6px; }
      .bd-scope-title { display:flex; align-items:flex-start; gap:8px; min-width:0; color:#334660; line-height:1.55; } .bd-scope-title strong { flex:0 0 auto; color:#5175aa; font-family:Consolas,"Microsoft YaHei",monospace; font-size:9.5px; font-weight:600; padding-top:1px; }
      .bd-export-list { display:flex; flex-direction:column; gap:8px; }
      .bd-export-row { display:flex; align-items:center; justify-content:space-between; gap:14px; padding:11px 12px; border:1px solid #e7edf5; border-radius:9px; background:#fcfdff; }
      .bd-export-new { border-color:#bfe2da; background:#f5fcf9; }
      .bd-export-file { display:flex; align-items:flex-start; gap:10px; min-width:0; } .bd-export-file > div { min-width:0; display:flex; flex-direction:column; gap:2px; } .bd-export-file strong { font-size:11px; overflow-wrap:anywhere; } .bd-export-file small { color:#8492a6; font-size:9.5px; } .bd-export-file code { color:#91a0b3; font-family:Consolas,monospace; font-size:8.5px; margin-top:2px; }
      .bd-export-actions { display:flex; align-items:center; justify-content:flex-end; gap:8px; flex:0 0 auto; }
      .bd-download-btn { padding:6px 10px; font-size:10.5px; }
      .bd-delivery-warning { border-color:#f1e3c8; background:#fffcf5; } .bd-delivery-warning .bd-eyebrow { color:#a06d1d; } .bd-delivery-warning h3 { margin-top:3px; } .bd-delivery-warning ul { margin:9px 0 0; padding-left:17px; color:#78633f; font-size:10.5px; line-height:1.8; } .bd-delivery-warning li { margin-bottom:3px; }
      .bd-checklist-static { display:flex; flex-direction:column; gap:9px; margin-top:10px; } .bd-checklist-static > label { display:flex; align-items:flex-start; gap:8px; cursor:pointer; } .bd-checklist-static input[type="checkbox"] { width:14px; height:14px; margin:3px 0 0; accent-color:var(--blue); flex:0 0 auto; } .bd-checklist-static p { color:#617189; font-size:10.5px; line-height:1.65; } .bd-checklist-static input:checked + p { color:var(--teal); text-decoration:line-through; text-decoration-color:rgba(8,127,115,.35); }
      .bd-boot { display:flex; align-items:center; justify-content:center; background:radial-gradient(800px 400px at 50% 0%,#e9f1ff,transparent 70%),var(--canvas); }
      .bd-boot-card { display:flex; flex-direction:column; align-items:center; gap:11px; width:min(440px,90vw); padding:32px 30px; background:#fff; border:1px solid var(--line); border-radius:16px; box-shadow:0 20px 60px rgba(30,63,119,.1); text-align:center; } .bd-boot-mark { width:44px; height:44px; display:flex; align-items:center; justify-content:center; border-radius:13px; background:#fff0f1; color:#b03641; font-size:22px; font-weight:700; } .bd-boot-error h3 { font-size:17px; } .bd-boot-error p { color:var(--muted); font-size:11.5px; line-height:1.7; } .bd-boot-hint { color:#8b98ac; font-size:10px; line-height:1.6; } .bd-boot-raw { width:100%; max-height:160px; overflow:auto; text-align:left; padding:9px; border-radius:7px; background:#f6f8fb; color:#7b899e; font-family:Consolas,monospace; font-size:9px; white-space:pre-wrap; overflow-wrap:anywhere; } .bd-boot-info { display:flex; flex-direction:column; gap:4px; color:#33695f; background:#f0faf7; border:1px solid #d4ebe5; border-radius:8px; padding:10px 12px; font-size:11px; } .bd-boot-actions { display:flex; gap:8px; flex-wrap:wrap; justify-content:center; }
      .bd-overview .bd-card-head { margin-bottom:12px; }
      .bd-stat-note { overflow-wrap:anywhere; }
      .bd-outline-summary .bd-stat:nth-child(1) { border-top:2px solid #4c82e8; } .bd-outline-summary .bd-stat:nth-child(2) { border-top:2px solid #8064d8; } .bd-outline-summary .bd-stat:nth-child(3) { border-top:2px solid #22a390; } .bd-outline-summary .bd-stat:nth-child(4) { border-top:2px solid #e0a04e; }
      .bd-check-summary-grid .bd-stat:nth-child(1) { border-top:2px solid #22a390; } .bd-check-summary-grid .bd-stat:nth-child(2) { border-top:2px solid #4c82e8; } .bd-check-summary-grid .bd-stat:nth-child(3) { border-top:2px solid #8064d8; } .bd-check-summary-grid .bd-stat:nth-child(4) { border-top:2px solid #e0a04e; }
      .bd-baseline-card { border-top:2px solid #4c82e8; }
      .bd-baseline-card .bd-eyebrow { margin-bottom:2px; }
      .bd-baseline-summary { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; margin-bottom:14px; }
      .bd-baseline-cell { display:flex; flex-direction:column; gap:4px; min-width:0; padding:11px 12px; border:1px solid #e4edf9; border-radius:10px; background:#f9fbff; }
      .bd-baseline-cell > span { color:#7d8ca3; font-size:9.5px; letter-spacing:.35px; }
      .bd-baseline-cell strong { color:#243a5c; font-size:14px; line-height:1.35; overflow-wrap:anywhere; }
      .bd-baseline-cell small { color:#8492a7; font-size:9.5px; line-height:1.55; overflow-wrap:anywhere; }
      .bd-baseline-pills { display:flex; flex-wrap:wrap; gap:5px; margin-top:1px; }
      .bd-kind-pill { display:inline-flex; align-items:center; padding:2px 6px; border:1px solid #e3e9f1; border-radius:5px; background:#f5f7fa; color:#8794a7; font-size:9px; }
      .bd-kind-ok { border-color:#ccece4; background:#edf9f6; color:#1b776a; }
      .bd-baseline-action-row { display:flex; align-items:center; justify-content:space-between; gap:16px; padding:13px 14px; border:1px solid #dce7f7; border-radius:10px; background:linear-gradient(115deg,#f5f9ff,#fbfdff); }
      .bd-baseline-action-ready { border-color:#cdeae2; background:linear-gradient(115deg,#f1faf7,#fbfefd); }
      .bd-baseline-action-copy { min-width:0; }
      .bd-baseline-action-copy strong { display:block; color:#2a4267; font-size:12px; }
      .bd-baseline-action-copy p { margin-top:3px; color:#76869d; font-size:10.5px; line-height:1.65; }
      .bd-baseline-confirm-inline { display:flex; align-items:center; gap:7px; flex:0 0 auto; color:#87570f; font-size:10.5px; }
      .bd-baseline-blockers { display:flex; flex-direction:column; gap:6px; margin-top:11px; padding:10px 12px; border:1px solid #f2dfbb; border-radius:9px; background:#fffaf0; }
      .bd-baseline-blocker { display:flex; align-items:flex-start; gap:8px; color:#7b591c; font-size:11px; line-height:1.6; }
      .bd-baseline-blocker > span:first-child { display:inline-flex; align-items:center; justify-content:center; flex:0 0 auto; width:15px; height:15px; margin-top:2px; border-radius:50%; background:#e8ae52; color:#fff; font-size:10px; font-weight:700; }
      .bd-gap-panel { margin-top:13px; padding:13px 14px; border:1px solid #f0dca9; border-radius:10px; background:#fffaf0; }
      .bd-gap-row { margin-top:9px; padding:11px 12px; border:1px solid #efd9ae; border-radius:9px; background:#fffef9; }
      .bd-gap-row-waived { border-color:#cfe9df; background:#f4fbf8; }
      .bd-gap-head { display:flex; align-items:center; flex-wrap:wrap; gap:7px; }
      .bd-gap-head strong { color:#493b25; font-size:11.5px; }
      .bd-gap-type { color:#9a8c75; font-size:9.5px; }
      .bd-gap-message { margin:4px 0 0; color:#6f654e; font-size:10.5px; line-height:1.65; overflow-wrap:anywhere; }
      .bd-gap-actions { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
      .bd-gap-actions .bd-btn { padding:5px 10px; font-size:10px; }
      .bd-gap-waiver { display:flex; align-items:flex-start; justify-content:space-between; gap:10px; margin-top:6px; color:#315f56; font-size:10.5px; line-height:1.65; }
      .bd-gap-waiver small { color:#6d968d; font-size:9.5px; }
      .bd-gap-waiver .bd-btn { flex:0 0 auto; padding:4px 8px; font-size:10px; }
      .bd-gap-form { display:flex; flex-direction:column; gap:8px; margin-top:9px; padding:10px 11px; border:1px dashed #d9c99f; border-radius:8px; background:#fffdf5; }
      .bd-gap-row-waived .bd-gap-form { border-color:#b9ddd3; background:#f5fcf9; }
      .bd-gap-form-title { color:#3c5274; font-size:11px; font-weight:600; }
      .bd-gap-form .bd-field { margin:0; }
      .bd-gap-form .bd-input { background:#fff; }
      .bd-gap-form-foot { display:flex; align-items:center; flex-wrap:wrap; gap:7px; }
      .bd-gap-form-foot > span { flex:1 1 230px; color:#7d8ca3; font-size:9.5px; line-height:1.6; }
      .bd-gap-form-foot .bd-btn { flex:0 0 auto; padding:5px 9px; font-size:10px; }
      .bd-conflict-list { margin-top:15px; padding-top:13px; border-top:1px solid #edf1f7; }
      .bd-subhead { display:flex; align-items:baseline; justify-content:space-between; flex-wrap:wrap; gap:7px; }
      .bd-subhead h4 { color:#273d5f; font-size:12px; }
      .bd-subhead span { color:#8c99ac; font-size:9.5px; line-height:1.6; }
      .bd-conflict { margin-top:9px; padding:12px; border:1px solid #f0d8db; border-radius:10px; background:#fffafb; }
      .bd-conflict-head { display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:8px; }
      .bd-conflict-head strong { color:#7f3038; font-size:11.5px; }
      .bd-conflict-option { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; padding:9px 0 0; margin-top:9px; border-top:1px dashed #f2dfe1; }
      .bd-conflict-value { min-width:0; }
      .bd-conflict-value > strong { display:block; color:#392b38; font-size:11.5px; overflow-wrap:anywhere; }
      .bd-conflict-source { color:#8a7d88; font-size:9.5px; line-height:1.6; margin-top:3px; overflow-wrap:anywhere; }
      .bd-conflict-option > .bd-btn { flex:0 0 auto; padding:5px 8px; font-size:10px; }
      .bd-facts-head { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; margin-top:16px; padding-top:13px; border-top:1px solid #edf1f7; }
      .bd-facts-lock { color:#8a98ab; font-size:9.5px; line-height:1.6; text-align:right; max-width:360px; }
      .bd-fact-list { margin-top:8px; border:1px solid #e8eef6; border-radius:10px; background:#fcfdff; overflow:hidden; }
      .bd-fact-row { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; padding:10px 12px; border-bottom:1px solid #eff3f8; }
      .bd-fact-row:last-child { border-bottom:0; }
      .bd-fact-main { min-width:0; flex:1; }
      .bd-fact-title { display:flex; align-items:center; flex-wrap:wrap; gap:6px; margin-bottom:4px; }
      .bd-fact-label { color:#61738c; font-size:10px; }
      .bd-fact-original { color:#a18e66; font-size:9.5px; overflow-wrap:anywhere; }
      .bd-fact-value { color:#263850; font-size:12px; font-weight:600; line-height:1.55; overflow-wrap:anywhere; }
      .bd-fact-source { margin-top:4px; color:#8a97aa; font-size:9.5px; line-height:1.65; overflow-wrap:anywhere; }
      .bd-fact-edit { display:flex; align-items:center; gap:6px; margin-top:3px; }
      .bd-fact-edit .bd-input { flex:1; min-width:80px; font-size:11px; padding:6px 8px; }
      .bd-fact-edit .bd-btn { flex:0 0 auto; padding:5px 8px; font-size:10px; }
      .bd-fact-actions { display:flex; flex:0 0 auto; gap:1px; }
      .bd-fact-actions .bd-btn { padding:5px 7px; font-size:10px; }
      .bd-dismissed, .bd-unclassified { margin-top:10px; border:1px solid #e7edf5; border-radius:9px; background:#fbfcfe; }
      .bd-dismissed > summary, .bd-unclassified > summary { cursor:pointer; padding:9px 11px; color:#6f8097; font-size:10.5px; user-select:none; }
      .bd-dismissed > summary:hover, .bd-unclassified > summary:hover { color:#355b9c; }
      .bd-dismissed-row { display:flex; align-items:center; justify-content:space-between; gap:10px; padding:6px 11px 9px; border-top:1px solid #eef2f8; color:#8491a3; font-size:10px; overflow-wrap:anywhere; }
      .bd-dismissed-row > span { min-width:0; }
      .bd-dismissed-row .bd-btn { flex:0 0 auto; padding:4px 7px; font-size:10px; }
      .bd-unclassified-hint { color:#8a97aa; font-size:9.5px; line-height:1.65; padding:0 11px 9px; }
      .bd-unclassified-row { padding:8px 11px 9px; border-top:1px solid #eef2f8; }
      .bd-unclassified-row > span { color:#8796aa; font-size:9.5px; }
      .bd-unclassified-row p { color:#5e6e84; font-size:10px; line-height:1.7; margin-top:2px; overflow-wrap:anywhere; }
      .bd-unclassified-more { padding:7px 11px; border-top:1px solid #eef2f8; color:#8d9bb0; font-size:9.5px; }
      .bd-issue-confirm .bd-issue-no { background:#fff4df; color:#a66a14; }
      .bd-issue-warning .bd-issue-no { background:#edf3fb; color:#56749e; }
      .bd-issue-tags { display:flex; align-items:center; gap:7px; flex-wrap:wrap; }
      .bd-issue-tags span { color:#7e8da3; font-size:9.5px; }
      .bd-issue-actions { display:flex; align-items:center; justify-content:flex-end; gap:7px; flex-wrap:wrap; }
      .bd-issue-actions .bd-btn { padding:4px 8px; font-size:10px; }
      .bd-evidence { margin:7px 0 0; padding:7px 9px; max-height:120px; overflow:auto; border:1px solid #e4ebf4; border-radius:6px; background:#f7f9fc; color:#52647e; font-family:Consolas,"Microsoft YaHei",monospace; font-size:9.5px; line-height:1.65; white-space:pre-wrap; overflow-wrap:anywhere; }
      .bd-review-tools { display:grid; grid-template-columns:minmax(180px,250px) minmax(0,1fr); gap:11px; margin-bottom:11px; padding:10px 11px; border:1px solid #e7edf5; border-radius:9px; background:#f8fbff; }
      .bd-review-tools .bd-field { margin:0; }
      .bd-review-tools .bd-textarea { min-height:36px; }
      .bd-sign-card { border-color:#d4e3f5; background:linear-gradient(145deg,#f8fbff,#ffffff); }
      .bd-sign-card .bd-muted-text { font-size:10.5px; line-height:1.7; margin:4px 0 10px; }
      .bd-sign-current-head { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:8px; }
      .bd-sign-meta { display:grid; grid-template-columns:1fr; gap:5px; margin:0 0 9px; }
      .bd-sign-meta > div { display:flex; align-items:flex-start; justify-content:space-between; gap:8px; padding-bottom:5px; border-bottom:1px solid #edf2f8; }
      .bd-sign-meta dt { color:#8190a5; font-size:10px; }
      .bd-sign-meta dd { margin:0; color:#354a67; font-size:10.5px; text-align:right; overflow-wrap:anywhere; }
      .bd-sign-meta code { color:#52709c; font-family:Consolas,monospace; font-size:9px; }
      .bd-sign-statement { margin:8px 0 9px; padding:9px 10px; border-left:3px solid #7fa5db; border-radius:0 6px 6px 0; background:#f2f7fd; color:#566b85; font-size:10px; line-height:1.75; }
      .bd-sign-form { display:flex; flex-direction:column; gap:9px; }
      .bd-sign-form .bd-field { margin:0; }
      .bd-sign-form .bd-textarea { min-height:72px; }
      .bd-attest-row { display:flex; align-items:flex-start; gap:7px; color:#5d6e85; font-size:10px; line-height:1.7; cursor:pointer; }
      .bd-attest-row input { flex:0 0 auto; margin-top:3px; accent-color:#2d6ed4; }
      .bd-sign-actions { display:flex; flex-direction:column; gap:7px; margin-top:10px; }
      .bd-signoff-list { display:flex; flex-direction:column; gap:7px; margin-top:10px; }
      .bd-signoff-row { display:flex; align-items:flex-start; justify-content:space-between; gap:10px; padding:9px 10px; border:1px solid #e9eef5; border-radius:8px; background:#fcfdff; }
      .bd-signoff-current { border-color:#c5e6dd; background:#f4fbf9; }
      .bd-signoff-main { min-width:0; } .bd-signoff-main > div { display:flex; align-items:center; gap:7px; flex-wrap:wrap; }
      .bd-signoff-main strong { font-size:11px; } .bd-signoff-main small { display:block; color:#8290a5; font-size:9.5px; margin-top:3px; line-height:1.55; }
      .bd-signoff-main p { color:#617189; font-size:10px; line-height:1.65; margin-top:3px; }
      .bd-signoff-row .bd-link-btn { flex:0 0 auto; font-size:10px; }
      .bd-delivery-metrics { grid-template-columns:repeat(4,minmax(0,1fr)); }
      .bd-export-list { gap:10px; }
      .bd-export-item { border:1px solid #e7edf5; border-radius:10px; overflow:hidden; background:#fcfdff; }
      .bd-export-item .bd-export-row { border:0; border-radius:0; background:transparent; }
      .bd-export-item.bd-export-new { border-color:#bfe2da; }
      .bd-render-panel { padding:10px 12px; border-top:1px solid #e7edf5; background:#f8fbff; }
      .bd-render-head { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; flex-wrap:wrap; }
      .bd-render-head > div:first-child { min-width:0; }
      .bd-render-head strong { display:block; color:#3f5471; font-size:10.5px; }
      .bd-render-head small { display:block; color:#8290a4; font-size:9.5px; line-height:1.6; margin-top:2px; }
      .bd-render-actions { display:flex; align-items:center; justify-content:flex-end; gap:6px; flex-wrap:wrap; }
      .bd-render-result { display:flex; align-items:center; gap:7px 12px; flex-wrap:wrap; margin-top:8px; color:#60738d; font-size:9.5px; }
      .bd-render-result code { color:#8496ad; font-family:Consolas,monospace; font-size:8.5px; }
      .bd-render-error { margin-top:8px; padding:7px 9px; border:1px solid #f3d5d8; border-radius:6px; background:#fff3f4; color:#97343d; font-size:10px; line-height:1.65; }
      .bd-materials-grid { display:grid; grid-template-columns:minmax(0,1.06fr) minmax(0,.94fr); gap:16px; align-items:start; }
      .bd-materials-column { display:flex; flex-direction:column; gap:16px; min-width:0; }
      .bd-materials-column > .bd-card { margin-bottom:0; }
      .bd-material-card .bd-form-grid { grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); }
      .bd-material-card input[type="file"] { padding:6px 8px; font-size:10.5px; line-height:1.5; color:#52647e; }
      .bd-material-card input[type="date"] { min-height:35px; }
      .bd-material-submit { display:flex; justify-content:flex-end; margin-top:12px; }
      .bd-template-form { display:flex; flex-direction:column; gap:0; }
      .bd-material-list { display:flex; flex-direction:column; gap:10px; }
      .bd-list-tools { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin:0 0 12px; }
      .bd-list-tools .bd-input { min-height:34px; padding:6px 10px; font-size:11px; }
      .bd-list-tools .bd-search { flex:1 1 170px; min-width:140px; }
      .bd-list-tools .bd-filter { flex:0 1 128px; min-width:112px; }
      .bd-pager { display:flex; align-items:center; justify-content:space-between; gap:10px; margin-top:11px; padding-top:9px; border-top:1px dashed #e4ebf4; color:#718198; font-size:10.5px; }
      .bd-pager-btns { display:flex; gap:12px; }
      .bd-pager-btns button[disabled] { opacity:.35; cursor:not-allowed; }
      .bd-asset-edit { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin-top:9px; padding:9px; border:1px solid #dbe6f3; border-radius:8px; background:#f4f8fd; }
      .bd-asset-edit select { min-height:32px; padding:5px 9px; font-size:11px; }
      .bd-viewer-mask { position:fixed; z-index:1050; inset:0; display:flex; align-items:center; justify-content:center; padding:28px; background:rgba(20,34,54,.55); }
      .bd-viewer { width:min(920px,95vw); max-height:88vh; display:flex; flex-direction:column; border-radius:14px; background:#fff; box-shadow:0 20px 70px rgba(12,28,52,.35); overflow:hidden; }
      .bd-viewer-head { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; padding:16px 20px; border-bottom:1px solid #e7eef6; }
      .bd-viewer-title { min-width:0; }
      .bd-viewer-title strong { display:block; color:#20364f; font-size:15px; overflow-wrap:anywhere; }
      .bd-viewer-title small { display:block; margin-top:5px; color:#7a8ca2; font-size:10.5px; overflow-wrap:anywhere; }
      .bd-viewer-body { overflow:auto; padding:16px 20px; color:#32465f; font-size:12px; line-height:1.8; }
      .bd-viewer-body pre { margin:0; white-space:pre-wrap; overflow-wrap:anywhere; font:12px/1.9 "Microsoft YaHei",sans-serif; }
      .bd-viewer-body img { display:block; max-width:100%; height:auto; margin:0 auto; border-radius:4px; }
      .bd-doc-viewer { width:min(1060px,96vw); max-height:92vh; }
      .bd-doc-preview-list { display:flex; flex-direction:column; gap:10px; margin:12px 0; }
      .bd-doc-preview-block { border:1px solid #e3ebf5; border-radius:10px; background:#fff; padding:12px 14px; }
      .bd-doc-preview-label { margin-bottom:6px; color:#8a9bb0; font-size:10.5px; letter-spacing:.02em; }
      .bd-doc-preview-block .bd-rich-content { color:#273c55; font-size:13px; line-height:1.9; }
      .bd-doc-preview-block .bd-rich-content img { max-height:760px; object-fit:contain; background:#f8fafc; }
      .bd-viewer-foot { display:flex; align-items:center; justify-content:flex-end; gap:10px; padding:12px 20px; border-top:1px solid #e7eef6; background:#fbfdff; }
      .bd-material-item { padding:12px 13px; border:1px solid #e7edf5; border-radius:10px; background:#fbfdff; }
      .bd-material-item-head { display:flex; align-items:flex-start; justify-content:space-between; gap:10px; }
      .bd-material-item-title { display:flex; flex-wrap:wrap; align-items:center; gap:6px; min-width:0; }
      .bd-material-item-title strong { color:#263b59; font-size:12.5px; line-height:1.5; overflow-wrap:anywhere; }
      .bd-material-meta { display:flex; flex-wrap:wrap; gap:4px 10px; margin-top:7px; color:#8090a6; font-size:10px; line-height:1.6; }
      .bd-material-summary { margin:7px 0 0; color:#586b84; font-size:10.5px; line-height:1.7; overflow-wrap:anywhere; }
      .bd-material-validity { display:flex; align-items:center; flex-wrap:wrap; gap:6px 8px; margin-top:9px; padding-top:9px; border-top:1px dashed #e4ebf4; }
      .bd-material-validity label { color:#64768e; font-size:10px; font-weight:600; }
      .bd-material-validity input { width:138px; flex:0 0 auto; }
      .bd-material-validity .bd-muted-text { font-size:9.5px; line-height:1.55; }
      .bd-ledger-card { margin-top:16px; }
      .bd-ledger-summary { display:flex; align-items:center; justify-content:flex-end; flex-wrap:wrap; gap:6px; }
      .bd-ledger-list { display:flex; flex-direction:column; }
      .bd-ledger-row { display:grid; grid-template-columns:118px minmax(0,1fr) auto; gap:13px; align-items:start; padding:12px 4px; border-top:1px solid #e9eef5; }
      .bd-ledger-row-warn { margin:0 -8px; padding:12px 12px; border:1px solid #f2dcc0; border-radius:9px; background:#fffbf4; }
      .bd-ledger-token strong { display:block; color:#23446f; font-family:Consolas,"Microsoft YaHei",monospace; font-size:16px; line-height:1.4; overflow-wrap:anywhere; }
      .bd-ledger-token small { display:block; margin-top:3px; color:#8191a6; font-size:9.5px; }
      .bd-ledger-body { min-width:0; }
      .bd-ledger-location { color:#68809f; font-size:10px; line-height:1.5; }
      .bd-ledger-body p { margin:5px 0 0; color:#3d4f69; font-size:11px; line-height:1.75; overflow-wrap:anywhere; }
      .bd-ledger-evidence { display:flex; flex-wrap:wrap; gap:5px; margin-top:6px; }
      .bd-ledger-evidence code { padding:2px 6px; border:1px solid #dbe8e3; border-radius:5px; background:#f2faf7; color:#417464; font-family:Consolas,"Microsoft YaHei",monospace; font-size:9px; line-height:1.6; overflow-wrap:anywhere; }
      .bd-ledger-missing { margin-top:6px; color:#a35b2d; font-size:10px; line-height:1.65; }
      .bd-media-card { margin-top:16px; }
      .bd-media-metrics { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:9px; margin:0 0 12px; }
      .bd-media-metric { display:flex; flex-direction:column; gap:3px; padding:10px 12px; border:1px solid #e4edf5; border-radius:9px; background:#f8fbfe; }
      .bd-media-metric strong { color:#1e4c7c; font-size:18px; line-height:1.25; }
      .bd-media-metric span { color:#8191a5; font-size:9.5px; line-height:1.5; }
      .bd-media-layout { display:grid; grid-template-columns:minmax(0,.72fr) minmax(0,1.28fr); gap:16px; align-items:start; margin-top:12px; }
      .bd-media-layout > .bd-card { margin-bottom:0; }
      .bd-media-upload { padding:14px; border:1px solid #e3ecf5; border-radius:12px; }
      .bd-media-upload .bd-field { margin-top:10px; }
      .bd-media-options { display:flex; flex-wrap:wrap; align-items:flex-start; gap:6px 14px; margin-top:10px; color:#4e617a; font-size:10px; line-height:1.65; }
      .bd-media-options label { display:flex; align-items:flex-start; gap:6px; cursor:pointer; }
      .bd-media-options input[type="checkbox"] { margin-top:2px; accent-color:#1d5bb8; }
      .bd-media-library { min-width:0; }
      .bd-media-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(255px,1fr)); gap:11px; }
      .bd-media-groups { display:flex; flex-direction:column; gap:12px; }
      .bd-media-group { border:1px solid #dce7f3; border-radius:11px; background:#f8fbff; padding:11px; }
      .bd-media-group-head { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:2px 2px 10px; }
      .bd-media-group-title { display:flex; align-items:center; flex-wrap:wrap; gap:8px; min-width:0; }
      .bd-media-group-title strong { color:#17355c; font-size:13px; overflow-wrap:anywhere; }
      .bd-media-group-meta { color:#72859c; font-size:11px; }
      .bd-media-collapsed { border:1px dashed #d8e4f1; border-radius:8px; padding:10px 12px; color:#6f8199; background:#fff; font-size:11.5px; line-height:1.7; }
      .bd-media-item { overflow:hidden; border:1px solid #e1eaf3; border-radius:11px; background:#fff; box-shadow:0 2px 8px rgba(28,56,91,.025); }
      .bd-media-item-off { opacity:.68; }
      .bd-media-thumb { height:165px; display:flex; align-items:center; justify-content:center; border-bottom:1px solid #e8eff6; background:#f1f5fa; overflow:hidden; }
      .bd-media-thumb img { width:100%; height:100%; object-fit:contain; }
      .bd-media-thumb-placeholder { color:#8696ab; font-size:10px; text-align:center; padding:15px; line-height:1.7; }
      .bd-media-body { padding:11px 12px 12px; }
      .bd-media-item-title { display:flex; flex-wrap:wrap; align-items:center; gap:5px 6px; }
      .bd-media-item-title strong { max-width:100%; color:#243b5a; font-size:12px; line-height:1.55; overflow-wrap:anywhere; }
      .bd-media-meta { display:flex; flex-wrap:wrap; align-items:center; gap:4px 9px; margin-top:6px; color:#7b8ca1; font-size:9.5px; line-height:1.6; overflow-wrap:anywhere; }
      .bd-media-origin { margin-top:7px; color:#61738a; font-size:9.5px; line-height:1.6; overflow-wrap:anywhere; }
      .bd-media-small-label { display:block; margin-top:9px; color:#72839a; font-size:9px; font-weight:600; letter-spacing:.02em; }
      .bd-media-body .bd-input { width:100%; margin-top:4px; }
      .bd-media-caption { min-height:54px; resize:vertical; }
      .bd-media-select-row { display:flex; align-items:center; gap:8px; margin-top:8px; color:#64768f; font-size:10px; }
      .bd-media-select-row select { flex:1; min-width:0; }
      .bd-media-actions { display:flex; align-items:center; gap:12px; margin-top:10px; padding-top:9px; border-top:1px dashed #e4ebf4; }
      .bd-media-ocr { margin-top:8px; padding-top:8px; border-top:1px dashed #e4ebf4; }
      .bd-media-ocr summary { cursor:pointer; color:#43648b; font-size:10px; font-weight:600; }
      .bd-media-ocr pre { max-height:150px; margin:7px 0 0; padding:9px; overflow:auto; border:1px solid #e4edf5; border-radius:6px; background:#f7fafc; color:#43566f; font-family:Consolas,"Microsoft YaHei",monospace; font-size:9.5px; line-height:1.7; white-space:pre-wrap; overflow-wrap:anywhere; }
      .bd-media-ocr-error { margin-top:8px; padding:7px 9px; border:1px solid #f4d5d8; border-radius:6px; background:#fff4f5; color:#983943; font-size:9.5px; line-height:1.6; }
      .bd-export-options { margin-bottom:14px; }
      .bd-export-option-badges { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:5px; }
      .bd-export-layout { display:block; margin-top:3px; color:#44718f; font-size:9.5px; line-height:1.55; }
      .bd-audit-card { margin-bottom:13px; }
      .bd-audit-kpis { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:8px; margin:4px 0 10px; }
      .bd-audit-kpi { display:flex; flex-direction:column; gap:2px; padding:9px 10px; border:1px solid #e5ecf5; border-radius:8px; background:#f9fbfe; }
      .bd-audit-kpi strong { color:#1c4f9a; font-size:17px; line-height:1.25; }
      .bd-audit-kpi span { color:#63748e; font-size:10px; }
      .bd-audit-kpi-bad { border-color:#f2c8ce; background:#fff5f6; } .bd-audit-kpi-bad strong { color:#b42635; }
      .bd-audit-kpi-warn { border-color:#f1dfbc; background:#fffaf1; } .bd-audit-kpi-warn strong { color:#9b5b0d; }
      .bd-audit-body { border-top:1px solid #e8eef6; padding-top:9px; }
      .bd-audit-group { margin:9px 0; }
      .bd-audit-group > strong { display:block; margin-bottom:5px; color:#34445d; font-size:11px; }
      .bd-audit-list { display:grid; gap:4px; max-height:230px; overflow:auto; padding:4px 5px 4px 0; }
      .bd-audit-item { display:flex; align-items:center; flex-wrap:wrap; gap:7px; min-height:27px; padding:4px 8px; border:1px solid #e8eef6; border-radius:6px; background:#fbfdff; font-size:11px; }
      .bd-audit-name { flex:1 1 190px; min-width:0; color:#263850; font-weight:600; overflow-wrap:anywhere; }
      .bd-audit-note { color:#697b92; font-size:10px; }
      .bd-ref-jumps { display:inline-flex; align-items:center; gap:4px; }
      .bd-ref-jump { border:1px solid #cbd9ed; border-radius:5px; background:#fff; color:#2454a4; padding:1px 6px; font-size:9.5px; line-height:1.55; cursor:pointer; }
      .bd-ref-jump:hover { background:#edf4ff; border-color:#9bb8e6; }
      .bd-audit-syntax { margin:8px 0 0; font-size:10px; }
      .bd-prompt-box { margin:11px 0 12px; border:1px solid #d7e3f3; border-radius:10px; background:linear-gradient(180deg,#f8fbff,#f3f8ff); overflow:hidden; }
      .bd-prompt-summary { display:flex; justify-content:space-between; align-items:center; gap:8px; padding:10px 12px; cursor:pointer; list-style:none; }
      .bd-prompt-summary::-webkit-details-marker { display:none; }
      .bd-prompt-summary > div:first-child { min-width:0; }
      .bd-prompt-summary strong { font-size:12px; color:#173f84; }
      .bd-prompt-summary .bd-muted-text { font-size:10px; }
      .bd-prompt-badges { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:5px; }
      .bd-prompt-body { padding:0 12px 11px; }
      .bd-prompt-textarea { width:100%; min-height:146px; resize:vertical; font-family:Consolas,"Microsoft YaHei",monospace; font-size:11px; line-height:1.75; background:#fff; color:#243850; }
      .bd-prompt-meta { display:flex; flex-wrap:wrap; gap:10px; margin-top:5px; color:#6d7e94; font-size:10px; }
      .bd-prompt-dirty { color:#9a5c0c; font-weight:700; }
      .bd-prompt-refs { display:flex; flex-wrap:wrap; align-items:center; gap:5px; margin-top:8px; }
      .bd-prompt-refs > strong { color:#4d6079; font-size:10.5px; }
      .bd-prompt-ref { display:inline-flex; align-items:center; gap:4px; color:#38506e; font-size:10px; }
      .bd-prompt-hint { margin:8px 0 0; font-size:10px; }
      .bd-prompt-actions { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:7px; margin-top:9px; }
      .bd-reset-check { display:flex; align-items:flex-start; gap:8px; margin:11px 0; color:#2d405a; font-size:12px; font-weight:600; cursor:pointer; }
      .bd-reset-check input { width:15px; height:15px; margin-top:1px; accent-color:#b33440; }
      .bd-reset-confirm.bd-btn-danger { border-color:#b33440; background:#b33440; color:#fff; }
      .bd-reset-confirm.bd-btn-danger:hover:not(:disabled) { border-color:#982733; background:#982733; color:#fff; }
      @media (max-width:1280px) { .bd-media-metrics { grid-template-columns:repeat(3,minmax(0,1fr)); } }
      @media (max-width:1120px) { .bd-materials-grid { grid-template-columns:1fr; } }
      @media (max-width:1280px) {
        .bd-frame { grid-template-columns:196px minmax(0,1fr); }
        .bd-scroll { padding:20px 21px 82px; } .bd-head { padding:0 21px; }
        .bd-project-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .bd-writing-layout { grid-template-columns:245px minmax(0,1fr); }
        .bd-check-layout, .bd-delivery-layout { grid-template-columns:minmax(0,1fr) 275px; }
      }
      @media (max-width:1080px) {
        .bd-frame { grid-template-columns:176px minmax(0,1fr); }
        .bd-rail .bd-brand { padding:19px 14px; } .bd-brand-text strong { font-size:13px; } .bd-brand-text span { font-size:8px; }
        .bd-overview-grid { grid-template-columns:1fr; } .bd-overview-grid-even { grid-template-columns:1fr 1fr; }
        .bd-writing-layout { grid-template-columns:220px minmax(0,1fr); }
        .bd-check-layout, .bd-delivery-layout { grid-template-columns:1fr; } .bd-check-aside, .bd-delivery-aside { display:grid; grid-template-columns:1fr 1fr; gap:12px; } .bd-check-aside .bd-card, .bd-delivery-aside .bd-card { margin-bottom:0; }
        .bd-stat-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .bd-baseline-summary { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .bd-hero-card { flex-direction:column; align-items:flex-start; } .bd-hero-actions { justify-content:flex-start; }
        .bd-home-hero { padding:27px 24px; } .bd-home-body { padding:20px 24px 34px; } .bd-home-brand h1 { font-size:25px; }
      }
      @media (max-width:850px) {
        .bd-ledger-row { grid-template-columns:minmax(95px,.3fr) minmax(0,1fr); } .bd-ledger-row > .bd-badge { grid-column:2; justify-self:start; }
        .bd-frame { grid-template-columns:62px minmax(0,1fr); }
        .bd-brand { padding:17px 13px !important; justify-content:center; } .bd-brand-text, .bd-rail-section, .bd-nav-label, .bd-nav-warn, .bd-rail-foot { display:none; }
        .bd-nav-item { justify-content:center; padding:11px 5px; } .bd-nav-no { width:auto; text-align:center; }
        .bd-head { height:64px; gap:9px; } .bd-head-titles h1 { max-width:31vw; font-size:14px; } .bd-head-sub { display:none; } .bd-model-pill { display:none; }
        .bd-page-head { flex-direction:column; gap:11px; } .bd-head-actions { justify-content:flex-start; }
        .bd-scroll { padding:17px 15px 84px; }
        .bd-writing-layout { grid-template-columns:1fr; } .bd-section-side { position:static; max-height:280px; }
        .bd-project-grid, .bd-home-trust { grid-template-columns:1fr; }
        .bd-home-hero { border-radius:0 0 17px 17px; flex-direction:column; align-items:flex-start; }
        .bd-home-hero-actions { width:100%; } .bd-home-brand { align-items:flex-start; }
        .bd-outline-summary, .bd-check-summary-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .bd-baseline-summary { grid-template-columns:1fr; }
        .bd-baseline-action-row, .bd-baseline-confirm-inline, .bd-facts-head, .bd-conflict-option, .bd-fact-row { align-items:stretch; flex-direction:column; }
        .bd-facts-lock { text-align:left; max-width:none; }
        .bd-fact-actions { justify-content:flex-end; }
        .bd-delivery-hero { grid-template-columns:1fr; } .bd-delivery-cover { min-height:142px; } .bd-scope-row { grid-template-columns:minmax(0,1fr) 48px 55px 88px; gap:7px; }
        .bd-check-aside, .bd-delivery-aside { grid-template-columns:1fr; } .bd-form-grid { grid-template-columns:1fr; }
        .bd-media-layout { grid-template-columns:1fr; } .bd-media-metrics { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .bd-review-tools { grid-template-columns:1fr; } .bd-delivery-metrics { grid-template-columns:repeat(2,minmax(0,1fr)); }
      }
      .bd-link-danger { color:#b42318 !important; }
      .bd-side-keyhint { margin-top:7px; padding:6px 8px; border-radius:7px; background:#f1f6fb; color:#6c7e91; font-size:11px; line-height:1.45; }
      .bd-rich-editor { border:1px solid #dfe8f2; border-radius:10px; background:#fff; overflow:hidden; }
      .bd-rich-editor-bar { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:8px 12px; border-bottom:1px solid #e7eff7; background:#f6f9fc; color:#5e738a; font-size:12px; }
      .bd-draft-rich { padding:20px 24px; max-height:68vh; overflow:auto; color:#253648; font-family:"Microsoft YaHei","PingFang SC",sans-serif; font-size:15px; line-height:1.85; }
      .bd-draft-rich h4 { margin:18px 0 10px; padding-left:10px; border-left:4px solid #2563eb; color:#123459; font-size:17px; font-weight:800; line-height:1.5; }
      .bd-draft-rich h4:first-child { margin-top:0; }
      .bd-draft-rich p { margin:8px 0 12px; white-space:pre-wrap; }
      .bd-draft-rich ul, .bd-draft-rich ol { margin:8px 0 12px; padding-left:26px; }
      .bd-draft-rich li { margin:4px 0; }
      .bd-draft-rich strong { color:#183a5d; font-weight:800; }
      .bd-draft-rich table { width:100%; border-collapse:collapse; margin:10px 0 16px; font-size:13px; }
      .bd-draft-rich th, .bd-draft-rich td { border:1px solid #cfddeb; padding:7px 9px; text-align:left; vertical-align:top; }
      .bd-draft-rich th { background:#edf4fc; color:#16385a; font-weight:700; }
      .bd-draft-rich hr { border:none; border-top:1px solid #dce8f3; margin:16px 0; }
      .bd-draft-rich code { padding:1px 5px; border-radius:4px; background:#eef4fa; font-size:.92em; }
      .bd-draft-rich .bd-template-figure { margin:18px auto; padding:12px; border:1px solid #d8e4f0; border-radius:10px; background:#fbfdff; text-align:center; }
      .bd-draft-rich .bd-template-figure img { display:block; max-width:100%; max-height:520px; margin:0 auto 8px; object-fit:contain; }
      .bd-draft-rich .bd-template-figure figcaption { color:#6b7d91; font-size:11px; line-height:1.6; }
      .bd-structured-batch { margin:10px 0 4px; padding:10px; border:1px solid #d5e3f1; border-radius:9px; background:#f7fbff; }
      .bd-structured-batch-head { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; margin-bottom:8px; }
      .bd-structured-batch-head p { margin:4px 0 0; color:#657a90; font-size:12px; }
      .bd-structured-batch-list { max-height:260px; overflow:auto; border:1px solid #dce8f3; border-radius:8px; background:#fff; }
      .bd-structured-batch-row { padding:9px 10px; border-bottom:1px solid #edf3f9; }
      .bd-structured-batch-row:last-child { border-bottom:none; }
      .bd-structured-batch-selected { background:#eef7ff; }
      .bd-structured-batch-invalid { background:#fffaf0; }
      .bd-structured-batch-title { display:flex; flex-wrap:wrap; align-items:center; gap:7px; font-size:13px; }
      .bd-structured-batch-detail { margin-top:4px; color:#526881; font-size:12px; line-height:1.55; word-break:break-word; }
      .bd-structured-batch-missing { margin-top:3px; color:#b45309; font-size:12px; }
      .bd-structured-batch-actions { display:flex; justify-content:flex-end; margin-top:4px; }
      .bd-outline-manage { display:flex; flex-wrap:wrap; gap:4px 10px; align-items:center; padding:3px 6px 5px 54px; }
      .bd-outline-manage .bd-link-btn { font-size:12px; padding:2px 4px; }
      .bd-outline-manage .bd-link-danger { color:#b42318; }
      .bd-outline-link-box { margin:4px 0 8px 54px; padding:10px 12px; border:1px dashed #bfd3e8; border-radius:9px; background:#f8fbff; }
      .bd-outline-link-head { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
      .bd-outline-link-head .bd-muted-text { font-size:12px; }
      .bd-outline-link-kind { width:auto; min-width:140px; padding:5px 8px; font-size:12px; }
      .bd-outline-link-pick { width:auto; max-width:330px; min-width:190px; padding:5px 8px; font-size:12px; }
      .bd-outline-link-list { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
      .bd-outline-link-chip { display:inline-flex; align-items:center; gap:5px; max-width:100%; padding:4px 7px; border:1px solid #cde5dc; border-radius:14px; background:#ecfbf5; color:#12624e; font-size:12px; overflow-wrap:anywhere; }
      .bd-outline-link-chip.bd-outline-link-warn { border-color:#f2ca8b; background:#fff8e8; color:#9a4e06; }
      .bd-outline-link-chip button { border:0; background:transparent; color:inherit; cursor:pointer; font-size:15px; line-height:1; padding:0 2px; }
      .bd-tree-view { display:flex; flex-direction:column; gap:3px; padding:4px 0; }
      .bd-tree-branch { border-left:1px solid #dbe7f3; margin:2px 0 2px 5px; padding-left:5px; }
      .bd-tree-controls { display:flex; flex-wrap:wrap; align-items:center; gap:5px; padding:7px 8px; border-bottom:1px solid #edf2f8; background:#fafcff; }
      .bd-tree-controls-label { color:#8091a7; font-size:10.5px; margin-right:2px; }
      .bd-tree-control-btn { border:1px solid #dce6f2; border-radius:6px; background:#fff; color:#526a89; padding:4px 7px; font-size:10.5px; cursor:pointer; }
      .bd-tree-control-btn:hover { border-color:#90b3e5; background:#eff6ff; color:#1f57b8; }
      .bd-tree-branch-head { display:flex; align-items:center; gap:6px; width:100%; min-height:28px; padding:3px 7px; border:0; border-radius:6px; background:transparent; color:#33465e; font-size:12.5px; text-align:left; cursor:pointer; }
      .bd-tree-branch-head:hover { background:#f1f7ff; color:#1e56b5; }
      .bd-tree-caret { flex:0 0 auto; color:#8194aa; font-size:10px; }
      .bd-tree-code { flex:0 0 auto; min-width:20px; color:#5b7897; font-family:Consolas,"Microsoft YaHei UI",monospace; font-size:11px; }
      .bd-tree-branch-title { min-width:0; flex:1; font-weight:700; overflow-wrap:anywhere; }
      .bd-tree-count { flex:0 0 auto; color:#8a9cb0; font-size:10.5px; }
      .bd-tree-children { margin-left:5px; }
      .bd-tree-leaf { display:flex; align-items:flex-start; justify-content:space-between; gap:8px; width:100%; border:1px solid transparent; border-radius:8px; background:transparent; padding:8px 8px 8px 14px; text-align:left; }
      .bd-tree-clickable { cursor:pointer; }
      .bd-tree-clickable:hover { background:#f4f8fe; border-color:#d9e7f8; }
      .bd-tree-active { background:#eef5ff; border-color:#a9c8f1; box-shadow:inset 3px 0 0 #2864d7; }
      .bd-tree-leaf-main { display:flex; align-items:flex-start; gap:7px; min-width:0; flex:1; }
      .bd-tree-title { min-width:0; color:#1d3049; font-size:12.5px; line-height:1.45; font-weight:650; overflow-wrap:anywhere; }
      .bd-tree-leaf-status { display:flex; align-items:center; justify-content:flex-end; flex-wrap:wrap; gap:4px 6px; flex:0 0 auto; max-width:54%; }
      .bd-tree-leaf-note { color:#6c7f94; font-size:10.5px; white-space:nowrap; }
      .bd-prompt-directory { margin-top:10px; padding:10px 11px; border:1px dashed #adc7e2; border-radius:9px; background:#f7fbff; }
      .bd-prompt-directory-head { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:6px 10px; color:#24476b; font-size:12px; }
      .bd-prompt-directory-head .bd-muted-text { font-size:10.5px; }
      .bd-prompt-directory-links { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
      .bd-prompt-directory-block { margin:8px 0 0; padding:9px 10px; max-height:180px; overflow:auto; border:1px solid #dbe8f3; border-radius:7px; background:#fff; color:#3f5670; font:11.5px/1.65 Consolas,"Microsoft YaHei UI",monospace; white-space:pre-wrap; }
      .bd-check-outline { padding:14px 18px; }
      .bd-check-outline-head { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; cursor:pointer; list-style:none; }
      .bd-check-outline-head::-webkit-details-marker { display:none; }
      .bd-check-outline-head h3 { font-size:15px; }
      .bd-check-outline-head p { margin-top:3px; color:var(--muted); font-size:11.5px; }
      .bd-check-outline .bd-tree-view { margin-top:10px; }
      .bd-delivery-tree { padding:4px 0; }
      .bd-delivery-tree .bd-tree-view { margin-top:0; }
      /* M19：目录生成选项、紧凑的节点操作栏、可读的树形标题 */
      .bd-outline-build-options { display:flex; flex-wrap:wrap; gap:10px 18px; align-items:flex-end; margin-bottom:12px; padding:12px 14px; border:1px solid #d9e6f4; border-radius:12px; background:#f7fbff; }
      .bd-outline-build-field { display:flex; flex-direction:column; gap:4px; flex:1 1 300px; min-width:230px; color:#4f6683; font-size:11px; font-weight:600; }
      .bd-outline-build-select { width:100%; padding:7px 9px; font-size:12px; font-weight:400; background:#fff; }
      .bd-outline-build-options p { flex:1 0 100%; margin:0; color:#607591; font-size:11px; line-height:1.65; }
      .bd-outline-add-help { margin-top:8px; }
      .bd-outline-manage { flex:0 0 auto; flex-wrap:nowrap; margin-left:auto; padding:0; gap:3px 7px; white-space:nowrap; }
      .bd-outline-manage .bd-link-btn { padding:2px 4px; white-space:nowrap; }
      .bd-outline-branch-head .bd-outline-title-input { flex:1 1 180px; width:auto; min-width:100px; }
      .bd-outline-branch-head > .bd-outline-manage, .bd-outline-root-head > .bd-outline-manage { margin-left:8px; }
      .bd-writing-layout { grid-template-columns:320px minmax(0,1fr); }
      .bd-tree-title { flex:1 1 100px; min-width:0; overflow-wrap:anywhere; word-break:normal; }
      .bd-tree-branch-title { flex:1 1 120px; }
      .bd-tree-leaf { flex-wrap:wrap; }
      .bd-tree-leaf-status { max-width:100%; }
      @media (max-width:760px) {
        .bd-task-stats { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .bd-task-row { flex-direction:column; }
        .bd-task-row-actions { flex-direction:row; flex-wrap:wrap; justify-content:flex-start; align-items:center; min-width:0; }
        .bd-task-filter-note { margin-left:0; padding-bottom:0; }
        .bd-task-foot { align-items:flex-start; flex-direction:column; }
        .bd-job-detail { padding:10px; }
        .bd-ctx-stats { grid-template-columns:repeat(2,minmax(0,1fr)); }
        .bd-ctx-segments { grid-template-columns:1fr; }
        .bd-unit-row { grid-template-columns:54px 60px minmax(80px,1fr); }
        .bd-unit-state, .bd-unit-extra, .bd-unit-next { grid-column:auto; }
        .bd-unit-error { grid-column:1 / -1; }
        .bd-jobdock-main { flex-wrap:wrap; }
        .bd-jobdock-progress { flex:1; min-width:60px; }
        .bd-jobdock-actions { width:100%; justify-content:flex-end; }
      }
      @media (prefers-reduced-motion:reduce) { .bd-app *, .bd-app *::before, .bd-app *::after { animation-duration:.01ms !important; transition-duration:.01ms !important; scroll-behavior:auto !important; } }
    `;

    return {
      inject: ['slots'],
      __test: { formatTime, formatBytes, KIND_LABEL, modelRoutes, modelRouteLabel, shortModel },
      apply(ctx) {
        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register(
          { name: 'sidebar.panellist', id: 'bid-doc', order: 60, label: '投标技术文件' },
          Icon,
        ));
        ctx.slots.inject('main', () => ctx.slots.register(
          { name: 'main', key: 'bid-doc' },
          App,
        ));
      },
    };
  },
});

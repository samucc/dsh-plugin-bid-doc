# 投标技术文件工作台 · dsh-plugin-bid-doc

一个面向**服务类采购技术响应文件**的 DeepSeek Harness 插件：把采购公告、采购文件和技术规范书带回同一个项目，从可追溯底册、目录、分章写作、人工采纳一路做到检查、签认和 DOCX/PDF 候选交付。

这是一个**有界辅助工作台**。它不会替投标人确认事实、替代独立复核或电子签章，也不会把模型生成的文字自动当成已采纳正文。

本项目采用 [MIT License](LICENSE) 开源，可自由使用、修改、分发和贡献，详见 [LICENSE](LICENSE)。

## 它解决什么

- 把来源文件解析成可回查的段落、表格、扫描页/图片文字；需要人工确认采购事实、冲突和缺口。
- 将技术条款、否决/资格条款和评分/办法类内容分开，保留原文出处；支持逐条核对提示、人工修正和处置。
- 用参考模板/往期成稿或内置骨架建立可编辑的层级目录，技术条款与技术响应章节保持可追溯。
- 为章节引用项目素材、参考模板、结构化和影像证据；证据不足时保留待核标记。
- 以持久后台任务逐节或整篇生成，按单元记录进度和失败原因；人工采纳后才进入本次交付稿。
- 进行确定性检查和版本化快照，记录待人工项；签认绑定内容与检查版本。
- 导出普通或暗标候选 DOCX，并可通过本机 Microsoft Word / LibreOffice 真实转 PDF 回读页数、标题、表格和提取文本。

## 主要界面

侧栏入口是「投标技术文件」。工作台共用同一份固定目录和项目数据，包含七个工作页：

1. 项目总览：阶段进度、阻断门禁和最近任务。
2. 资料与底册：上传公告/采购文件/规范书，查看来源块、事实台账、冲突、缺口和人工处置。
3. 素材与证据：企业素材、参考模板、影像/OCR、结构化证据和写作名单。
4. 计划与目录：模板骨架、条款逐条应答、目录编辑/重排/资料关联与固定。
5. 写作与采纳：按节/整篇生成、候选对比、人工修改采纳、章节提示词和上下文预算。
6. 检查与问题：规则检查快照、逐项定位、人工确认、评审策略模板与复核。
7. 预览与交付：签认候选、目录/格式模板选项、DOCX 导出、渲染回读、文件管理与删除。

页头还有一个全局**任务管理**入口（当前项目的生成/导入等后台任务，可暂停、继续、重试或取消）和**模型配置管理**入口（当前项目的模型路由、输出上限、温度、思考强度；供应商密钥仍由 DSH 宿主管理）。

## 架构

```text
DeepSeek Harness Desktop (Web UI)
              │  authenticated host RPC
              ▼
dsh-plugin-bid-doc  (Node host + browser client)
              │  localhost + per-process token
              ▼
Python/Flask + waitress engine  ──►  MySQL (bid_doc)
              │                         project data, snapshots, versions
              └── model requests bridged through DSH host LLM route
```

- 模型由用户已在 DSH 中配置的 provider/model 提供；本插件不存储供应商密钥。
- 本地引擎只绑定回环地址。浏览器请求先经过 DSH host 的鉴权通道，不会直接访问引擎。
- 数据库文件与导出文件保存在用户本机；插件不提供云同步。项目资料是否被发送到模型取决于用户选择的任务和 DSH 的模型路由。
- 内置版本化迁移、后台 Worker、单实例看护、模型调用凭据/重试与恢复。

## 依赖

- DeepSeek Harness（支持 `dsh.bundle` 的版本）
- Node.js 22+（插件运行时由 DSH 提供 React；开发测试依赖见 `package.json`）
- Python 3.10+ 与 pip
- MySQL 8.x（可创建本地数据库；默认库名 `bid_doc`）
- 可选：Microsoft Word 或 LibreOffice（仅用于真实渲染回读）；OCR 依赖按需安装 `RapidOCR` / `Pillow` / `numpy`。

Python 基础依赖见 [`engine/requirements.txt`](engine/requirements.txt)。OCR 不是启动必需，但扫描页识别需要本地 OCR 依赖可用。

## 安装与首次配置

1. 发布到 npm 或附加 GitHub Release 包之后，可在 DSH 插件市场安装，或从 npm 安装（下面的版本号按实际发布替换）：

   ```sh
   dsh plugin add dsh-plugin-bid-doc@2.5.0
   ```

   尚未发布 npm 包时，请从 GitHub 仓库源码或 Release 的预构建 tarball 安装。安装后首次打开应看到侧栏「投标技术文件」。

2. 本地引擎依赖 Python。**从源码目录部署**时，在仓库根目录执行 `python -m pip install -r engine/requirements.txt`；新版本 DSH 的 npm 安装只安装 Node 部分，如需安装到 DSH 的插件目录，请在已安装包的 `engine` 目录下安装同一份 requirements。缺少 OCR 依赖时启动、文本解析和写作仍可用，扫描页识别会显示待安装提示。

3. 准备本机 MySQL 8，然后创建配置（下面以从源码目录部署为例）：

   ```powershell
   Copy-Item engine\config.example.json engine\config.local.json
   ```

   编辑 `engine/config.local.json`，填写 `database.host`、`port`、`user`、`password`、`name`。也可以使用环境变量 `BIDDOC_DB_HOST`、`BIDDOC_DB_PORT`、`BIDDOC_DB_USER`、`BIDDOC_DB_PASSWORD`、`BIDDOC_DB_NAME`。不要把真实密码提交到仓库。

   启动时会自动创建 `bid_doc` 数据库（若账号有权限）并应用 `engine/migrations`。若数据库不存在且账号无建库权限，请先由 DBA 建库。若页面显示「标书内核尚未就绪」，检查 Python 路径、依赖、MySQL 和 `engine/config.local.json`。

4. 不需要把 API Key 填进本插件。先在 DSH 设置中配置好可用的模型路由，然后在工作台选择该路由；页面只显示供应商/模型的公开路由标识和非敏感参数。

### 可选环境变量

| 变量 | 用途 |
| --- | --- |
| `BIDDOC_PYTHON` | Python 可执行文件；默认 `python` |
| `BIDDOC_ENGINE_ROOT` | Python 引擎目录；默认包内 `engine/` |
| `BIDDOC_CONFIG` | 本地配置文件；默认 `engine/config.local.json` |
| `BIDDOC_DATA_ROOT` | 导入原文件与导出文件的本地数据根目录 |
| `BIDDOC_PORT` | 本地引擎端口；默认 `8791`（仅监听 127.0.0.1） |
| `BIDDOC_INTERNAL_TOKEN` | DSH host 与本地引擎之间的内部令牌 |

## 使用流程（推荐）

1. 新建项目并填写本次项目名称/编号，选择模型路由。
2. 上传采购公告、采购文件和本次技术规范书；查看解析结果。核对候选事实、冲突、缺口和强制条款；有缺口可人工补全并注明依据，或明确标记不阻断。确认底册后固定版本。
3. 选择格式模板/往期指南或条目生成的目录，校对层级、技术条款对应与章节归属并固定。
4. 先维护素材与证据：企业资料、合同/发票/人员/知识产权、方案图与扫描件、参考模板。确认写作名单；未确认或失效的名单不会被静默用于写作。
5. 逐节或整篇生成。生成是后台任务；切换页面不会停止。失败后可查看逐单元进度、恢复起点、提示词上下文与模型调用诊断，选择原上下文或压缩重试。
6. 审阅候选并**人工采纳**。已采纳正文拥有独立版本，重新生成不会覆盖；改变目录/证据/签认状态前请回看对应提示。
7. 运行检查，处理阻断项和待人工项。按实际采购文件维护项目评审策略；未配置的规则会明确显示为待人工，不会冒充通过。
8. 阅读后由本人签名/自审说明，签认当前检查版本。导出「已签认候选」；内部审阅可导出带草案标记的完整草案。
9. 需要时执行真实渲染回读。系统会显示实际使用的 Word/LibreOffice 引擎与回读结果；失败就显示失败，不把空结果当通过。

## 规则范围和诚实边界

本插件是投标文件编制工具，不是评标、法律、资格或真实性认证系统。

- 规则库中有自动、部分、待人工和未实现等不同状态；界面按状态分别计数，未配置不足以判断的规则保持待人工。自动检查覆盖有限，不能承诺中标或等同于专家评审。
- OCR 文本、证书、合同、发票、人员在职、专利/软著权属、签章、授权和材料真实性都需人工核对，工具不会自动认证。
- 模板保真以可提取的段落/表格/样式和可回读的结构为主；不承诺任意 Word 的 100% 像素级还原、宏、SmartArt、复杂浮动对象或外部受保护对象。
- 暗标导出只做已登记实体的规则化处理；图片像素里的水印/印章/截图内容仍需人工视觉复核。
- 页面上的绿色仅表示对应确定性检查无发现，不代表文档语义质量、无遗漏或投标结论。最终文件须由投标负责人逐页复核。

## 验证与开发

源码仓库包含 Node 自检、Host 集成测试、UI 端到端测试以及 Python 回归测试（界面测试需要本机已有运行中的 DSH、Python/MySQL 或按测试脚本启动的临时引擎）。快速自检：

```sh
npm install
npm test
```

当前仓库按运行需要分成 Node 插件壳和内置 Python 引擎；核心数据 API 在 `engine/bidengine/app.py`，持久后台任务在 `engine/bidengine/worker.py`，Word/PDF 导出回读在 `engine/bidengine/exporter.py` 与 `renderer.py`，浏览器工作台在 `client.js`。

没有真实测试数据会随仓库发布：`engine/config.local.json`、`engine/data`、客户文件名、项目截图和 `__pycache__` 均已排除。请使用自己的采购文件；若需公开演示样例，请只使用脱敏或合成材料。

## 数据与安全

- 不要提交 `engine/config.local.json`、数据目录或导出的投标文件。
- 模型路由由 DSH 宿主管理；项目资料会在执行的写作/抽取任务中送到所选模型，与所选供应商的数据处理规则一致。
- 本地引擎仅监听 `127.0.0.1`，通过 DSH host 的内部令牌访问。不要把内部引擎端口直接暴露到公网。
- 插件没有遥测或自动上传项目资料到第三方服务的设计。若你的部署加入代理、共享数据库或外部插件，请自行评估其数据流向。

## English

A local DeepSeek Harness workbench for **service procurement technical bid documents**. It turns source documents into a traceable baseline, an editable section outline, per-section/whole-document writing tasks, human-adopted versions, checks, sign-off, and DOCX/PDF candidate exports. Provider credentials stay with DSH; project files and MySQL records stay local. The plugin is an authoring aid, not a bid-evaluation, legal, or authenticity certification system.

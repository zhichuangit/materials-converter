# 11 Web 服务详细设计（BookForge：PDF 图书数字化 Web 工作台）

> 状态：设计稿（未实施）。基于 `docs\03` 与 `scripts\` 当前实现（只读核对）。
> 设计目标：把现有「命令行脚本流水线」封装成**本机 Web 服务**，在浏览器里完成：
> 上传 PDF → 体检分型 → 方案确认/编辑 → 抽样校准 → 分段解析（可续跑）→ 合并 → 保真/重排构建 → 质检 → 预览对比 → 下载；全程可见进度、可中断、可重跑。

---

## 0. 前提与约束（来自现状核实）

| 约束 | 实况 | 对设计的影响 |
|---|---|---|
| 单机单用户 | 一台 Windows 11 + RTX 5060 Ti 16 GB，模型在本地 | 无需多租户/权限体系；默认只监听 `127.0.0.1` |
| GPU 只能串行 | `docs\09`：串行最稳，显存占用约 2.6 GB | 解析任务**全局并发 = 1**（GPU 锁），其余任务（体检/构建/质检）可并行 1–2 |
| 解析很慢 | 实测 413 页 ≈ 30.4 分钟（0.226 页/秒）；854 页预计 > 1 小时 | **必须**是异步任务 + 进度条 + 可取消 + 断点续跑（复用 chunk zip 续跑机制） |
| 文件大 | 原书 238.6 MB，成品 PDF 95.7 MB | 分片上传；预览用按页渲染缩略图，不整本加载 |
| 离线 | 不能访问 CDN / Google Fonts | 前端静态资源、字体、pdf.js worker 全部本地打包 |
| 当前阻塞项 | `mineru-kit.exe` / `mineru.exe` 为 uv 蹦床，内嵌旧路径 `E:\ProjectsMonth202612\.venv\Scripts\python.exe`，当前 `--help` 退出码 1；`~/.mineru/config.yaml` 的 `base_dir` 仍指旧 `models\mineru` | Web 服务启动前必须做**环境自检**，阻塞时首页横幅提示并给修复指引；Web 端改为直接调用 `.venv\Scripts\python.exe -m ...` 或修复后入口 |
| 现有 venv 已带 Web 依赖 | `fastapi 0.168.1`、`uvicorn 0.58.0`、`pydantic 2.14.4`、`python-multipart 0.0.34`、`httpx 0.29.0`、`pypdf 7.2.0`、`pypdfium2`、`PIL 13.0.0` 均已可导入；Node v22 + npm 10 可用 | 后端零新增重依赖；前端可本地 `npm run build` |
| 已存在的代码级缺口 | `plan.cleanup.*` 无消费者；`10-parse-one` 不传 `--ocr-mode`；`22-build` 以「同名 png 已存在」跳过转换；`13-merge` 用整串 replace 重命名；`20-quality-check` 用裸 `python` | 封装时在服务层修正或显式暴露（见 §3.4、§9） |

**技术选型（默认假设，可替换）**

| 层 | 选择 | 理由 |
|---|---|---|
| 后端 | Python 3.11 + **FastAPI + Uvicorn**（复用 `.venv`） | venv 里已有；与现有 Python 脚本同进程导入，少一套运行时 |
| 任务执行 | 同进程 `asyncio` 调度 + 独立子进程跑 MinerU/Typst | 单机单用户，无需 Redis/Celery；子进程可被整树 kill |
| 状态存储 | **SQLite（WAL）** `data\bookforge.db` | 零运维；存 book/job/chunk/settings |
| 实时进度 | **SSE**（`StreamingResponse`）+ 轮询兜底 | 单向推送足够；无需额外依赖 |
| 前端 | **React 18 + Vite + TypeScript + Tailwind CSS + shadcn/ui(Radix) + lucide-react**，PDF 预览用 **pdfjs-dist** | 与 design-system 组件语义贴合；可完全本地构建 |
| 字体 | 本地打包：UI 正文 **Fira Sans + 系统中文（Microsoft YaHei / Noto Sans SC）**，日志/公式/ID **Fira Code**；不引用 Google Fonts | 离线可用 |
| 部署 | `python -m bookforge serve` 一条命令；可选 `start-bookforge.ps1` 后台拉起 | 单进程 + 静态前端目录 |

---

## 1. 总体架构

```
┌──────────────────────────── 浏览器（React SPA，本地静态资源）────────────────────────────┐
│  任务台 Dashboard │ 书库 Books │ 书详情（方案 / 解析 / 预览对比 / 质检 / 日志）│ 系统自检  │
└───────────────▲──────────────────────────────────────────────▲────────────────────────┘
                │ REST /api/*  +  SSE /api/jobs/{id}/events      │ 静态资源 /
┌───────────────┴──────────────────────────────────────────────┴────────────────────────┐
│                          FastAPI（127.0.0.1:8765）                                      │
│  routers: books / uploads / plan / jobs / files / preview / quality / system / settings │
│  services: BookService  PlanService  JobService  ArtifactService  PreviewService        │
│  runner : asyncio.Queue(FIFO) + GpuLock(1) + CpuSemaphore(2)                            │
│  adapters（薄封装，复用 scripts\ 现有逻辑）                                              │
│    ProfileAdapter → 30-profile-book.py 逻辑（pypdf）                                    │
│    PlanAdapter    → 31-plan.py                                                          │
│    ProbeAdapter   → mineru parse 1-6 页 + 32-probe-metrics.py + 31-plan.py              │
│    ParseAdapter   → .venv\Scripts\python.exe -m <mineru> parse --format zip --pages A-B │
│    MergeAdapter   → 13-merge-chunks.py  (import)                                        │
│    BuildAdapter   → build_preserve.py + typst compile   /   md_from_json → clean_md →   │
│                     pandoc → typst compile（reflow）                                    │
│    QualityAdapter → quality_check.py (import)                                           │
│    PreviewAdapter → pypdfium2 渲染页图为 PNG/WebP 并缓存                                 │
└───────────────┬────────────────────────────────────────────────────────────────────────┘
                │ 子进程（同一 venv / 本地工具）
   ┌────────────▼───────────┐   ┌─────────────┐   ┌──────────────┐   ┌────────────────┐
   │ mineru-kit / python -m │   │ typst.exe   │   │ pandoc.exe   │   │ pypdfium2/PIL  │
   │ （GPU，互斥 1 个）      │   │ （构建/预览）│   │ （reflow）   │   │ （缩略图/转png）│
   └────────────┬───────────┘   └─────────────┘   └──────────────┘   └────────────────┘
                │
   ┌────────────▼───────────────────────────────────────────────────────────────────────┐
   │ 磁盘：沿用现有目录约定，CLI 仍可独立使用                                              │
   │  input\<Book>\<原文件名>.pdf      原文件（服务层只登记，不再重复拷贝）                 │
   │  output\<Book>\                    现有产物目录（book-profile.json / plan.json /      │
   │                                     _chunks\chunk-*.zip / merged\ / middle_json.json│
   │                                     / images\ / _build\ / <Book>.pdf / quality-*）   │
   │  data\bookforge.db                 SQLite：books / jobs / chunks / settings         │
   │  data\uploads\<upload_id>\          分片上传暂存                                    │
   │  data\thumbs\<book_id>\<n>.webp     预览缩略图缓存                                   │
   │  logs\jobs\<job_id>.log            Web 任务日志（统一 UTF-8）                        │
   └───────────────────────────────────────────────────────────────────────────────────┘
```

**进程模型**：单进程 FastAPI（uvicorn）内运行调度循环；MinerU/Typst/pandoc 一律以**子进程数组参数**方式调用（不经 shell，避免路径空格与注入）；每次执行前写 `data\runtime\gpu.lock`（PID+job_id，进程存活检测），保证 GPU 互斥。启动时扫描 `jobs` 表中 `running` 状态 → 改 `interrupted`（可续跑）。

---

## 2. 领域模型与状态机

### 2.1 数据表（SQLite）

```sql
Create Table books (
  id            TEXT Primary Key,          -- 短 id，如 b_7f3a9c（用于 URL，不直接暴露路径）
  slug          TEXT Unique Not Null,      -- 输出目录名 = 原文件名去扩展名（与 CLI 的 -Book 对齐）
  title         TEXT Not Null,             -- 展示名（默认同 slug，可改）
  source_path   TEXT Not Null,             -- input\<slug>\<file>.pdf 相对路径
  pages         INTEGER, size_bytes INTEGER, sha256 TEXT, page_w_pt REAL, page_h_pt REAL,
  kind          TEXT,                      -- native_text | scanned_with_ocr | scanned_image
  stage         TEXT Not Null,             -- uploaded|profiled|planned|parsing|parsed|built|failed  (派生展示用)
  created_at    TEXT, updated_at TEXT
);

Create Table jobs (
  id          TEXT Primary Key,
  book_id     TEXT References books(id) On Delete Cascade,
  type        TEXT Not Null,   -- profile|plan|probe|pipeline|parse|merge|build|rebuild|quality
  status      TEXT Not Null,   -- queued|running|succeeded|failed|canceled|interrupted
  params_json TEXT,            -- {layout?, chunk_indices?, plan_only?, skip_parse?, probe?}
  stage       TEXT,            -- 当前阶段：profile|plan|probe|parse|merge|build|quality
  progress    REAL Default 0,  -- 0..1
  eta_seconds INTEGER,
  error       TEXT, exit_code INTEGER,
  log_path    TEXT,
  created_at  TEXT, started_at TEXT, finished_at TEXT
);

Create Table chunks (
  book_id TEXT, idx INTEGER, page_from INTEGER, page_to INTEGER,
  status TEXT,                 -- pending|running|done|failed
  zip_path TEXT, duration_s REAL, error TEXT,
  Primary Key (book_id, idx)
);

Create Table settings (key TEXT Primary Key, value TEXT);
```

**任务状态机**

```
queued ──▶ running ──▶ succeeded
   │          ├──────▶ failed ──(retry)──▶ queued
   │          ├──────▶ canceled
   │          └──────▶ interrupted（服务重启/断电）──(resume)──▶ queued
   └─(cancel)─▶ canceled
```
- 规则：同一 book 同一时刻只允许 1 个 `queued|running` 任务；书籍级操作按钮在运行中禁用并显示原因（悬停提示）。
- 取消：`taskkill /PID <pid> /T /F`（Windows 进程树）；已完成的 `chunk-*.zip` 保留 → 下次「继续解析」天然续跑。
- 失败自动重试：仅对 `parse` 单个 chunk 失败做 1 次自动重试（间隔 5 s），仍失败则 job 置 `failed` 并给出失败段号与日志尾 20 行。

### 2.2 书籍阶段（页面顶部 Stepper 的 6 步）

`① 已上传` → `② 体检` → `③ 方案` → `④ 解析` → `⑤ 构建` → `⑥ 质检`
每步由磁盘/DB 派生（不单独存状态机）：
- ② 完成 ⇔ `output\<slug>\book-profile.json` 存在
- ③ 完成 ⇔ `plan.json` 存在
- ④ 完成 ⇔ `merged\middle_json.json` 或 `middle_json.json` 存在；进行中 ⇔ `_chunks\chunk-*.zip` 数量 0 < n < N
- ⑤ 完成 ⇔ `output\<slug>\<slug>.pdf` 存在（记录 mtime 对比 plan 更新时间，判断是否"过期"）
- ⑥ 完成 ⇔ `quality-report.md` 存在

---

## 3. 后端接口设计

统一前缀 `/api`，JSON；错误体 `{ "error": { "code": "...", "message": "中文可读信息", "detail": "..." } }`。

### 3.1 书籍与上传

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/uploads` | 创建上传会话 `{filename, size, sha256?}` → `{upload_id, chunk_size}`；若 sha256 已存在则直接返回已有 `book_id`（去重） |
| PUT | `/api/uploads/{upload_id}/parts/{n}` | 上传第 n 分片（二进制 body）；返回 `{received:[n..]}`；断线后 `GET /api/uploads/{upload_id}` 查已收分片 |
| POST | `/api/uploads/{upload_id}/complete` | 合并分片 → 校验 `%PDF-` 魔数、大小、页数（pypdf）→ 落盘 `input\<slug>\<filename>.pdf` → 创建 book → 返回 `{book_id}` |
| GET | `/api/books?query=&kind=&stage=` | 书库列表（含最新 job 摘要、页数、阶段、成品大小） |
| GET | `/api/books/{id}` | 书详情（profile、plan、chunks 汇总、artifacts 清单） |
| PATCH | `/api/books/{id}` | 改 `title`（展示名） |
| DELETE | `/api/books/{id}` | 删除（`?keep_files=false` 默认连同 `output\<slug>` 一起删；需 confirm 字符串二次确认） |
| POST | `/api/books/{id}/profile` | 同步执行体检（<5 s，直接用 pypdf）→ 返回 profile；或作为 job |
| PUT | `/api/books/{id}/plan` | 编辑方案（白名单字段：`tier`、`ocr_mode`、`layout`、`engine`、`chunk_pages`、`notes`）→ 校验写回 `plan.json`，保留 `reasons` |
| POST | `/api/books/{id}/jobs` | 创建任务，body：`{type, params}`，见 3.2 |
| GET | `/api/books/{id}/files` | 产物清单：`[{name, kind, bytes, mtime, url}]` |
| GET | `/api/books/{id}/files/{artifact}` | 下载（`original_pdf` / `output_pdf` / `middle_json` / `md` / `quality_md` / `checklist` / `log`），带 `Content-Disposition` |
| GET | `/api/books/{id}/preview/{which}/pages/{n}?w=360` | 第 n 页渲染图（`which` ∈ `source|output`），返回 webp/png；LRU 缓存到 `data\thumbs\` |
| GET | `/api/books/{id}/preview/meta` | `{source:{pages,w,h}, output:{pages,w,h}}`，供对比视图 |
| GET | `/api/books/{id}/quality` | 解析 `quality-report.md` → 结构化 `{summary:{error,warn,info}, issues:[{file,level,type,detail}], md}` |
| GET | `/api/books/{id}/md?path=` | 读取最终 md 文本（供「源文」标签页查看） |

### 3.2 任务类型（`POST /api/books/{id}/jobs`）

| type | params | 内部动作（对应现有脚本） | 预计耗时 |
|---|---|---|---|
| `probe` | – | mineru parse `--pages 1-6` → 32-probe-metrics → 31-plan 二次校准 → 返回新 plan | 1–3 分钟 |
| `pipeline` | `{plan_only?, probe?, skip_parse?, layout?}` | 等价 `40-run-all.ps1`：体检→方案→(probe)→按 `chunk_pages>0` 走分段解析+合并，否则整本解析（**显式传 `--ocr-mode`**）→ 构建（preserve/reflow）→ 质检 | 依页数 |
| `parse` | `{chunk_indices?: number[]}` | 只跑解析：`chunk_indices` 为空=全部未完成段；并回传 chunk 级进度 | 每 100 页约 7–8 分钟 |
| `merge` | – | `13-merge-chunks.py --book <slug>` | 秒级 |
| `build` | `{layout: "preserve" \| "reflow", engine?: "typst"}` | preserve：png 归一化 → `build_preserve.py` → `typst compile`；reflow：`md_from_json` → `clean_md` → pandoc → `typst compile` | 20–60 s |
| `quality` | `{target?: "md" \| "pdf"}` | `quality_check.py <book_dir>`（只读） | <3 s |

### 3.3 任务查询与事件

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/jobs?book_id=&status=&limit=` | 队列列表（运行中、等待、最近历史） |
| GET | `/api/jobs/{id}` | 单任务详情（含阶段、进度、eta、chunks、失败段） |
| GET | `/api/jobs/{id}/events` | **SSE**：`event: progress` `data:{stage,progress,eta,chunks:[...]}`，每 1 s 或状态变化时推；`event: log` `data:{lines}`；`event: done` 后关闭；心跳注释行 `: ping` 每 15 s |
| GET | `/api/jobs/{id}/log?offset=` | 拉取日志增量（UTF-8，按字节 offset），无需 SSE 也可用 |
| POST | `/api/jobs/{id}/cancel` | 取消 |
| POST | `/api/jobs/{id}/retry` | 仅 `failed/canceled/interrupted` 可用；新建一条同参数任务 |

### 3.4 服务层修正（封装时一并处理，不破坏 CLI）

1. **解析入口**：不调用 `.exe` 蹦床，改为 `[venv\Scripts\python.exe, "-m", <mineru 入口模块>, "parse", ...]`（或先修复入口再调用）；启动时自检两种方式，取可用者写入 settings。
2. **整本解析透传 `--ocr-mode`**：`10-parse-one` 遗漏的 `--ocr-mode` 在 Web 解析器里显式传入 `plan.ocr_mode`。
3. **图片缓存失效**：`_build\images\*.png` 转换改为按 `(mtime, size)` 指纹判断，源图更新则重转（修复 22-build 的 stale png 问题）。
4. **chunk 状态落库**：`chunks` 表在解析开始前按 `ceil(pages/chunk_pages)` 预建，运行时由 stdout 与 zip 存在性双写状态。
5. **`__pycache__`/导入**：`13-merge-chunks.py`、`31-plan.py`、`quality_check.py` 文件名含连字符，服务层统一用 `importlib.util.spec_from_file_location` 加载（与 `32-probe-metrics.py` 现有做法一致）。
6. **进度解析**：读取子进程 stdout 合并流（`stderr=STDOUT`，`encoding='utf-8', errors='replace'`——现有日志显示控制台存在编码混杂），用正则提取 MinerU 的 tqdm 行：`(OCR-det|VLM Predict|Layout|Failed).*?(\d+)/(\d+)` → 当前段内进度；总进度 = `(已完成段数 + 当前段内进度) / 总段数`；ETA = 已完成段均值 × 剩余页数。
7. **`plan.cleanup.*`**：Web 端不隐藏——`split_options` 是否生效当前写死在 `clean_md`（始终开），设计上把 cleanup 键作为只读徽标展示并注明「当前恒开」，或作为下一迭代接线项（在此文档标为已知差异）。

### 3.5 系统类接口

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/api/system/preflight` | `{checks:[{id,name,ok,detail,fix_hint}]}`：GPU（torch.cuda）、Python 3.11、venv 存在、mineru 入口、模型目录（`models\mineru` 存在 + `~/.mineru config base_dir` 指向）、typst、pandoc、xelatex(可选)、E 盘剩余空间、GPU 锁状态 |
| GET | `/api/system/status` | `{gpu:{name,mem_used,mem_total,util}, queue:{running,queued}, disk:{free_gb}, version}` |
| GET / PUT | `/api/settings` | `{concurrency:1, default_layout:"preserve", model_source:"modelscope", typst_path, mineru_entry, bind:"127.0.0.1:8765"}` |

---

## 4. 关键流程（用户旅程）

### 4.1 新建一本书（主流程）

```
书库页「＋ 添加图书」
  → 拖拽/选择 PDF（支持多选排队上传）
  → 上传进度条（分片，可暂停/续传；显示 238 MB / 12.4 MB/s）
  → 上传完成 → 自动「体检」（<5 s，转圈）→ 弹出「方案确认」抽屉
       ├─ 显示：854 页 · 238.6 MB · 开本 489.54×736 pt · 类型 scanned_image（无文字层）
       ├─ 建议方案：tier=standard · ocr_mode=ocr · layout=preserve · engine=typst · 每 100 页一段（共 9 段）
       ├─ 可选：☑ 先试解析前 6 页校准公式密度（+1~3 分钟）  /  ☐ 仅出方案，不解析
       └─ 按钮：[开始解析]（主）  [只出方案]  [取消]
  → 进入「书详情 → 解析进度」页
  → 完成后自动继续：合并 → 构建 → 质检（阶段条逐步点亮）
  → 完成态：主按钮变为「在线预览」「下载 PDF」「重建版式」
```

### 4.2 断点续跑 / 失败段重跑

- 页面上方若 `chunks.done < total` 且无运行中任务 → 横幅：「已完成 3/9 段，还有 6 段未解析」+ 主按钮 **[继续解析]**。
- 某段失败：chunk 卡片红色 + 「只重跑失败段（第 4 段）」按钮 → `POST jobs {type:"parse", params:{chunk_indices:[4]}}`。
- 取消确认文案：「正在解析第 4/9 段（第 301–400 页）。取消后已完成的 3 段会保留，下次可继续。」

### 4.3 方案编辑

右滑抽屉（Sheet）打开 `plan.json` 的字段表单，每个字段带「为什么是这个值」的 helper（来自 `reasons[]`）：
- `tier`：Segmented（flash / basic / standard / advanced），下方风险提示：「公式书禁止 flash（实测定积分公式会退化成图片）」
- `ocr_mode`：Segmented（txt / ocr / auto）；`native_text` 时默认 txt
- `layout`：Segmented（保真 preserve / 电子书重排 reflow），说明文字随选项切换
- `chunk_pages`：数字步进（0 = 不分段；提示 100 页/段 ≈ 7–8 分钟/段）
- `engine`：固定 typst（LaTeX 显示为禁用项，标注「MiKTeX 未安装」）
- 底部：[保存方案]（只写 plan.json，不触发任务） [保存并开始构建]

### 4.4 预览对比（核心验收界面）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  [← 返回书库]  《离散数学及其应用》第8版   [方案] [解析进度] [预览对比●] [质检] [日志] │
├──────────────────────────────────────────────────────────────────────────────┤
│ 视图: [并排] [叠层(透明度 ─────●──)]   同步滚动: ☑   页码: [ 150 / 10 ▾ ]  ← →   │
├──────────────────────────────────────────────────────────────────────────────┤
│ ┌─ 缩略图栏 ─┐  ┌──────────── 原书 PDF ────────────┐  ┌──── 重建后 PDF ────────┐ │
│ │ ▢ 150      │  │                                   │  │                        │ │
│ │ ▣ 151      │  │        page canvas (pdf.js)       │  │     page canvas        │ │
│ │ ▢ 152      │  │                                   │  │                        │ │
│ │ ▢ 153      │  │                                   │  │                        │ │
│ └────────────┘  └───────────────────────────────────┘  └────────────────────────┘ │
│  左/右方向键翻页 · 按住空格拖动平移 · 双击放大至 200%                               │
└──────────────────────────────────────────────────────────────────────────────┘
```

- 原书与重建页数可能不同（reflow 时）：分栏独立页码，顶部同时显示 `原 413 页 / 新 511 页` 并在页码框旁标「页数不等」。
- 质检问题定位：在质检表里点「查看」→ 跳转预览并高亮对应页（通过 issue.detail 中可解析的页码/行号）。

---

## 5. UI/UX 设计（依据 ui-ux-pro-max：Data-Dense Dashboard 风格 + 专业蓝绿配色）

### 5.1 设计方向

- **风格**：Data-Dense Dashboard（信息密度高、网格布局、紧凑但可读），面向**长时间盯着的内部工作台**而非营销页：中性浅灰背景、白卡片、蓝色主操作、绿=成功、橙=等待/提示、红=失败。侧边导航深色（#0C4A6E）压住视觉重心。
- **信息架构**（3 个一级页面 + 书详情 6 个 Tab）：

```
Sidebar (240px)
├─ 任务台        /                      KPI + 运行中任务 + 队列 + 最近书
├─ 书库          /books                 搜索 / 类型筛选 / 状态筛选 / ＋添加图书
└─ 系统          /system               预检项、GPU、磁盘、设置
书详情 /books/:id
├─ 概览 | 方案 | 解析 | 预览对比 | 质检 | 日志
```
- **响应式**：主用 ≥1280（三栏）；1024–1279 侧栏收为图标、对比视图上下叠；<768（应急可用）单列 + 底部 Tab；触控目标 ≥44px。

### 5.2 Design Tokens

```css
/* Color — 专业蓝 + 成功绿（来自 ui-ux-pro-max design_system 生成，按工作台语义微调） */
--color-primary:        #0369A1;   /* 主按钮、选中态、链接 */
--color-primary-hover:  #075985;
--color-primary-soft:   #E0F2FE;   /* 选中背景、信息 chip 底 */
--color-secondary:      #0EA5E9;
--color-success:        #16A34A;  --color-success-soft: #DCFCE7;
--color-warning:        #D97706;  --color-warning-soft: #FEF3C7;
--color-danger:         #DC2626;  --color-danger-soft:  #FEE2E2;
--color-bg:             #F8FAFC;   /* 页面底 */
--color-surface:        #FFFFFF;   /* 卡片 */
--color-surface-2:      #F1F5F9;   /* 表头/次级底 */
--color-border:         #E2E8F0;
--color-text:           #0F172A;
--color-text-muted:     #64748B;
--color-sidebar-bg:     #0C4A6E;  --color-sidebar-text: #E0F2FE;
--color-console-bg:     #0B1220;  --color-console-text: #CBD5E1;
/* 对比度：text on surface 15.8:1；muted on surface 4.8:1；white on primary 5.9:1 —— 均 ≥ WCAG AA */

/* Typography */
--font-sans: "Fira Sans", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif;
--font-mono: "Fira Code", "Cascadia Mono", Consolas, monospace;
--text-xs: 12px/18px; --text-sm: 13px/20px; --text-base: 14px/22px;  /* 工作台默认 14px 正文 */
--text-lg: 16px/24px; --text-xl: 20px/28px; --text-2xl: 24px/32px; --text-kpi: 30px/36px;
--weight-regular: 400; --weight-medium: 500; --weight-semibold: 600;

/* Spacing（4 起步） */
--space-1:4px; --space-2:8px; --space-3:12px; --space-4:16px; --space-5:20px; --space-6:24px; --space-8:32px;
/* Radius / Shadow / Motion */
--radius-sm:6px; --radius-md:10px; --radius-lg:14px; --radius-pill:999px;
--shadow-card: 0 1px 2px rgba(15,23,42,.06), 0 1px 3px rgba(15,23,42,.08);
--shadow-pop:  0 8px 24px rgba(15,23,42,.14);
--motion-fast:150ms; --motion-base:220ms; --ease: cubic-bezier(.2,.8,.2,1);
/* Layout */
--sidebar-w:240px; --sidebar-w-collapsed:64px; --topbar-h:56px; --table-row-h:44px;
```

字体方案备选（二选一）：A) `Fira Sans + Fira Code`（已由 design_system 产出，技术感/面板感强，中文回落雅黑）；B) `Inter + JetBrains Mono`（更中性）。**推荐 A**，与现有"技术/数据/精确"气质一致。

### 5.3 组件清单与状态规格

| 组件 | 关键规格 / 状态 |
|---|---|
| `Sidebar` | 240px 深蓝底；项高 40px；选中：左侧 3px 亮条 `#38BDF8` + 背景 `rgba(255,255,255,.08)` + 文字白；hover 背景 `rgba(255,255,255,.06)` 150ms；聚焦环 2px `#7DD3FC` 外偏 2px；底部显示当前书解析中数量气泡 |
| `TopBar` | 56px；左：面包屑（`书库 / 《离散数学…》`）；右：环境状态点（绿=就绪/红=阻塞，点开跳到系统页）、全局任务铃铛（运行中计数） |
| `StatusChip` | 胶囊 24px 高、`text-xs medium`；6 种：`待解析`(灰) `解析中`(蓝，前缀 8px 旋转环) `已完成`(绿) `失败`(红) `已取消`(灰虚线) `已中断`(橙)。图标用 lucide（CheckCircle2 / Loader2 / XCircle / AlertTriangle / CircleDashed），**不用 emoji**；`aria-label` 写在 chip 上 |
| `KpiCard` | 白卡 `--radius-md` `--shadow-card` padding 16px；标签 `text-xs muted`、数值 `--text-kpi semibold tabular-nums`、下方一行辅助（如「队列 2 个 · 约 14 分钟」） |
| `Stepper`（6 步） | 横向；每步：24px 圆点 + 标签；状态：完成=绿勾实心、进行中=蓝环脉冲（`prefers-reduced-motion` 时改静态描边）、未开始=灰描边；可点击跳到对应 Tab |
| `UploadDropzone` | 虚线 2px `--color-border` 圆角 14px；hover 边框主色 + 背景 `--primary-soft`；拖入时高亮；文案「拖入 PDF，或点击选择（单文件 ≤ 1 GB）」；多文件显示队列，每项：文件名、大小、进度条、速度、[取消] |
| `PlanForm` | 字段行：标签(左 180px) + 控件 + helper 14px muted；`SegmentedControl` 选项 36px 高；被禁用项（LaTeX）置灰并 tooltip 说明；改动后底部出现粘性保存条 |
| `ChunkGrid` | 网格 `repeat(auto-fill,minmax(200px,1fr))`，gap 12px；每格：`第 4 段`、`301–400 页`、状态 chip、耗时；运行中显示段内进度条；失败格右下「重跑」链接按钮；点击未跑格可单选／多选后「解析所选段」 |
| `ProgressBar` | 8px 高、圆角 pill；轨道 `#E2E8F0`；填充 `--primary`（运行中带 40%→70% 宽度的斜纹或轻微流动高光，静止时可关）；"95% 后不假完成"：显示真实百分比 |
| `LogConsole` | 深色 `--console-bg`，`--font-mono` 12px/20px；左侧行号列（muted）；`自动滚动` 开关；`复制` 按钮；WARNING 行 `#FBBF24`、ERROR 行 `#F87171`；最多保留 5000 行到 DOM（虚拟滚动）；`role="log" aria-live="polite"` |
| `PdfCompareView` | 三栏：缩略图栏(120px) + 原书 + 重建；工具条：视图切换 `并排/叠层`、叠层透明度滑块 0–100%、页码输入、`同步滚动` 复选、`适应宽度/100%`；快捷键 `←/→` 翻页、`+/-` 缩放 |
| `IssueTable` | 列：级别(图标+文字 chip)、类型、说明（可换行 2 行可展开）、操作(「查看」)；顶部 3 个统计 chip：`错误 2`(红) `警告 3`(橙) `提示 1`(灰)；空态：「未发现机械错误。公式语义与阅读顺序仍需人工抽检（docs\07）」 |
| `Alert/Banner` | 4 级：info(蓝) success(绿) warning(橙) danger(红)；左 4px 色条 + 图标 + 正文 + 可选行动按钮；`role="alert"`（danger） |
| `EmptyState` | 居中 240px 高：线框图标 + 一句主文案 + 一句帮助 + 主按钮（例：「书库还是空的。把一本扫描 PDF 拖进来，剩下的交给工作台。」） |
| `Toast` | 右上角，3 秒自动消失；错误类改为手动关闭；`aria-live` |
| `ConfirmDialog` | 危险操作（删除书、取消解析）使用；按钮次序：次要在左、危险在右；危险按钮红底白字 |

### 5.4 关键页面线框

**① 任务台 `/`**

```
┌──────────┬──────────────────────────────────────────────────────────────────────────────┐
│ ◈ BookForge│ 任务台                                              ● 环境就绪   🔔 1          │
│          ├──────────────────────────────────────────────────────────────────────────────┤
│ ▣ 任务台  │ ┌ 书库 4 ┐ ┌ 解析中 1 ┐ ┌ 队列 2 ┐ ┌ GPU 3.1/15.9 GB ┐ ┌ E盘 480 GB ┐         │
│ ○ 书库    │                                                                              │
│ ⚙ 系统    │ ── 正在运行 ─────────────────────────────────────────────────────────────────  │
│          │ ┌ 《离散数学及其应用》第8版 · 分段解析 ────────────────────────── 52% · 剩 21 分 ┐│
│          │ │ ①体检✓ ②方案✓ ③解析●(4/9 段，第 301–400 页) ④合并 ⑤构建 ⑥质检              ││
│          │ │ ▓▓▓▓▓▓▓▓▓▓░░░░░░░░░░░░  第 4 段内 41%                                        ││
│          │ │ [查看详情]  [取消]                                         日志尾: VLM 41%… ││
│          │ └────────────────────────────────────────────────────────────────────────────┘│
│          │ ── 等待队列 ──  1) 《概率论》 体检 → 方案  2) 《算法导论》Probe 6 页           │
│          │ ── 最近完成 ──  《嵌入式计算系统设计原理》第4版 · 511 页 · 95.7 MB [预览][下载] │
└──────────┴──────────────────────────────────────────────────────────────────────────────┘
```

**② 书库 `/books`**

```
┌ 书库  [+ 添加图书]            [🔍 搜书名]  类型:全部 ▾   阶段:全部 ▾ ┐
│ ▤《嵌入式计算…》第4版  413→511页   reflow   ✓已构建  今日 06:39  [预览][下载][⋯] │
│ ▤《离散数学…》第8版    854页       —        ②方案已定  [继续解析] [方案][删除]  │
│ ▤ 离散数学_样张150-159 10→22页     reflow   ✓已构建   [预览][下载]            │
│ ▤ 测试样张            2→3页        reflow   ✓已构建                            │
└ 空态（无书时）：图标 + 「书库还是空的。把一本扫描 PDF 拖进来，剩下的交给工作台。」+ [添加图书] ┘
```

**③ 书详情 · 解析 Tab（核心页）**

```
┌ 《离散数学及其应用》_第8版        [概览] [方案] [解析●] [预览对比] [质检] [日志]          ┐
│ ①已上传✓ ─ ②体检✓ ─ ③方案✓ ─ ④解析● 4/9 ─ ⑤合并 ─ ⑥构建 ─ ⑦质检       页数对照: 854 页  │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ ⚠ 还有 5 段未完成。[继续解析]                                   覆盖方案: layout=preserve│
│ 总进度 ▓▓▓▓▓▓▓▓▓░░░░░░░░░ 46% · 已用 28:10 · 预计剩余 26 分      [取消任务] [重跑失败段]  │
│ ┌ chunk-0001 ┐ ┌ chunk-0002 ┐ ┌ chunk-0003 ┐ ┌ chunk-0004 ┐ ┌ chunk-0005 ┐            │
│ │ 1–100 页    │ │ 101–200     │ │ 201–300     │ │ 301–400     │ │ 401–500     │            │
│ │ ✓ 已完成 7:12│ │ ✓ 已完成 6:55│ │ ✓ 已完成 7:31│ │ ● 解析中 41% │ │ ○ 待解析     │            │
│ └────────────┘ └────────────┘ └────────────┘ └────────────┘ └────────────┘            │
│ …（共 9 段）                                                                          │
│ ┌ 解析日志（自动滚动 ●） ───────────────────────────────────── [复制] [展开全屏] ────────┐│
│ │ 1188  2026-12-18 07:12:24 | INFO | Runtime device selected: backend=torch, mode=gpu  ││
│ │ 1189  VLM Predict:  41%|████▏     | 517/1264 [02:10<03:08, 3.98it/s]                 ││
│ └──────────────────────────────────────────────────────────────────────────────────────┘│
└──────────────────────────────────────────────────────────────────────────────────────┘
```

**④ 系统自检 `/system`**（本项目当前会命中的阻塞项在首页与书详情顶部也要显示红 Banner）

```
┌ 环境自检 ───────────────────────────────────────────────────────────────────────┐
│ ✓ Python 3.11.9（.venv）           ✓ Typst 0.15.1        ✓ pandoc 3.15         │
│ ✓ 模型权重 models\mineru（3 个仓库） ✓ GPU RTX 5060 Ti 15.9 GB  ✓ E 盘 480 GB     │
│ ✗ MinerU 解析入口：mineru-kit.exe 无法启动（uv trampoline 指向旧路径）             │
│   修复：用 .venv\Scripts\python.exe 重新安装入口，或由服务改用 python -m 调用        │
│ ✗ 模型路径配置：%USERPROFILE%\.mineru\config.yaml 的 base_dir 指向旧目录            │
│   [一键写入新路径]（写前显示新旧值，需确认）                                          │
│ 提示：xelatex 未安装 —— reflow/latex 引擎不可用（当前 plan.engine 恒为 typst）       │
└──────────────────────────────────────────────────────────────────────────────────┘
```

### 5.5 交互与微文案

| 场景 | 文案 |
|---|---|
| 空书库 | 「书库还是空的。把一本扫描 PDF 拖进来，剩下的交给工作台。」 |
| 上传中 | 「正在上传 128.4 / 238.6 MB · 11.2 MB/s · 预计 10 秒」 |
| 非 PDF | 「这不是 PDF 文件（只能处理 .pdf）。」 |
| 超限 | 「文件 1.24 GB，超过 1 GB 上限。请先拆分或压缩后再上传。」 |
| 重复 | 「这本书已经在书库里了（相同文件）。[打开已有书]」 |
| 体检完成 | 「854 页 · 238.6 MB · 无文字层 → 建议 standard + 全量 OCR + 每 100 页分段（可续跑）」 |
| 取消确认 | 「正在解析第 4/9 段（第 301–400 页）。取消后已完成的 3 段会保留，下次可继续。」 |
| 解析失败 | 「第 4 段解析失败：未生成 zip。已自动重试 1 次。[只重跑第 4 段] [查看日志]」 |
| 构建过期 | 「方案在解析之后改过，当前成品基于旧方案。[重新构建（约 40 秒，无需重新解析）]」 |
| 公式书警告 | 「检测到公式约 10 个/页：不要用 flash 档，公式会退化成图片。」 |
| 删除确认 | 「删除《离散数学…》及其全部产物（解析结果、插图、成品 PDF），不可恢复。」 |
| 质检空 | 「未发现机械错误。公式语义与阅读顺序仍需人工抽检（见 docs\07）。」 |

### 5.6 键盘与无障碍（WCAG AA）

- 全部交互元素 `cursor:pointer`；hover/active/focus 三态完整；focus-visible 2px `--color-primary` 外偏 2px，深色侧栏用 `#7DD3FC`。
- 任务进度变化通过 `aria-live="polite"` 区域播报（「第 4 段开始解析」「解析完成 9/9」）；错误用 `role="alert"`。
- 颜色不作唯一状态载体：chip 同时有图标 + 文字；问题级别用图标+文字。
- 全局快捷键：`U` 添加图书、`/` 聚焦搜索、`←/→` 预览翻页、`G` 然后 `D/B/S` 切页；对话框内焦点陷阱、Esc 关闭、关闭后焦点归还触发按钮。
- `prefers-reduced-motion: reduce` 时禁用脉冲/流动动画，仅保留 0.01ms 过渡。
- 对比度：正文 ≥ 4.5:1（token 已选过）；大号 KPI ≥ 3:1；深色控制台文字 #CBD5E1 on #0B1220 ≈ 11:1。

---

## 6. 进度与可观测性设计

| 阶段 | 进度算法 | 数据源 |
|---|---|---|
| profile/plan | 瞬时（不计进度，直接 done） | 返回码 |
| probe | 6 页整体进度：0–100% 由 tqdm 行解析；无行时按 60 s 匀速动画估算 | stdout |
| parse（分段） | `progress = (已完成段页数 + 当前段页数 × 段内比例) / 总页数`；`eta = 剩余页数 / 已完成段平均速度` | chunk zip 是否存在 + tqdm 正则 |
| merge | 0→1 按 chunk 数 | 打印 `[k/N]` 行 |
| build | preserve：固定子步骤 0.1/0.6/0.9（转 png/生成 layout/编译）；reflow：0.15/0.3/0.6/0.9 | 子进程退出 |
| quality | 瞬时 | 退出码（有 error 也产出报告，任务仍记 succeeded 并在 UI 显示 error 数） |

- 所有子进程 stdout/stderr **合并**写 `logs\jobs\<job_id>.log`（UTF-8，去 `rope_parameters|Qwen2VLConfig` 噪声行——沿用现有脚本过滤规则）；文件行同时进内存环形缓冲供 SSE 推送增量。
- 日志截断：单文件 > 50 MB 时滚动为 `.1`。

---

## 7. 安全与部署

- **绑定**：默认 `127.0.0.1:8765`；如需局域网访问，`settings.bind="0.0.0.0:8765"` 时必须同时设置 `access_token`（`Authorization: Bearer`，前端登录页输入一次存 `sessionStorage`）。
- **输入校验**：book_id 仅 `[a-z0-9_]`；`artifact` 白名单枚举；`preview/{which}/{n}` 的 n 做范围校验；上传只认 `.pdf` + `%PDF-` 魔数 + ≤1 GB；slug 生成时去除 Windows 非法字符（`\ / : * ? " < > |`）并截断到 40 字符（提示「书名较长，产物目录也会很长」）。
- **子进程**：`subprocess` 数组参数、`shell=False`、`cwd` 固定、带超时（profile 60 s / build 600 s / 单 chunk 3600 s）；取消用 `taskkill /T /F`。
- **启动方式**：`python -m bookforge serve --port 8765`；`web/` 下 `npm run build` 产出 `web/dist/` 由 FastAPI `StaticFiles` 托管（SPA 回退到 `index.html`）；开发态 Vite 代理 `/api` → 8765。
- **自恢复**：服务启动 `reconcile()`：`running` job → `interrupted`；孤儿 `gpu.lock`（PID 不存在）删除；缺失的 chunk zip 对应 chunk 状态改回 `pending`。
- **备份**：`data\bookforge.db` + `output\` 即全部状态；SQLite 每日 `VACUUM INTO data\backup\bookforge-YYYYMMDD.db`（保留 7 份）。

---

## 8. 与现有脚本的映射（实施清单）

| Web 能力 | 复用方式 | 改动点 |
|---|---|---|
| 体检 | 直接 import `30-profile-book.py` 的 `main` 逻辑（或抽 `profile_book(pdf)->dict` 函数） | 抽函数，CLI 保留 |
| 方案 | `importlib` 加载 `31-plan.py` 调 `decide(profile, metrics)` | 无 |
| Probe 指标 | 加载 `32-probe-metrics.py` 的 `count_stats`（其内部已加载 13 合并模块） | 无 |
| 分段解析 | 新写 `bookforge/adapters/parse.py`：按 `chunks` 表逐段 `python.exe -m <mineru> parse <pdf> -o chunk-xxxx.zip --format zip --pages A-B --tier T --ocr-mode M` | 用 `-m` 避开坏蹦床；显式 `--ocr-mode`；解析 tqdm 输出 |
| 合并 | `importlib` 加载 `13-merge-chunks.py` 调 `merge(book_dir, chunk_pages, out)` | 将 `blob.replace` 改为按 `pages[].blocks` 结构化替换 `image_path`（可选修复） |
| 保真构建 | `build_preserve.py` 的 `main` 子进程调用 + `typst compile` | png 归一化按 mtime/size 指纹重转 |
| 重排构建 | 子进程：`md_from_json.py` → `clean_md.py` → `pandoc` → `typst compile`（模板 `config\book-template.typ`） | 无 text 级改动；统一 UTF-8 读写 |
| 质检 | import `quality_check.py` 的 `check()` 并写 `quality-report.md` | 返回结构化 issues 给 API |
| 预览 | 新写 `bookforge/services/preview.py`（pypdfium2 渲染 + Pillow webp 缓存） | 新增 |
| 任务台/SSE/锁 | 新写 `bookforge/runner.py`、`routes/jobs.py` | 新增 |

**建议目录**

```
materials-converter\
├─ bookforge\                 # 新 Python 包
│  ├─ __main__.py             # python -m bookforge serve
│  ├─ app.py  config.py  db.py  models.py
│  ├─ runner.py  adapters\{profile,plan,parse,merge,build,quality}.py
│  ├─ services\{books,preview,files,preflight}.py
│  └─ routes\{books,uploads,jobs,files,preview,quality,system}.py
├─ web\                       # 新前端（Vite + React + TS + Tailwind + shadcn/ui）
│  ├─ src\pages\{Dashboard,Books,BookDetail,System}.tsx
│  ├─ src\components\{Sidebar,TopBar,KpiCard,StatusChip,Stepper,ChunkGrid,LogConsole,PdfCompareView,IssueTable,...}.tsx
│  ├─ src\lib\{api.ts,sse.ts,format.ts}
│  └─ dist\                   # 构建产物，由后端托管
├─ data\                      # 运行时（gitignore）：bookforge.db, uploads\, thumbs\, runtime\, backup\
├─ docs\11-Web服务详细设计.md  # 本文档
└─ scripts\                   # 现有 CLI 原样保留
```

---

## 9. 已知风险与待决策

1. **MinerU 入口修复方式**：`pip install --force-reinstall --no-deps` 重装 vs 服务层 `python -m`。建议先做「服务层 `python -m`」验证可用（需要确认模块名），再决定是否重建 venv。→ 实施第 0 步验证。
2. **`~/.mineru/config.yaml` 的 `base_dir`**：Web 不应在用户不知情时改用户主目录配置；设计为系统页展示并提供「一键写入新路径」（确认对话框显示新旧值）。
3. **本机 `python` shim**：文档记录过 `python` 被运行时 shim 抢占；服务内一律用 `sys.executable` / `$PY` 绝对路径，前端无关。
4. **tqdm 输出格式稳定性**：MinerU 进度依赖 tqdm 正则；若匹配不到，进度退化为"按 chunk 粒度"（仍可用）。
5. **503 / 单任务队列**：同一时刻只跑 1 个 GPU 任务；用户一次拖入 10 本书时按上传完成顺序 FIFO 排队，队列页可调序（P2）。
6. **100 MB 成品 PDF 在浏览器**：pdf.js 按需加载页 + 缓存；低端机器对比视图降级为「仅缩略图 + 点击放大」。
7. **在线改 md / 公式修正**：本期不做（涉及回写 md 后重跑 reflow 构建），列为后续迭代。
8. **多用户/远程访问**：本期不做账号体系；仅支持可选 Bearer token。

---

## 10. 实施计划与验收

| 阶段 | 交付 | 验收标准 |
|---|---|---|
| **P0 解阻（0.5 天）** | 确认可用解析入口；系统自检接口 | `GET /api/system/preflight` 8 项中 GPU/Python/Typst/pandoc/模型目录/解析入口全部 ok；用测试样张 2 页解析成功 |
| **P1 后端 MVP（2 天）** | FastAPI + SQLite + runner + 上传/书/方案/任务/文件/SSE/预览/质检/系统 | 用 `curl`/`httpx`：上传 `测试样张.pdf` → profile → plan → parse → merge → build → quality 全链路产出 `output\…\<Book>.pdf`，页数与 CLI 产物一致；取消任务后已完成 chunk 保留；重启服务后 `running`→`interrupted` 并可续跑 |
| **P2 前端 MVP（2–3 天）** | 任务台、书库、书详情（方案/解析/日志）、预览对比、系统页；设计 token 落地 | 1440/1024 两档可用；全流程无刷新；SSE 断开自动重连回退轮询；键盘可达；对比视图 854 页样张翻页 < 300ms（缓存后） |
| **P3 体验完善（1–2 天）** | Probe 校准、chunk 多选重跑、质检→预览跳转、方案过期提示、删除二次确认、Toast/空态/错误态全覆盖 | 错误注入（删掉 zip、改坏 plan）时 UI 给出中文错误与下一步动作；`npm run build` 后离线可用（无外网请求） |
| **P4 打磨** | 快捷键、aria-live、reduced-motion、设置页、备份 | 对比度抽查通过；Lighthouse a11y ≥ 95（本地打开 dist 时） |

**交付物**：`bookforge\` 包 + `web\` 前端源码与 `dist\` + 更新的 `README.md`（新增「Web 工作台」章节）+ 本设计文档。
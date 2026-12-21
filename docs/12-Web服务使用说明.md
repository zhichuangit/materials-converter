# 12 · BookForge Web 服务使用说明（React + SQLite 实现版）

配套设计稿：`docs/11-Web服务详细设计.md`。本文是**已落地实现**的运行说明与实现–设计差异记录。

## 1. 启动

```powershell
# 推荐：一键脚本（等价于 python -m bookforge serve --port 8765）
scripts\41-web.ps1                # 附加参数：-Port 8765   -Reload（开发热重载）

# 或手动
.\.venv\Scripts\python.exe -m bookforge serve --port 8765
```

浏览器打开 **http://127.0.0.1:8765** 即可使用；Swagger 接口文档在 http://127.0.0.1:8765/docs 。

前端开发模式（改动前端时用，可选）：

```powershell
cd web
npm run dev        # http://localhost:5173 ，/api 自动代理到 127.0.0.1:8765
npm run build      # 重新构建到 web/dist，后端自动托管，无需重启
```

> `node` / `npm` 不在系统 PATH 时，先把本机 node 目录加入 `$env:Path` 再执行 npm。

## 2. 界面结构

- **工作台 `/`**：书库数 / 队列 / GPU / 磁盘 四个指标卡；环境自检清单（Python、MinerU、模型权重、Typst、pandoc、CUDA、磁盘、主目录配置提醒）；最近任务；最近图书。
- **书库 `/books`**：全部图书表格，按书名/类型/阶段筛选；每本书显示阶段徽章、方案、成品 PDF 大小，运行中显示进度条。
- **图书详情 `/books/:id`**：五步阶段条（体检→方案→解析→排版→质检）+ 运行中任务条（进度%、阶段、ETA、实时日志末行、取消）+ 6 个页签：
  1. **方案与流水线**：体检结果卡片、可编辑方案（tier / ocr_mode / layout / chunk_pages）、执行区（一键流水线、仅解析、仅合并、仅排版、仅质检）、进度摘要。
  2. **解析进度**：chunk 列表（页码、状态、耗时、zip 是否存在、错误）+ 完成度进度条。
  3. **预览对比**：原书 vs 成品 PDF 同页码并排对照，可翻页、调宽度；由 pypdfium2 服务端渲染 WebP 并缓存。
  4. **质检报告**：error/warn/info 汇总、可筛选的问题表格、原始 Markdown 折叠、下载 quality-report.md / 抽检清单。
  5. **文件下载**：成品 PDF、原始 PDF、middle_json、整本 Markdown（可在线查看）、质检报告、抽检清单、最近任务日志。
  6. **运行日志**：SSE 实时日志终端（可滚回查看历史行）。
- **任务队列 `/queue`**：队列状态与暂停/恢复/清空；正在运行（进度、阶段、ETA、取消）；排队中（顺序号、置顶/上移/下移/置底/取消）；最近结束（可重试）。详见 §10。
- **系统设置 `/system`**：新书默认方案（layout / tier / ocr_mode / chunk_pages，默认「跟随脚本推荐」）+ 完整环境自检 + 部署信息。详见 §10.2。
- 右上角 **上传 PDF**：拖拽或选择文件，带上传进度；上传完成后端自动 **体检 + 生成方案**，随后自动进入详情页。同内容文件按 SHA-256 判重，不会重复占用空间。

## 3. 后端结构（`bookforge/`）

| 文件 | 职责 |
|---|---|
| `config.py` | 路径常量、`.venv` Python、typst/pandoc 定位、`data/runtime/mineru-config.yaml` 生成（通过 `MINERU_CONFIG` 注入，不改 `~/.mineru/config.yaml`） |
| `db.py` | SQLite（WAL）`data/bookforge.db`，表：`books / jobs / chunks / settings` |
| `adapters/scripts.py` | 调用既有脚本的子进程封装：体检、方案、指标探测、`python -m mineru.kit.main parse`、解压、合并、preserve/reflow 排版、质检；进度正则解析 tqdm；`kill_tree` 取消 |
| `runner.py` | 单队列后台线程 `JobManager`：提交/取消/重试、阶段进度与 ETA、断点续跑（已 done 的 chunk / 已合并的 middle_json / 已存在的 build 会跳过）、启动时 `running→interrupted` 回收 |
| `app.py` | FastAPI 路由（REST + SSE）+ `web/dist` 静态托管与 SPA 回退 |
| `__main__.py` | `python -m bookforge serve [--host 127.0.0.1] [--port 8765] [--reload]` |

任务类型：`profile` `plan` `probe` `pipeline` `parse` `merge` `build` `quality`。同一本书同一时刻只允许一个活动任务（冲突返回 409）。

### SSE 事件

`GET /api/jobs/{id}/events`（`text/event-stream`）：

- `event: progress` → 任务 JSON（status / stage / progress / eta_seconds …），约每 0.5 s 一次
- `event: log` → `{"lines": [...]}` 日志增量（只发完整行）
- `event: done` → 任务进入终态后发送并关闭

## 4. API 一览（实现版）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/system/preflight` | 环境自检（checks 列表，GPU 结果缓存 120 s） |
| GET | `/api/system/status` | GPU / 队列 / 磁盘 / 当前任务 |
| GET / PUT | `/api/settings` | 默认设置（`default_layout`） |
| POST | `/api/books/upload` | **单次 multipart** 上传 PDF（上限 1 GB，校验 `%PDF-` 头、SHA-256 判重），随后同步体检 + 生成方案 |
| GET | `/api/books` | 图书列表（含 stage / phase / active_job / output_pdf） |
| GET / PATCH / DELETE | `/api/books/{id}` | 详情 / 改书名 / 删除（连带取消任务、删 input、output、缩略图、chunks、jobs） |
| POST | `/api/books/{id}/profile` | 同步重新体检 |
| PUT | `/api/books/{id}/plan` | 修改方案（`tier / ocr_mode / layout / engine / chunk_pages`，校验枚举，有活动任务时 409） |
| POST | `/api/books/{id}/jobs` | 提交任务 `{type, params}` |
| GET | `/api/jobs` / `/api/jobs/{id}` | 任务列表 / 详情（含 book、chunks） |
| POST | `/api/jobs/{id}/cancel` | 取消（排队→canceled；运行→杀进程树） |
| POST | `/api/jobs/{id}/retry` | 失败/取消/中断任务重跑 |
| GET | `/api/jobs/{id}/log?offset=` | 日志增量拉取（SSE 之外的回退通道） |
| GET | `/api/jobs/{id}/events` | SSE 实时进度 + 日志 |
| GET | `/api/books/{id}/files` | 产物文件清单 |
| GET | `/api/books/{id}/files/{artifact}` | 下载：`output_pdf / original_pdf / middle_json / md / quality_md / checklist / log:<job_id>` |
| GET | `/api/books/{id}/preview/meta` | 原书与成品页数、页面尺寸 |
| GET | `/api/books/{id}/preview/{source\|output}/pages/{n}?w=420` | 页面缩略图 WebP（带 mtime 版本，磁盘缓存） |
| GET | `/api/books/{id}/quality` | 质检报告解析（summary / issues / markdown） |
| GET | `/api/books/{id}/md` | 整本 Markdown 文本（详情页「查看」用） |

## 5. 实现与设计稿（docs/11）的差异

1. **上传**：设计稿为分片上传（`/api/uploads` 系列）；实现采用单次 multipart `POST /api/books/upload` + 浏览器端进度条（本机 127.0.0.1 场景足够，1 GB 上限在服务端强制校验）。分片接口留作后续大文件/弱网扩展。
2. **认证**：设计稿中可选的本地口令未实现（服务只监听 127.0.0.1）；`/api/settings` 中的 `access_token` 字段保留占位。
3. **字段命名**：阶段派生 `phase`（uploaded / profiled / planned / partial / parsed / running / built）由服务端计算；SSE 的 `stage/progress/eta` 仍按 `progress ∈ [0,1]` 传输，前端转百分比。
4. 质检脚本原先裸用 `python` 的问题，Web 侧统一用 `config.PYTHON`（.venv 解释器）规避。
5. 任务队列为**单并发**：同一时间只跑一个任务（GPU 显存约束），后续任务排队；`pipeline` 为一次入队跑完全部阶段，避免多任务交错。

## 6. 已验证的端到端流程

用 `input/测试样张/测试样张.pdf` 副本经 Web 接口完整走通：

1. `POST /api/books/upload` → 自动体检（2 页、595.44×842.04 pt、`scanned_image`）+ 自动方案（`preserve / standard / ocr / chunk_pages=0`，依据「无文字层，必须整页 OCR + VLM」）
2. `POST /api/books/{id}/jobs {"type":"pipeline"}` → 真实 MinerU VLM 解析 2 页（约 11 s）→ 合并 → build_preserve + Typst 编译 → 质检；全程约 50 s，`status=succeeded`
3. 产物：成品 PDF（2 页，83 KB）、`middle_json.json`、Markdown、`quality-report.md`（error 0 / warn 2 / info 1）
4. 预览接口：原书与成品第 1 页均返回 WebP 缩略图（HTTP 200）
5. 重新上传同内容文件 → 命中 SHA-256 判重返回原书；上传新内容 → 自动生成方案；`POST /profile`、`DELETE /books/{id}`（连带清理 input/output/缩略图）均验证通过。

> 说明：以上演示数据验证后已从书库删除，当前书库为空。

## 7. 数据与目录

- SQLite：`data/bookforge.db`；运行时配置：`data/runtime/mineru-config.yaml`（自动生成）
- 上传源文件：`input/<书名>/`；输出：`output/<书名>/`（chunk zip 在 `_chunks/`，合并结果在 `merged/`，构建中间件在 `_build/`）
- 任务日志：`logs/jobs/<type>-<job_id>.log`；缩略图缓存：`data/thumbs/<book_id>/`
- 前端构建：`web/dist/`（由后端托管）

## 8. 常见问题

- **页面 404 / 还是旧界面**：`web/dist` 未构建或缓存旧 hash，重新 `cd web; npm run build` 后刷新（后端无需重启，index.html 每次从磁盘读）。
- **上传后体检失败**：在「系统状态」页看自检项；常见为 `.venv` 不完整、GPU/CUDA 不可用（解析任务会失败，体检/方案不依赖 GPU）。
- **取消任务**：运行中任务通过 `taskkill /T /F` 杀进程树，状态记为 `canceled`，chunk 状态回滚为可重跑。
- **服务重启**：启动时自动把遗留的 `running` 任务标记为 `interrupted`，`queued` 重新入队，缺 zip 的 chunk 回到 `pending`。

## 9. 自查与修复记录（2026-12-19）

上线后做了一轮代码走查 + 实测，发现并修复：

| # | 问题 | 影响 | 修复 |
|---|---|---|---|
| 1 | 「一键流水线」每次开头都重跑 `31-plan.py`，把用户手工改过的方案（tier / ocr_mode / layout / chunk_pages）覆盖回推荐值 | 用户在页面上的方案编辑被悄悄丢弃 | 流水线已有 `plan.json` 时保留原方案；传入的覆盖参数合并后落盘；probe 重排后也会把用户覆盖项套回 |
| 2 | 改了方案里的解析参数后点「仅解析」 | 旧 chunk 是 `done` 被跳过，什么都不跑 | `PUT /plan` 检测到 tier / ocr_mode / chunk_pages 变化时作废旧 chunks 并按新 chunk_pages 重建布局；接口返回 `parse_params_changed`，界面提示需重新解析 |
| 3 | `chunk_pages` 改变后旧 chunk 的页码范围对不上却仍是 `done` | 复用了错误页段的 zip | `_update_chunks_plan` 对范围变化的块强制重置 pending 并清空 zip_path |
| 4 | 「仅解析」忽略页面上未保存的下拉框值；「一键流水线」只带 layout | 未点保存的 tier/ocr 修改不生效 | `_job_parse` / `_job_pipeline` 支持 params 临时覆盖 tier / ocr_mode / chunk_pages；界面把表单值一并传入 |
| 5 | 整本解析（chunk_pages=0）时取消任务，chunk 被标成 `failed` 而不是回滚 | 取消后进度页显示「失败」误导 | 增加 `except Canceled → pending` 分支 |
| 6 | 整本模式无需合并，但「仅合并」还能对整本解析的书执行 | 合并脚本报不友好错误 | `_job_merge` 前置校验并给出明确提示 |
| 7 | 删除正在跑任务的图书：先取消又立刻删目录，子进程可能还在写 | 残留文件 / 竞态 | 有活动任务时返回 409「已发送取消请求，请等任务结束再删」 |
| 8 | 缩略图缓存以 mtime 命名，重新生成 PDF 后旧缓存永不清理 | `data/thumbs` 无限膨胀 | 渲染新版本时顺手删同页旧版本文件 |
| 9 | 服务重启回收：整本模式的 `running` chunk 不会复位（无 zip_path） | chunk 永远显示「解析中」 | `_reconcile` 区分整本/分块模式，`running→pending`、`done` 但产物缺失→pending |
| 10 | 前端 `System.tsx` 设置加载类型不匹配（`tsc --noEmit` 报 TS2345） | 严格类型检查不通过 | 补泛型；`tsc --noEmit` 现为 0 错误 |
| 11 | 运行期间「解析进度」页签不会刷新 chunk 状态（只在任务结束时刷新） | chunk 表看似不动 | 详情页在任务运行中每 3 s 静默刷新（不打断 SSE 日志） |

修复后新增实测（真实 MinerU VLM，2 页样张）：把方案改为 `reflow + chunk_pages=1` 后点流水线 → 2 个各 1 页的 chunk（22.4 s / 19.7 s）→ 合并 → reflow 排版（成品 4 页）→ 质检，全程成功且方案未被覆盖；并发再提交任务返回 409；运行中删除返回 409 并成功取消（无残留 mineru 进程）；取消后删除图书正常。

### 已知限制（未做，如需可加）

- **历史 output 目录未入库**：之前用脚本直接产出的 `output\嵌入式计算系统设计原理_第4版` 等不会出现在书库（书库只认通过 Web 上传的图书）；需要的话可以重新上传，或后续加一个「扫描 output/ 导入」功能。
- 整本重新解析会先清空该书目录下的旧解析/成品产物（沿用原脚本语义），中途取消需要重新跑解析。
- 上传为单次 multipart（非分片）、无登录口令（仅监听 127.0.0.1）。
- 任务队列单并发（GPU 显存约束），多本同时提交会排队。

## 10. 队列管理与配置中心（2026-12-19 第二批）

### 10.1 任务队列升级

队列改为「SQLite 即队列」：`jobs.queue_order` 决定顺序，worker 循环每次取 `status='queued'` 中 `queue_order` 最小的一条，用 `UPDATE ... WHERE status='queued'` 原子抢占（避免与取消排队竞争）。重启后排队任务保持原顺序继续。

- **新页面「任务队列」`/queue`**：队列状态（空闲/运行中/已暂停、运行数、排队数）、**正在运行**卡片（书名、任务类型、阶段、进度条、ETA、已运行时长、取消按钮）、**排队中**列表（顺序号、图书、任务、参数摘要、入队时间；操作：置顶 / 上移 / 下移 / 置底 / 取消）、**最近结束**（最近 12 条终态任务，失败/取消/中断可一键「重试」）。
- **暂停 / 恢复队列**：暂停后正在跑的那条不受影响，排队任务不再被取出；状态持久化在 `settings.queue_paused`，重启后仍保持。
- **清空排队**：把排队中的任务一次性取消（运行中不受影响）。
- **批量排队**：在「书库」勾选多本书（运行中的书不可勾选）→「批量排队 · 一键流水线」，按书库列表顺序依次入队；已有任务的书、无方案的书会被跳过并在提示里说明原因。
- 侧栏「任务队列」带排队数徽标与暂停图标；顶栏显示正在运行的任务类型与进度。

新增接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/queue` | `{paused, concurrency, running, queued[{...,index}], recent}`（均带 book 信息） |
| POST | `/api/queue/pause` | `{paused: true\|false}` 暂停/恢复队列 |
| POST | `/api/queue/clear` | 清空排队，返回 `{cleared}` |
| POST | `/api/jobs/{id}/move` | `{direction: top\|up\|down\|bottom}` 调整排队顺序，返回最新队列 |
| POST | `/api/queue/batch` | `{book_ids:[...], type:"pipeline", params:{}}` 批量入队，返回 `{submitted, skipped[{title, reason}]}` |

### 10.2 配置中心（系统设置页）

`/api/settings` 现在管理「新书默认方案」四项，全部可选「跟随脚本推荐」（存空串）：

| 键 | 含义 | 取值 |
|---|---|---|
| `default_layout` | 默认排版路线 | `""` / `preserve` / `reflow` |
| `default_tier` | 默认解析精度 | `""` / `flash` / `basic` / `standard` / `advanced` |
| `default_ocr_mode` | 默认 OCR 模式 | `""` / `auto` / `txt` / `ocr` |
| `default_chunk_pages` | 默认每块页数 | `""`（跟随推荐）/ `0–1000` |

生效规则（已修复原先 `default_layout` 存了不用的空壳问题）：`31-plan.py` 生成推荐方案后，由 `JobManager._apply_default_plan` 用上述非空值覆盖，再落盘 `plan.json`。覆盖发生在「上传时自动生成方案」「任务 `plan`」「流水线里首次生成方案」「probe 重新生成方案」之后；**已存在的书不受影响**，也不影响用户通过 `PUT /plan`、预设按钮或流水线参数做的显式覆盖。系统设置页还提供「全部恢复跟随推荐」和各字段说明；校验失败返回 400 + 中文原因。

### 10.3 方案预设

图书详情「方案与流水线」页签顶部新增 4 个预设按钮，一键填 `tier / ocr_mode / layout`（`chunk_pages` 不动），仍需点「保存修改」生效（未保存直接点「一键流水线 / 仅解析」也会以表单值作为本次覆盖参数传入）：

| 预设 | tier | ocr_mode | layout | 适用 |
|---|---|---|---|---|
| 快速预览 | flash | txt | preserve | 只求快速看效果 |
| 标准保真 | standard | auto | preserve | 有文字层的常规书 |
| 扫描件高精度 | standard | ocr | preserve | 无文字层的扫描/影印书 |
| 重排阅读 | standard | ocr | reflow | 单栏流式，适合阅读/打印 |

当前表单值与某预设一致时该按钮高亮；最近一次使用的预设记在 `localStorage`（`bf_preset`）。

### 10.4 本轮实测

- 设置 `default_layout=reflow, default_tier=basic, default_chunk_pages=2` 后上传 3 本新书 → 自动方案均为 `reflow / basic / ocr(脚本推荐) / chunk_pages=2`；随后恢复默认。
- 暂停队列 → 批量入队 3 本（按书库顺序）→ 置顶第 3 本得到 [3,1,2] → 下移第 1 本得到 [3,2,1] → 取消排队的第 1 个（第 3 本）→ 恢复队列后 worker 自动取出队首（队列测试 2）运行 → 取消运行中任务后 worker 立即接着跑下一个排队任务 → 全部取消后删除图书，无残留 mineru 进程。
- 前端 `tsc --noEmit` 0 错误；新增页面截图：`docs/images/web-queue.png`、`docs/images/web-system.png`。
---

## 11. 文件夹批量导入 + 自动回写（v0.1.0 新增）

入口：顶栏 **「导入文件夹」** 按钮（`FolderModal.tsx`）。服务就跑在这台电脑上，因此不需要把文件拖进浏览器——直接填本机文件夹路径即可（绝对路径，相对路径按项目根解析）。

### 11.1 使用步骤

1. 填文件夹路径（如 `D:\scans\books`，支持含中文、空格、引号，会自动去掉首尾引号）→ 点 **扫描**；
2. 扫描结果给出：找到 N 个 PDF / 可导入（新）M 个 / 已在书库 K 个 / 合计大小，并列出相对路径、大小和状态（只显示前 200 个，导入按全量）；
3. 勾选项（全部记在 `localStorage` 的 `bf_folder_import`，下次打开自动恢复）：
   - **包含子文件夹（递归扫描）**（默认开）；
   - **导入后自动加入队列，逐本执行「一键流水线」**（默认开）；
   - **处理完成后自动回写结果到原文件夹**（默认开，可取消勾选 = 不回写）；
     - **另存为新文件**（默认，后缀默认 `_数字化`）：原目录生成「原文件名_数字化.pdf」，原文件不动；
     - **替换原文件**：用成品 PDF 覆盖原路径 PDF；**首次替换前**把原文件备份到 `data\backups\<图书ID>\<原文件名>`，且 `input\<slug>\` 中的原件副本始终保留，可随时恢复；
4. 点 **导入 N 本并加入队列** → 返回导入/跳过明细与排队数，可直接「去书库 / 查看任务队列」。

### 11.2 后端接口与实现

| 接口 | 说明 |
|---|---|
| `POST /api/folders/scan` | `{path, recursive, suffix}` → `{folder,count,new_count,total_bytes,files[],truncated}`，只读 |
| `POST /api/folders/import` | `{path, recursive, auto_queue, writeback:{enabled,mode:"new"\|"replace",suffix}}` → `{folder, imported:[{id,title,file,relpath,job_id}], skipped:[{file,relpath,reason}], queued, writeback}` |

- **扫描规则**（`_scan_pdfs`）：只收 `.pdf`；跳过 `~$`/`.` 开头、以回写后缀结尾（默认 `_数字化`）的产物、以及项目自己的 `input\` / `output\` 目录；单次上限 500 个 PDF；`origin_path` 已存在于书库的标 `already=true`，导入时跳过。
- **去重**：导入时按 SHA-256 与书库判重，重复的进 `skipped` 并说明与哪本书相同。
- **导入**：每个 PDF 复制到 `input\<slug>\<原文件名>`，`books` 新增三列：`origin_path`（原文件绝对路径）、`writeback_json`（`{enabled,mode,suffix}`）、`writeback_result`（最近一次回写结果 `{ok,target,mode,at,error}`）；旧库启动时自动 `ALTER TABLE` 迁移。
- **回写时机**（`runner.writeback_book`）：`pipeline` 或 `build` 任务**成功**后、状态置 `succeeded` 之前触发；写入采用「同目录临时文件 + `os.replace`」原子替换；结果追加一行 `[writeback] …` 到任务日志（SSE 日志与详情页都能看到），并写入 `books.writeback_result`。
- **不触发回写**：任务失败 / 被取消、未勾选回写、单本「上传 PDF」来的书（没有 `origin_path`）。
- **失败不影响任务**：回写失败（如原文件夹被删）只在 `writeback_result.error` 与日志里记录原因，任务仍算成功。
- **删除图书**：同时清理 `output\`、`input\`、`data\thumbs\`、`data\backups\<图书ID>\`，**不会动你的原文件夹**。

### 11.3 图书详情页

`origin_path` 存在时，右侧「当前进度摘要」下方多一张 **自动回写** 卡片：原文件路径 / 方式（替换原文件 or 另存新文件+后缀 / 未启用）/ 上次回写时间与目标路径（或失败原因）。

### 11.4 本轮实测（2026-12-19）

- 样张：`.tmp\fw-test\样张A.pdf`（2 页）、`.tmp\fw-test\sub\m_subset.pdf` → 扫描 2 个 / 新 2 个；导入 `auto_queue=true`、`writeback={enabled:true,mode:"new",suffix:"_数字化"}` → 排队 2 个，流水线均 succeeded；原文件未动，生成 `样张A_数字化.pdf`、`sub\m_subset_数字化.pdf`，与 `output\<slug>\<slug>.pdf` SHA-256 完全一致；`writeback_result.ok=true`；任务日志含 `[writeback] 已回写（另存新文件）→ …`。
- 复扫同一文件夹：`count=2, new=0`，两本均 `already=true`（回写产物被跳过）。
- 替换模式：`.tmp\fw-test2\replace-me.pdf` → 成功后原路径文件 SHA-256 变为成品哈希；`data\backups\<图书ID>\replace-me.pdf` 哈希等于替换前原文件；目录内无残留临时文件。
- 错误路径 `Z:\no-such-folder` → HTTP 400 `{code:"NOT_FOUND", message:"文件夹不存在：…"}`。
- `tsc --noEmit` 0 错误，`npm run build` 通过（`index-CoSoP1i1.js`）；测试图书与临时文件已清理。

### 11.5 追加自查修复（同日）

| # | 问题 | 修复 |
|---|---|---|
| 1 | 「替换原文件」回写后原文件内容已变（SHA-256 对不上书库记录），再次导入同一文件夹会被当成新书重复入库（虽然扫描标了“已在书库”，但导入接口没据此跳过） | `import_folder` 先按 `origin_path` 归一化路径（`os.path.normcase(normpath)`）比对，命中则跳过并给出原因「该文件已在书库中（同一原路径已导入过）」；`scan` 的 `already` 同样用归一化比较（解决 `d:\` vs `D:\` 大小写差异） |
| 2 | 扫描用 `rglob`，遇到无权限子目录可能整次 500 | 改用 `os.walk(..., onerror=忽略)` / `iterdir` 逐个产出，单文件异常跳过 |
| 3 | `scan` 的 `suffix` 未做非法字符清洗，与 `import` 不一致 | 统一走 `_clean_suffix()` |
| 4 | 导入后无法再改回写开关/方式/后缀 | `PATCH /api/books/{id}` 支持 `writeback:{enabled,mode,suffix}`（仅对 `origin_path` 存在的书生效）；图书详情页「自动回写」卡片增加 **启用自动回写** 复选框、方式下拉（另存为新文件 / 替换原文件）、后缀输入（回车或失焦保存） |
| 5 | 文件夹弹窗里改后缀后，旧的扫描结果不刷新（new_count 可能不准） | 修改后缀时清空上次扫描结果，需重新扫描 |

回归实测：替换模式回写后复扫 `count=1,new=0,already=true`；再次导入 `imported=0`、`skipped=该文件已在书库中（同一原路径已导入过）`；PATCH 停用 → `{enabled:false,mode:"replace",suffix:"_数字化"}`，再启用为另存新文件 `_ocr` → `{enabled:true,mode:"new",suffix:"_ocr"}`；`tsc --noEmit` 0 错、构建通过（`index-C_bAqE7V.js`），测试数据已清理。

---

## 12. 排版优化美化（Web 界面 + 电子重排 PDF 模板，2026-12-19）

### 12.1 电子重排（reflow）PDF 模板美化 —— `config/book-template.typ`

只改模板，不改流水线代码；`build_reflow` 仍按“（书名）”占位替换后与 pandoc 生成的 `content.typ` 一起编译。

| 元素 | 优化后 |
|---|---|
| 封面 | 无页眉页脚无页码；上半 44% 深蓝 `#0C4A6E` 色块（标签「BOOKFORGE · 数字重建版」+ 25pt 白字书名 + `#38BDF8` 短横线 + 副说明），右侧半透明圆形装饰；下半「电子重排阅读版」说明；底部双色条 |
| 页面/页眉页脚 | A4，x 2.3cm / top 2.7cm / bottom 2.5cm；页眉左侧书名、右侧「BOOKFORGE · 数字重建版」，下方 0.4pt 细线；页脚居中 `— 页码 —` |
| 页码 | 封面无页码；目录页罗马数字 `i` 并重置计数器；正文从 1 重新计数 |
| 目录 | 「目　录」20pt 标题 + 1.1pt 主题色横线；级别区分（一级加粗深色、二级正文色、三级灰色），深度 3 |
| 正文字体 | `("Times New Roman", "Noto Serif SC", "SimSun")`；标题 `("Noto Sans SC", "SimHei", "Microsoft YaHei")`；正文 10.5pt / 行距 0.95em / 段距 1.05em / 首行缩进 2em / 两端对齐 |
| 一级标题（章） | 另起页；23pt 加粗 `#0F172A` + 3.2cm 主题色圆角短线 + 全宽细线 |
| 二级标题（节） | 左侧 4pt 主题色竖块 + 14.5pt 加粗（grid 对齐） |
| 三级标题 | 11.8pt 加粗 |
| 四级（示例/要点） | 浅底 `#F8FAFC` 圆角卡片 + 左侧 3pt 主题色条 |
| 五/六级 | 加粗 / 灰色斜体加粗 |
| 引用块 | 浅灰底 + 左侧 2.5pt `#94A3B8` 色条 + 圆角 + 不缩进 |
| 代码块 | `#F6F8FA` 底 + 左侧 2.5pt 天蓝条 + 等宽 8.8pt；行内代码浅灰圆角底 |
| 表格 | 三线表：表头行浅灰底加粗 + 1.1pt 底边，数据行 0.5pt 细线，单元格不缩进不两端对齐 |
| 图片/公式 | 图片居中、宽 100%；行间公式上下各 1.1em 留白；链接主题色 |
| 列表 | 缩进与项距收紧（spacing 0.8em） |

> 保真版式（preserve）是“按原书坐标落位”的还原路线，不做视觉改造（改了就不是保真）。
> 已生成过成品的旧书：到图书详情页对 reflow 方案点一次「仅排版」即可套用新模板。

### 12.2 Web 工作台界面美化

设计变量（`web/tailwind.config.js`、`web/src/index.css`）：圆角 sm 8 / md 12 / lg 16；新增 `shadow-lift`、`ink-soft`、`violet` 色；正文字号体系不变（13–15px，数字 `tabular-nums`）。
- 按钮：主按钮加内高光 + 投影，hover 提升阴影，按下 `scale(.98)`；ghost 白底细边；`btn-icon` 统一图标按钮；`input` hover/focus 三层 focus ring；`.th/.td` 行高与内边距统一，行 hover `trow`。
- 侧栏（`Layout.tsx`）：228px 深蓝渐变 `#0B3E60 → #0C4A6E → #072B44`；品牌块加大；「导航 / 快捷入口」分组标签；当前项白色圆角胶囊 + 阴影 + 主题色图标；队列徽标与暂停图标随激活态变色；底部状态卡（GPU 呼吸点、队列、版本）。
- 顶栏：高 64、毛玻璃 `bg-white/90 backdrop-blur`；页面标题 + 副标题；右侧运行中任务胶囊 + 「导入文件夹」「上传 PDF」。
- 工作台（`Dashboard.tsx`）：四张指标卡统一为 `StatCard`（彩色图标徽章 sky/violet/emerald/amber、30px 等宽大数字、说明行）；「环境自检」「最近任务」「书库」卡片头统一 `card-head / card-title`；书库为空时显示带图标的虚线引导块。
- 书库（`Books.tsx`）：搜索框加宽加图标、筛选下拉设最小宽；「共 N 本」改为胶囊 chip；批量选择条渐变底；空状态改为图标 + 主副文案；行内操作改用 `btn-icon`（删除悬停变红）。

### 12.3 本轮实测

- `typst compile` 新模板分别编译真实样张（sample_a，4 页：封面 / 目录 / 正文）与覆盖表格、代码、引用、列表、五级标题的测试稿，0 报错；`web/src/pages`、`config/book-template.typ` 渲染截图见 `docs/images/pdf-reflow-*.png`。
- 通过 Web 接口对 sample_a 提交「仅排版（reflow）」：任务 succeeded，成品 4 页 / 127 KB，封面、目录罗马页码、页眉页脚、三线表/卡片均正常。
- 前端 `tsc --noEmit` 0 错，`npm run build` 通过；Edge 无头截图五页（`docs/images/web-dashboard.png`、`web-books.png`、`web-book-detail.png`、`web-queue.png`、`web-system.png`）。测试图书与临时文件已清理。

---

## 13. 查看文件具体位置（路径展示 · 复制 · 资源管理器定位）

需求来源：书库列表里的书名/文件名经常被截断，用户看不到 PDF 实际存在哪里。本轮把「文件位置」补齐到所有涉及文件的界面，并新增「在资源管理器中打开」能力。

### 13.1 后端接口变化（`bookforge/app.py`）

- `GET /api/books` 每项新增 `paths`：`source_rel / source_abs`（书库输入副本 `input\<slug>\<文件名>`）、`output_rel / output_abs`（输出目录 `output\<slug>`）、`input_dir_abs`、`root_abs`（项目根）、`origin_abs`（文件夹导入的原文件，非导入为 null）。`GET /api/books/{id}` 同。
- `GET /api/books/{id}/files` 每项（含任务日志）新增 `path`（相对项目根的展示路径）与 `abs`（绝对路径）。
- `job_public()` 新增 `log_rel / log_abs`：队列、最近任务、详情里都能拿到日志文件位置 `logs\jobs\<job_id>.log`。
- 新增 `POST /api/books/{id}/reveal`，body：`{target: "source"|"output"|"origin"}` 或 `{path: "<绝对路径>"}`。
  - `path` 必须属于该书的已知文件（输入 PDF、输出目录、产物、任务日志、原文件），否则 400 `BAD_PATH`；不存在返回 404。
  - Windows 用 `explorer /select,"文件"` 在资源管理器中选中该文件，目录则直接打开；macOS 用 `open -R`，Linux 用 `xdg-open`。
  - 未开回写的非文件夹导入图书请求 `origin` 返回 404 `NO_ORIGIN`。

### 13.2 界面改动

- 通用组件（`components/ui.tsx`）：`CopyPath`（默认显示相对路径，悬停 title 显示完整绝对路径，点一下复制绝对路径并 toast，图标短暂变对勾）、`PathRow`（说明 + 路径 + 「打开所在文件夹」图标按钮）、`copyText`（Clipboard API + `execCommand` 兜底）。
- 书库列表（`Books.tsx`）：图书列在书名、文件名下方新增一行 `位置 input\<slug>\<文件名>`，过长省略，悬停看完整绝对路径，点击复制（不会触发行跳转）。
- 图书详情 · 方案与流水线右侧新增「**文件位置**」卡片：输入文件（书库副本）、输出目录、原文件位置（仅文件夹导入的书）、项目根目录；每行都可点路径复制、点文件夹图标在资源管理器中定位（`target=source|output|origin`）。自动回写卡片里的「原文件位置」和回写目标也改成同样的可复制/可定位样式。
- 文件下载 Tab：新增「**具体位置**」列（每行产物的相对路径，点击复制绝对路径），操作列新增文件夹图标，可直接在资源管理器中定位该产物或日志文件；底部说明补充各类文件所在目录。
- 运行日志 Tab：底部显示当前/最近任务日志文件的位置（`logs\jobs\<job_id>.log`），可复制、可定位。
- 任务队列 · 最近结束：说明列下方显示该任务日志位置，可点击复制。

### 13.3 实测

- `tsc --noEmit` 0 错，`npm run build` 通过（`index-Eeif6r0u.js` / `index-Dl-ig6tf.css`），重启服务后接口验证：
  - `GET /api/books`、`GET /api/books/{id}` 返回完整 `paths`；`/files` 返回 `path/abs`；`last_job` 返回 `log_rel/log_abs`。
  - `reveal` 传非法路径 → 400 `BAD_PATH`；非导入书 `origin` → 404 `NO_ORIGIN`；`output` → `{ok:true}` 且实际打开输出目录。
- Edge 无头截图：书库页每行出现「位置 input\…」；详情页右侧「文件位置」卡片正常渲染。

### 13.4 表格适配修复（窄列换行 / 截断 / 宽度）

用户反馈工作台「最近任务」表里「任务」列被挤成竖排单字，顺带排查了其余表格：
- **工作台 · 最近任务**：任务列 `whitespace-nowrap`；图书列改为定宽 + 内层 `truncate`（悬停看完整书名）；状态/耗时列固定宽度不换行；进度列 `w-[26%] min-w-[150px]`，被中断/取消的任务若已有进度也显示灰色进度条 + 百分比。
- **耗时口径**：中断/取消任务没有 `finished_at`，此前用「当前时间 − 开始时间」会显示成「10 时 21 分」；现改为显示「未完成」（悬停说明任务被中断）。任务队列页「最近结束」同步修正。
- **工作台 · 书库表**：书名列改为定宽 + 内层 `truncate` + `title`，其余列固定宽度 + `whitespace-nowrap`。
- **书库列表**：表格单元格内边距收紧（`px-2.5`），各列设定合理宽度，图书列改为 `w-[26%] min-w-[190px] max-w-[340px]`；1280 宽度下整表完整可见（不再把「更新 / 操作」列挤出视口），更窄时表格容器横向滚动；「阶段」列 `chunk x/y` 不再拆成两行；类型列定宽省略。
- **图书详情**：解析进度表前五列 `whitespace-nowrap` 并给状态/耗时列定宽；质检问题表的「文件」列改为内层 `truncate` + 悬停标题。
- **文件夹导入弹窗**：扫描结果表的「大小 / 状态」、导入结果表的「任务」列加 `whitespace-nowrap`。
- 通用 `ProgressBar` 新增 `gray` 色调（用于中断/取消任务的进度条）。
- 回归：`tsc --noEmit` 0 错、`npm run build` 通过；Edge 无头分别在 1440 / 1280 / 1024 宽度截图工作台、书库、详情、队列、系统设置核对，无竖排换行与列被挤出问题。

### 13.5 支持删除任务记录

此前只能取消排队任务（清空排队）、重试失败任务，已结束的历史任务记录无法删除，日志文件会一直留在 `logs\jobs\`。现补齐：
- `DELETE /api/jobs/{id}`：删除一条已结束（成功/失败/取消/中断）的任务记录，并删除对应日志文件（`?delete_log=false` 可保留日志）；运行中或排队中的任务返回 409，需先取消。
- `POST /api/queue/history/clear`：一键清空全部已结束任务记录及日志，返回删除条数。
- 删除只影响 jobs 表记录与日志文件，不动书库、成品 PDF、解析产物和 chunks。图书详情左侧「当前进度摘要」的最近任务随之更新。
- 任务队列页「最近结束」：每行新增删除（垃圾桶）图标按钮，表头新增「清空历史」按钮，均二次确认；只删单条不影响其它任务。

### 13.6 修复：保真版式（preserve）质检报「未找到 Markdown 产物」退出码 2

现象：保真版式图书跑完一键流水线，在最后「质检」阶段失败，日志为 `质检脚本异常（退出码 2）… quality_check.py … 未找到 Markdown 产物。[exit] 2`（成品 PDF 其实已生成）。
根因：`quality_check.py` 只扫描书名目录顶层的 `*.md`；保真版式分块解析后，解析产物在 `merged/`（`middle_json.json`、`markdown-合并.md`、`images/`），顶层没有 md；reflow 会在顶层生成 `<slug>.md`，所以只有 preserve 路线会踩到。
修复：
- `scripts/quality_check.py` 新增 `-o/--report` 指定报告写入路径（目标为单个 md 文件时也能把报告写到 `output\<slug>\quality-report.md`）。
- `bookforge/adapters/scripts.py` 的 `quality_check()` 自动挑选质检对象：顶层有 `*.md` → 仍按目录质检（整本解析 / reflow 不变）；没有 → 依次用 `merged/markdown-合并.md`、`merged/middle_json.json`（现跑 `md_from_json.py` 重建）、整本 `middle_json.json`（重建 `<slug>.md`）；都没有时给出明确报错「请先完成解析 / 合并」。
- 流水线 `_job_pipeline` 与「仅质检」共用该函数，两个入口一并修复。
验证：重启服务后对《爱情催眠术》（preserve）提交「仅质检」任务 → succeeded，quality-report.md 生成（检查 `markdown-合并.md`：164627 字符，未发现异常），详情页质检摘要 0 错 / 0 警。


### 13.7 保真版式（preserve）输出质量优化：全书排版模型 + 字号/行距求解重写

现象：保真版式成品与源书对比（《爱情催眠术》第 5 页）字号忽大忽小（6.5pt 与 19pt 在同一页并存）、行距明显偏紧、段落占高与原书对不上。

根因：`scripts/build_preserve.py` 的旧 `fit_font_size()` 逐块「猜字号 → 按宽度算行数 → 按高度反推字号」迭代 3 次不收敛、在两值间振荡；且模板统一写死 `leading: 0.55em / justify: false`，没有考虑原书实际行距（本书实测行距 ≈ 31.7pt，约为字号的 2.6 倍）。

改造（只改 `scripts/build_preserve.py`，CLI 参数与调用方式不变，reflow 路线不受影响）：
- 新增 `estimate_layout(pages, W, H)`：先统计**整本书**的排版模型再逐块排——
  - `line_h`：所有正文块高度的 20 分位（单行块行框高）；
  - `pitch`：块高按 `line_h + (n-1)×pitch` 建模，用多行块高度差的聚类估计原书行距（同时兼容 1.25 倍紧排和 2.5 倍疏排）；
  - `base`：单行完整短句「块宽 ÷ 视觉字数」取 25 分位再减 0.25pt 补偿 bbox 留白，吸附 0.25pt（本书 12.25pt）；
  - `leading = pitch / base − 0.70`（0.70 为 Typst 中 SimSun 自带行高/字号，实测 12.5pt → 8.7pt），写入模板 `#set par(leading: <模型值>em …)`，让 Typst 实际行距与原书一致（本书 1.889em ≈ 31.7pt）。
- `fit_font_size()` 重写为闭式求解：按块高与行距反推原书占几行 `n`；正文默认用 `base`，仅在 `base` 排不下 `n` 行时收缩到 `n×块宽/视觉字数`，最终钳在 `[0.92, 1.05]×base`；单行块额外受宽度硬约束不超宽；标题取 `min(n×块宽/字数, 1.6×base)` 加粗、钳在 `[0.95, 1.8]×base`；页眉/页脚/页码等 `min(块宽/字数, 块高)`、钳在 `[0.55, 1.05]×base`；最后向下吸附到 0.5pt 网格，消除块间字号抖动。
- 模板 `#set par(justify: true)` 正文两端对齐；行首注释打印全书模型（基准字号 / 行距 / leading），构建日志同步输出，便于排查。
- 兼容保留：`equation`（convert 失败回退裁图）、`image/chart/table` 裁图、`code` raw、`doc_title/paragraph_title` 加粗、`header/footer/page_number` 灰色等分支均未改动，仅调用新的字号函数。

验证（《爱情催眠术》314 页，通过页面「仅排版（preserve）」重建，任务 succeeded）：
- 全书模型：基准字号 12.25pt、行距 31.71pt、leading 1.889em；
- 字号分布（2178 块）：12.0pt 1427 块、12.5pt 318 块、11.0–11.5pt 39 块，标题 13.5–19.5pt 约 80 块；正文区不再出现 6.5pt / 19pt 乱跳（优化前 ≤8pt 55 块、≥15pt 223 块；现 ≤8pt 仅 10 块且均为页码/页脚等小字元素）；
- 第 5 页与原书并排对比：字号一致、行距一致、段落纵向位置一致，换行位置误差在 0–2 字以内（SimSun 与原书字距的微小差异所致，属字体度量误差）。


### 13.8 新增「重新处理」（强制全流程重跑）

原来「一键流水线」为断点续跑设计：已完成的 chunk（`_chunks/chunk-*.zip`）自动跳过、已合并的直接复用，页面上没有「忽略已有结果、从头再跑一遍」的入口。

- 后端 `bookforge/runner.py`：任务参数新增 `force: true`。`_step_parse()` / `_step_parse_mapped()` 增加 `force` 参数，`_job_parse` 与 `_job_pipeline` 透传 `params.force`。force 时调用 `_reset_chunks_for_force()`：删除 `output\<书名>\_chunks\chunk-*.zip` 与 `%TMP%\<book_id>-whole.zip`，把 chunks 表全部置回 `pending` 并清空 `zip_path/duration_s/error`，随后从解析开始依次重跑 → 合并（`13-merge-chunks.py` 会重建 `merged/`）→ 排版 → 质检；日志写入 `[pipeline] 重新处理（force）：…`。整本解析（chunk_pages=0）同样会清目录后重跑。
- 前端「图书详情 → 方案与流水线 → ③ 执行」：一键流水线旁新增按钮「重新处理（忽略已有分块）」，点击弹出二次确认（说明会作废旧分块与合并产物、大书耗时较长），确认后提交 `pipeline` 且 `params.force = true`；原「一键流水线」保持断点续跑不变。
- 接口用法：`POST /api/books/{id}/jobs`，body 例：`{"type":"pipeline","params":{"layout":"preserve","tier":"standard","ocr_mode":"txt","chunk_pages":200,"force":true}}`（`type` 也可为 `parse`，只强制重跑解析）。
- 验证：《爱情催眠术》（314 页 / 2 chunk）提交 force 流水线 → 删除旧 zip 后从第 1 页重新解析 → 合并 → 保真排版 → 质检，任务 succeeded，质检 0 错 / 0 警，成品 PDF 314 页。


### 13.9 新增「文本替换 / 删除规则」（系统设置里预配，排版时自动生效）

需求：处理任务时要能对书里的某些文字做替换或删除，且规则要提前配置好、之后每次跑任务自动应用。

配置入口：**系统设置 → 文本替换 / 删除规则**（全局，存 `settings.text_rules`，JSON 数组，无需重启）。每条规则字段：

| 字段 | 说明 |
| --- | --- |
| 启用 `enabled` | 勾选才生效，可临时停用某条 |
| 方式 `mode` | `replace` 替换 / 删除文字（普通查找替换；「替换为」留空 = 删掉这段文字）；`regex` 正则替换（Python `re.sub` 语法，留空 = 删掉匹配段）；`drop` 删除整块（命中则该文字块/整行整块不输出，适合页脚广告行、斜向水印） |
| 查找 `find` | 要查找/匹配的内容（`replace` 为普通子串；`regex` 与 `drop` 按正则匹配，非法正则自动退回普通包含判断） |
| 替换为 `replace` | 替换后的文字；留空即删除 |

执行时机与范围：
- 规则按列表从上到下依次执行；**保真版式（preserve）**：在 `build_preserve.py` 生成 `layout.typ` 前对每个文字块（text / 标题 / 页眉页脚 / 页码 / code 等）应用，`replace/regex` 只改块内文字，`drop` 整块不输出，块被删空也整块删除；图片、表格、公式块不动。
- **重排版式（reflow）**：`build_reflow` 在 `clean_md.py` 之后对 Markdown 按行应用（`drop` 删除命中的整行）；注意 reflow 每次都会从 middle_json 重建 md，所以规则会在每次排版时重新应用。
- 只影响「排版 / 一键流水线 / 重新处理」的产物，不改写 `merged/middle_json.json` 原始解析数据；改了规则后重新「仅排版」即可看到效果，日志会打印 `[build] 应用文本规则 N 条…` 以及 `文本规则：N 条 替换 X 块 整块删除 Y 块`。

接口：`PUT /api/settings` 增加 `text_rules` 字段（数组），保存前校验（find 非空、mode 合法、正则有效）；非法返回 400 `SETTINGS_INVALID` 并给出具体第几条规则出错；`GET /api/settings` 原样返回。实现文件：`bookforge/textrules.py`（规则校验/加载/文本与 Markdown 应用）、`scripts/build_preserve.py`（`--rules <json>` + `apply_text_rules`）、`bookforge/adapters/scripts.py`（preserve 写 `_build/text-rules.json` 传参；reflow 调 `apply_to_markdown`）、`web/src/pages/System.tsx`（规则编辑卡片）。

验证（《爱情催眠术》314 页，preserve）：
- 测试规则：① 替换「生活7 kc5中」→「生活中」；② 正则替换 `微信[:：]\s*\w+` → 空；③ 整块删除「朋友圈每日更新」。
- 「仅排版」日志：`文本规则：3 条　替换 6 块　整块删除 314 块`（每页页脚广告行 1 块全部去掉）；重新生成的 `layout.typ` 第 5 页正文为「…生活中有大量催眠或类催眠现象」，页脚广告行不再输出；编译后 PDF 第 5 页可提取文本中已无「朋友圈」「sm99878」。验证后已把测试规则清空，规则由用户自行配置。

顺带修复：`typst` 编译改为先输出 `<slug>.building.pdf` 再原子替换成品；若成品 PDF 正被 PDF 阅读器/浏览器占用（os error 32），任务失败信息改为可读提示「成品 PDF 正被其他程序占用…请关闭占用它的程序后重试」，不再直接抛 typst 原始报错。

---

## 13.10 预览对比双模式：逐页对比 + 连续滚动（手动）

**背景**：原先「预览对比」只能同页码左右并排逐页看，长书里来回翻找某处改动效率低；希望同时支持连续滚动，并保留人工控制（左右两栏各自手动滚，不自动同步）。

**两种模式**（工具栏左侧分段按钮切换，选择会记到 `localStorage.bf_preview_mode`，下次进入沿用）：

| 模式 | 用法 |
| --- | --- |
| **逐页对比**（默认） | 左右锁定同一页码；`‹ 上一页` / 页码输入框 / `下一页 ›` 翻页；任一栏超出自身页数时显示「原书只有 N 页」「成品只有 N 页（第 M 页超出范围）」 |
| **连续滚动** | 左右两栏各自 `overflow-y` 独立滚动，**互不跟随**；工具栏实时显示「原书 当前页/总页数 · 成品 当前页/总页数」；「跳到 [页码] → 定位」会让两栏各自滚到同页码（之后仍可各滚各的）；栏内当前页页码标签高亮为主色 |

两模式共用「宽度」滑杆（360–900 px），页图由服务端按宽度渲染并缓存为 WebP（`data\thumbs\<book_id>\<which>-<w>-<n>-<mtime>.webp`），改宽度只会产生新宽度缓存，不影响原书与成品文件。

**切换行为**：
- 逐页 → 连续滚动：自动定位到刚才逐页看的那一页，不用重新翻。
- 连续滚动 → 逐页：页码取原书栏当前看到的页，接着逐页对比。
- 深链支持：`/books/<id>?tab=preview&pv=paged` 或 `?tab=preview&pv=scroll` 可直接打开对应标签/模式；`?tab=overview|chunks|preview|quality|files|log` 均可直达对应标签页。

**性能处理（按窗口加载）**：连续滚动不再一次性把整本书几百页 `<img>` 全渲染。每栏只加载「当前页 ± 4 页」的真实图片，其余页面用与原页等比例（取 PDF页面 `page_pt` 宽高比）的虚线占位框撑住高度，滚到哪加载到哪；滚动到新页后旧页图片随即释放。实测打开《爱情催眠术》（原书 314 页 + 成品 119 页）连续滚动模式只请求 **10 张**页图（5 + 5），此前为 433 张。

**改动文件**：`web/src/pages/BookDetail.tsx`
- `PreviewTab` 重写：`type PreviewMode = 'paged' | 'scroll'`、`mode/curS/curO/jump` 状态、`srcUrl(p)/outUrl(p)` 构造函数、`scrollToPage(p)`（按 `data-page` 的 `offsetTop` 滚两栏）、`onColumnScroll`（用 `scrollTop + 80` 找当前页，左栏同步回写 `page`）、`pageBox(...)` 窗口渲染、`switchMode` 自动定位；图标用 `Columns2` / `ScrollText`（lucide）。
- `BookDetail`：`tab` 初始值与 `useEffect` 支持从 URL `?tab=` 读取（限白名单 `overview/chunks/preview/quality/files/log`），`PreviewTab` 的 `mode` 支持 `?pv=` 覆盖。

**验证**（无头 Edge 1440×1180 两个模式截图 `shot-pv-paged.png` / `shot-pv-scroll2.png`）：
- 逐页对比：工具栏「逐页对比 | 连续滚动 | ‹ 上一页 | 1 / 314 页 | 下一页 › | 宽度 560px」，左「原书·第 1 页 共 314 页 · 595.3×841.9pt」，右「成品·第 1 页 共 119 页 · 595.28×841.89pt」，两图正常。
- 连续滚动：工具栏「原书 1/314 页 · 成品 1/119 页 | 跳到 [1] 定位」；两栏标题「原书 · 连续滚动（手动）」「成品 · 连续滚动（手动）」，页图与页码标签正常，服务端日志确认只请求每栏 1–5 页。

> 备注：本次测试时《爱情催眠术》的成品 PDF 是 11:59 强制重新处理后的 **reflow 重排版（119 页，带封面）**，而不是之前 preserve 保真版（314 页）——因为 force 流水线重新跑了「方案」阶段，`plan.layout` 被重新判定为 `reflow`。预览对比两种模式与页数无关，原书 314 页 / 成品 119 页混排时超出页码的提示已生效。如需回到保真版式，把方案里的版式改为 `preserve` 后重新运行「仅排版」或一键流水线即可。

---

## 13.11 AI 辅助（阶段 1）：接入底座 + 方案 AI 顾问 + AI 找规则

按 `docs\13-AI能力接入需求与开发设计.md` 落地第一批（P0）：AI 接入底座 + **AI-01 方案 AI 顾问** + **AI-02 文本规则建议**。当前已配置 DeepSeek：`base_url=https://api.deepseek.com`（保存时自动规范化为 `…/chat/completions`）、`model=deepseek-flash`、Key 打码存于服务端；月预算上限 20 元。

### 使用入口

**1）系统设置 → AI 辅助（DeepSeek / OpenAI 兼容）卡片**
- 总开关、服务地址（可贴完整 `…/chat/completions`，也支持本地 Ollama/vLLM 的 OpenAI 兼容地址）、API Key（密码框，保存后只显示 `sk-36****4d64`，留空不改）、模型、超时、最大输出 token、月预算、输入/输出单价（仅用于估算费用）。
- 按钮：**保存 AI 配置**、**测试连接**（用未保存的表单值发最小请求，显示模型/延迟/端点）、**清除 Key**、**清空 AI 缓存**；下方显示本月/今日调用次数、缓存命中、token 与估算费用（按任务分列）。
- 关闭总开关或未填 Key 时所有 AI 按钮返回可读中文提示，系统行为与纯规则版本完全一致。

**2）图书详情 → 方案与流水线 → AI 方案顾问（AI-01）**
- 「AI 复核方案」把体检摘要 + 当前方案 + 均匀抽取的 5 页源文本（每页 ≤1200 字）交给模型，返回 `layout / tier / ocr_mode / cleanup(清理项) / 置信度 / 理由 / 风险 / 依据页`，写入 `output\<书名>\plan.ai.json`，**不改** `plan.json`。
- 卡片显示建议徽标与逐条理由；与当前方案有差异时出现「采纳 AI 建议」（`POST /api/books/{id}/ai/plan/apply`，只写回白名单字段；若改了 tier/ocr_mode 会作废解析 chunk 并提示重跑）；方案在复核后被手工改过会提示「建议已过期」；一致时提示无需采纳。
- 自动触发：生成方案（「生成方案」或流水线首次出方案）后，若规则指标存在不确定点（有公式线索 / 乱码率 0.02–0.25 / 页均字符 200–600 / 抽样含图 / 扫描件带文字层），自动追加一次 AI 复核；失败只记日志 `[ai] 方案顾问未完成（已跳过…）`，不阻断流水线。

**3）系统设置 → 文本替换 / 删除规则 → AI 找规则（AI-02）**
- 选一本书点「让 AI 找候选规则」：从 `merged\markdown-合并.md`（没有则 `output\<书名>\<书名>.md`）均匀抽 18 段 × 8 行（带全局行号）交给模型归纳 `replace / regex / drop` 规则，写入 `output\<书名>\rules.suggested.json`。
- **服务端全文回放校验**：逐条在全 Markdown 行上统计命中，丢弃——原文找不到该片段（模型改写）、命中 <2 行、命中占比 >30%（可能误伤正文）、正则能匹配空串、替换结果与原文相同、非法正则；保留项显示「方式 / 查找 / 替换为 / 全文命中 N 行 / 理由」。
- 勾选后点「采纳所选」→ `POST /api/books/{id}/ai/rules/apply` 合并进全局 `text_rules`（按 mode+find 去重），随后重新「仅排版」或「重新处理」生效。**不自动写入任何规则**。

### 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET / PUT | `/api/ai/config` | 读取（Key 打码）/ 保存 AI 配置，非法值 400 `AI_CONFIG_INVALID` |
| POST | `/api/ai/test` | 测试连通性，可带未保存的 base_url/model/key |
| GET | `/api/ai/usage` | 今日/本月用量、估算费用、按任务分列 |
| DELETE | `/api/ai/cache` | 清空 `data\ai\cache\` |
| POST | `/api/books/{id}/ai/{plan\|rules}` | 提交 AI 任务（队列类型 `ai_plan` / `ai_rules`，与其它任务同队列串行） |
| GET | `/api/books/{id}/ai/{plan\|rules}/latest` | 读取最近一次建议产物 |
| POST | `/api/books/{id}/ai/plan/apply` | 采纳 AI 方案建议 |
| POST | `/api/books/{id}/ai/rules/apply` | 采纳所选规则，body `{rules:[{find,replace,mode}]}` |

`GET /api/books/{id}` 新增 `plan_ai`、`rules_ai` 字段；任务类型标签新增「AI 方案复核」「AI 找规则」。

### 实现文件

- `bookforge/ai/store.py`：`ai_*` 配置读写与校验、Key 打码、地址规范化、缓存（`data\ai\cache\<sha256>.json`）、审计（`data\ai\audit\<book_id>\calls.jsonl`）、用量与月预算。
- `bookforge/ai/client.py`：OpenAI 兼容 `chat_json()`——`response_format=json_object`、429/5xx/超时指数退避重试 2 次、401/402/400 可读中文报错、JSON 鲁棒提取、缓存/预算/审计；**推理模型额度自适应**：`deepseek-flash` 会先消耗思考 token，若 `finish_reason=length` 或 content 为空/被截断，自动把 `max_tokens` 翻倍重试（上限 16384），仍为空则提示调大「最大输出 token」。
- `bookforge/ai/plan_advisor.py`：不确定性判定 `needs_advice()`、源 PDF 抽样、提示词、枚举校验与 `changed_fields` 计算。
- `bookforge/ai/rules_suggest.py`：Markdown 抽样、提示词、`validate_and_replay()` 全文回放校验与去重排序。
- `bookforge/runner.py`：`_job_ai_plan` / `_job_ai_rules`，`_maybe_ai_plan()` 在方案生成后按需自动复核。
- `bookforge/app.py`：AI 配置/测试/用量/缓存接口、AI 任务提交与产物读取、方案/规则采纳接口。
- `web/src/types.ts`、`api.ts`、`pages/System.tsx`（AI 配置卡片 + AI 找规则列表）、`pages/BookDetail.tsx`（AI 方案顾问卡片）。

### 实测（《爱情催眠术》314 页，2026-12-19）

- 测试连接：成功，`deepseek-flash`，延迟约 0.6s。
- **AI 方案顾问**：抽 5 页（p1/63/125/187/249），4.5s 返回——建议 `layout=reflow`、`tier=standard`、`ocr_mode=txt`，`drop_running_heads=true`、`keep_page_numbers=false`，置信度 0.85，理由指出「抽样页每页底部都有朋友圈广告页脚」「reflow 下残留原书页码会成孤立数字」。消耗 3,075 输入 / 873 输出 token。
- **AI 找规则**：首轮在 `max_tokens=2048` 下模型把 2048 token 全花在思考上（`finish_reason=length`，content 为空）→ 触发自动翻倍重试并在系统设置默认改为 8192；复测（抽 144 行 / 全文 2818 行）68.4s 返回 **11 条候选，全部通过全文回放**：如 `手书`→空（175 行）、正则 `987\s*(?:sm|s)?`→空（139 行）、`:k`→空（138 行）、`7 585`→空（114 行）、`67 585`→空（27 行）、`<!-- ===== chunk` 整块删除（2 行）等；消耗 10,605 输入 / 8,921 输出 token。
- 采纳接口：`POST …/ai/rules/apply` 首次 added=1、重复提交 skipped=1，验证后已把 `text_rules` 恢复为空 `[]`；`GET /api/settings` 不含任何 Key 明文。
- 用量统计：本月 3 次调用，13,764 输入 / 9,827 输出 token，估算费用 ¥0.106。
- 截图：`.tmp\shot-sys-ai.png`（系统设置：AI 候选规则列表 + AI 配置卡片）、`.tmp\shot-book-ai.png`（图书详情：AI 方案顾问建议与采纳按钮）。

### 已知说明

- `deepseek-flash` 属推理模型，单次 AI 找规则约 1 分钟、消耗约 1 万输出 token；想更省可在设置里把抽样段数调小（接口 `POST /api/books/{id}/ai/rules` body `{"segments": 12}`）。
- AI 规则仅为候选，采纳前请逐条核对，尤其是正则与 `drop` 类规则；采纳后先「仅排版」看效果，不要直接覆盖成品。
- 阶段 2（AI-03 可疑行清洗、AI-04 质检解读、AI-05 版面视觉审查、AI-06 失败诊断）与阶段 3 已全部实施，设计见 `docs\13`。

---

## 13.12 AI 辅助（阶段 2 + 3）：全部 AI 能力与功能开关（2026-12-19）

`docs\13` 中 AI-03～AI-14 全部落地，且**每个 AI 能力都能单独开关**。入口：侧边栏「系统设置 → AI 辅助 → AI 功能开关」；图书详情新增「AI 助手」标签页；工作台新增「AI 一句话派活」；书库新增「语义搜索」；任务队列与图书详情会展示失败任务的 AI 诊断。

### 13.12.1 功能开关矩阵（三层控制）

| 层级 | 位置 | 说明 |
|---|---|---|
| ① 总开关 | 系统设置 → AI 辅助 → 「启用 AI 辅助」 | 关闭后所有 AI 能力一律不可用 |
| ② 功能开关（14 项） | 系统设置 → AI 辅助 → 「AI 功能开关」 | 每项三态：**自动 + 手动**（任务时自动触发，也可手动运行）/ **仅手动**（只在图书详情点按钮运行）/ **关闭**（接口与任务直接返回 403 `AI_FEATURE_OFF`）；「恢复默认」一键还原 |
| ③ 按书停用 | 图书详情右上角「停用本书 AI」 | 只停这一本的 AI（含自动钩子），不影响其他书；详情页顶部会提示「本书已停用 AI」 |

默认模式：

| 功能 | 默认 | 功能 | 默认 | 功能 | 默认 |
|---|---|---|---|---|---|
| AI-01 方案顾问 | 自动 + 手动 | AI-02 文本规则建议 | 仅手动 | AI-03 可疑行清洗 | 仅手动 |
| AI-04 质检解读 | 仅手动 | AI-05 版面视觉审查 | 仅手动（需视觉模型，默认 `deepseek-flash`） | AI-06 失败诊断 | 自动 + 手动 |
| AI-07 元数据与目录 | 仅手动 | AI-08 跨页断段合并 | 仅手动 | AI-09 书内语义问答 | 仅手动 |
| AI-10 跨书库语义搜索 | 仅手动 | AI-11 摘要与标签 | 自动 + 手动 | AI-12 自然语言派活 | 仅手动 |
| AI-13 版式模板沉淀 | 仅手动 | AI-14 公式异常检查 | 仅手动 | | |

> 自动钩子说明：`plan` 在方案生成后按不确定性触发复核；`diagnose` 在非 AI 任务失败后自动诊断；`summary` 在排版（build / pipeline）成功后自动生成摘要，`qa`/`search` 为自动时建本地向量索引。自动钩子任何失败都只写日志，不影响主流程。修改开关后点「保存 AI 配置」（矩阵右上角也有「保存开关」）。

### 13.12.2 各能力用法（图书详情 → AI 助手）

| 功能 | 操作 | 产物 / 行为 |
|---|---|---|
| AI-03 可疑行清洗 | 「运行清洗」→ 查看逐行裁决（删除/替换/原文/理由/置信度）→ 「应用补丁并重新排版」或「丢弃补丁」 | `ai-clean.patch.json`，**不自动生效**；仅 `reflow` 方案、且以 `build` 参数 `ai_patch=true` 重排时按「行号 + 原文」精确匹配应用（写入重排日志），不是整段改写。默认每次最多送审 80 行（接口 `max_lines` 可调 10–200），每批 12 行；模型返回被截断时自动二分重试，仍失败只跳过该批并记入 rejected，不让整个任务失败 |
| AI-08 跨页断段合并 | 「检查断段」 | `ai-join.patch.json`，只拼接原文不改写；与清洗补丁一起在应用时生效 |
| AI-04 质检解读 | 「运行质检解读」 | `quality.ai-review.json` + `quality.ai-review.md`（可下载）；对照原书均匀抽样页与成品文本，给出 verdict（pass / review / fail）、问题清单（类型/严重度/原书页/成品页/引文/建议）与建议动作 |
| AI-05 版面视觉审查 | 「运行视觉审查」 | `quality.ai-vision.json`；把原书/成品页渲染成对送**视觉模型**，系统设置里「视觉模型 vision_model」默认 `deepseek-flash`（该模型已原生支持图片输入，用 OpenAI 兼容 `image_url` base64 传入）；留空则不可用。实测 4 组页约 10.6 秒、6.2k 输入 / 2.3k 输出 token；默认「仅手动」 |
| AI-06 失败诊断 | 任务失败后图书详情顶部红色横幅「AI 诊断失败原因」；队列页失败行自动展开摘要 | 写入 `jobs.ai_diag`（summary / cause / suggestion / actions）；已有诊断不重复调用，可点「重新诊断」强制重算 |
| AI-07 元数据与目录 | 「抽取元数据」→ 查看书目信息与目录树 → 「应用书名」可把书名写回 `books.title` | `toc.ai.json`（只读） |
| AI-11 摘要与标签 | 「生成摘要」/「重新生成」；简介与标签可直接编辑后「保存修订」 | `ai-summary.json` + `books.ai_meta`（书库/工作台展示）；自动模式下排版成功即生成 |
| AI-09 书内语义问答 | 「建索引」/「重建索引」→ 输入问题 → 查看回答与引用页码 → 点引用跳「逐页对比」对应页 | 本地 512 维特征哈希向量存 `ai_vectors` 表（零调用费用）；提问时取 top6 片段送模型，校验回答引用的页码与原文片段 |
| AI-10 跨书库语义搜索 | 书库页「语义搜索：开」→ 输入自然语言问题回车 | `GET /api/ai/search?q=`，按段落相似度返回每本书最高分片段，点击进书；不调用模型 |
| AI-12 自然语言派活 | 工作台顶部「AI 一句话派活」→ 输入一句话 → 「解析意图」→ 核对提案 → 「确认提交任务」 | 仅白名单任务（profile/plan/probe/pipeline/parse/merge/build/quality）与白名单参数；只出提案，**绝不自动执行**；指代不清时返回澄清问题 |
| AI-13 版式模板沉淀 | 系统设置 → 「版式模板库」：选来源书 → 「AI 起名与说明」（可选）→ 保存为模板；选目标书 → 「套用」；可删除 | `data\templates\layouts\<名称>.json`；套用后合并去重全局 `text_rules`，并把模板的 layout/tier/ocr_mode/cleanup 写入该书 `plan.json`；「重建全部向量索引」为所有已解析图书重建 `ai_vectors` |
| AI-14 公式异常检查 | 「运行检查」 | `formula.ai.json` + `_build\latex-warnings.ai.md`（可下载）；规则先标可疑（乱码/括号不配对/残缺命令/`\left` 不成对等），再送模型给修复建议（只读） |

### 13.12.3 新增接口一览

- `POST /api/books/{id}/ai/{task}`：task ∈ clean / join / review / vision / meta / summary / index / formula（plan / rules 仍可用）；`GET …/ai/{task}/latest`；`DELETE …/ai/patch/{clean|join}`；`POST …/ai/meta/apply`；`PUT …/ai/summary`；`POST …/ai/qa`（已移到通配路由之前）。
- `GET /api/ai/search?q=`、`POST /api/ai/index/all`、`POST /api/ai/nlu`、`GET/POST /api/ai/templates`、`POST /api/ai/templates/suggest`、`POST /api/ai/templates/{name}/apply`、`DELETE /api/ai/templates/{name}`、`POST /api/jobs/{id}/ai/diagnose`。
- `GET /api/ai/config` 新增 `ai_features`（14 项 catalog，含 key/name/group/desc/default/mode）；`PUT /api/ai/config` 接受 `ai_features: {key: mode}` 逐项校验。
- `GET /api/books/{id}` 新增 `ai_disabled`、`ai_meta`、`ai_artifacts{clean,join,review,vision,toc,summary,formula,index}`；`PATCH /api/books/{id}` 支持 `ai_disabled`；`job_public` 增加 `ai_diag`。

### 13.12.4 实测（《爱情催眠术》314 页，`deepseek-flash`，2026-12-19）

| 功能 | 结果 |
|---|---|
| AI-03 可疑行清洗（旧规则 17 行） | 16 条补丁（drop 3 / replace 13 / keep 1），如 L34 广告整行删除、L182「解:k微信8→解决掉」；离线应用补丁行数 2818 → 2815、16 条全部匹配、`kc58567` 已清除。随后收紧并扩展噪声规则（新增 `:k微信`、`7 585` 类混排样式，乱码占比需 ≥8 个可见字符），可疑行升至上限 80 行（含大量真实 OCR 广告碎片）；40 行/批时输出被截断导致整任务失败 → 改为 12 行/批 + 截断自动二分重试 + 单批失败只跳过不拖垮任务。重跑 7 批约 5 分钟成功：**80 条全部采纳（drop 1 / replace 79，rejected 0）**；离线应用 80/80 条精确命中，行数 2818 → 2817，`微信` 出现 99 → 48 次、`7 585` 114 → 57 次（剩余噪声超过单次 80 行上限，应用补丁重排后再跑一轮即可继续清理） |
| AI-04 质检解读 | 约 19s，verdict = fail；指出页脚广告碎片混入正文（p115/p58）、抽样 p29 内容与原书不对应疑似串页，并给出可执行建议（规则词表等） |
| AI-07 元数据与目录 | 约 22s，书名「爱情催眠术」、目录页 1–2、2 级目录约 60 条（章带起始页码），备注说明扉页未提供作者/ISBN |
| AI-11 摘要与标签 | 约 5s，得到一句话简介、5 个标签、12 条分章摘要 |
| AI-08 断段合并 / AI-14 公式检查 | 0 候选 / 0 公式，均秒级完成并说明原因 |
| AI-09 书内问答 | 「这本书怎么解释初恋难以忘怀？」约 4s，found=true，4 点回答并引用 p95/96/106 原文片段，校验通过 |
| AI-10 跨书库语义搜索 | 「如何挽回变心的恋人」命中《爱情催眠术》0.156，返回片段与页码 |
| AI-12 自然语言派活 | 「把《爱情催眠术》重新排版一下，开启AI补丁」→ build + `{ai_patch:true}`；「帮我搞一下那个」→ clarify 并列出可选书目与任务 |
| AI-06 失败诊断 | 旧失败任务 `j_a3d0d92050` 约 1.6s：摘要「模型返回空内容或非 JSON」、根因、建议与 actions=[retry, check_log, manual_check] |
| 开关拦截 | formula=off → 403 `AI_FEATURE_OFF`；按书 `ai_disabled=true` → 403「《爱情催眠术》已单独停用 AI」；恢复后正常；AI-05 视觉模型留空 → 400 `NO_VISION_MODEL`；填 deepseek-flash 后正常执行 |
| AI-05 视觉审查 | 用 `deepseek-flash` 实测成功：4 组页 10.6 秒，6180 输入 / 2268 输出 token，识别出正文混入 OCR 水印碎片（「7 585」「:k 微信」「987 sm」「手书」）及断段问题，共 4 条 |
| 修复的问题 | ①`ai_index.build_index` 在写事务里回报进度导致 SQLite 写锁自锁（已改为事务外算向量、一次性短事务写入）；②`/api/books/{id}/ai/qa` 被通配 `/ai/{task}` 抢先匹配返回「未知 AI 任务：qa」（已把 qa 路由提前）；③模板列表字段与前端不一致（前端改用 `name`/`rules`/`rules_count`）；④可疑行初版把含数字的正文、`:k微信`、`7 585` 漏检或误报，已调优规则（乱码占比需 ≥8 个可见字符） |

截图：`.tmp\shot-sys-ai2.png`（系统设置：AI 功能开关矩阵）、`.tmp\shot-book-ai2.png`（图书详情 AI 助手：清洗补丁/质检解读/元数据目录/摘要标签/问答/公式/失败诊断横幅）、`.tmp\shot-dash-ai.png`（工作台：AI 一句话派活）。

### 13.12.5 已知限制

- AI-03/08 行级补丁只对 `reflow` 方案生效；应用补丁会重新排版并覆盖成品 PDF，而补丁里的段落/行号来自当前 Markdown，重新解析或合并后旧补丁会失效（应用时自动跳过不匹配行）。
- AI-03 每次最多送审 80 行（按广告 > 乱码 > 混排 > 孤立数字优先级取前 80）；一本书噪声很多时，建议先应用并重排，再运行一次清洗处理剩余部分。
- `deepseek-flash` 为推理模型：AI-03 每批 12 行约 10–20s，80 行约 2–4 分钟；建议在关键书上使用，并按需把该功能设为「仅手动」。
- AI-09/10 使用本地哈希向量，只做字词相似度而非真正语义理解，适合找关键词相关段落/找书，不能替代模型推理；换书/重新解析后请重建索引。
- AI-05 使用系统设置里的「视觉模型 vision_model」，默认 `deepseek-flash`（已支持看图）；换成不支持的模型时接口会报错，请填支持 `image_url` 的 OpenAI 兼容模型。

### 13.13 规则页迁移、页眉与「版式与外观」配置

**规则页（`/rules`「清洗规则」）**：原在系统设置页的「文本替换 / 删除规则」「AI 找规则」「版式模板库」已迁到左侧导航「清洗规则」独立页；系统设置保存不再提交 `text_rules`，不会误清空规则。AI 助手（AI-03 清洗结果）每行有「采纳为规则」、底部有「清洗规则页 →」。另修复「一键流水线」点击报 `Converting circular structure to JSON`（事件对象被当作任务参数传入，已改为无参回调）。

**版式与外观（图书详情 → 方案与流水线 → ② 排版方案 内「版式与外观」卡片，仅 `reflow` 重排流式生效）**：全部为可选项，留空即不显示；改完点「保存修改」，再「仅排版」或「一键流水线」后生效。配置存在该书 `plan.json` 的对应顶层字段：

| 项 | plan 字段 | 默认 | 说明 |
|---|---|---|---|
| 主题色 | `theme` | `blue` 天蓝 | 可选 `blue / green / red / mono`，影响标题色条、链接、封面/封底与主题色块 |
| 页眉 | `header` | 关闭 | `enabled / left / right`；默认关闭，不勾选则不输出页眉与分隔线 |
| 页脚 | `footer` | 开启，中栏 `— {page} —` | `enabled / left / center / right` 三段；文本支持 `{page}` 当前页、`{total}` 总页数；界面提供页码格式预设（`— {page} —`、`{page}`、`第 {page} 页`、`第 {page} 页 / 共 {total} 页`、`{page} / {total}`）一键填入中栏；三段都留空或取消勾选则无页脚 |
| 水印 | `watermark` | 关闭 | `enabled / text / style(diag 斜向 / center 居中横向) / strength(light / medium / strong)`；只加在目录与正文页，封面、尾页不加 |
| 封面 | `cover` | 开启，纯色版式 | `enabled / style(color 纯色版式 / image 原书第 1 页整页图)`；纯色版式可改 `title`（留空用图书标题）、`subtitle`、`author`、`publisher`、`badge`（顶部小字）、`note`（底部说明，可换行），留空则不显示；图片封面用 `pypdfium2` 渲染原书 PDF 第 1 页存 `_build/cover.png`，找不到源文件自动退回纯色版式 |
| 目录 | `toc` | 开启，标题「目　录」，深度 3 | `enabled / title（清空则只显示条目）/ depth(1–3)`；关闭则不生成前置目录页 |
| 尾页 | `back` | `none` 无 | `kind = none 无 / blank 纯色封底 / card 说明卡（title + text，主题色底居中）/ end 仅「全书完」` |

- 界面形态：方案卡片内「版式与外观」一块，右上角为 4 个主题色圆点；下面是「页眉页脚 / 封面 / 目录与尾页 / 水印」4 个小页签，每页只放当前组的字段；复选框未勾选时隐藏其下输入框，避免一屏几十个输入框。
- 模板（AI-13）：保存版式模板时会把以上 7 个字段一起存入 `style`；套用模板时一并写回目标书 `plan.json`（因此模板列表新增 `style_count`）。
- 后端：`bookforge/presentation.py` 负责规范化校验（`app.py` 的 `put_plan` 调用 `normalize_key`，非法类型返回 400 `PLAN_INVALID`）与 Typst 渲染（`render` 替换模板 `config/book-template.typ` 中的主题色、页脚、水印与 `（封面块）/（目录块）/（正文分页）/（尾页块）` 占位符）；`scripts.build` / `build_reflow` 新增 `src_pdf` 参数，`runner` 传入 `config.ROOT / book["source_path"]`。构建日志会逐项打印本次生效的主题色、页眉页脚、封面、目录、尾页、水印。
- 实测（《Q帝学徒解码》临时副本）：全开配置（墨绿主题、三段页脚、斜向水印、自定义封面文字、2 级目录、说明卡尾页）59 页编译 0.9s 成功；图片封面 + 无目录 + 尾页全书完 + 红色主题 + 居中水印 + 关闭页脚 57 页成功；纯默认配置 55 页成功。截图：`.tmp\shot-style-ui.png`（版式与外观面板）、`.tmp\pres-cover.png` / `.tmp\pres-body.png` / `.tmp\pres-back.png`（墨绿主题封面、正文页脚+水印、说明卡尾页）、`.tmp\v-img-first.png` / `.tmp\v-img-last.png`（原书首页图片封面、全书完尾页）。
- 已知限制：版式外观只对 `reflow` 生效；封面纯色版式为 A4 绝对坐标排版，暂不支持 A5/B5 等其他纸张；暂不支持封面上传自定义图片；`cleanup` 三个清理勾选项在构建链路中尚未真正消费，故本次未在界面暴露。

### 13.14 配方（Recipe）与批次（Batch）

设计全文见 `docs/14-批量排队与配方优化开发设计.md`。一句话：**配置一次（配方）→ 选书 → 入队**。

**配方** = 任务基参数（layout / tier / ocr_mode / chunk_pages，留空 = 跟随方案推荐）+ 版式外观（theme / header / footer / watermark / cover / toc / back）+ 清洗规则（留空 = 入队时快照当前全局规则）+ AI 补丁开关。内置「默认配方」（`rc_default`），启动时自动创建。

- **书的三种状态**：跟随默认配方（`books.recipe_id IS NULL`，新书默认）／跟随指定配方（`books.recipe_id = 配方 id`）／自定义（`__self__`，在详情页点过「保存修改」）。
- **详情页**：② 排版方案 顶部显示「跟随配方 · XX」或「已自定义」徽标，旁边下拉可切换「跟随默认配方 / 跟随配方：XX」；「存为配方…」把本书已保存的方案存成新配方。改任何字段后点「保存修改」→ 本书转为自定义；随时可切回跟随配方。
- **清洗规则页 `/rules` → 配方库**：查看各配方摘要（版本、版式/精度/OCR/主题/页眉/页脚/水印/尾页、规则条数），可「设为默认」（所有跟随默认的书按新默认重算）或删除非默认配方（原跟随书回到默认）。
- **书库批量**：勾选多本 → 选区条出现配方下拉：「各书自身配置（跟随配方 / 自定义）」／「全部用默认配方」／「全部用配方：XX」→「批量排队 · 一键流水线」。选了具体配方时还会出现「套用配方给所选书」（永久改为跟随该配方）。
- **入队快照**：提交时把每本书生效配置完整写入 `jobs.params_json.config`（含配方 id/名称/版本），执行期只认快照；之后改配方、改全局规则都不影响已入队任务；除原本没有 `plan.json` 的书首次定稿外，**不会写回**书的 `plan.json`。
- **批次**：一次批量入队生成一条 `batches` 记录。队列页「批次」卡片显示每批进度与各状态计数，可展开看每本书；支持「取消整批」「重试未完成（N）」（按原快照重新提交失败/取消/被中断的任务）。排队行与最近结束列表会标注「批次」和所用配方。
- **修复的 5 个缺陷**：①「生成方案 / 抽样体检」不再冲掉 `plan.json` 里的 theme/header/footer/watermark/cover/toc/back；② 执行期不再读实时 `plan.json` 与全局 `text_rules`（改为快照），也不回写；③ 批次任务回写即使书设为「替换原文件」也强制另存新文件（日志提示），且删除图书不再清 `data/backups/<book_id>`；④ `submit()` 查重加锁，重复点击批量入队不会重复入队；⑤ `ai_*` 交互任务在队列中排在批量流水线之前。
- **接口**：`GET/POST /api/recipes`、`PUT/DELETE /api/recipes/{id}`、`POST /api/recipes/{id}/default`、`POST /api/recipes/{id}/apply {book_ids}`、`POST /api/books/{id}/follow-recipe {recipe_id: null|id}`、`POST /api/queue/batch {book_ids, type, recipe_id?}`、`GET /api/batches`、`POST /api/batches/{id}/cancel`、`POST /api/batches/{id}/retry-failed`；`GET /api/queue` 增加 `batches`，书详情增加 `recipe`。


### 13.15 配方与批次的 P1 增强（2026-12-19）

- **书库选区条**：选书后，配方下拉右侧会显示该配方的摘要（版式 · 精度 · 主题 · 页眉/页脚/水印 · 规则数）；并显示「预计占用磁盘约 X（可用 Y）」，可用空间不足 90% 时转红提醒（仅参考，不阻止入队）。
- **书库刷新**：有任务在跑时 3 秒刷新一次，空闲时 20 秒一次，切走标签页时暂停刷新。
- **图书详情 ② 排版方案**：徽标区分「跟随默认配方 · XX」「跟随配方 · XX」「已自定义」；自定义后出现「恢复跟随默认」按钮，一键放弃本书自定义。
- **任务队列 · 排队中**：同一批次的任务会在表格上方出现一行分组头（批次名、配方与版本、本批排队/已完成数量、整批取消），不再只能靠每行的「批次」小徽标辨认。
- **批次内的 AI 自动任务**：批量构建成功后，如果系统设置开了「AI 摘要 / 向量索引」的「自动」，它们会作为同批次的低优先级子任务排在所有入队任务之后再跑，不再一本一本卡住批次，也不会插到别的排队任务前面。
- **整本模式重新解析更安全**：解析结果先写到暂存目录，成功后才替换书目录里的旧成品与旧解析产物；解析失败或取消时旧文件保持不变。


### 13.16 存储位置可配置（input / output 目录，2026-12-19）

- **界面**：系统设置页最上方新增「存储位置（input / output 目录）」卡片。两个路径输入框（留空或点「默认」= 项目内 `input/`、`output/`）＋「同时迁移已有文件」勾选框（默认勾）＋「保存」/「放弃」。有排队/运行中任务时后端返回 409 并提示等队列清空再改。
- **校验**：必须绝对路径；不能指向项目根或其上级；不能放进项目内受保护目录（`bookforge / web / data / scripts / config / models / tools / .venv / .git / logs`）；input 与 output 不能是同一目录，也不能互相包含。
- **接口**：`GET /api/storage` → `{input:{path,default,is_default,exists}, output:{…}, books, busy}`；`POST /api/storage {input_dir, output_dir, migrate}` → `{…同 GET, migrated:{input:项数, output:项数}, source_path_rewritten, warnings[]}`。settings 表 `input_dir` / `output_dir` 存自定义绝对路径，空串 = 默认。
- **生效方式**：`bookforge/config.py` 新增 `DEFAULT_INPUT_DIR / DEFAULT_OUTPUT_DIR`、`refresh_dirs()`（按 settings 重算运行期 `INPUT_DIR / OUTPUT_DIR`）、`resolve_source(path)`（绝对路径直接用，相对路径按项目根解析）、`source_for_store(p)`（项目内存相对、项目外存绝对）。新上传源文件存到当前 `INPUT_DIR`；服务启动时自动加载 settings 中的目录。
- **迁移安全设计**（`bookforge/storage_migrate.py`，与 `app.py` 解耦、可单测）：
  - 同盘：`os.rename` 原子移动；中途任一项失败 → 把本次已移动的兄弟项搬回、目标目录不留残留、源恢复原样，返回 409/500 消息。
  - 跨盘：先完整复制到新位置 → 校验文件数（目录）/大小（文件）一致 → 才删旧文件；旧文件删不掉（被占用，WinError 32）只追加 `warnings`，不回滚、不删新副本（宁可两份也不丢数据），前端以黄色 toast 展示。
  - 输入/输出整体原子：输出目录迁移失败时，已迁走的输入目录原路搬回；迁移前先检查目标目录同名冲突（409 `TARGET_NOT_EMPTY`，提示换空文件夹或取消勾选迁移）。
  - 迁移成功后重写 `books.source_path` 指向新位置；未勾选迁移时把旧书的 `source_path` 统一成绝对路径，旧文件仍可访问。
- **重复上传自愈**：同一个 PDF（sha256 相同）再次上传时，如果原 `source_path` 文件已不存在，会把新上传文件补回 `INPUT_DIR/<slug>/` 并更新 `source_path`，不会报「已存在」。
- **单测**（纯合成临时目录，21 项断言全绿）：同盘迁移成功 / 目标冲突 409 且源不动 / 同盘中途失败整体回滚 / 跨盘成功 / 跨盘源被占用时新位置完整且旧文件保留并告警 / 输出冲突时输入目录整体回滚且不留空目录 / migrate=false 不碰文件。脚本为一次性验证，跑完已清理。

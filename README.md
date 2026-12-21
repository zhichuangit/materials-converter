# PDF 图书数字化工程（扫描书 → 带公式与插图的可用 PDF）

> 一台本机、一张 16 GB 显卡、全离线，把扫描 PDF 或图片型书本转成
> **公式可编辑（LaTeX）、插图独立、可搜索可重排**的新 PDF。

## 这台机器能做什么

| 项 | 实测 |
|---|---|
| GPU | NVIDIA RTX 5060 Ti **16 GB**（Blackwell / sm_120） |
| CPU | i7-12700K，12 核 20 线程 |
| 内存 | 32 GB |
| 系统 | Windows 11 Enterprise 26204+ / Build 26200 |
| 落盘 | `E:\ProjectsMonth202612`（E 盘剩余 506 GB） |

**结论：可以本地跑 MinerU 最高档 `advanced`，全流程无需云端 API。**

## 技术路线（一句话）

```
PDF → MinerU（本地 VLM：版面 + OCR + 公式→LaTeX + 插图裁切）
    → Markdown + images + content.json
    → 质检/抽检 → LaTeX 或 Typst 重建 → 新 PDF
```

为什么不用"一键改 PDF"：那样公式只能停在图片形态、不可搜索、不可编辑，
不满足"最优秀方案"的要求。详见 `docs\02`。

## 现状：已在本机跑通（2026-12-18）

- 环境：Python 3.11.9 + MinerU 4.4.6 + **PyTorch 2.14.1+cu130** + llama.cpp（GGUF）引擎
- 模型：4.2 GB，全部落在 `E:\ProjectsMonth202612\models\mineru`
- 实测：2 页样张 4–5 秒（热态），约 0.4 页/秒，显存占用 2.6 GB
- 产物：`output\测试样张\` 的 md + images + json + **重建 PDF** 已生成
- 踩坑与修正全部记录在 `docs\09-本机实测记录.md`（四个坑，含 cu128 装成 CPU 版、LMDeploy 在 Triton 3.9 崩溃）

## 快速开始（三步）

```powershell
cd E:\ProjectsMonth202612

# 1. 体检（确认显卡、Python 3.11、E 盘空间）
.\scripts\00-check-hardware.ps1

# 2. 环境（已建好可跳过；重建时按此顺序）
.\scripts\01-setup-venv.ps1
.\scripts\02b-fix-torch-cu130.ps1   # 关键：cu130 版 torch
.\scripts\03-fetch-models.ps1
.\scripts\04-verify.ps1

# 3. 解析 + 质检 + 重建
.\scripts\10-parse-one.ps1 -Pdf "E:\ProjectsMonth202612\input\某书.pdf"
.\scripts\20-quality-check.ps1 -Book "某书"
.\scripts\21-rebuild-pdf.ps1 -Book "某书" -Engine typst
```

**推荐的新入口（按书自动选方案 + 保真排版）**：

```powershell
# 体检 → 定方案 → 分段解析（可续跑）→ 合并 → 保真 PDF，一条命令
.\scripts\40-run-all.ps1 -Pdf "G:\某书.pdf"
.\scripts\40-run-all.ps1 -Pdf "G:\某书.pdf" -Probe     # 先试 6 页校准公式密度
.\scripts\40-run-all.ps1 -Pdf "G:\某书.pdf" -PlanOnly  # 只看体检和方案
.\scripts\22-build.ps1 -Book "某书"                    # 只重建版式，约 40 秒
```

它按书的实际类型（纯文字 / 扫描件 / 图文混排 / 公式密集）自动挑档位与 OCR 模式，并按**原书页面尺寸与内容坐标**重排，页数、页眉页码、插图位置跟原件一致。详见 `docs\10-自动分型与保真排版.md`。

**不需要装 CUDA Toolkit**：PyTorch 的 Windows 轮子自带 CUDA 运行时，实测直接可用（见 `docs\09` 第 2 节）。

## Web 上传：PDF / Word / Markdown / 图片合集

工作台右上角「上传图书」提供四种素材类型，最终都会归一成一个 PDF，再走同样的体检 → 方案 → 解析 → 重建流程：

| 类型 | 输入 | 说明 |
|---|---|---|
| PDF 文档 | 单个 `.pdf` | 与原来一致 |
| Word 文档 | 单个 `.docx` / `.doc` | 上传后调用本机 LibreOffice（无头模式）转成 PDF；找不到时可用环境变量 `SOFFICE_PATH` 指定 `soffice.exe` |
| Markdown 文档 | 一个或多个 `.md` / `.markdown` / `.mdown` / `.mkd`（最多 300 个） | 按文件名自然排序（弹窗内可手动上移/下移调整顺序），按顺序拼接成一份文档 → pandoc 转 docx（支持标题、列表、表格、`$...$` 公式）→ LibreOffice 转 A4 PDF，成为「一本书」，只需填一个书名，后续只针对这一个结果；找不到 pandoc 时可用环境变量 `PANDOC_PATH` 指定 |
| 图片（可多选） | 最多 300 张 `.png/.jpg/.jpeg/.webp/.bmp/.tif/.tiff/.gif` | 按文件名自然排序（弹窗内可手动调整顺序），每张图一页按 A4 等比居中合并成「一本书」，只需填一个书名，后续只针对这一个结果 |

- 合并/转换后的 PDF 保存在 `input\<书名>\<书名>.pdf`，与普通上传的书完全一样；Word / Markdown 生成的 PDF 文字层可信，体检直接判为原生文字，不会误走 OCR。
- 单次上传总大小上限 1 GB；一次只能上传同一类素材（PDF / Word / Markdown / 图片请分开上传）。
- 新书的默认排版路线为「重排流式 reflow」（系统设置里可改）：单栏重新排版成可读的电子版；需要按原书版面还原时选「保真版式 preserve」。

## 文档地图

| 文档 | 内容 |
|---|---|
| `docs\01-硬件清单与能力评估.md` | 实测配置、能跑到什么档位、三个硬约束 |
| `docs\02-方案选型决策.md` | 8 个方案横向对比、双轨架构、为什么不选别的 |
| `docs\03-系统架构设计.md` | 数据流、目录结构、模块边界、路径重定向策略 |
| `docs\04-环境搭建手册.md` | 7 步安装 + 验证 + 故障速查 |
| `docs\05-使用手册.md` | 三种用法、档位选择、输出解读、单页重跑 |
| `docs\06-公式插图与PDF重建规范.md` | 公式校对六类、插图三规则、LaTeX/Typst 模板 |
| `docs\07-质量验收标准.md` | 自动质检 10 项、人工抽检流程、验收模板 |
| `docs\08-实施计划与风险.md` | 6 阶段计划、12 条风险、扩展路线 |
| `docs\09-本机实测记录.md` | 真实书实测数据、踩坑记录（与手册冲突时以此为准） |
| `docs\10-自动分型与保真排版.md` | 按书定方案、按原书坐标重排、LaTeX→Typst 转换 |

## 两条不能混的产出

| 轨道 | 工具 | 产物 | 公式 |
|---|---|---|---|
| 主轨（内容轨） | MinerU + LaTeX/Typst | 重排后的新 PDF + Markdown | 可编辑、可搜索 |
| 副轨（存档轨） | OCRmyPDF | 原版式双图层 PDF/A | 不可编辑，原样保留 |

主轨内部还有两种排版策略，由 `plan.json` 的 `layout` 决定：

- `reflow`（默认）：重新设计版式（章另起页、标题分级、丢掉页眉页码），读起来更像电子书。
- `preserve`：按原书页面尺寸与内容坐标重排，页数、页眉页码、插图位置跟原件一致。

### 公式与特殊符号规范化

`scripts\normalize_math.py` 会在重排（`clean_md.py`）与保真（`build_preserve.py`）两条路线之前统一修复 MinerU 常见的公式 OCR 畸形：`{cases}` 伪环境还原为可排版的 `cases`（并给条件列补 `\quad` 间距），`\pm \operatorname{od}` 按同余式还原为 `\equiv \pmod{…}`，`^{\wedge}`/`_{-}`/`\text {…}`/裸花括号上划线（`{AB}` → `\overline{AB}`）等上下标与符号伪影修正，拆散的数字与字母合并，`\Sigma(i=1..N)` 转为 `\sum_{i=1}^{N}`、`∅` 导数还原为 `\Phi`、移位 `x + (x 1)` 还原为 `x \ll 1`，并处理正文里被当成公式定界符的汇编寄存器（`$r3`）与跨行断裂的行内公式。MinerU 在表格里用 `<eq>…</eq>` 标记的公式也会在转 Markdown 表格时恢复成 `$…$`（`clean_md.py`）。`quality_check.py` 也同步修正了 `$` 配平与空公式的统计口径（跳过代码块/备份文件）。

### 小表格 / 图表保留为图片

重排路线在 `md_from_json.py` 里对 `table` 块做尺寸判断：高度 ≤ 96pt 或宽度 ≤ 160pt 的小表格 / 图表不转成 Markdown 文本，而是直接嵌入原书裁图（`--small-table-max-h` / `--small-table-max-w` 可调，环境变量 `BOOKFORGE_SMALL_TABLE_MAX_H_PT` / `BOOKFORGE_SMALL_TABLE_MAX_W_PT` 亦可；`--no-small-table-image` 可关闭）。这样小字号符号、上下标、示意图和表格不会被 OCR 成错字，大表格仍保留为可检索的文本表格。

## 目录

```
docs\       设计文档（先文档后实施）
scripts\    可执行脚本，编号即执行顺序
config\     模板与配置
input\      待处理 PDF（每本书一个子目录）
output\     处理结果（每本书一个子目录）
models\     模型权重（不入版本库）
logs\       运行日志
```

## 关键约束（新手最容易踩）

1. **必须用 Python 3.11**，不能用本机默认的 3.13（Windows 上 ray 不支持 3.13）。
2. **torch 必须是 cu128 及以上**，否则 RTX 5060 Ti 直接报 no kernel image。
3. **C 盘只剩 31.6 GB**，所有缓存/模型必须指向 E 盘，先运行 `env.ps1`。
4. **保真排版也不等于像素级复制**：块位置按原坐标落，但字号是反推的、段内换行会重排、公式宽度会略有出入。

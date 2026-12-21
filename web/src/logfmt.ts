/**
 * 运行日志与阶段文案规范化（仅用于展示；磁盘上的原始 .log 文件不变）。
 *
 * - stageLabel：把后端的内部阶段 key（parse / merge / ai_plan…）转成中文短语
 * - normalizeLogLine：把 MinerU / tqdm 的原始进度条行（如 `VLM Predict: 30%|██ | 241/800 [00:40<01:40, 5.56it/s]`）
 *   转成可读的一句话
 * - normalizeLogs：对整段日志做规范化，并把连续的同名进度条更新折叠成一行（只保留最新状态）
 */

const ANSI_RE = /\u001b\[[0-9;?]*[A-Za-z]/g

const STAGE_LABELS: Record<string, string> = {
  parse: '解析',
  probe: '抽样体检',
  profile: '体检',
  plan: '生成方案',
  merge: '合并',
  build: '排版',
  quality: '质检',
  ai_plan: 'AI 复核方案',
  ai_rules: 'AI 找规则',
  ai_clean: 'AI 清洗',
  ai_join: 'AI 断段检查',
  ai_review: 'AI 质检解读',
  ai_vision: 'AI 视觉审查',
  ai_meta: 'AI 元数据',
  ai_summary: 'AI 摘要',
  ai_index: 'AI 向量索引',
  ai_formula: 'AI 公式修复',
  ai_diagnose: 'AI 失败诊断',
}

/** 阶段 key → 中文；未知值原样返回 */
export function stageLabel(stage?: string | null): string {
  if (!stage) return ''
  const s = String(stage).trim()
  return STAGE_LABELS[s] || s
}

/** 正在进行的阶段（带「中」）：用于「任务 — 解析中」 */
export function stageLabelRunning(stage?: string | null): string {
  const s = stageLabel(stage)
  if (!s || s.startsWith('AI ')) return s
  return `${s}中`
}

const PROGRESS_NAME: Record<string, string> = {
  'vlm predict': 'VLM 文字识别',
  'layout predict': '版面分析',
  'formula predict': '公式识别',
  'table predict': '表格识别',
  'ocr predict': 'OCR 识别',
  'mfr predict': '公式识别',
  'extract': '内容抽取',
  'progress': '处理进度',
  'processing': '处理进度',
  'fetching': '下载资源',
  'downloading': '下载资源',
}

/** `HH:MM` / `HH:MM:SS` → 「1 分 40 秒」；太小或无法解析时返回空串 */
function humanDuration(hms: string): string {
  const parts = hms.trim().split(':').map((x) => Number(x))
  if (!parts.length || parts.some((n) => Number.isNaN(n))) return ''
  let sec = 0
  for (const p of parts) sec = sec * 60 + p
  if (sec <= 0) return ''
  if (sec < 60) return `${sec} 秒`
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  const s = sec % 60
  return [h ? `${h} 小时` : '', m ? `${m} 分` : '', !h && s ? `${s} 秒` : ''].filter(Boolean).join(' ')
}

/** 速率：`5.56it/s` → `5.56 步/秒`；`1.20s/it` → `每步 1.20 秒`；`3.2MB/s` → `3.2 MB/秒` */
function humanRate(rate: string): string {
  const r = rate.trim()
  let m = r.match(/^([\d.]+)\s*it\/s$/i)
  if (m) return `${m[1]} 步/秒`
  m = r.match(/^([\d.]+)\s*s\/it$/i)
  if (m) return `每步 ${m[1]} 秒`
  m = r.match(/^([\d.]+)\s*([KMG]?B)\/s$/i)
  if (m) return `${m[1]} ${m[2].toUpperCase()}/秒`
  m = r.match(/^([\d.]+)\/(page|file|img|item)$/i)
  if (m) return `${m[1]} 个/秒`
  return ''
}

function prettyName(raw: string): string {
  const t = raw.replace(/[:\s]+$/, '').trim()
  if (!t) return ''
  return PROGRESS_NAME[t.toLowerCase()] || t
}

// `VLM Predict: 30%|██ | 241/800 [00:40<01:40, 5.56it/s]`
const TQDM_PCT = /^(.*?)\s*(\d+)%\s*\|[^|]*\|\s*(\d+)\/(\d+)\s*(?:\[([^\]]*)\])?/
// `|███      | 241/800 [00:40<01:40, 5.56it/s]`（没有百分比、没有标题）
const TQDM_BARE = /^\s*(.*?)\s*\|[^|]*\|\s*(\d+)\/(\d+)\s*(?:\[([^\]]*)\])?\s*$/
// `Downloading model.safetensors:  42%|...`
const TQDM_NAMED = /^(.+?):\s*(\d+)%\|/

function fromProgress(name: string, pct: number, cur: string, total: string, bracket?: string): string {
  const segs = (bracket || '').split(',').map((x) => x.trim()).filter(Boolean)
  let eta = ''
  let rate = ''
  for (const s of segs) {
    if (s.includes('<')) { const right = s.split('<')[1]; if (right) eta = humanDuration(right) }
    else if (s.includes('/') || s.includes('it')) rate = humanRate(s)
  }
  const label = prettyName(name) || '处理进度'
  const tail = [`${cur}/${total}`]
  if (rate) tail.push(rate)
  if (eta) tail.push(`预计还需 ${eta}`)
  return `${label} ${pct}%（${tail.join('，')}）`
}

/** 提取进度条行的「分组键」，用于折叠同一进度的连续刷新；非进度行返回 null */
function progressKey(s: string): string | null {
  if (TQDM_PCT.test(s) || TQDM_BARE.test(s)) {
    const m = s.match(TQDM_PCT)
    if (m) return `p:${prettyName(m[1]) || '处理进度'}`
    return 'p:处理进度'
  }
  const n = s.match(TQDM_NAMED)
  if (n) return `p:${prettyName(n[1])}`
  return null
}

/**
 * 规范化单行日志。返回空串表示该行只是进度条残片/纯空白，展示时可忽略。
 */
export function normalizeLogLine(raw: string): string {
  let s = String(raw ?? '').replace(ANSI_RE, '').replace(/\r/g, '')
  // 有些程序用 \r 刷新同一行：取最后一段非空内容
  const crParts = s.split('\r').map((x) => x.trim()).filter(Boolean)
  if (crParts.length > 1) s = crParts[crParts.length - 1]
  s = s.trim()
  if (!s) return ''

  // 1) 带百分比的 tqdm：`VLM Predict: 30%|██ | 241/800 [00:40<01:40, 5.56it/s]`
  const mp = s.match(TQDM_PCT)
  if (mp) {
    const name = mp[1] || ''
    return fromProgress(name, Number(mp[2]), mp[3], mp[4], mp[5])
  }
  // 2) 命名进度但后面不是标准 tqdm：`Downloading model.safetensors: 42%`
  const mn = s.match(TQDM_NAMED)
  if (mn) return `${prettyName(mn[1])} ${mn[2]}%`

  // 3) 只有进度条、没有标题：`|██ | 5/10 [00:03<00:03, 1.2it/s]`
  const mb = s.match(TQDM_BARE)
  if (mb) {
    const cur = Number(mb[2]); const total = Number(mb[3])
    const pct = total > 0 ? Math.min(100, Math.round((cur / total) * 100)) : 0
    return fromProgress(mb[1] || '', pct, mb[2], mb[3], mb[4])
  }
  // 4) 纯进度条残片（只有方块/空格/| 等）：忽略
  if (/^[|│┃║\s█▉▊▋▌▍▎▏░▒▓■□·.━─═]+$/.test(s)) return ''
  // 5) 常见「裸比例」进度：`Progress: 241/800`
  return s
}

/** 规范化整段日志：去掉空行/残片，并把连续的同名进度更新折叠为最后一条 */
export function normalizeLogs(lines: string[]): string[] {
  const out: string[] = []
  let lastKey: string | null = null
  for (const raw of lines || []) {
    const clean = String(raw ?? '').replace(ANSI_RE, '').replace(/\r/g, '').trim()
    if (!clean) continue
    const text = normalizeLogLine(raw)
    if (!text) continue
    const key = progressKey(clean)
    if (key && key === lastKey && out.length) {
      out[out.length - 1] = text // 同一进度刷新的最新状态，替换上一行
    } else {
      out.push(text)
    }
    lastKey = key
  }
  return out
}

/** 去掉 ANSI 控制符（原始日志展示用） */
export function stripAnsi(raw: string): string {
  return String(raw ?? '').replace(ANSI_RE, '')
}
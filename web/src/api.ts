async function req<T>(path: string, opts: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...opts,
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
  })
  if (!res.ok) {
    let msg = `请求失败（HTTP ${res.status}）`
    try {
      const j = await res.json()
      msg = j?.detail?.message || j?.detail || msg
      if (typeof msg !== 'string') msg = JSON.stringify(msg)
    } catch { /* ignore */ }
    throw new Error(msg)
  }
  return res.json() as Promise<T>
}

export const api = {
  get: <T>(p: string) => req<T>(p),
  post: <T>(p: string, body?: any) => req<T>(p, { method: 'POST', body: JSON.stringify(body ?? {}) }),
  put: <T>(p: string, body?: any) => req<T>(p, { method: 'PUT', body: JSON.stringify(body ?? {}) }),
  patch: <T>(p: string, body?: any) => req<T>(p, { method: 'PATCH', body: JSON.stringify(body ?? {}) }),
  del: <T>(p: string) => req<T>(p, { method: 'DELETE' }),
}

/** 上传文件（单个走 `file` 字段，多张图片走重复的 `files` 字段），附带额外表单字段如 title。 */
export function uploadWithProgress<T>(url: string, file: File | File[], onProgress: (pct: number, loaded: number, total: number) => void, fields: Record<string, string> = {}): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100), e.loaded, e.total)
    }
    xhr.onload = () => {
      try {
        const j = JSON.parse(xhr.responseText || '{}')
        if (xhr.status >= 200 && xhr.status < 300) resolve(j as T)
        else reject(new Error(j?.detail?.message || `上传失败（HTTP ${xhr.status}）`))
      } catch {
        reject(new Error(`上传失败（HTTP ${xhr.status}）`))
      }
    }
    xhr.onerror = () => reject(new Error('网络错误，上传中断'))
    const fd = new FormData()
    if (Array.isArray(file)) file.forEach((f) => fd.append('files', f))
    else fd.append('file', file)
    Object.entries(fields).forEach(([k, v]) => { if (v) fd.append(k, v) })
    xhr.send(fd)
  })
}

// ---------------- 格式化工具 ----------------

export function fmtBytes(n?: number | null): string {
  if (n == null) return '—'
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

export function toMs(ts?: number | string | null): number | null {
  if (ts == null || ts === '') return null
  if (typeof ts === 'number') return ts * 1000
  const t = Date.parse(ts)
  return Number.isNaN(t) ? null : t
}

export function fmtTime(ts?: number | string | null): string {
  const ms = toMs(ts)
  if (ms == null) return '—'
  const d = new Date(ms)
  const p = (x: number) => String(x).padStart(2, '0')
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

/** 耗时（秒）：started → finished（缺省则为现在） */
export function durSeconds(start?: number | string | null, end?: number | string | null): number | null {
  const a = toMs(start)
  if (a == null) return null
  const b = toMs(end) ?? Date.now()
  return Math.max(0, (b - a) / 1000)
}

/** 把 ISO 时间字符串转成可用于缓存键的数字 */
export function tsNum(ts?: number | string | null): number {
  return toMs(ts) ?? 0
}

export function fmtDur(s?: number | null): string {
  if (s == null) return '—'
  if (s < 60) return `${Math.round(s)} 秒`
  if (s < 3600) return `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`
  return `${Math.floor(s / 3600)} 时 ${Math.floor((s % 3600) / 60)} 分`
}

export const JOB_TYPE_LABEL: Record<string, string> = {
  profile: '体检', plan: '方案', probe: '指标探测', pipeline: '一键流水线',
  parse: '解析', merge: '合并', build: '排版', quality: '质检',
  ai_plan: 'AI 方案复核', ai_rules: 'AI 找规则',
  ai_clean: 'AI 可疑行清洗', ai_join: 'AI 断段合并', ai_review: 'AI 质检解读', ai_vision: 'AI 版面视觉审查',
  ai_meta: 'AI 元数据与目录', ai_summary: 'AI 摘要与标签', ai_index: 'AI 语义索引', ai_formula: 'AI 公式异常检查',
  ai_diagnose: 'AI 失败诊断',
}

export const STATUS_LABEL: Record<string, string> = {
  queued: '排队中', running: '运行中', succeeded: '成功', failed: '失败', canceled: '已取消', interrupted: '被中断',
}

export const PHASE_LABEL: Record<string, string> = {
  uploaded: '已上传', profiled: '已体检', planned: '已出方案', partial: '解析中', parsed: '已解析',
  running: '运行中', built: '已出成品',
}

export function connState(j: { id: string } | null): string {
  return j ? j.id.slice(0, 8) : ''
}
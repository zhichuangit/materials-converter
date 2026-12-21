import { useEffect, useMemo, useRef, useState } from 'react'
import { Copy, Download, Maximize2, Terminal, X } from 'lucide-react'
import type { Job } from '../types'
import { JOB_TYPE_LABEL, fmtTime } from '../api'
import { Badge, Spinner, StatusBadge, copyText } from './ui'
import { normalizeLogs, stripAnsi } from '../logfmt'

const MAX_LINES = 5000

/** 订阅某任务的 SSE（progress/log/done），返回日志行与最新任务状态 */
export function useJobStream(jobId: string | null | undefined, onProgress?: (j: Job) => void, onDone?: (j: Job) => void) {
  const [lines, setLines] = useState<string[]>([])
  const [job, setJob] = useState<Job | null>(null)
  const [connected, setConnected] = useState(false)
  const ref = useRef({ onProgress, onDone })
  ref.current = { onProgress, onDone }

  useEffect(() => {
    setLines([])
    setJob(null)
    if (!jobId) { setConnected(false); return }
    const es = new EventSource(`/api/jobs/${jobId}/events`)
    es.onopen = () => setConnected(true)
    es.addEventListener('log', (ev: any) => {
      try {
        const d = JSON.parse(ev.data)
        setLines((prev) => {
          const next = [...prev, ...(d.lines || [])]
          return next.length > MAX_LINES ? next.slice(next.length - MAX_LINES) : next
        })
      } catch { /* */ }
    })
    es.addEventListener('progress', (ev: any) => {
      try {
        const j = JSON.parse(ev.data) as Job
        setJob(j)
        ref.current.onProgress?.(j)
      } catch { /* */ }
    })
    es.addEventListener('done', () => {
      setConnected(false)
      es.close()
      fetch(`/api/jobs/${jobId}`).then((r) => r.json()).then((j: Job) => { setJob(j); ref.current.onDone?.(j) }).catch(() => {})
    })
    es.onerror = () => { setConnected(false) }
    return () => { es.close() }
  }, [jobId])

  return { lines, job, connected }
}

/** 拉取某任务完整日志文本（行数组） */
async function fetchJobLog(jobId: string): Promise<string[]> {
  try {
    const r = await fetch(`/api/jobs/${jobId}/log?offset=0`)
    const d = await r.json()
    return String(d.text || '').split(/\r?\n/)
  } catch { return [] }
}

/** 规范化日志的可滚动控制台（含「规范化 / 原始」切换与底部自动跟随） */
export function NormalizedConsole({ lines, height = 300, placeholder = '暂无日志输出', raw = false }: {
  lines: string[]; height?: number | string; placeholder?: string; raw?: boolean
}) {
  const boxRef = useRef<HTMLDivElement>(null)
  const [stick, setStick] = useState(true)
  const shown = useMemo(() => (raw ? (lines || []).map(stripAnsi) : normalizeLogs(lines || [])), [lines, raw])

  useEffect(() => {
    if (stick && boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight
  }, [shown, stick])

  function onScroll() {
    const el = boxRef.current
    if (!el) return
    setStick(el.scrollHeight - el.scrollTop - el.clientHeight < 24)
  }

  return (
    <div ref={boxRef} onScroll={onScroll} style={{ height }}
      className="overflow-auto px-3 py-2 font-mono text-[12px] leading-5 text-console-text whitespace-pre-wrap break-all">
      {shown.length === 0 ? <span className="text-console-text/40">{placeholder}</span> : shown.map((l, i) => <div key={i}>{l || '\u00a0'}</div>)}
    </div>
  )
}

/** 内嵌日志控制台（详情页「运行日志」页签用）：支持切原始/规范化 */
export default function LogConsole({ lines, height = 300, placeholder = '暂无日志输出' }: { lines: string[]; height?: number; placeholder?: string }) {
  const [raw, setRaw] = useState(false)
  const shownCount = useMemo(() => normalizeLogs(lines || []).length, [lines])
  const rawCount = (lines || []).filter((l) => stripAnsi(l).trim()).length
  return (
    <div className="rounded-md overflow-hidden border border-console bg-console">
      <div className="flex items-center justify-between px-3 h-8 bg-white/5 text-console-text/80 text-xs border-b border-white/10">
        <span className="inline-flex items-center gap-1.5"><Terminal size={13} />运行日志</span>
        <span className="flex items-center gap-3 font-mono">
          <span>{raw ? `${rawCount} 行原始日志` : `${shownCount} 行（进度已折叠）`}</span>
          <button type="button" onClick={() => setRaw((v) => !v)} className="underline decoration-dotted hover:text-white">
            {raw ? '切回规范化显示' : '显示原始日志'}
          </button>
        </span>
      </div>
      <NormalizedConsole lines={lines} height={height} placeholder={placeholder} raw={raw} />
    </div>
  )
}

/**
 * 完整日志面板（点击任务条上的日志行打开）：
 * 大窗口展示某任务的完整输出，实时追加、自动滚动到底部，支持 规范化/原始 切换、复制、下载 .log。
 */
export function LogModal({ open, onClose, job, lines, connected }: {
  open: boolean; onClose: () => void; job: Job | null | undefined; lines: string[]; connected?: boolean
}) {
  const [raw, setRaw] = useState(false)
  const [fetched, setFetched] = useState<string[]>([])
  const [loading, setLoading] = useState(false)
  const [jobState, setJobState] = useState<Job | null>(null)
  const jobId = job?.id || ''

  useEffect(() => {
    if (!open) return
    setRaw(false)
    setJobState(job || null)
    setFetched([])
    if (!jobId) return
    let alive = true
    setLoading(true)
    fetchJobLog(jobId).then((ls) => { if (alive) setFetched(ls) }).finally(() => { if (alive) setLoading(false) })
    fetch(`/api/jobs/${jobId}`).then((r) => r.json()).then((j: Job) => { if (alive) setJobState(j) }).catch(() => {})
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, jobId])

  useEffect(() => {
    if (!open) return
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [open, onClose])

  // 实时流（lines）非空且属于同一任务时优先用流；否则用拉取到的完整日志
  const live = !!(job && lines.length > 0)
  const source = live ? lines : fetched
  const normCount = useMemo(() => normalizeLogs(source).length, [source])
  const rawCount = useMemo(() => source.filter((l) => stripAnsi(l).trim()).length, [source])

  if (!open) return null
  const jb = jobState || job || null
  const running = jb?.status === 'running' || jb?.status === 'queued'

  async function copyAll() {
    const text = (raw ? source.map(stripAnsi) : normalizeLogs(source)).join('\n')
    try {
      await navigator.clipboard.writeText(text)
      copyText(text, `已复制 ${raw ? '原始' : '规范化'}日志全文（${text.length} 字）`)
    } catch { copyText(text, '已复制日志全文') }
  }

  function download() {
    const text = source.map(stripAnsi).join('\n')
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${jb?.type || 'job'}-${jb?.id || 'log'}.log`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 2000)
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-6" role="dialog" aria-modal="true" aria-label="完整运行日志">
      <div className="absolute inset-0 bg-ink/50 backdrop-blur-[2px]" onClick={onClose} />
      <div className="relative bg-white rounded-lg shadow-pop border border-line w-full max-w-[1040px] max-h-[92vh] flex flex-col overflow-hidden">
        {/* 头部 */}
        <div className="flex flex-wrap items-center gap-2 px-5 py-3 border-b border-line">
          <Terminal size={16} className="text-primary" />
          <div className="font-semibold text-[15px]">运行日志</div>
          {jb && <span className="text-[13px] text-ink-muted">· {JOB_TYPE_LABEL[jb.type] || jb.type}任务</span>}
          {jb && <StatusBadge status={jb.status} />}
          {running && connected && <Badge tone="green">实时连接</Badge>}
          {jb?.started_at && <span className="text-[12px] text-ink-muted">开始 {fmtTime(jb.started_at)}</span>}
          {jb?.finished_at && <span className="text-[12px] text-ink-muted">结束 {fmtTime(jb.finished_at)}</span>}
          <div className="flex-1" />
          <button onClick={onClose} className="p-1.5 rounded-sm hover:bg-surface-2 text-ink-muted" aria-label="关闭"><X size={18} /></button>
        </div>
        {/* 工具条 */}
        <div className="flex flex-wrap items-center gap-2 px-5 py-2 bg-surface-2/50 border-b border-line text-[12px] text-ink-muted">
          <span>{raw ? `原始 ${rawCount} 行` : `规范化 ${normCount} 行（连续进度已折叠）`}{live && source.length >= MAX_LINES ? ` · 仅保留最近 ${MAX_LINES} 行` : ''}</span>
          <div className="flex-1" />
          <button type="button" className="btn-ghost btn-sm" onClick={() => setRaw((v) => !v)}>
            {raw ? '切回规范化显示' : '显示原始日志'}
          </button>
          <button type="button" className="btn-ghost btn-sm" onClick={copyAll} disabled={!source.length}><Copy size={13} />复制全部</button>
          <button type="button" className="btn-ghost btn-sm" onClick={download} disabled={!source.length}><Download size={13} />下载 .log</button>
        </div>
        {/* 日志主体 */}
        <div className="border-t border-console bg-console flex-1 min-h-[300px] max-h-[68vh] overflow-hidden">
          {loading && !source.length ? (
            <div className="h-[420px] grid place-items-center text-console-text/60 text-[13px]"><Spinner className="mr-2" />正在读取完整日志…</div>
          ) : (
            <NormalizedConsole lines={source} height="min(68vh, 640px)" raw={raw} placeholder={running ? '任务刚启动，等待日志输出…' : '该任务没有日志输出'} />
          )}
        </div>
        {jb?.error && (
          <div className="px-5 py-2 bg-danger-soft text-danger text-[12.5px] border-t border-danger/20 break-all">失败信息：{jb.error}</div>
        )}
      </div>
    </div>
  )
}

/** 任务条上的一行「最新日志」：点击打开完整日志面板 */
export function LogPeek({ line, onClick, title = '点击查看完整日志' }: { line: string; onClick: () => void; title?: string }) {
  return (
    <button type="button" onClick={onClick} title={title}
      className="mt-1.5 w-full flex items-center gap-2 text-left rounded-sm px-1.5 py-1 -mx-1.5 hover:bg-white/70 group transition-colors">
      <Terminal size={12} className="shrink-0 text-ink-muted" />
      <span className="flex-1 min-w-0 font-mono text-[11.5px] text-ink-muted truncate">{line || '暂无日志输出'}</span>
      <span className="shrink-0 inline-flex items-center gap-1 text-[11.5px] text-primary">
        查看完整日志 <Maximize2 size={12} />
      </span>
    </button>
  )
}
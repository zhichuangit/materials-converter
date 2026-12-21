import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { CheckCircle2, XCircle, AlertTriangle, X, Loader2, Info, Copy, Check, FolderOpen } from 'lucide-react'
import { STATUS_LABEL } from '../api'

// ---------------- 复制文本 / 路径展示 ----------------
function fallbackCopy(text: string): boolean {
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch { return false }
}

export function copyText(text: string, okMsg = '已复制路径'): void {
  const done = () => toast(okMsg, 'success')
  const fail = () => toast('复制失败，请手动选中文本复制', 'error')
  if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(done).catch(() => (fallbackCopy(text) ? done() : fail()))
  else fallbackCopy(text) ? done() : fail()
}

/** 可点击复制的路径文本：默认显示相对路径，悬停显示绝对路径，点击复制绝对路径。 */
export function CopyPath({ text, label, className = '', iconSize = 11 }: { text: string; label?: string; className?: string; iconSize?: number }) {
  const [copied, setCopied] = useState(false)
  const timer = useRef<number | null>(null)
  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current) }, [])
  return (
    <button
      type="button"
      title={`点击复制绝对路径：\n${text}`}
      onClick={(e) => {
        e.stopPropagation()
        copyText(text)
        setCopied(true)
        if (timer.current) window.clearTimeout(timer.current)
        timer.current = window.setTimeout(() => setCopied(false), 1400)
      }}
      className={`group/copy inline-flex items-center gap-1 min-w-0 max-w-full text-left font-mono text-[11.5px] leading-4 text-ink-muted hover:text-primary transition-colors cursor-copy ${className}`}
    >
      <span className="truncate">{label ?? text}</span>
      {copied ? <Check size={iconSize} className="shrink-0 text-success" /> : <Copy size={iconSize} className="shrink-0 opacity-50 group-hover/copy:opacity-100" />}
    </button>
  )
}

/** 文件位置一行：说明 + 可复制路径 + 可选「打开所在文件夹」按钮。 */
export function PathRow({ label, rel, abs, onReveal, revealTitle = '在资源管理器中打开' }: {
  label: string; rel?: string; abs: string; onReveal?: () => void; revealTitle?: string
}) {
  return (
    <div className="flex items-start gap-2 min-w-0">
      <div className="flex-1 min-w-0">
        <div className="text-[11.5px] text-ink-muted">{label}</div>
        <CopyPath text={abs} label={rel || abs} className="mt-0.5 w-full" />
      </div>
      {onReveal && (
        <button type="button" className="btn-icon shrink-0 mt-2.5" title={revealTitle} aria-label={revealTitle}
          onClick={(e) => { e.stopPropagation(); onReveal() }}>
          <FolderOpen size={14} />
        </button>
      )}
    </div>
  )
}

// ---------------- Badge ----------------
const badgeTones: Record<string, string> = {
  gray: 'bg-surface-2 text-ink-muted border-line',
  blue: 'bg-primary-soft text-primary border-primary/20',
  green: 'bg-success-soft text-success border-success/20',
  amber: 'bg-warning-soft text-warning border-warning/20',
  red: 'bg-danger-soft text-danger border-danger/20',
}
export function Badge({ tone = 'gray', children, className = '' }: { tone?: keyof typeof badgeTones; children: React.ReactNode; className?: string }) {
  return <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[11px] font-medium leading-4 whitespace-nowrap ${badgeTones[tone]} ${className}`}>{children}</span>
}

export function StatusBadge({ status }: { status: string }) {
  const tone = status === 'succeeded' ? 'green' : status === 'failed' ? 'red' : status === 'running' ? 'blue' : status === 'queued' ? 'amber' : 'gray'
  return (
    <Badge tone={tone as any}>
      {status === 'running' && <Loader2 size={11} className="animate-spin" />}
      {STATUS_LABEL[status] || status}
    </Badge>
  )
}

export function Spinner({ size = 16, className = '' }: { size?: number; className?: string }) {
  return <Loader2 size={size} className={`animate-spin ${className}`} />
}

// ---------------- Progress ----------------
export function ProgressBar({ value, tone = 'primary', className = '' }: { value: number; tone?: 'primary' | 'green' | 'red' | 'gray'; className?: string }) {
  const v = Math.max(0, Math.min(100, value))
  const bar = tone === 'green' ? 'bg-success' : tone === 'red' ? 'bg-danger' : tone === 'gray' ? 'bg-ink-soft/60' : 'bg-primary'
  return (
    <div className={`h-2 rounded-full bg-surface-2 overflow-hidden ${className}`} role="progressbar" aria-valuenow={Math.round(v)} aria-valuemin={0} aria-valuemax={100}>
      <div className={`h-full ${bar} rounded-full transition-[width] duration-500`} style={{ width: `${v}%` }} />
    </div>
  )
}

// ---------------- Modal ----------------
export function Modal({ open, onClose, title, children, width = 560, footer }: {
  open: boolean; onClose: () => void; title: React.ReactNode; children: React.ReactNode; width?: number; footer?: React.ReactNode
}) {
  useEffect(() => {
    if (!open) return
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [open, onClose])
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true">
      <div className="absolute inset-0 bg-ink/45 backdrop-blur-[2px]" onClick={onClose} />
      <div className="relative bg-white rounded-lg shadow-pop border border-line max-h-[90vh] flex flex-col w-full" style={{ maxWidth: width }}>
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-line">
          <div className="font-semibold text-[15px]">{title}</div>
          <button onClick={onClose} className="p-1.5 rounded-sm hover:bg-surface-2 text-ink-muted" aria-label="关闭"><X size={18} /></button>
        </div>
        <div className="px-5 py-4 overflow-auto">{children}</div>
        {footer && <div className="px-5 py-3 border-t border-line flex justify-end gap-2 bg-surface-2/40">{footer}</div>}
      </div>
    </div>
  )
}

// ---------------- Toast ----------------
type ToastItem = { id: number; tone: 'success' | 'error' | 'info' | 'warn'; text: string }
let toastSub: ((t: ToastItem) => void) | null = null
let toastSeq = 1
export function toast(text: string, tone: ToastItem['tone'] = 'info') {
  toastSub?.({ id: toastSeq++, tone, text })
}
export function Toaster() {
  const [items, setItems] = useState<ToastItem[]>([])
  useEffect(() => {
    toastSub = (t) => {
      setItems((s) => [...s, t])
      setTimeout(() => setItems((s) => s.filter((x) => x.id !== t.id)), t.tone === 'error' ? 6000 : 3500)
    }
    return () => { toastSub = null }
  }, [])
  const icon = (tone: ToastItem['tone']) => tone === 'success' ? <CheckCircle2 size={16} className="text-success" />
    : tone === 'error' ? <XCircle size={16} className="text-danger" />
    : tone === 'warn' ? <AlertTriangle size={16} className="text-warning" /> : <Info size={16} className="text-primary" />
  return (
    <div className="fixed top-4 right-4 z-[60] flex flex-col gap-2 max-w-[380px]">
      {items.map((t) => (
        <div key={t.id} role="status" className="flex items-start gap-2 bg-white border border-line rounded-md shadow-pop px-3.5 py-2.5 text-[13px] animate-[fadeIn_.15s_ease-out]">
          <span className="mt-0.5 shrink-0">{icon(t.tone)}</span>
          <span className="break-words leading-5">{t.text}</span>
        </div>
      ))}
    </div>
  )
}

// ---------------- Tabs ----------------
export function Tabs({ tabs, value, onChange }: { tabs: { key: string; label: React.ReactNode; badge?: React.ReactNode }[]; value: string; onChange: (k: string) => void }) {
  return (
    <div className="flex items-center gap-1 border-b border-line overflow-x-auto" role="tablist">
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={value === t.key} onClick={() => onChange(t.key)}
          className={`relative px-3.5 h-10 text-sm whitespace-nowrap inline-flex items-center gap-1.5 border-b-2 -mb-px transition-colors ${value === t.key ? 'border-primary text-primary font-semibold' : 'border-transparent text-ink-muted hover:text-ink'}`}>
          {t.label}{t.badge != null && <span className="text-[11px] px-1.5 rounded-full bg-surface-2 text-ink-muted">{t.badge}</span>}
        </button>
      ))}
    </div>
  )
}

// ---------------- Confirm ----------------
export function useConfirm() {
  const [state, setState] = useState<{ title: string; body: string; danger?: boolean; onOk: () => void } | null>(null)
  const confirm = useCallback((title: string, body: string, onOk: () => void, danger = true) => setState({ title, body, onOk, danger }), [])
  const node = state ? (
    <Modal open onClose={() => setState(null)} title={state.title} width={440}
      footer={<>
        <button className="btn-ghost" onClick={() => setState(null)}>取消</button>
        <button className={state.danger ? 'btn-danger' : 'btn-primary'} onClick={() => { const f = state.onOk; setState(null); f() }}>确认</button>
      </>}>
      <p className="text-sm leading-6 text-ink">{state.body}</p>
    </Modal>
  ) : null
  return { confirm, node }
}

// ---------------- Polling hook ----------------
export function useInterval(fn: () => void, ms: number | null) {
  const ref = useRef(fn)
  ref.current = fn
  useEffect(() => {
    if (ms == null) return
    const t = setInterval(() => ref.current(), ms)
    return () => clearInterval(t)
  }, [ms])
}
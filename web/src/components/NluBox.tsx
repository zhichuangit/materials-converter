import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Sparkles, Send, Check, X } from 'lucide-react'
import { api, JOB_TYPE_LABEL } from '../api'
import { Badge, Spinner, toast } from '../components/ui'
import type { Job, NluResult } from '../types'

/**
 * AI-12 自然语言任务提交：一句话 → 模型映射为白名单任务与参数 → 必须人工点「确认提交」才会创建任务。
 * 开关关闭/模型不可用时只提示，不影响其它功能。
 */
export function NluBox() {
  const nav = useNavigate()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState<NluResult | null>(null)
  const [submitting, setSubmitting] = useState(false)

  async function parse() {
    const t = text.trim()
    if (t.length < 2) { toast('请用一句话描述要做什么', 'warn'); return }
    setBusy(true); setRes(null)
    try {
      const r = await api.post<NluResult>('/api/ai/nlu', { text: t })
      setRes(r)
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(false) }
  }

  async function confirmSubmit() {
    const p = res?.proposal
    if (!p) return
    setSubmitting(true)
    try {
      const j = await api.post<Job>(`/api/books/${p.book_id}/jobs`, { type: p.job_type, params: p.params || {} })
      toast(`已提交「${p.job_label || JOB_TYPE_LABEL[p.job_type] || p.job_type}」任务：${p.book_title}`, 'success')
      setRes(null); setText('')
      nav(`/books/${p.book_id}?tab=${j.type === 'pipeline' || j.type === 'plan' ? 'overview' : j.type === 'parse' ? 'chunks' : 'overview'}`)
    } catch (e: any) { toast(e.message, 'error') } finally { setSubmitting(false) }
  }

  const params = res?.proposal?.params || {}
  const paramEntries = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '' && v !== false)

  return (
    <div className="card px-4 py-3.5 border-violet/20 bg-gradient-to-r from-violet-soft/50 to-white">
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 text-[13.5px] font-semibold text-violet"><Sparkles size={15} />AI 一句话派活</span>
        <span className="text-[12px] text-ink-muted">例如「把《爱情催眠术》重新排版，带上 AI 补丁」——模型只生成提案，确认后才会提交</span>
      </div>
      <div className="mt-2.5 flex items-center gap-2">
        <input className="input flex-1" placeholder="用一句话描述要给哪本书做什么…" value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !busy) parse() }} disabled={busy} />
        <button className="btn-primary btn-sm" onClick={parse} disabled={busy || !text.trim()}>{busy ? <Spinner size={13} /> : <Send size={13} />}{busy ? 'AI 理解中…' : '解析意图'}</button>
      </div>
      {res && (
        <div className="mt-3 rounded-md border border-line bg-white px-3.5 py-3 text-[13px] space-y-2">
          {res.intent === 'clarify' || !res.proposal ? (
            <div className="flex items-start gap-2">
              <Badge tone="amber">需要补充信息</Badge>
              <span className="leading-6">{res.question || res.explanation || '无法确定要操作哪本书或做什么，请把书名和任务说得更具体一些。'}</span>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="blue">{res.proposal.job_label || JOB_TYPE_LABEL[res.proposal.job_type] || res.proposal.job_type}</Badge>
                <span className="font-medium">{res.proposal.book_title}</span>
                {paramEntries.map(([k, v]) => <span key={k} className="text-[12px] rounded-sm bg-surface-2 px-1.5 py-0.5 font-mono text-ink-muted">{k}={String(v)}</span>)}
                <span className="text-[11.5px] text-ink-muted ml-auto">{res.model || 'AI'}{res.cached ? ' · 缓存' : ''}</span>
              </div>
              <div className="text-ink-muted leading-6">{res.explanation}</div>
              <div className="flex items-center gap-2">
                <button className="btn-primary btn-sm" onClick={confirmSubmit} disabled={submitting}>{submitting ? <Spinner size={13} /> : <Check size={13} />}{submitting ? '提交中…' : '确认提交任务'}</button>
                <button className="btn-ghost btn-sm" onClick={() => setRes(null)}><X size={13} />取消</button>
                <span className="text-[12px] text-ink-muted">AI 不会自动执行；请核对书名、任务类型与参数后再确认</span>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
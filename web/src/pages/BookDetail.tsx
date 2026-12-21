import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ArrowLeft, Download, Play, XCircle, RefreshCw, Stethoscope, ListChecks, Hammer, ShieldCheck,
  Layers, Columns2, ScrollText, FileText, Terminal, RotateCw, Save, Pencil, AlertTriangle, CheckCircle2, Circle, Clock, FolderSearch, Sparkles,
} from 'lucide-react'
import { api, fmtBytes, fmtDur, fmtTime, tsNum, JOB_TYPE_LABEL } from '../api'
import { Badge, CopyPath, Modal, PathRow, ProgressBar, Spinner, StatusBadge, Tabs, toast, useConfirm, useInterval } from '../components/ui'
import LogConsole, { LogModal, LogPeek, useJobStream } from '../components/LogConsole'
import { normalizeLogLine, stageLabelRunning } from '../logfmt'
import { AiTab, FailedDiagCard } from '../components/AiPanel'
import type { BookDetail as BD, BookFile, Job, Plan, Quality, RecipeItem, RecipeList} from '../types'

const TIER_OPTIONS = [
  { v: 'flash', l: 'flash', d: '最快，最低精度（仅纯文字）' },
  { v: 'basic', l: 'basic', d: '基础精度，速度快' },
  { v: 'standard', l: 'standard', d: '标准精度（推荐，默认）' },
  { v: 'advanced', l: 'advanced', d: '最高精度，最慢' },
]
const OCR_OPTIONS = [
  { v: 'auto', l: 'auto 自动', d: '按页面是否可选中文字自动切换' },
  { v: 'txt', l: 'txt 文本层', d: '强制走 PDF 文本层抽取' },
  { v: 'ocr', l: 'ocr 强制识别', d: '强制走 OCR 模型（扫描件）' },
]
const LAYOUT_OPTIONS = [
  { v: 'preserve', l: '保真版式 preserve', d: '还原原书版面（build_preserve + typst）' },
  { v: 'reflow', l: '重排流式 reflow', d: '单栏重排（md→pandoc→typst）' },
]

// 方案预设：点一下填好 tier / ocr_mode / layout（chunk_pages 不动），仍需点「保存修改」生效
const PRESETS = [
  { key: 'fast', label: '快速预览', hint: 'flash · txt · 保真 — 只求快速看效果', v: { tier: 'flash', ocr_mode: 'txt', layout: 'preserve' as const } },
  { key: 'std', label: '标准保真', hint: 'standard · auto · 保真 — 有文字层的常规书', v: { tier: 'standard', ocr_mode: 'auto', layout: 'preserve' as const } },
  { key: 'scan', label: '扫描件高精度', hint: 'standard · ocr · 保真 — 无文字层的扫描/影印书', v: { tier: 'standard', ocr_mode: 'ocr', layout: 'preserve' as const } },
  { key: 'reflow', label: '重排阅读', hint: 'standard · ocr · reflow — 单栏流式，适合阅读/打印', v: { tier: 'standard', ocr_mode: 'ocr', layout: 'reflow' as const } },
]

const STEPS = [
  { key: 'profiled', label: '体检', icon: Stethoscope },
  { key: 'planned', label: '方案', icon: ListChecks },
  { key: 'parsed', label: '解析', icon: Layers },
  { key: 'built', label: '排版', icon: Hammer },
  { key: 'quality', label: '质检', icon: ShieldCheck },
] as const

function chunkTone(s: string) {
  return s === 'done' ? 'green' : s === 'running' ? 'blue' : s === 'failed' ? 'red' : 'gray'
}
const CHUNK_LABEL: Record<string, string> = { pending: '待解析', running: '解析中', done: '完成', failed: '失败' }

export default function BookDetail() {
  const { id = '' } = useParams()
  const [detail, setDetail] = useState<BD | null>(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState<string>(() => {
    const t = new URLSearchParams(window.location.search).get('tab') || ''
    return ['overview', 'chunks', 'preview', 'quality', 'ai', 'files', 'log'].includes(t) ? t : 'overview'
  })
  const [jobId, setJobId] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState<string | null>(null)
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleInput, setTitleInput] = useState('')
  const [logOpen, setLogOpen] = useState(false)
  const { confirm, node } = useConfirm()

  const load = useCallback(async () => {
    try {
      const d = await api.get<BD>(`/api/books/${id}`)
      setDetail(d); setErr('')
      if (d.active_job) setJobId(d.active_job.id)
    } catch (e: any) { setErr(e.message) }
  }, [id])
  useEffect(() => {
    setDetail(null); setJobId(null)
    const t = new URLSearchParams(window.location.search).get('tab') || ''
    setTab(['overview', 'chunks', 'preview', 'quality', 'ai', 'files', 'log'].includes(t) ? t : 'overview')
    load()
  }, [load])

  const onDone = useCallback((j: Job) => {
    load()
    if (j.status === 'succeeded') toast(`${JOB_TYPE_LABEL[j.type] || j.type}任务完成`, 'success')
    else if (j.status === 'failed') toast(`${JOB_TYPE_LABEL[j.type] || j.type}任务失败：${j.error || '未知错误'}`, 'error')
    else if (j.status === 'canceled') toast('任务已取消', 'warn')
    else toast('任务被中断（服务重启过）', 'warn')
  }, [load])

  const { lines, job: liveJob, connected } = useJobStream(jobId, (j) => {
    setDetail((prev) => (prev ? { ...prev, active_job: j } : prev))
  }, onDone)

  const streaming = !!liveJob && (liveJob.status === 'running' || liveJob.status === 'queued')
  const curJob: Job | null = liveJob || detail?.active_job || null
  // 任务条上的「最新一行日志」：规范化后的可读文案（跳过进度条残片/空行）
  const lastLine = useMemo(() => {
    for (let i = lines.length - 1; i >= 0; i--) { const t = normalizeLogLine(lines[i]); if (t) return t }
    return ''
  }, [lines])
  // 任务运行期间定期刷新详情，让「解析进度」的 chunk 状态跟着动（不打断 SSE 日志流）
  useInterval(load, streaming ? 3000 : null)

  async function runJob(type: string, params: Record<string, any> = {}) {
    setSubmitting(type)
    try {
      const j = await api.post<Job>(`/api/books/${id}/jobs`, { type, params })
      setJobId(j.id)
      setDetail((prev) => (prev ? { ...prev, active_job: j } : prev))
      setTab(type === 'pipeline' || type === 'plan' ? 'overview' : type === 'quality' ? 'quality' : type === 'parse' ? 'chunks' : type === 'build' ? 'preview' : 'overview')
      toast(`已提交「${JOB_TYPE_LABEL[type] || type}」任务`, 'info')
    } catch (e: any) { toast(e.message, 'error') } finally { setSubmitting(null) }
  }

  async function cancelJob() {
    if (!curJob) return
    try { await api.post(`/api/jobs/${curJob.id}/cancel`); toast('正在取消…', 'info'); load() } catch (e: any) { toast(e.message, 'error') }
  }

  /** 在资源管理器里定位文件/目录：target=source|output|origin 或传具体 path（由后端校验归属） */
  async function reveal(payload: { target?: string; path?: string }) {
    try { await api.post(`/api/books/${id}/reveal`, payload) } catch (e: any) { toast(e.message, 'error') }
  }

  async function toggleBookAi() {
    const next = !d.ai_disabled
    try {
      const r = await api.patch<BD>(`/api/books/${id}`, { ai_disabled: next })
      setDetail(r); toast(next ? '已停用本书 AI' : '已启用本书 AI', 'success')
    } catch (e: any) { toast(e.message, 'error') }
  }

  async function saveTitle() {
    const t = titleInput.trim()
    if (!t) { setEditingTitle(false); return }
    try { const d = await api.patch<BD>(`/api/books/${id}`, { title: t }); setDetail(d); setEditingTitle(false); toast('书名已更新', 'success') } catch (e: any) { toast(e.message, 'error') }
  }

  if (err) return <div className="max-w-[800px] mx-auto card p-8 text-center text-danger">{err}<div className="mt-3"><Link to="/books" className="btn-ghost btn-sm">返回书库</Link></div></div>
  if (!detail) return <div className="p-12 text-center text-ink-muted"><Spinner className="inline mr-2" />加载中…</div>

  const d = detail
  const pct = curJob ? Math.round((curJob.progress ?? 0) * 100) : 0
  const plan = d.plan

  return (
    <div className="max-w-[1400px] mx-auto space-y-4">
      {/* 头部 */}
      <div className="card px-5 py-4">
        <div className="flex flex-wrap items-start gap-3">
          <Link to="/books" className="btn-ghost btn-sm mt-0.5"><ArrowLeft size={14} />书库</Link>
          <div className="flex-1 min-w-[260px]">
            {editingTitle ? (
              <div className="flex items-center gap-2">
                <input className="input flex-1 max-w-[420px]" value={titleInput} autoFocus onChange={(e) => setTitleInput(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') saveTitle(); if (e.key === 'Escape') setEditingTitle(false) }} />
                <button className="btn-primary btn-sm" onClick={saveTitle}>保存</button>
                <button className="btn-ghost btn-sm" onClick={() => setEditingTitle(false)}>取消</button>
              </div>
            ) : (
              <h1 className="text-[18px] font-semibold leading-7 break-all">
                {d.title}
                <button className="ml-2 text-ink-muted hover:text-primary align-middle" title="修改书名" onClick={() => { setTitleInput(d.title); setEditingTitle(true) }}><Pencil size={14} /></button>
              </h1>
            )}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mt-1 text-[12.5px] text-ink-muted">
              <span className="truncate max-w-[320px]" title={d.filename}>{d.filename}</span>
              <span>·</span><span>{d.pages ?? '?'} 页</span>
              <span>·</span><span>{fmtBytes(d.size_bytes)}</span>
              {d.kind && <><span>·</span><span>类型 <span className="text-ink">{d.kind}</span></span></>}
              {d.page_pt && <><span>·</span><span className="font-mono">{d.page_pt[0]}×{d.page_pt[1]} pt</span></>}
              <span>·</span><span>上传于 {fmtTime(d.created_at)}</span>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {d.ai_disabled && <Badge tone="amber">本书已停用 AI</Badge>}
            <button className="btn-ghost btn-sm" onClick={toggleBookAi} title="按书停用/启用全部 AI 能力（不影响系统设置）">{d.ai_disabled ? '启用本书 AI' : '停用本书 AI'}</button>
            {d.output_pdf && (
              <a className="btn-primary btn-sm" href={`/api/books/${d.id}/files/output_pdf`} download><Download size={14} />成品 PDF · {fmtBytes(d.output_pdf.bytes)}</a>
            )}
          </div>
        </div>

        {/* 阶段条 */}
        <div className="mt-4 grid grid-cols-2 sm:grid-cols-5 gap-2">
          {STEPS.map((s, i) => {
            const done = (d.stage as any)[s.key] as boolean
            return (
              <div key={s.key} className={`flex items-center gap-2 rounded-sm border px-3 py-2 text-[13px] ${done ? 'border-success/30 bg-success-soft/60 text-success' : 'border-line bg-surface-2/40 text-ink-muted'}`}>
                {done ? <CheckCircle2 size={15} /> : <Circle size={15} />}
                <span className="font-medium">{i + 1}. {s.label}</span>
                <span className="ml-auto text-[11px]">{done ? '完成' : '待办'}</span>
              </div>
            )
          })}
        </div>
      </div>

      {/* 运行中任务条 */}
      {curJob && (streaming || curJob.status === 'queued') && (
        <div className="card px-5 py-3 border-primary/30 bg-primary-soft/40">
          <div className="flex flex-wrap items-center gap-3">
            <Spinner className="text-primary" />
            <div className="font-medium text-[13.5px]">
              {JOB_TYPE_LABEL[curJob.type] || curJob.type} 任务 — {curJob.status === 'queued' ? '排队中，等待前面的任务完成…' : (stageLabelRunning(curJob.stage) || '准备中')}
            </div>
            {curJob.status === 'running' && curJob.eta_seconds != null && <Badge tone="blue"><Clock size={11} />预计剩余 {fmtDur(curJob.eta_seconds)}</Badge>}
            {connected && <Badge tone="green">实时连接</Badge>}
            <div className="flex-1" />
            <span className="font-mono text-sm font-semibold text-primary tabular-nums">{pct}%</span>
            <button className="btn-danger btn-sm" onClick={cancelJob}><XCircle size={14} />取消任务</button>
          </div>
          <ProgressBar value={pct} className="mt-2" />
          <LogPeek line={curJob.status === 'queued' ? '排队中，等待前面的任务完成…' : lastLine} onClick={() => setLogOpen(true)} />
        </div>
      )}

      {d.stale_build && (
        <div className="flex items-center gap-2 text-[13px] text-warning bg-warning-soft border border-warning/20 rounded-md px-3.5 py-2.5">
          <AlertTriangle size={15} />方案在成品生成之后被修改过，当前成品 PDF 可能不是最新方案的产物，建议重新运行排版。
        </div>
      )}

      {d.last_job?.status === 'failed' && <FailedDiagCard job={d.last_job} onReload={load} />}

      {/* Tabs */}
      <div className="card">
        <div className="px-2">
          <Tabs value={tab} onChange={setTab} tabs={[
            { key: 'overview', label: '方案与流水线' },
            { key: 'chunks', label: '解析进度', badge: d.chunks.length ? `${d.stage.chunk_done}/${d.stage.chunk_total}` : undefined },
            { key: 'preview', label: '预览对比' },
            { key: 'quality', label: '质检报告', badge: d.quality_summary ? (d.quality_summary.error + d.quality_summary.warn) : undefined },
            { key: 'ai', label: 'AI 助手', badge: d.ai_disabled ? '已停用' : undefined },
            { key: 'files', label: '文件下载' },
            { key: 'log', label: '运行日志' },
          ]} />
        </div>
        <div className="p-4 sm:p-5">
          {tab === 'overview' && <Overview d={d} onRun={runJob} submitting={submitting} onReload={load} onReveal={reveal} />}
          {tab === 'chunks' && <ChunksTab d={d} />}
          {tab === 'preview' && <PreviewTab d={d} />}
          {tab === 'quality' && <QualityTab d={d} onRun={runJob} submitting={submitting} />}
          {tab === 'ai' && <AiTab d={d} onReload={load} onRun={runJob} submitting={submitting} />}
          {tab === 'files' && <FilesTab d={d} onReveal={reveal} />}
          {tab === 'log' && (
            <div className="space-y-3">
              <LogConsole lines={lines} height={420} placeholder={jobId ? '正在连接日志流…' : '还没有在本页发起任务；提交任务后这里会实时显示日志。'} />
              {!jobId && d.last_job && <div className="text-xs text-ink-muted">最近一次任务：{JOB_TYPE_LABEL[d.last_job.type]} · <StatusBadge status={d.last_job.status} /> · {fmtTime(d.last_job.created_at)}</div>}
              {d.last_job?.log_abs && (
                <div className="rounded-md border border-line p-3 max-w-[520px]">
                  <PathRow label={`${jobId && jobId !== d.last_job.id ? '最近一次' : '当前'}任务日志文件位置`} rel={d.last_job.log_rel} abs={d.last_job.log_abs}
                    onReveal={() => reveal({ path: d.last_job!.log_abs! })} revealTitle="在资源管理器中选中该日志文件" />
                </div>
              )}
            </div>
          )}
        </div>
      </div>
      <LogModal open={logOpen} onClose={() => setLogOpen(false)} job={curJob || d.last_job} lines={lines} connected={connected} />
      {node}
    </div>
  )
}

// ============================================================ 方案与流水线

const DEF_HEADER = { enabled: false, left: '', right: 'BOOKFORGE · 数字重建版' }
const DEF_FOOTER = { enabled: true, left: '', center: '— {page} —', right: '' }
const DEF_WM = { enabled: false, text: '', style: 'diag', strength: 'light' }
const DEF_COVER = {
  enabled: true, style: 'color', title: '', subtitle: '', author: '', publisher: '', badge: 'BOOKFORGE · 数字重建版',
  note: '本版按原书内容重新排版，文字可检索、可复制，公式为可编辑的数学排版，插图已独立裁切成图；\n版面、分页与页码均与原书不同，原书影像请以原件为准。',
}
const DEF_TOC = { enabled: true, title: '目　录', depth: 3 }
const DEF_BACK = { kind: 'none', title: '', text: '' }
const STYLE_DEFS: Record<string, any> = { header: DEF_HEADER, footer: DEF_FOOTER, watermark: DEF_WM, cover: DEF_COVER, toc: DEF_TOC, back: DEF_BACK }
const THEMES = [
  { v: 'blue', l: '天蓝', c: '#0369A1' }, { v: 'green', l: '墨绿', c: '#047857' },
  { v: 'red', l: '暗红', c: '#B91C1C' }, { v: 'mono', l: '墨灰', c: '#334155' },
]
const PAGE_FORMATS = ['— {page} —', '{page}', '第 {page} 页', '第 {page} 页 / 共 {total} 页', '{page} / {total}']
const BACK_KINDS = [
  ['none', '无'], ['blank', '纯色封底'], ['card', '说明卡（标题 + 正文）'], ['end', '仅「全书完」'],
]

function Overview({ d, onRun, submitting, onReload, onReveal }: {
  d: BD; onRun: (t: string, p?: any) => void; submitting: string | null; onReload: () => void
  onReveal: (payload: { target?: string; path?: string }) => void
}) {
  const [form, setForm] = useState<Partial<Plan>>({})
  const [saving, setSaving] = useState(false)
  const [profiling, setProfiling] = useState(false)
  const [lastPreset, setLastPreset] = useState<string>(() => { try { return localStorage.getItem('bf_preset') || '' } catch { return '' } })
  const [wbSaving, setWbSaving] = useState(false)
  const [aiBusy, setAiBusy] = useState(false)
  const [aiAdopting, setAiAdopting] = useState(false)
  const busy = !!d.active_job
  const { confirm, node } = useConfirm()

  async function saveWriteback(patch: Record<string, any>) {
    setWbSaving(true)
    try {
      const cur = d.writeback || { enabled: false, mode: 'new', suffix: '_数字化' }
      await api.patch(`/api/books/${d.id}`, { writeback: { ...cur, ...patch } })
      toast('回写设置已更新', 'success')
      onReload()
    } catch (e: any) { toast(e.message, 'error') } finally { setWbSaving(false) }
  }

  function applyPreset(p: typeof PRESETS[number]) {
    setForm((f) => ({ ...f, tier: p.v.tier, ocr_mode: p.v.ocr_mode, layout: p.v.layout }))
    setLastPreset(p.key)
    try { localStorage.setItem('bf_preset', p.key) } catch { /* ignore */ }
    toast(`已填入预设「${p.label}」，点「保存修改」后生效`, 'info')
  }

  const [styleTab, setStyleTab] = useState<'hf' | 'cover' | 'toc' | 'wm'>('hf')
  // 配方（docs/14）：跟随默认 / 跟随指定 / 自定义
  const [recipes, setRecipes] = useState<RecipeItem[]>([])
  useEffect(() => { api.get<RecipeList>('/api/recipes').then((r) => setRecipes((r.items || []).filter((x) => !x.is_default))).catch(() => {}) }, [])
  async function followRecipe(rid: string | null) {
    setSaving(true)
    try {
      await api.post(`/api/books/${d.id}/follow-recipe`, { recipe_id: rid })
      toast(rid ? '已切换为跟随指定配方' : '已恢复跟随默认配方', 'success'); onReload()
    } catch (e: any) { toast(e.message, 'error') } finally { setSaving(false) }
  }
  async function saveAsRecipe() {
    const name = window.prompt('把本书当前「已保存」的方案存为新配方，输入配方名称：', `${d.title} 配方`)
    if (!name || !name.trim()) return
    try {
      const r = await api.post<{ recipe: RecipeItem }>('/api/recipes', { name: name.trim(), book_id: d.id })
      toast(`已存为配方「${r.recipe.name}」，可在书库批量排队或 /rules 配方库里选用`, 'success')
      api.get<RecipeList>('/api/recipes').then((x) => setRecipes((x.items || []).filter((y) => !y.is_default))).catch(() => {})
    } catch (e: any) { toast(e.message, 'error') }
  }

  useEffect(() => {
    if (d.plan) {
      const pk = d.plan
      setForm({
        tier: pk.tier, ocr_mode: pk.ocr_mode, layout: pk.layout || 'preserve', chunk_pages: pk.chunk_pages,
        header: { ...DEF_HEADER, ...(pk.header || {}), enabled: pk.header?.enabled === true },
        footer: { ...DEF_FOOTER, ...(pk.footer || {}) },
        watermark: { ...DEF_WM, ...(pk.watermark || {}) },
        theme: pk.theme || 'blue',
        cover: { ...DEF_COVER, ...(pk.cover || {}) },
        toc: { ...DEF_TOC, ...(pk.toc || {}) },
        back: { ...DEF_BACK, ...(pk.back || {}) },
      })
    }
  }, [d.plan?.tier, d.plan?.ocr_mode, d.plan?.layout, d.plan?.chunk_pages,
    JSON.stringify([d.plan?.header, d.plan?.footer, d.plan?.watermark, d.plan?.theme, d.plan?.cover, d.plan?.toc, d.plan?.back])])

  const hdr: any = { ...DEF_HEADER, ...(form.header || {}), enabled: form.header?.enabled === true }
  const ftr: any = { ...DEF_FOOTER, ...(form.footer || {}) }
  const wm: any = { ...DEF_WM, ...(form.watermark || {}) }
  const cv: any = { ...DEF_COVER, ...(form.cover || {}) }
  const tc: any = { ...DEF_TOC, ...(form.toc || {}) }
  const bk: any = { ...DEF_BACK, ...(form.back || {}) }
  const theme = form.theme || 'blue'
  const patchStyle = (key: 'header' | 'footer' | 'watermark' | 'cover' | 'toc' | 'back', patch: Record<string, any>) =>
    setForm((f) => ({ ...f, [key]: { ...STYLE_DEFS[key], ...((f as any)[key] || {}), ...patch } }))
  const savedStyle = {
    header: { ...DEF_HEADER, ...(d.plan?.header || {}), enabled: d.plan?.header?.enabled === true },
    footer: { ...DEF_FOOTER, ...(d.plan?.footer || {}) },
    watermark: { ...DEF_WM, ...(d.plan?.watermark || {}) },
    theme: d.plan?.theme || 'blue',
    cover: { ...DEF_COVER, ...(d.plan?.cover || {}) },
    toc: { ...DEF_TOC, ...(d.plan?.toc || {}) },
    back: { ...DEF_BACK, ...(d.plan?.back || {}) },
  }
  const dirty = !!d.plan && (form.tier !== d.plan.tier || form.ocr_mode !== d.plan.ocr_mode || form.layout !== d.plan.layout || Number(form.chunk_pages) !== d.plan.chunk_pages
    || JSON.stringify({ header: hdr, footer: ftr, watermark: wm, theme, cover: cv, toc: { ...tc, depth: Number(tc.depth) || 3 }, back: bk }) !== JSON.stringify(savedStyle))

  async function savePlan() {
    setSaving(true)
    try {
      const res: any = await api.put(`/api/books/${d.id}/plan`, { ...form, chunk_pages: Number(form.chunk_pages) })
      if (res?.parse_params_changed) toast('方案已保存；解析参数有变，原有解析结果已作废，请重新「解析」或「一键流水线」', 'warn')
      else toast('方案已保存（本书已转为自定义配置，不再跟随配方）', 'success')
      onReload()
    } catch (e: any) { toast(e.message, 'error') } finally { setSaving(false) }
  }

  async function reprofile() {
    setProfiling(true)
    try { await api.post(`/api/books/${d.id}/profile`); toast('体检完成', 'success'); onReload() } catch (e: any) { toast(e.message, 'error') } finally { setProfiling(false) }
  }

  function startPipeline(extra: Record<string, any> = {}) {
    const layout = form.layout || d.plan?.layout || 'preserve'
    onRun('pipeline', {
      layout, tier: form.tier || d.plan?.tier, ocr_mode: form.ocr_mode || d.plan?.ocr_mode,
      chunk_pages: form.chunk_pages != null ? Number(form.chunk_pages) : d.plan?.chunk_pages,
      ...extra,
    })
  }

  /** 重新处理：忽略已有 chunk / 合并产物，从解析开始整条流水线强制重跑 */
  function restartPipeline() {
    confirm(
      '重新处理（强制全流程）',
      '将作废已有解析分块（_chunks/*.zip）与合并产物，从「体检 → 解析 → 合并 → 排版 → 质检」完整重跑一遍。大书（如数百页扫描件）耗时较长，确认继续？',
      () => startPipeline({ force: true }),
      false,
    )
  }

  // ---------- AI 方案顾问（docs/13 AI-01） ----------
  const ai = d.plan_ai
  const aiCleanupKeys = ['drop_running_heads', 'split_options', 'keep_page_numbers'] as const
  const curCleanup = (d.plan?.cleanup || {}) as Record<string, any>
  const aiHasDiff = !!ai && !!d.plan && (
    ai.suggestion.layout !== d.plan.layout || ai.suggestion.tier !== d.plan.tier || ai.suggestion.ocr_mode !== d.plan.ocr_mode ||
    aiCleanupKeys.some((k) => ai.cleanup && k in ai.cleanup && !!ai.cleanup[k] !== !!curCleanup[k])
  )
  const aiStale = !!ai && !!d.plan && (
    ai.base_plan?.layout !== d.plan.layout || ai.base_plan?.tier !== d.plan.tier || ai.base_plan?.ocr_mode !== d.plan.ocr_mode ||
    aiCleanupKeys.some((k) => ai.base_plan?.cleanup && k in ai.base_plan.cleanup && !!ai.base_plan.cleanup[k] !== !!curCleanup[k])
  )

  async function runAiPlan() {
    setAiBusy(true)
    try {
      const j = await api.post<Job>(`/api/books/${d.id}/ai/plan`, {})
      let cur: Job = j
      for (let i = 0; i < 160 && (cur.status === 'queued' || cur.status === 'running'); i++) {
        await new Promise((r) => setTimeout(r, 1500))
        cur = await api.get<Job>(`/api/jobs/${j.id}`)
      }
      if (cur.status === 'succeeded') { toast('AI 方案复核完成，请查看建议后决定是否采纳', 'success'); onReload() }
      else toast(`AI 复核未完成：${cur.error || cur.status}`, 'error')
    } catch (e: any) { toast(e.message, 'error') } finally { setAiBusy(false) }
  }

  async function adoptAiPlan() {
    setAiAdopting(true)
    try {
      const res: any = await api.post(`/api/books/${d.id}/ai/plan/apply`, {})
      if (res?.parse_params_changed) toast('已采纳 AI 建议；解析参数有变，原有解析结果已作废，请重新「解析」或「一键流水线」', 'warn')
      else toast('已采纳 AI 建议并更新方案', 'success')
      onReload()
    } catch (e: any) { toast(e.message, 'error') } finally { setAiAdopting(false) }
  }

  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
      {/* 左列：体检 + 方案 */}
      <div className="xl:col-span-2 space-y-5">
        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="font-semibold text-[15px] flex items-center gap-1.5"><Stethoscope size={16} className="text-primary" />① 体检结果</h2>
            <button className="btn-ghost btn-sm" onClick={reprofile} disabled={profiling || busy}>{profiling ? <Spinner size={13} /> : <RefreshCw size={13} />}重新体检</button>
          </div>
          {d.profile ? (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {[
                ['页数', d.profile.pages],
                ['页面尺寸 (pt)', Array.isArray(d.profile.page_pt) ? `${d.profile.page_pt[0]} × ${d.profile.page_pt[1]}` : '—'],
                ['图书类型', d.profile.kind || '—'],
                ['公式线索', d.profile.formula_hint ?? '—'],
              ].map(([k, v]) => (
                <div key={k as string} className="rounded-sm border border-line bg-surface-2/40 px-3 py-2">
                  <div className="text-[11.5px] text-ink-muted">{k}</div>
                  <div className="font-medium text-[14px] mt-0.5 break-all">{String(v)}</div>
                </div>
              ))}
            </div>
          ) : <div className="text-sm text-ink-muted border border-dashed border-line rounded-sm p-4">尚无体检结果。</div>}
        </section>

        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="font-semibold text-[15px] flex items-center gap-1.5"><ListChecks size={16} className="text-primary" />② 排版方案</h2>
            {!d.plan && <button className="btn-ghost btn-sm" onClick={() => onRun('plan')} disabled={busy || submitting === 'plan'}>{submitting === 'plan' ? <Spinner size={13} /> : <Play size={13} />}生成方案</button>}
          </div>
          {d.recipe && (
            <div className="flex flex-wrap items-center gap-2 mb-2.5 rounded-sm border border-line bg-surface-2/40 px-3 py-2 text-[12.5px]">
              {d.recipe.is_self
                ? <Badge tone="amber">已自定义</Badge>
                : <Badge tone="green">{d.recipe.mode === 'default' ? `跟随默认配方 · ${d.recipe.name}` : `跟随配方 · ${d.recipe.name}`}</Badge>}
              {d.recipe.is_self && (
                <button className="btn-ghost btn-sm" onClick={() => followRecipe(null)} disabled={busy || saving} title="放弃本书的自定义，改回跟随默认配方（方案按默认配方重算）">恢复跟随默认</button>
              )}
              <select className="input h-7 py-0 text-[12px] w-auto max-w-[200px]" disabled={busy || saving}
                value={d.recipe.is_self ? '__self__' : (d.recipe.id || '')}
                onChange={(e) => { if (e.target.value === '__self__') return; followRecipe(e.target.value || null) }}
                title="跟随配方：换配方后，本书的方案会按该配方重算；也可以只改本书（保存修改即变为自定义）">
                {d.recipe.is_self && <option value="__self__">已自定义（本书单独配置）</option>}
                <option value="">跟随默认配方</option>
                {recipes.map((r) => <option key={r.id} value={r.id}>跟随配方：{r.name}</option>)}
              </select>
              <span className="text-[11.5px] text-ink-muted">点「保存修改」即转为本书自定义；随时可切回跟随配方</span>
              <div className="flex-1" />
              <button className="btn-ghost btn-sm" onClick={saveAsRecipe} disabled={busy} title="把本书已保存的方案（基参数 + 外观 + 当前全局清洗规则）存为新配方，供其他书复用">存为配方…</button>
            </div>
          )}
          {!d.plan ? (
            <div className="text-sm text-ink-muted border border-dashed border-line rounded-sm p-4">还没有方案。点击「生成方案」让系统根据体检结果给出推荐（tier / ocr_mode / layout / 分块页数）。</div>
          ) : (
            <div className="space-y-3">
              <div>
                <div className="label mb-1.5">方案预设（一键填好三个字段，再点「保存修改」）</div>
                <div className="flex flex-wrap gap-2">
                  {PRESETS.map((p) => {
                    const active = form.tier === p.v.tier && form.ocr_mode === p.v.ocr_mode && form.layout === p.v.layout
                    return (
                      <button key={p.key} type="button" title={p.hint} onClick={() => applyPreset(p)} disabled={busy}
                        className={`h-8 px-3 rounded-sm border text-[13px] transition-colors disabled:opacity-50 ${active ? 'border-primary bg-primary text-white font-medium' : 'border-line bg-white text-ink hover:border-primary/60 hover:bg-primary-soft/50'}`}>
                        {p.label}
                        {lastPreset === p.key && !active && <span className="ml-1 text-[10px] opacity-70">上次用</span>}
                      </button>
                    )
                  })}
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <Field label="解析精度 tier" hint={TIER_OPTIONS.find((o) => o.v === form.tier)?.d}>
                  <select className="input w-full" value={form.tier || ''} onChange={(e) => setForm({ ...form, tier: e.target.value })} disabled={busy}>
                    {TIER_OPTIONS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
                  </select>
                </Field>
                <Field label="OCR 模式 ocr_mode" hint={OCR_OPTIONS.find((o) => o.v === form.ocr_mode)?.d}>
                  <select className="input w-full" value={form.ocr_mode || ''} onChange={(e) => setForm({ ...form, ocr_mode: e.target.value })} disabled={busy}>
                    {OCR_OPTIONS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
                  </select>
                </Field>
                <Field label="排版路线 layout" hint={LAYOUT_OPTIONS.find((o) => o.v === form.layout)?.d}>
                  <select className="input w-full" value={form.layout || 'preserve'} onChange={(e) => setForm({ ...form, layout: e.target.value as any })} disabled={busy}>
                    {LAYOUT_OPTIONS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
                  </select>
                </Field>
                <Field label="每块页数 chunk_pages" hint="0 表示自动；越大越省显存调度、越小越容易断点续跑">
                  <input type="number" min={0} max={1000} className="input w-full" value={form.chunk_pages ?? 0} onChange={(e) => setForm({ ...form, chunk_pages: Number(e.target.value) })} disabled={busy} />
                </Field>
              </div>
{/* 版式与外观（仅重排流式 reflow 生效；全部可选，留空即不显示） */}
              <div className="rounded-md border border-line bg-surface-2/30 p-3 space-y-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-medium">版式与外观</span>
                  <span className="text-[11.5px] text-ink-muted">仅「重排流式 reflow」生效 · 各项均可留空，留空即不显示</span>
                  <div className="ml-auto flex items-center gap-1.5">
                    <span className="text-[11.5px] text-ink-muted">主题色</span>
                    {THEMES.map((t) => (
                      <button key={t.v} type="button" title={t.l} disabled={busy} onClick={() => setForm((f) => ({ ...f, theme: t.v }))}
                        className={`w-5 h-5 rounded-full border-2 transition-transform disabled:opacity-50 ${theme === t.v ? 'border-ink scale-110' : 'border-transparent'}`} style={{ background: t.c }} />
                    ))}
                    <span className="text-[11.5px] text-ink-muted ml-1 w-8">{THEMES.find((t) => t.v === theme)?.l}</span>
                  </div>
                </div>
                <div className="flex flex-wrap gap-1">
                  {([['hf', '页眉页脚'], ['cover', '封面'], ['toc', '目录与尾页'], ['wm', '水印']] as const).map(([k, l]) => (
                    <button key={k} type="button" onClick={() => setStyleTab(k)}
                      className={`h-7 px-2.5 rounded-sm text-[12.5px] border transition-colors ${styleTab === k ? 'border-primary bg-primary-soft text-primary font-medium' : 'border-line bg-white text-ink-soft hover:border-primary/50'}`}>{l}</button>
                  ))}
                </div>

                {styleTab === 'hf' && (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <input type="checkbox" id="st-hdr" checked={hdr.enabled === true} onChange={(e) => patchStyle('header', { enabled: e.target.checked })} disabled={busy} />
                      <label htmlFor="st-hdr" className="text-[12.5px] font-medium cursor-pointer">页眉</label>
                      <span className="text-[11.5px] text-ink-muted">默认关闭；不勾选则正文顶部不输出页眉与分隔线</span>
                    </div>
                    {hdr.enabled === true && (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <input className="input w-full text-[12.5px]" placeholder="页眉左侧文字（留空 = 左侧不显示）" value={hdr.left || ''} maxLength={80} disabled={busy} onChange={(e) => patchStyle('header', { left: e.target.value })} />
                        <input className="input w-full text-[12.5px]" placeholder="页眉右侧文字（留空 = 右侧不显示）" value={hdr.right || ''} maxLength={80} disabled={busy} onChange={(e) => patchStyle('header', { right: e.target.value })} />
                      </div>
                    )}
                    <div className="border-t border-line/70 pt-2.5 flex flex-wrap items-center gap-2">
                      <input type="checkbox" id="st-ftr" checked={ftr.enabled !== false} onChange={(e) => patchStyle('footer', { enabled: e.target.checked })} disabled={busy} />
                      <label htmlFor="st-ftr" className="text-[12.5px] font-medium cursor-pointer">页脚</label>
                      <span className="text-[11.5px] text-ink-muted">文本里 {'{page}'} = 当前页，{'{total}'} = 总页数；三段都留空则不显示页脚</span>
                    </div>
                    {ftr.enabled !== false && (
                      <>
                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                          <input className="input w-full text-[12.5px]" placeholder="左（留空不显示）" value={ftr.left || ''} maxLength={80} disabled={busy} onChange={(e) => patchStyle('footer', { left: e.target.value })} />
                          <input className="input w-full text-[12.5px]" placeholder="中，如 — {page} —" value={ftr.center || ''} maxLength={80} disabled={busy} onChange={(e) => patchStyle('footer', { center: e.target.value })} />
                          <input className="input w-full text-[12.5px]" placeholder="右（留空不显示）" value={ftr.right || ''} maxLength={80} disabled={busy} onChange={(e) => patchStyle('footer', { right: e.target.value })} />
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[11.5px] text-ink-muted">页码格式（点一下填入中栏）：</span>
                          {PAGE_FORMATS.map((p) => (
                            <button key={p} type="button" disabled={busy} onClick={() => patchStyle('footer', { center: p })}
                              className={`h-6 px-2 rounded-sm border text-[11.5px] transition-colors ${ftr.center === p ? 'border-primary text-primary bg-primary-soft' : 'border-line bg-white text-ink-soft hover:border-primary/50'}`}>{p}</button>
                          ))}
                        </div>
                      </>
                    )}
                  </div>
                )}

                {styleTab === 'cover' && (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <input type="checkbox" id="st-cv" checked={cv.enabled !== false} onChange={(e) => patchStyle('cover', { enabled: e.target.checked })} disabled={busy} />
                      <label htmlFor="st-cv" className="text-[12.5px] font-medium cursor-pointer">封面</label>
                      <span className="text-[11.5px] text-ink-muted">不勾选则成品第一页直接是目录 / 正文</span>
                      {cv.enabled !== false && (
                        <div className="ml-auto flex items-center gap-1.5">
                          <span className="text-[11.5px] text-ink-muted">样式</span>
                          <select className="input h-7 py-0 text-[12px]" value={cv.style || 'color'} disabled={busy} onChange={(e) => patchStyle('cover', { style: e.target.value })}>
                            <option value="color">纯色版式（文字可改）</option>
                            <option value="image">原书第 1 页图片</option>
                          </select>
                        </div>
                      )}
                    </div>
                    {cv.enabled !== false && cv.style === 'image' && (
                      <div className="text-[11.5px] text-ink-muted">直接用原书 PDF 第 1 页整页作为封面；若找不到原书文件会自动退回纯色版式。</div>
                    )}
                    {cv.enabled !== false && cv.style !== 'image' && (
                      <>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                          <input className="input w-full text-[12.5px]" placeholder="书名（留空 = 用图书标题）" value={cv.title || ''} maxLength={60} disabled={busy} onChange={(e) => patchStyle('cover', { title: e.target.value })} />
                          <input className="input w-full text-[12.5px]" placeholder="副标题（留空不显示）" value={cv.subtitle || ''} maxLength={80} disabled={busy} onChange={(e) => patchStyle('cover', { subtitle: e.target.value })} />
                          <input className="input w-full text-[12.5px]" placeholder="作者（留空不显示）" value={cv.author || ''} maxLength={60} disabled={busy} onChange={(e) => patchStyle('cover', { author: e.target.value })} />
                          <input className="input w-full text-[12.5px]" placeholder="出版社 / 年份（留空不显示）" value={cv.publisher || ''} maxLength={60} disabled={busy} onChange={(e) => patchStyle('cover', { publisher: e.target.value })} />
                        </div>
                        <input className="input w-full text-[12.5px]" placeholder="顶部小字（如 BOOKFORGE · 数字重建版；留空不显示）" value={cv.badge || ''} maxLength={60} disabled={busy} onChange={(e) => patchStyle('cover', { badge: e.target.value })} />
                        <textarea className="input w-full text-[12.5px]" rows={2} placeholder="底部说明（留空不显示；可换行）" value={cv.note || ''} maxLength={400} disabled={busy} onChange={(e) => patchStyle('cover', { note: e.target.value })} />
                      </>
                    )}
                  </div>
                )}

                {styleTab === 'toc' && (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <input type="checkbox" id="st-toc" checked={tc.enabled !== false} onChange={(e) => patchStyle('toc', { enabled: e.target.checked })} disabled={busy} />
                      <label htmlFor="st-toc" className="text-[12.5px] font-medium cursor-pointer">目录</label>
                      <span className="text-[11.5px] text-ink-muted">独立前置页，罗马数字页码；不勾选则不生成目录页</span>
                      {tc.enabled !== false && (
                        <div className="ml-auto flex items-center gap-1.5">
                          <span className="text-[11.5px] text-ink-muted">深度</span>
                          <select className="input h-7 py-0 text-[12px]" value={Number(tc.depth) || 3} disabled={busy} onChange={(e) => patchStyle('toc', { depth: Number(e.target.value) })}>
                            <option value={1}>1 级（仅章）</option>
                            <option value={2}>2 级（章 / 节）</option>
                            <option value={3}>3 级（章 / 节 / 小节）</option>
                          </select>
                        </div>
                      )}
                    </div>
                    {tc.enabled !== false && (
                      <input className="input w-full text-[12.5px]" placeholder="目录标题（默认「目　录」；清空则只显示目录条目）" value={tc.title ?? ''} maxLength={30} disabled={busy} onChange={(e) => patchStyle('toc', { title: e.target.value })} />
                    )}
                    <div className="border-t border-line/70 pt-2.5 flex flex-wrap items-center gap-2">
                      <span className="text-[12.5px] font-medium">尾页</span>
                      <select className="input h-7 py-0 text-[12px]" value={bk.kind || 'none'} disabled={busy} onChange={(e) => patchStyle('back', { kind: e.target.value })}>
                        {BACK_KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                      </select>
                      <span className="text-[11.5px] text-ink-muted">正文结束后自动追加；封底与说明卡用当前主题色</span>
                    </div>
                    {bk.kind === 'card' && (
                      <>
                        <input className="input w-full text-[12.5px]" placeholder="说明卡标题（留空不显示）" value={bk.title || ''} maxLength={40} disabled={busy} onChange={(e) => patchStyle('back', { title: e.target.value })} />
                        <textarea className="input w-full text-[12.5px]" rows={2} placeholder="说明卡正文（留空不显示；可换行）" value={bk.text || ''} maxLength={400} disabled={busy} onChange={(e) => patchStyle('back', { text: e.target.value })} />
                      </>
                    )}
                  </div>
                )}

                {styleTab === 'wm' && (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <input type="checkbox" id="st-wm" checked={wm.enabled === true} onChange={(e) => patchStyle('watermark', { enabled: e.target.checked })} disabled={busy} />
                      <label htmlFor="st-wm" className="text-[12.5px] font-medium cursor-pointer">水印</label>
                      <span className="text-[11.5px] text-ink-muted">默认关闭；只加在目录与正文页，封面 / 尾页不加水印</span>
                    </div>
                    {wm.enabled === true && (
                      <>
                        <input className="input w-full text-[12.5px]" placeholder="水印文字（如：内部资料 · 请勿外传；留空 = 不显示）" value={wm.text || ''} maxLength={40} disabled={busy} onChange={(e) => patchStyle('watermark', { text: e.target.value })} />
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                          <label className="flex items-center gap-2 text-[12px]">
                            <span className="text-ink-muted shrink-0">样式</span>
                            <select className="input w-full h-7 py-0 text-[12px]" value={wm.style || 'diag'} disabled={busy} onChange={(e) => patchStyle('watermark', { style: e.target.value })}>
                              <option value="diag">斜向（约 -30°）</option>
                              <option value="center">居中横向</option>
                            </select>
                          </label>
                          <label className="flex items-center gap-2 text-[12px]">
                            <span className="text-ink-muted shrink-0">深浅</span>
                            <select className="input w-full h-7 py-0 text-[12px]" value={wm.strength || 'light'} disabled={busy} onChange={(e) => patchStyle('watermark', { strength: e.target.value })}>
                              <option value="light">浅（不挡正文）</option>
                              <option value="medium">中</option>
                              <option value="strong">明显</option>
                            </select>
                          </label>
                        </div>
                      </>
                    )}
                  </div>
                )}

                <div className="text-[11.5px] text-ink-muted">改完点「保存修改」，再执行「仅排版」或「一键流水线」，PDF 里生效。</div>
              </div>
              <div className="flex items-center gap-2">
                <button className="btn-primary btn-sm" onClick={savePlan} disabled={!dirty || saving || busy}><Save size={13} />{saving ? '保存中…' : dirty ? '保存修改' : '方案已保存'}</button>
                {d.plan.reasons && d.plan.reasons.length > 0 && <span className="text-xs text-ink-muted">方案依据：{d.plan.reasons.slice(0, 2).join('；')}</span>}
              </div>

              <div className="rounded-md border border-primary/25 bg-primary-soft/30 p-3 space-y-2 text-[13px]">
                <div className="flex flex-wrap items-center gap-2">
                  <Sparkles size={14} className="text-primary" />
                  <span className="font-medium">AI 方案顾问</span>
                  <span className="text-xs text-ink-muted">规则方案有不确定点时（公式 / 临界指标 / 图文混排）让模型给第二意见；只写建议文件，不会自动改方案</span>
                  <div className="flex-1" />
                  {ai && aiHasDiff && !aiStale && (
                    <button className="btn-primary btn-sm" onClick={adoptAiPlan} disabled={aiAdopting || busy}><CheckCircle2 size={13} />{aiAdopting ? '采纳中…' : '采纳 AI 建议'}</button>
                  )}
                  <button className="btn-ghost btn-sm" onClick={runAiPlan} disabled={aiBusy || busy}>
                    {aiBusy ? <Spinner size={13} /> : <Sparkles size={13} />}{aiBusy ? 'AI 复核中（约 5–20 秒）…' : ai ? '重新让 AI 复核' : 'AI 复核方案'}
                  </button>
                </div>
                {ai && (
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone="blue">建议版式 {ai.suggestion.layout === 'preserve' ? 'preserve 保真' : 'reflow 重排'}</Badge>
                      <Badge tone="gray">精度 {ai.suggestion.tier}</Badge>
                      <Badge tone="gray">OCR {ai.suggestion.ocr_mode}</Badge>
                      <Badge tone={ai.confidence >= 0.75 ? 'green' : 'amber'}>置信度 {Math.round((ai.confidence || 0) * 100)}%</Badge>
                      {ai.cleanup?.drop_running_heads && <Badge tone="gray">清理页眉页脚</Badge>}
                      {ai.cached && <Badge tone="gray">命中缓存</Badge>}
                      <span className="text-[11.5px] text-ink-muted">模型 {ai.model} · {fmtTime(ai.generated_at)}{ai.evidence_pages?.length ? ` · 依据页 ${ai.evidence_pages.join('、')}` : ''}</span>
                    </div>
                    {aiStale && <div className="text-xs text-warning">当前方案在 AI 复核之后被修改过，这条建议可能已过期，建议「重新让 AI 复核」。</div>}
                    {!aiStale && !aiHasDiff && <div className="text-xs text-success">AI 建议与当前方案一致，无需采纳。</div>}
                    {ai.reasons?.length > 0 && (
                      <ul className="list-disc pl-5 text-[12.5px] text-ink-soft space-y-0.5">{ai.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
                    )}
                    {ai.risks?.length > 0 && (
                      <div className="text-[12px] text-warning">风险提示：{ai.risks.join('；')}</div>
                    )}
                    <div className="text-[11.5px] text-ink-muted">AI 生成，仅供参考；采纳后仍需「仅排版 / 一键流水线」才会体现在成品里。</div>
                  </div>
                )}
              </div>
              {(d.plan.notes?.length || d.plan.metrics) && (
                <details className="text-[12.5px] text-ink-muted bg-surface-2/50 rounded-sm px-3 py-2">
                  <summary className="cursor-pointer select-none">查看方案明细（notes / metrics）</summary>
                  {d.plan.notes?.length ? <ul className="list-disc pl-5 mt-1.5 space-y-0.5">{d.plan.notes.map((n, i) => <li key={i}>{n}</li>)}</ul> : null}
                  {d.plan.metrics && <pre className="mt-1.5 font-mono text-[11.5px] whitespace-pre-wrap break-all">{JSON.stringify(d.plan.metrics, null, 2)}</pre>}
                </details>
              )}
            </div>
          )}
        </section>

        {/* ③ 流水线操作 */}
        <section>
          <h2 className="font-semibold text-[15px] flex items-center gap-1.5 mb-2"><Play size={16} className="text-primary" />③ 执行</h2>
          <div className="rounded-md border border-line p-3.5 space-y-3 bg-surface-2/30">
            <div className="flex flex-wrap items-center gap-2">
              <button className="btn-primary" onClick={() => startPipeline()} disabled={busy || submitting === 'pipeline' || !d.plan}>
                {submitting === 'pipeline' ? <Spinner size={15} /> : <Play size={15} />}一键流水线（解析 → 合并 → 排版 → 质检）
              </button>
              <button className="btn-ghost" onClick={restartPipeline} disabled={busy || submitting === 'pipeline' || !d.plan} title="作废已有解析/合并产物，从解析开始强制重跑整条流水线">
                <RotateCw size={15} />重新处理（忽略已有分块）
              </button>
              <span className="text-xs text-ink-muted">一键流水线：已有 chunk 会自动跳过，按阶段续跑；需要从头再跑一遍请用「重新处理」。</span>
            </div>
            <div className="flex flex-wrap gap-2 pt-1 border-t border-line/70">
              <button className="btn-ghost btn-sm" onClick={() => onRun('parse', { layout: form.layout || d.plan?.layout, tier: form.tier || d.plan?.tier, ocr_mode: form.ocr_mode || d.plan?.ocr_mode, chunk_pages: form.chunk_pages != null ? Number(form.chunk_pages) : d.plan?.chunk_pages })} disabled={busy || !d.plan}><Layers size={14} />仅解析</button>
              <button className="btn-ghost btn-sm" onClick={() => onRun('merge')} disabled={busy || !d.stage.parsed}><Columns2 size={14} />仅合并</button>
              <button className="btn-ghost btn-sm" onClick={() => onRun('build', { layout: form.layout || d.plan?.layout })} disabled={busy || !d.stage.parsed}><Hammer size={14} />仅排版</button>
              <button className="btn-ghost btn-sm" onClick={() => onRun('quality')} disabled={busy || !d.stage.built}><ShieldCheck size={14} />仅质检</button>
            </div>
            {!d.stage.parsed && d.plan && <div className="text-xs text-ink-muted">提示：「仅合并 / 仅排版」需要先完成解析（存在 middle_json）。</div>}
          </div>
        </section>
      </div>

      {/* 右列：状态摘要 */}
      <div className="space-y-3">
        <div className="rounded-md border border-line p-4 space-y-2.5 text-[13px]">
          <div className="font-semibold text-[14px]">当前进度摘要</div>
          <Row k="体检" v={d.stage.profiled ? <Ok /> : <No />} />
          <Row k="方案" v={d.plan ? <Badge tone="blue">{d.plan.layout === 'preserve' ? 'preserve' : 'reflow'} · {d.plan.tier} · {d.plan.ocr_mode}</Badge> : <No />} />
          <Row k="解析 chunks" v={d.stage.chunk_total ? <Badge tone={d.stage.chunk_done === d.stage.chunk_total ? 'green' : 'amber'}>{d.stage.chunk_done} / {d.stage.chunk_total}</Badge> : <No />} />
          <Row k="合并 middle_json" v={d.stage.parsed ? (d.stage.merged ? <Badge tone="green">merged</Badge> : <Badge tone="green">整本</Badge>) : <No />} />
          <Row k="成品 PDF" v={d.output_pdf ? <Badge tone="green">{d.output_pdf.pages ?? '?'} 页 · {fmtBytes(d.output_pdf.bytes)}</Badge> : <No />} />
          <Row k="质检" v={d.quality_summary ? <Badge tone={d.quality_summary.error ? 'red' : d.quality_summary.warn ? 'amber' : 'green'}>{d.quality_summary.error} 错 / {d.quality_summary.warn} 警</Badge> : <No />} />
          {d.last_job && (
            <div className="pt-2 border-t border-line/70 text-xs text-ink-muted">
              最近任务：{JOB_TYPE_LABEL[d.last_job.type]} · <StatusBadge status={d.last_job.status} /> · {fmtTime(d.last_job.created_at)}
              {d.last_job.status === 'failed' && d.last_job.error && <div className="mt-1 text-danger break-all">{d.last_job.error}</div>}
            </div>
          )}
        </div>
        {d.paths && (
          <div className="rounded-md border border-line p-4 space-y-3 text-[13px]">
            <div className="font-semibold text-[14px] flex items-center justify-between gap-2">
              <span>文件位置</span>
              <span className="text-[11px] font-normal text-ink-muted">点路径复制 · 点文件夹图标定位</span>
            </div>
            <PathRow label="输入文件（书库副本）" rel={d.paths.source_rel} abs={d.paths.source_abs}
              onReveal={() => onReveal({ target: 'source' })} revealTitle="在资源管理器中选中该 PDF" />
            <PathRow label="输出目录（成品 / 解析产物 / 日志产物）" rel={d.paths.output_rel} abs={d.paths.output_abs}
              onReveal={() => onReveal({ target: 'output' })} revealTitle="打开输出目录" />
            {d.paths.origin_abs && (
              <PathRow label="原文件位置（文件夹导入）" abs={d.paths.origin_abs}
                onReveal={() => onReveal({ target: 'origin' })} revealTitle="在资源管理器中选中原文件" />
            )}
            {d.paths.root_abs && <div className="text-[11.5px] text-ink-muted leading-4">项目根目录：<CopyPath text={d.paths.root_abs} /></div>}
          </div>
        )}
        {d.origin_path && (
          <div className="rounded-md border border-line p-4 space-y-2 text-[13px]">
            <div className="font-semibold text-[14px] flex items-center gap-1.5">自动回写</div>
            <PathRow label="原文件位置（文件夹导入）" abs={d.origin_path} onReveal={() => onReveal({ target: 'origin' })} revealTitle="在资源管理器中选中原文件" />
            {d.writeback?.enabled ? (
              d.writeback.mode === 'replace'
                ? <Row k="方式" v={<Badge tone="amber">替换原文件</Badge>} />
                : <Row k="方式" v={<Badge tone="blue">另存为新文件 · 后缀 {d.writeback.suffix || '_数字化'}</Badge>} />
            ) : (
              <Row k="回写" v={<Badge tone="gray">未启用</Badge>} />
            )}
            {d.writeback?.enabled && (
              d.writeback_result
                ? (d.writeback_result.ok
                  ? <div className="text-xs text-success break-all">上次回写 {fmtTime(d.writeback_result.at)}：已写入 {d.writeback_result.target ? <CopyPath text={d.writeback_result.target} className="!inline-flex align-middle text-success hover:text-primary" /> : null}</div>
                  : <div className="text-xs text-ink-muted">上次回写失败 {d.writeback_result.at ? fmtTime(d.writeback_result.at) : ''}：{d.writeback_result.error}</div>)
                : <div className="text-xs text-ink-muted">尚未回写（流水线 / 仅排版任务成功后自动执行）。</div>
            )}
            <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-line/70">
              <label className="flex items-center gap-1.5 cursor-pointer select-none">
                <input type="checkbox" checked={!!d.writeback?.enabled} disabled={wbSaving} onChange={(e) => saveWriteback({ enabled: e.target.checked })} />
                启用自动回写
              </label>
              {d.writeback?.enabled && (
                <select className="input h-7 py-0 text-[12.5px]" value={d.writeback.mode} disabled={wbSaving} onChange={(e) => saveWriteback({ mode: e.target.value })}>
                  <option value="new">另存为新文件</option>
                  <option value="replace">替换原文件</option>
                </select>
              )}
              {d.writeback?.enabled && d.writeback.mode === 'new' && (
                <input key={d.writeback.suffix} className="input h-7 w-28 font-mono text-[12.5px]" defaultValue={d.writeback.suffix || '_数字化'} disabled={wbSaving}
                  title="新文件后缀（回车或失焦保存）"
                  onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
                  onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== d.writeback?.suffix) saveWriteback({ suffix: v }) }} />
              )}
              {wbSaving && <Spinner size={13} />}
            </div>
          </div>
        )}
        {d.plan && d.plan.layout === 'preserve' && (
          <div className="rounded-md border border-line bg-surface-2/40 p-3.5 text-[12.5px] text-ink-muted leading-5">
            <b className="text-ink">保真版式流程</b>：merged/middle_json.json → build_preserve.py 生成 layout.typ → Typst 编译为 PDF。版面、公式位置尽量与原书一致。
          </div>
        )}
        {d.plan && d.plan.layout === 'reflow' && (
          <div className="rounded-md border border-line bg-surface-2/40 p-3.5 text-[12.5px] text-ink-muted leading-5">
            <b className="text-ink">重排流式流程</b>：md_from_json → clean_md → 图片 webp 转 png → pandoc → book-template.typ → Typst 编译。适合单栏阅读。
          </div>
        )}
      </div>
      {node}
    </div>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <div className="label mb-1">{label}</div>
      {children}
      {hint && <div className="text-[11.5px] text-ink-muted mt-1 leading-4">{hint}</div>}
    </label>
  )
}
function Row({ k, v }: { k: string; v: React.ReactNode }) { return <div className="flex items-center justify-between gap-2"><span className="text-ink-muted">{k}</span><span>{v}</span></div> }
function Ok() { return <Badge tone="green"><CheckCircle2 size={11} />已就绪</Badge> }
function No() { return <span className="text-ink-muted text-xs">未完成</span> }

// ============================================================ 解析进度

function ChunksTab({ d }: { d: BD }) {
  if (d.chunks.length === 0) return <div className="text-sm text-ink-muted border border-dashed border-line rounded-sm p-6 text-center">还没有解析分块。方案确定后运行「解析」或「一键流水线」会自动生成 chunks。</div>
  const done = d.chunks.filter((c) => c.status === 'done').length
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <div className="flex-1"><ProgressBar value={(done / d.chunks.length) * 100} tone={done === d.chunks.length ? 'green' : 'primary'} /></div>
        <span className="text-[13px] font-mono tabular-nums text-ink-muted">{done}/{d.chunks.length} 块完成</span>
      </div>
      <div className="overflow-auto border border-line rounded-md">
        <table className="w-full text-[13px]">
          <thead><tr><th className="th w-[56px]">#</th><th className="th">页码</th><th className="th w-[104px]">状态</th><th className="th w-[96px]">耗时</th><th className="th">产物</th><th className="th">错误</th></tr></thead>
          <tbody>
            {d.chunks.map((c) => (
              <tr key={c.idx} className="hover:bg-surface-2/40">
                <td className="td font-mono text-ink-muted whitespace-nowrap">{String(c.idx).padStart(3, '0')}</td>
                <td className="td tabular-nums whitespace-nowrap">P{c.page_from} – P{c.page_to} <span className="text-ink-muted">({c.page_to - c.page_from + 1} 页)</span></td>
                <td className="td whitespace-nowrap"><Badge tone={chunkTone(c.status) as any}>{c.status === 'running' && <Spinner size={10} />}{CHUNK_LABEL[c.status] || c.status}</Badge></td>
                <td className="td tabular-nums text-ink-muted whitespace-nowrap">{c.duration_s != null ? fmtDur(c.duration_s) : '—'}</td>
                <td className="td text-ink-muted whitespace-nowrap">{c.status === 'done' ? (c.zip_exists ? 'chunk zip 已保存' : 'zip 缺失') : '—'}</td>
                <td className="td text-danger text-xs max-w-[320px] break-all">{c.error || ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="text-xs text-ink-muted">解析是断点续跑：重新提交解析或流水线时只跑未完成（pending / failed）的块。失败块点「仅解析」重跑即可。</div>
    </div>
  )
}

// ============================================================ 预览对比

type PreviewMode = 'paged' | 'scroll'

function PreviewTab({ d }: { d: BD }) {
  const [meta, setMeta] = useState<any>(null)
  const initPage = Math.max(1, Number(new URLSearchParams(window.location.search).get('page')) || 1)
  const [page, setPage] = useState(initPage)
  const [zoom, setZoom] = useState(560)
  const [mode, setMode] = useState<PreviewMode>(() => {
    const q = new URLSearchParams(window.location.search).get('pv')
    if (q === 'scroll' || q === 'paged') return q
    try { return (localStorage.getItem('bf_preview_mode') as PreviewMode) || 'paged' } catch { return 'paged' }
  })
  const [jump, setJump] = useState('')
  const [errS, setErrS] = useState(false)
  const [errO, setErrO] = useState(false)
  const [curS, setCurS] = useState(initPage)
  const [curO, setCurO] = useState(initPage)
  const leftRef = useRef<HTMLDivElement>(null)
  const rightRef = useRef<HTMLDivElement>(null)
  const ver = tsNum(d.updated_at)
  useEffect(() => { api.get(`/api/books/${d.id}/preview/meta`).then(setMeta).catch(() => {}) }, [d.id, d.output_pdf?.bytes])
  useEffect(() => { setErrS(false); setErrO(false) }, [page, d.id, d.output_pdf?.bytes, zoom])

  const sPages: number = meta?.source?.pages || d.pages || 0
  const oPages: number = meta?.output?.pages || 0
  const maxPages = Math.max(sPages, oPages, 1)
  const clamp = (n: number) => Math.max(1, Math.min(maxPages, n))

  function switchMode(m: PreviewMode) {
    if (m === mode) return
    setMode(m)
    try { localStorage.setItem('bf_preview_mode', m) } catch {}
    if (m === 'scroll') {
      // 从逐页切到连续滚动：自动定位到刚才看的那一页
      const p = clamp(page)
      setCurS(Math.min(p, Math.max(sPages, 1)))
      setCurO(Math.min(p, Math.max(oPages, 1)))
      requestAnimationFrame(() => requestAnimationFrame(() => scrollToPage(p)))
    }
  }

  // 连续滚动：每栏只保留当前页前后 NEAR 页的真实图片，其余用等比例占位，避免大书一次性请求几百张图
  const NEAR = 4
  const pageBox = (n: number, pw: number, ph: number, url: string, alt: string, cur: number) => (
    <div key={n} data-page={n} className="flex flex-col items-center gap-1.5">
      <span className={`text-[11px] tabular-nums ${n === cur ? 'text-primary font-medium' : 'text-ink-muted'}`}>第 {n} 页</span>
      {Math.abs(n - cur) <= NEAR ? (
        <img src={url} alt={alt} decoding="async"
          className="shadow-card border border-line bg-white max-w-full h-auto" style={{ width: zoom, aspectRatio: `${pw} / ${ph}` }} />
      ) : (
        <div className="shadow-card border border-dashed border-line bg-white flex items-center justify-center text-xs text-ink-muted/60 select-none"
          style={{ width: zoom, aspectRatio: `${pw} / ${ph}` }}>{n}</div>
      )}
    </div>
  )

  const sRatio: [number, number] = meta?.source?.page_pt?.length === 2 ? [meta.source.page_pt[0], meta.source.page_pt[1]] : [595.3, 841.9]
  const oRatio: [number, number] = meta?.output?.page_pt?.length === 2 ? [meta.output.page_pt[0], meta.output.page_pt[1]] : [595.3, 841.9]

  const srcUrl = (p: number) => `/api/books/${d.id}/preview/source/pages/${p}?w=${zoom}&v=${ver}`
  const outUrl = (p: number) => `/api/books/${d.id}/preview/output/pages/${p}?w=${zoom}&v=${d.output_pdf?.bytes || 0}`

  /** 连续滚动模式下跳到指定页：左右两栏分别滚到各自同页码位置（之后仍可各自手动滚动） */
  function scrollToPage(p: number) {
    const n = clamp(Number(p) || 1)
    setPage(n)
    setJump('')
    for (const [ref, max] of [[leftRef, sPages], [rightRef, oPages]] as const) {
      const box = ref.current
      if (!box) continue
      const target = Math.min(n, max)
      const el = box.querySelector<HTMLElement>(`[data-page="${target}"]`)
      if (el) box.scrollTo({ top: Math.max(0, el.offsetTop - 8), behavior: 'auto' })
    }
  }

  /** 滚动时更新当前看到的页码（用于工具栏显示） */
  function onColumnScroll(box: HTMLDivElement | null, setter: (n: number) => void) {
    if (!box) return
    const top = box.scrollTop + 80
    const nodes = box.querySelectorAll<HTMLElement>('[data-page]')
    let cur = 1
    for (const el of Array.from(nodes)) {
      if (el.offsetTop <= top) cur = Number(el.dataset.page) || cur
      else break
    }
    setter(cur)
  }

  const seg = (m: PreviewMode, label: string, icon: React.ReactNode) => (
    <button onClick={() => switchMode(m)}
      className={`inline-flex items-center gap-1.5 h-8 px-3 rounded-sm text-[13px] border transition-colors ${mode === m ? 'bg-primary text-white border-primary' : 'bg-white border-line text-ink-muted hover:bg-surface-2'}`}>
      {icon}{label}
    </button>
  )

  return (
    <div className="space-y-3">
      {/* 工具栏 */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="inline-flex items-center gap-1.5" role="tablist" aria-label="预览模式">
          {seg('paged', '逐页对比', <Columns2 size={14} />)}
          {seg('scroll', '连续滚动', <ScrollText size={14} />)}
        </div>
        {mode === 'paged' ? (
          <>
            <button className="btn-ghost btn-sm" onClick={() => setPage((p) => clamp(p - 1))} disabled={page <= 1}>‹ 上一页</button>
            <div className="flex items-center gap-1.5 text-[13px]">
              <input type="number" className="input w-[84px] text-center" value={page} min={1} max={maxPages} onChange={(e) => setPage(clamp(Number(e.target.value) || 1))} />
              <span className="text-ink-muted">/ {maxPages} 页</span>
            </div>
            <button className="btn-ghost btn-sm" onClick={() => setPage((p) => clamp(p + 1))} disabled={page >= maxPages}>下一页 ›</button>
          </>
        ) : (
          <>
            <span className="text-[13px] text-ink-muted">
              原书 <b className="text-ink tabular-nums">{curS}</b>/{sPages || '?'} 页 · 成品 <b className="text-ink tabular-nums">{curO}</b>/{oPages || '?'} 页
            </span>
            <div className="flex items-center gap-1.5 text-[13px]">
              <span className="text-ink-muted">跳到</span>
              <input type="number" className="input w-[76px] text-center h-8" min={1} max={maxPages} placeholder={String(curS)} value={jump}
                onChange={(e) => setJump(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && jump) scrollToPage(Number(jump)) }} />
              <button className="btn-ghost btn-sm" onClick={() => jump && scrollToPage(Number(jump))} disabled={!jump}>定位</button>
            </div>
          </>
        )}
        <div className="flex-1" />
        <label className="flex items-center gap-2 text-xs text-ink-muted">宽度
          <input type="range" min={360} max={900} step={20} value={zoom} onChange={(e) => setZoom(Number(e.target.value))} />
          <span className="font-mono w-10">{zoom}px</span>
        </label>
      </div>

      {mode === 'paged' ? (
        <>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <figure className="rounded-md border border-line overflow-hidden bg-surface-2/50">
              <figcaption className="px-3 h-9 flex items-center justify-between text-[13px] bg-white border-b border-line">
                <span className="font-medium">原书 · 第 {clamp(page)} 页</span>
                <span className="text-xs text-ink-muted">{sPages ? `共 ${sPages} 页` : '源文件缺失'} · {meta?.source?.page_pt ? `${meta.source.page_pt[0]}×${meta.source.page_pt[1]}pt` : ''}</span>
              </figcaption>
              <div className="p-3 flex justify-center min-h-[300px] items-start">
                {page > sPages ? <div className="text-sm text-ink-muted py-16">原书只有 {sPages} 页</div>
                  : errS ? <div className="text-sm text-ink-muted py-16">该页渲染失败或无源文件</div>
                    : <img src={srcUrl(clamp(page))} alt={`原书第 ${page} 页`} className="shadow-card border border-line max-w-full h-auto" onError={() => setErrS(true)} loading="lazy" />}
              </div>
            </figure>
            <figure className="rounded-md border border-line overflow-hidden bg-surface-2/50">
              <figcaption className="px-3 h-9 flex items-center justify-between text-[13px] bg-white border-b border-line">
                <span className="font-medium">成品 · 第 {clamp(page)} 页</span>
                <span className="text-xs text-ink-muted">{oPages ? `共 ${oPages} 页` : '尚未生成'} · {meta?.output?.page_pt ? `${meta.output.page_pt[0]}×${meta.output.page_pt[1]}pt` : ''}</span>
              </figcaption>
              <div className="p-3 flex justify-center min-h-[300px] items-start">
                {!oPages ? <div className="text-sm text-ink-muted py-16 text-center">还没有成品 PDF。<br />在「方案与流水线」里运行排版后会出现在这里。</div>
                  : page > oPages ? <div className="text-sm text-ink-muted py-16">成品只有 {oPages} 页（第 {page} 页超出范围）</div>
                    : errO ? <div className="text-sm text-ink-muted py-16">该页渲染失败（可能超出成品页数）</div>
                      : <img src={outUrl(clamp(page))} alt={`成品第 ${page} 页`} className="shadow-card border border-line max-w-full h-auto" onError={() => setErrO(true)} loading="lazy" />}
              </div>
            </figure>
          </div>
          <div className="text-xs text-ink-muted">逐页对比：左右两侧锁定同一页码；原书与成品总页数不同时，超出范围的页码会显示提示。缩略图服务端缓存为 WebP。</div>
        </>
      ) : (
        <>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <figure className="rounded-md border border-line overflow-hidden bg-surface-2/50">
              <figcaption className="px-3 h-9 flex items-center justify-between text-[13px] bg-white border-b border-line">
                <span className="font-medium flex items-center gap-1.5"><ScrollText size={14} className="text-primary" />原书 · 连续滚动（手动）</span>
                <span className="text-xs text-ink-muted">{sPages ? `共 ${sPages} 页` : '源文件缺失'} · 当前第 {curS} 页</span>
              </figcaption>
              <div ref={leftRef} data-pv-col="src" onScroll={(e) => onColumnScroll(e.currentTarget, (n) => { setCurS(n); setPage(n) })}
                className="relative overflow-y-auto p-3 space-y-3 bg-surface-2/30 h-[76vh] min-h-[420px]">
                {!sPages ? <div className="text-sm text-ink-muted py-16 text-center">源文件缺失</div>
                  : Array.from({ length: sPages }, (_, i) => i + 1).map((n) => pageBox(n, sRatio[0], sRatio[1], srcUrl(n), `原书第 ${n} 页`, curS))}
              </div>
            </figure>
            <figure className="rounded-md border border-line overflow-hidden bg-surface-2/50">
              <figcaption className="px-3 h-9 flex items-center justify-between text-[13px] bg-white border-b border-line">
                <span className="font-medium flex items-center gap-1.5"><ScrollText size={14} className="text-primary" />成品 · 连续滚动（手动）</span>
                <span className="text-xs text-ink-muted">{oPages ? `共 ${oPages} 页` : '尚未生成'} · 当前第 {curO} 页</span>
              </figcaption>
              <div ref={rightRef} data-pv-col="out" onScroll={(e) => onColumnScroll(e.currentTarget, setCurO)}
                className="relative overflow-y-auto p-3 space-y-3 bg-surface-2/30 h-[76vh] min-h-[420px]">
                {!oPages ? <div className="text-sm text-ink-muted py-16 text-center">还没有成品 PDF。<br />在「方案与流水线」里运行排版后会出现在这里。</div>
                  : Array.from({ length: oPages }, (_, i) => i + 1).map((n) => pageBox(n, oRatio[0], oRatio[1], outUrl(n), `成品第 ${n} 页`, curO))}
              </div>
            </figure>
          </div>
          <div className="text-xs text-ink-muted">连续滚动（手动）：左右两栏各自独立滚动，互不跟随；拖动栏内滚动条逐页向下看，或在工具栏输入页码点「定位」让两栏跳到同一页。每栏只加载当前页前后各 {NEAR} 页，滚到哪加载到哪，其余页面按等比例占位，大书滚动也不卡。</div>
        </>
      )}
    </div>
  )
}

// ============================================================ 质检

function QualityTab({ d, onRun, submitting }: { d: BD; onRun: (t: string, p?: any) => void; submitting: string | null }) {
  const [q, setQ] = useState<Quality | null>(null)
  const [loading, setLoading] = useState(false)
  const [showRaw, setShowRaw] = useState(false)
  const [levelFilter, setLevelFilter] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    api.get<Quality>(`/api/books/${d.id}/quality`).then(setQ).catch(() => setQ(null)).finally(() => setLoading(false))
  }, [d.id])
  useEffect(() => { load() }, [load, d.stage.quality, d.updated_at])

  if (!q?.available) return (
    <div className="text-center py-10 space-y-3">
      <ShieldCheck size={30} className="mx-auto text-ink-muted/50" />
      <div className="text-sm text-ink-muted">还没有质检报告。{d.stage.built ? '' : '先完成排版生成成品 PDF，再运行质检。'}</div>
      <button className="btn-primary btn-sm" onClick={() => onRun('quality')} disabled={!d.stage.built || submitting === 'quality'}>{submitting === 'quality' ? <Spinner size={13} /> : <ShieldCheck size={13} />}运行质检</button>
    </div>
  )
  const issues = q.issues.filter((i) => !levelFilter || i.level === levelFilter)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="red">错误 {q.summary.error}</Badge>
        <Badge tone="amber">警告 {q.summary.warn}</Badge>
        <Badge tone="blue">提示 {q.summary.info}</Badge>
        <div className="flex-1" />
        {q.checklist_available && <a className="btn-ghost btn-sm" href={`/api/books/${d.id}/files/checklist`} download><Download size={13} />抽检清单.md</a>}
        <a className="btn-ghost btn-sm" href={`/api/books/${d.id}/files/quality_md`} download><Download size={13} />quality-report.md</a>
        <button className="btn-ghost btn-sm" onClick={load} disabled={loading}>{loading ? <Spinner size={13} /> : <RefreshCw size={13} />}刷新</button>
        <button className="btn-primary btn-sm" onClick={() => onRun('quality')} disabled={!d.stage.built || submitting === 'quality' || !!d.active_job}>{submitting === 'quality' ? <Spinner size={13} /> : <RotateCw size={13} />}重新质检</button>
      </div>
      <div className="flex items-center gap-2">
        {['', 'error', 'warn', 'info'].map((lv) => (
          <button key={lv} onClick={() => setLevelFilter(lv)} className={`px-2.5 h-7 rounded-sm text-xs border ${levelFilter === lv ? 'bg-primary text-white border-primary' : 'bg-white border-line text-ink-muted hover:bg-surface-2'}`}>
            {lv === '' ? `全部 ${q.issues.length}` : lv === 'error' ? `错误 ${q.summary.error}` : lv === 'warn' ? `警告 ${q.summary.warn}` : `提示 ${q.summary.info}`}
          </button>
        ))}
        <div className="flex-1" />
        <button className="text-xs text-primary hover:underline" onClick={() => setShowRaw((s) => !s)}>{showRaw ? '收起原始报告' : '查看原始报告 Markdown'}</button>
      </div>
      {issues.length === 0 ? (
        <div className="rounded-md border border-success/30 bg-success-soft/50 px-4 py-3 text-sm text-success flex items-center gap-2"><CheckCircle2 size={16} />{q.issues.length === 0 ? '质检未发现问题。' : '当前筛选级别下没有问题。'}</div>
      ) : (
        <div className="overflow-auto border border-line rounded-md max-h-[420px]">
          <table className="w-full text-[13px]">
            <thead className="sticky top-0"><tr><th className="th">级别</th><th className="th">类型</th><th className="th">文件</th><th className="th">详情</th></tr></thead>
            <tbody>
              {issues.map((it, i) => (
                <tr key={i} className="hover:bg-surface-2/40">
                  <td className="td whitespace-nowrap"><Badge tone={it.level === 'error' ? 'red' : it.level === 'warn' ? 'amber' : 'blue'}>{it.level}</Badge></td>
                  <td className="td whitespace-nowrap">{it.type}</td>
                  <td className="td text-ink-muted max-w-[200px]"><div className="truncate" title={it.file || ''}>{it.file || '—'}</div></td>
                  <td className="td break-all">{it.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {showRaw && (
        <pre className="font-mono text-[12px] leading-5 bg-surface-2/60 border border-line rounded-md p-3 overflow-auto max-h-[420px] whitespace-pre-wrap break-words">{q.markdown}</pre>
      )}
    </div>
  )
}

// ============================================================ 文件

function FilesTab({ d, onReveal }: { d: BD; onReveal: (payload: { target?: string; path?: string }) => void }) {
  const [files, setFiles] = useState<BookFile[] | null>(null)
  const [md, setMd] = useState<{ name: string; chars: number; text: string } | null>(null)
  const [mdLoading, setMdLoading] = useState(false)
  const load = useCallback(() => { api.get<BookFile[]>(`/api/books/${d.id}/files`).then(setFiles).catch((e) => toast(e.message, 'error')) }, [d.id])
  useEffect(() => { load() }, [load, d.updated_at, d.output_pdf?.bytes, d.stage.quality])

  async function viewMd() {
    setMdLoading(true)
    try { setMd(await api.get(`/api/books/${d.id}/md`)) } catch (e: any) { toast(e.message, 'error') } finally { setMdLoading(false) }
  }
  const LABEL: Record<string, string> = {
    output_pdf: '成品 PDF', original_pdf: '原始 PDF', middle_json: '合并后的 middle_json', md: '整本 Markdown',
    quality_md: '质检报告 (Markdown)', checklist: '抽检清单',
  }
  return (
    <div className="space-y-4">
      {files === null ? <div className="text-sm text-ink-muted"><Spinner className="inline mr-2" />加载文件列表…</div> : files.length === 0 ? (
        <div className="text-sm text-ink-muted border border-dashed border-line rounded-sm p-6 text-center">还没有任何产物文件。</div>
      ) : (
        <div className="overflow-auto border border-line rounded-md">
          <table className="w-full text-[13px]">
            <thead><tr><th className="th">产物</th><th className="th">文件名</th><th className="th">具体位置</th><th className="th">大小</th><th className="th">生成时间</th><th className="th w-40">操作</th></tr></thead>
            <tbody>
              {files.map((f) => (
                <tr key={f.artifact} className="hover:bg-surface-2/40">
                  <td className="td font-medium"><span className="flex items-center gap-1.5"><FileText size={14} className="text-primary shrink-0" />{LABEL[f.artifact] || (f.artifact.startsWith('log:') ? '任务日志' : f.artifact)}</span></td>
                  <td className="td font-mono text-[12px] text-ink-muted break-all">{f.name}</td>
                  <td className="td max-w-[300px]">{f.abs ? <CopyPath text={f.abs} label={f.path || f.abs} /> : <span className="text-ink-soft">—</span>}</td>
                  <td className="td tabular-nums whitespace-nowrap">{fmtBytes(f.bytes)}</td>
                  <td className="td text-ink-muted whitespace-nowrap">{fmtTime(f.mtime)}</td>
                  <td className="td whitespace-nowrap">
                    <a className="btn-ghost btn-sm" href={f.url} download><Download size={13} />下载</a>
                    {f.artifact === 'md' && <button className="btn-ghost btn-sm ml-1.5" onClick={viewMd} disabled={mdLoading}>{mdLoading ? <Spinner size={13} /> : '查看'}</button>}
                    {f.abs && <button className="btn-icon ml-1 align-middle" title="在资源管理器中定位该文件" aria-label="在资源管理器中定位该文件" onClick={() => onReveal({ path: f.abs })}><FolderSearch size={14} /></button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="text-xs text-ink-muted leading-5">
        「具体位置」列显示文件相对项目根目录的位置，<b className="text-ink-muted">点一下路径即可复制绝对路径</b>，悬停可看完整路径，点右侧文件夹图标可在资源管理器中直接定位该文件。产物来自输出目录 <span className="font-mono">output\{d.slug}\</span>；「原始 PDF」即上传到 <span className="font-mono">input\{d.slug}\</span> 的源文件；任务日志位于 <span className="font-mono">logs\jobs\</span>。
      </div>
      <Modal open={!!md} onClose={() => setMd(null)} title={md ? `${md.name}（${fmtBytes(md.chars)}）` : ''} width={900}
        footer={<button className="btn-ghost" onClick={() => setMd(null)}>关闭</button>}>
        <pre className="font-mono text-[12px] leading-5 whitespace-pre-wrap break-words max-h-[60vh] overflow-auto">{md?.text}</pre>
      </Modal>
    </div>
  )
}
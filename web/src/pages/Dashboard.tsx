import { useCallback, useEffect, useState } from 'react'
import { stageLabelRunning } from '../logfmt'
import { Link, useNavigate } from 'react-router-dom'
import { BookOpen, Library, Cpu, HardDrive, CheckCircle2, XCircle, AlertTriangle, ArrowRight, Activity, RefreshCw, ShieldCheck, Clock3, UploadCloud } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api, fmtBytes, fmtTime, fmtDur, durSeconds, JOB_TYPE_LABEL, PHASE_LABEL } from '../api'
import { Badge, ProgressBar, Spinner, StatusBadge, useInterval } from '../components/ui'
import type { BookListItem, Job, PreflightCheck } from '../types'
import { NluBox } from '../components/NluBox'

function StatCard({ icon: Icon,
  label, tone, children, foot,
}: {
  icon: LucideIcon
  label: string
  tone: string
  children: React.ReactNode
  foot: React.ReactNode
}) {
  return (
    <div className="card card-hover p-4 relative overflow-hidden">
      <div className="flex items-start justify-between gap-2">
        <div className="text-[12.5px] font-medium text-ink-muted pt-1">{label}</div>
        <span className={`w-9 h-9 rounded-[10px] grid place-items-center ring-1 shrink-0 ${tone}`}><Icon size={17} /></span>
      </div>
      <div className="mt-1.5 flex items-baseline gap-1.5 flex-wrap">{children}</div>
      <div className="text-xs text-ink-muted mt-1.5 truncate">{foot}</div>
    </div>
  )
}

export default function Dashboard() {
  const [checks, setChecks] = useState<PreflightCheck[] | null>(null)
  const [pfLoading, setPfLoading] = useState(true)
  const [status, setStatus] = useState<any>(null)
  const [books, setBooks] = useState<BookListItem[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const nav = useNavigate()

  const loadPf = useCallback(() => {
    setPfLoading(true)
    api.get<{ checks: PreflightCheck[] }>('/api/system/preflight').then((r) => setChecks(r.checks)).catch(() => setChecks([])).finally(() => setPfLoading(false))
  }, [])
  const load = useCallback(() => {
    api.get('/api/system/status').then(setStatus).catch(() => {})
    api.get<BookListItem[]>('/api/books').then(setBooks).catch(() => {})
    api.get<Job[]>('/api/jobs?limit=8').then(setJobs).catch(() => {})
  }, [])
  useEffect(() => { loadPf(); load() }, [loadPf, load])
  useInterval(load, 4000)

  const builtCount = books.filter((b) => b.stage.built).length
  const failCount = (checks || []).filter((c) => c.status === 'fail').length
  const warnCount = (checks || []).filter((c) => c.status === 'warn').length

  const icon = (s: string) => s === 'ok' ? <CheckCircle2 size={15} className="text-success" /> : s === 'warn' ? <AlertTriangle size={15} className="text-warning" /> : <XCircle size={15} className="text-danger" />

  return (
    <div className="space-y-5 max-w-[1400px] mx-auto animate-fade-up">
      {/* 指标卡 */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <StatCard icon={Library} label="书库图书" tone="bg-sky-50 text-primary ring-sky-100"
          foot={<span>已出成品 <span className="text-success font-semibold">{builtCount}</span> 本</span>}>
          <span className="text-[30px] leading-none font-semibold tracking-tight tabular-nums">{books.length}</span>
          <span className="text-[13px] text-ink-muted">本</span>
        </StatCard>

        <StatCard icon={Activity} label="任务队列" tone="bg-violet-soft text-violet ring-violet/20"
          foot={status?.queue?.paused ? <span className="text-warning font-medium">队列已暂停</span> : status?.current ? `当前：${JOB_TYPE_LABEL[status.current.type] || status.current.type} ${stageLabelRunning(status.current.stage)}` : '队列空闲，可提交新任务'}>
          <span className="text-[30px] leading-none font-semibold tracking-tight tabular-nums">{status?.queue?.running ?? 0}</span>
          <span className="text-[13px] text-ink-muted">运行</span>
          <span className="text-ink-soft mx-0.5">/</span>
          <span className="text-[22px] leading-none font-semibold tracking-tight tabular-nums text-ink-muted">{status?.queue?.queued ?? 0}</span>
          <span className="text-[13px] text-ink-muted">排队</span>
        </StatCard>

        <StatCard icon={Cpu} label="GPU / CUDA" tone={status?.gpu?.ok ? 'bg-emerald-50 text-success ring-emerald-100' : 'bg-danger-soft text-danger ring-red-200/70'}
          foot={status?.gpu?.ok ? status.gpu.name : 'CUDA 不可用，无法运行解析'}>
          {status?.gpu?.ok
            ? <><span className="text-[30px] leading-none font-semibold tracking-tight tabular-nums">{status.gpu.total_gb}</span><span className="text-[13px] text-ink-muted">GB 显存</span></>
            : <span className="text-[24px] leading-none font-semibold text-danger">未就绪</span>}
        </StatCard>

        <StatCard icon={HardDrive} label="磁盘空间" tone="bg-amber-50 text-warning ring-amber-100"
          foot="E 盘 · 输入 / 输出 / 模型">
          <span className="text-[30px] leading-none font-semibold tracking-tight tabular-nums">{status?.disk_free_gb ?? '—'}</span>
          <span className="text-[13px] text-ink-muted">GB 可用</span>
        </StatCard>
      </div>

      <NluBox />

      <div className="grid grid-cols-1 xl:grid-cols-5 gap-5">
        {/* 环境自检 */}
        <div className="card xl:col-span-2">
          <div className="card-head">
            <div className="card-title">
              <ShieldCheck size={17} className="text-primary" />环境自检
              {!pfLoading && checks && (failCount > 0 ? <Badge tone="red">{failCount} 项未通过</Badge> : warnCount > 0 ? <Badge tone="amber">{warnCount} 项提醒</Badge> : <Badge tone="green">全部就绪</Badge>)}
            </div>
            <button className="btn-ghost btn-sm" onClick={loadPf} disabled={pfLoading}>{pfLoading ? <Spinner size={14} /> : <RefreshCw size={14} />}重新检测</button>
          </div>
          <div className="divide-y divide-line/60">
            {pfLoading && !checks && <div className="p-6 text-sm text-ink-muted flex items-center gap-2"><Spinner />正在检测 Python / MinerU / 模型 / Typst / pandoc / GPU…</div>}
            {(checks || []).map((c) => (
              <div key={c.id} className="px-4 py-2.5 flex items-start gap-2.5 hover:bg-surface-2/40 transition-colors">
                <span className="mt-0.5 shrink-0">{icon(c.status)}</span>
                <div className="min-w-0 flex-1">
                  <div className="text-[13.5px] font-medium">{c.name}</div>
                  <div className="text-xs text-ink-muted break-all leading-5">{c.detail}</div>
                  {c.status !== 'ok' && c.fix_hint && <div className="text-xs text-warning mt-0.5">修复：{c.fix_hint}</div>}
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* 最近任务 */}
        <div className="card xl:col-span-3 flex flex-col">
          <div className="card-head">
            <div className="card-title"><Clock3 size={17} className="text-primary" />最近任务</div>
            <Link to="/queue" className="text-xs text-primary font-medium hover:underline inline-flex items-center gap-0.5">任务队列 <ArrowRight size={12} /></Link>
          </div>
          <div className="overflow-auto">
            <table className="w-full text-[13px]">
              <thead><tr><th className="th w-[104px]">任务</th><th className="th">图书</th><th className="th w-[92px]">状态</th><th className="th w-[26%] min-w-[150px]">进度</th><th className="th w-[104px]">耗时</th></tr></thead>
              <tbody>
                {jobs.length === 0 && <tr><td colSpan={5} className="td text-center text-ink-muted py-10 border-b-0">还没有任务。点击右上角「上传图书」开始第一本书。</td></tr>}
                {jobs.map((j) => {
                  const bk = books.find((b) => b.id === j.book_id)
                  const dur = j.finished_at ? durSeconds(j.started_at, j.finished_at) : null
                  const showBar = j.progress != null && (j.status === 'running' || j.status === 'succeeded' || j.status === 'interrupted' || j.status === 'canceled')
                  const title = bk?.title || j.book_id
                  return (
                    <tr key={j.id} className="trow cursor-pointer" onClick={() => nav(`/books/${j.book_id}`)}>
                      <td className="td whitespace-nowrap"><span className="font-medium">{JOB_TYPE_LABEL[j.type] || j.type}</span></td>
                      <td className="td max-w-0 w-[30%]"><div className="truncate" title={title}>{title}</div></td>
                      <td className="td whitespace-nowrap"><StatusBadge status={j.status} /></td>
                      <td className="td">
                        {showBar ? (
                          <div className="flex items-center gap-2 min-w-[110px]">
                            <ProgressBar value={(j.progress ?? 0) * 100} tone={j.status === 'succeeded' ? 'green' : j.status === 'interrupted' || j.status === 'canceled' ? 'gray' : 'primary'} className="flex-1 !h-1.5" />
                            <span className="font-mono text-[11px] text-ink-muted w-9 text-right tabular-nums">{Math.round((j.progress ?? 0) * 100)}%</span>
                          </div>
                        ) : j.status === 'failed' ? <span className="text-danger text-xs truncate block max-w-[220px]" title={j.error || ''}>{j.error || '失败'}</span> : <span className="text-ink-muted text-xs whitespace-nowrap">{stageLabelRunning(j.stage) || '等待中'}</span>}
                      </td>
                      <td className="td text-ink-muted whitespace-nowrap tabular-nums" title={dur == null && j.started_at ? '任务被中断，没有正常结束时间' : undefined}>{dur != null ? fmtDur(dur) : (j.started_at ? '未完成' : fmtTime(j.created_at))}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* 书库 */}
      <div className="card">
        <div className="card-head">
          <div className="card-title"><BookOpen size={17} className="text-primary" />书库</div>
          <Link to="/books" className="text-xs text-primary font-medium hover:underline inline-flex items-center gap-0.5">全部图书 <ArrowRight size={12} /></Link>
        </div>
        {books.length === 0 ? (
          <div className="p-6 sm:p-8">
            <div className="rounded-lg border border-dashed border-line bg-gradient-to-b from-surface-2/50 to-white px-6 py-9 text-center">
              <span className="mx-auto w-12 h-12 rounded-[14px] bg-primary-soft text-primary grid place-items-center"><UploadCloud size={22} /></span>
              <div className="mt-3 text-[14.5px] font-semibold text-ink">书库还是空的</div>
              <div className="mt-1 text-[13px] text-ink-muted">点击右上角「上传图书」添加单本书（支持 PDF、Word、Markdown，或多张图片 / 多个 Markdown 合并成一本），或用「导入文件夹」批量导入整个文件夹（可自动排队、自动回写）。</div>
            </div>
          </div>
        ) : (
          <div className="overflow-auto">
            <table className="w-full text-[13px]">
              <thead><tr><th className="th">书名</th><th className="th w-[72px]">页数</th><th className="th w-[100px]">大小</th><th className="th w-[120px]">阶段</th><th className="th w-[100px]">方案</th><th className="th w-[160px]">成品</th></tr></thead>
              <tbody>
                {books.slice(0, 6).map((b) => (
                  <tr key={b.id} className="trow cursor-pointer" onClick={() => nav(`/books/${b.id}`)}>
                    <td className="td font-medium max-w-0"><div className="truncate" title={b.title}>{b.title}</div></td>
                    <td className="td tabular-nums whitespace-nowrap">{b.pages ?? '—'}</td>
                    <td className="td tabular-nums text-ink-muted whitespace-nowrap">{fmtBytes(b.size_bytes)}</td>
                    <td className="td whitespace-nowrap"><Badge tone={b.phase === 'built' ? 'green' : b.phase === 'running' ? 'blue' : 'gray'}>{b.active_job ? '运行中' : PHASE_LABEL[b.phase]}</Badge></td>
                    <td className="td text-ink-muted whitespace-nowrap">{b.layout ? (b.layout === 'preserve' ? '保真版式' : '重排流式') : '—'}</td>
                    <td className="td text-ink-muted whitespace-nowrap">{b.output_pdf ? `${b.output_pdf.pages} 页 · ${fmtBytes(b.output_pdf.bytes)}` : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
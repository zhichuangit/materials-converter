import { Fragment, useCallback, useEffect, useState } from 'react'
import { stageLabelRunning } from '../logfmt'
import { Link } from 'react-router-dom'
import {
  ListOrdered, Play, Pause, Trash2, ArrowUp, ArrowDown, ArrowUpToLine, ArrowDownToLine,
  XCircle, RotateCw, Clock, Activity, CheckCircle2, Layers, ChevronDown, ChevronRight,
} from 'lucide-react'
import { api, fmtDur, fmtTime, durSeconds, JOB_TYPE_LABEL } from '../api'
import { Badge, CopyPath, ProgressBar, Spinner, StatusBadge, toast, useConfirm, useInterval } from '../components/ui'
import type { BatchInfo, QueueData } from '../types'

function paramSummary(p: Record<string, any> | undefined): string {
  if (!p) return '—'
  const parts: string[] = []
  if (p.layout) parts.push(p.layout === 'reflow' ? 'reflow' : 'preserve')
  if (p.tier) parts.push(String(p.tier))
  if (p.ocr_mode) parts.push(String(p.ocr_mode))
  if (p.chunk_pages != null) parts.push(`chunk ${p.chunk_pages}`)
  if (p.recipe?.name) parts.push(`配方 ${p.recipe.name}`)
  return parts.length ? parts.join(' · ') : '默认'
}


export default function Queue() {
  const [data, setData] = useState<QueueData | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [diagOpen, setDiagOpen] = useState<string>('')
  const [openBatch, setOpenBatch] = useState<Record<string, boolean>>({})
  const { confirm, node } = useConfirm()

  const load = useCallback(() => {
    api.get<QueueData>('/api/queue').then((d) => { setData(d); setErr('') }).catch((e) => setErr(e.message))
  }, [])
  useEffect(() => { load() }, [load])
  useInterval(load, 2000)

  async function togglePause() {
    if (!data) return
    setBusy('pause')
    try {
      const r = await api.post<{ paused: boolean }>('/api/queue/pause', { paused: !data.paused })
      toast(r.paused ? '队列已暂停：正在运行的任务不受影响，排队中的任务会等恢复后再执行' : '队列已恢复', 'info')
      load()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
  }

  function clearQueued() {
    if (!data || data.queued.length === 0) return
    confirm('清空排队', `确定把排队中的 ${data.queued.length} 个任务全部取消吗？正在运行的任务不受影响。`, async () => {
      setBusy('clear')
      try {
        const r = await api.post<{ cleared: number }>('/api/queue/clear')
        toast(`已清除 ${r.cleared} 个排队任务`, 'success'); load()
      } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
    })
  }

  async function move(id: string, direction: 'top' | 'up' | 'down' | 'bottom') {
    setBusy(`${id}:${direction}`)
    try {
      const q = await api.post<QueueData>(`/api/jobs/${id}/move`, { direction })
      setData(q)
    } catch (e: any) { toast(e.message, 'error'); load() } finally { setBusy(null) }
  }

  async function cancelJob(id: string) {
    setBusy(`cancel:${id}`)
    try { await api.post(`/api/jobs/${id}/cancel`); toast('已取消', 'info'); load() } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
  }

  async function retryJob(id: string) {
    setBusy(`retry:${id}`)
    try { await api.post(`/api/jobs/${id}/retry`); toast('已重新提交到队列', 'success'); load() } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
  }

  async function cancelBatch(b: BatchInfo) {
    const n = (b.counts.queued || 0) + (b.counts.running || 0)
    confirm('取消整批', `取消「${b.name}」中还在排队/运行的 ${n} 个任务？已成功的不受影响。`, async () => {
      setBusy(`bcancel:${b.id}`)
      try { const r = await api.post<{ canceled: number }>(`/api/batches/${b.id}/cancel`); toast(`已取消 ${r.canceled} 个任务`, 'info'); load() }
      catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
    })
  }

  async function retryBatch(b: BatchInfo) {
    setBusy(`bretry:${b.id}`)
    try {
      const r = await api.post<{ submitted: { title: string }[]; skipped: { title: string | null; reason: string }[] }>(`/api/batches/${b.id}/retry-failed`)
      if (r.skipped.length === 0) toast(`已按原快照重新提交 ${r.submitted.length} 个未完成任务`, 'success')
      else toast(`重新提交 ${r.submitted.length} 个；跳过 ${r.skipped.length} 个（${r.skipped[0]?.reason || ''}）`, 'warn')
      load()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
  }

  function deleteJob(j: { id: string; type: string }) {
    confirm('删除任务记录', `确定删除这条「${JOB_TYPE_LABEL[j.type] || j.type}」任务记录吗？\n会同时删除它的日志文件；不会影响书库、成品 PDF 和已解析的产物。`, async () => {
      setBusy(`del:${j.id}`)
      try { await api.del(`/api/jobs/${j.id}`); toast('任务记录已删除', 'success'); load() } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
    })
  }

  function clearHistory() {
    if (!data || data.recent.length === 0) return
    confirm('清空历史任务', `确定删除全部 ${data.recent.length} 条已结束的任务记录吗？\n会同时删除这些任务的日志文件；不影响书库、成品 PDF 和已解析的产物。`, async () => {
      setBusy('history')
      try {
        const r = await api.post<{ deleted: number }>('/api/queue/history/clear')
        toast(`已清空 ${r.deleted} 条历史任务`, 'success'); load()
      } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
    })
  }

  if (err && !data) return <div className="max-w-[800px] mx-auto card p-8 text-center text-danger">{err}</div>
  if (!data) return <div className="p-12 text-center text-ink-muted"><Spinner className="inline mr-2" />加载队列…</div>

  const run = data.running
  const runDur = run ? durSeconds(run.started_at, null) : null

  return (
    <div className="max-w-[1300px] mx-auto space-y-4">
      {/* 队列状态条 */}
      <div className="card px-5 py-3.5 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2 text-[15px] font-semibold">
          <ListOrdered size={18} className="text-primary" />任务队列
          {data.paused ? <Badge tone="amber">已暂停</Badge> : run ? <Badge tone="blue"><Activity size={11} />运行中</Badge> : <Badge tone="green">空闲</Badge>}
        </div>
        <div className="text-[12.5px] text-ink-muted">
          单并发（GPU 互斥）· 运行 {run ? 1 : 0} · 排队 {data.queued.length}
        </div>
        <div className="flex-1" />
        <button className={data.paused ? 'btn-primary btn-sm' : 'btn-ghost btn-sm'} onClick={togglePause} disabled={busy === 'pause'}>
          {busy === 'pause' ? <Spinner size={13} /> : data.paused ? <Play size={14} /> : <Pause size={14} />}
          {data.paused ? '恢复队列' : '暂停队列'}
        </button>
        <button className="btn-danger btn-sm" onClick={clearQueued} disabled={data.queued.length === 0 || busy === 'clear'}>
          {busy === 'clear' ? <Spinner size={13} /> : <Trash2 size={14} />}清空排队
        </button>
      </div>

      {/* 运行中 */}
      <div className="card">
        <div className="px-4 h-11 flex items-center gap-2 border-b border-line font-semibold text-[14px]">
          <Activity size={15} className="text-primary" />正在运行
        </div>
        {!run ? (
          <div className="px-4 py-6 text-sm text-ink-muted">
            {data.paused ? '队列已暂停，恢复后才会取下一个任务。' : data.queued.length > 0 ? '即将开始下一个排队任务…' : '当前没有运行中的任务。在书库勾选多本书可以批量排队，或在图书详情页发起流水线。'}
          </div>
        ) : (
          <div className="p-4">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <Link to={`/books/${run.book_id}`} className="font-semibold text-[15px] text-primary hover:underline">{run.book?.title || run.book_id}</Link>
              <Badge tone="blue">{JOB_TYPE_LABEL[run.type] || run.type}</Badge>
              <span className="text-[13px] text-ink-muted">阶段：{stageLabelRunning(run.stage) || '准备中'}</span>
              {run.eta_seconds != null && <span className="text-[13px] text-ink-muted inline-flex items-center gap-1"><Clock size={13} />预计剩余 {fmtDur(run.eta_seconds)}</span>}
              <span className="text-[13px] text-ink-muted">已运行 {fmtDur(runDur)}</span>
              <div className="flex-1" />
              <span className="font-mono text-sm font-semibold text-primary tabular-nums">{Math.round((run.progress ?? 0) * 100)}%</span>
              <button className="btn-danger btn-sm" onClick={() => cancelJob(run.id)} disabled={busy === `cancel:${run.id}`}>
                {busy === `cancel:${run.id}` ? <Spinner size={13} /> : <XCircle size={14} />}取消
              </button>
            </div>
            <ProgressBar value={(run.progress ?? 0) * 100} className="mt-3" />
            <div className="mt-1.5 text-xs text-ink-muted">任务 {run.id} · 开始于 {fmtTime(run.started_at)}</div>
          </div>
        )}
      </div>

      {/* 排队中 */}
      <div className="card">
        <div className="px-4 h-11 flex items-center justify-between border-b border-line">
          <div className="font-semibold text-[14px] flex items-center gap-2"><Clock size={15} className="text-primary" />排队中 <span className="text-ink-muted font-normal text-[12.5px]">按顺序执行，可调整先后</span></div>
          {data.paused && <span className="text-xs text-warning">队列暂停中 — 恢复后才开始执行</span>}
        </div>
        <div className="overflow-auto">
          <table className="w-full text-[13px]">
            <thead>
              <tr>
                <th className="th w-14">顺序</th><th className="th">图书</th><th className="th">任务</th><th className="th">参数</th>
                <th className="th">入队时间</th><th className="th w-[210px]">调整 / 操作</th>
              </tr>
            </thead>
            <tbody>
              {data.queued.length === 0 && (
                <tr><td colSpan={6} className="td py-8 text-center text-ink-muted">没有排队的任务。到「书库」勾选多本书，点「批量排队」可以把它们依次加入队列。</td></tr>
              )}
              {data.queued.map((j, i) => {
                const prev = i > 0 ? data.queued[i - 1] : null
                const showHead = !!j.batch_id && (!prev || prev.batch_id !== j.batch_id)
                const bb = showHead ? (data.batches || []).find((x) => x.id === j.batch_id) : null
                const inBatch = showHead ? data.queued.filter((x) => x.batch_id === j.batch_id).length : 0
                const doneCnt = bb ? (bb.counts.succeeded || 0) + (bb.counts.failed || 0) + (bb.counts.canceled || 0) + (bb.counts.interrupted || 0) : 0
                return (
                <Fragment key={j.id}>
                  {showHead && (
                    <tr className="bg-primary-soft/40">
                      <td colSpan={6} className="td py-2">
                        <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
                          <Layers size={14} className="text-primary" />
                          <span className="font-semibold">{bb?.name || '批次任务'}</span>
                          <Badge tone="gray">配方 {bb?.recipe_name || j.params?.recipe?.name || '各书自身方案'}{bb?.recipe_version ? ` v${bb.recipe_version}` : ''}</Badge>
                          <span className="text-ink-muted">本批排队 {inBatch} 个{bb ? ` · 已完成 ${doneCnt}/${bb.total}` : ''}</span>
                          <div className="flex-1" />
                          {bb && (
                            <button className="btn-ghost btn-sm text-danger hover:bg-danger-soft" onClick={() => cancelBatch(bb)} disabled={busy === `bcancel:${bb.id}`}>
                              {busy === `bcancel:${bb.id}` ? <Spinner size={13} /> : <XCircle size={13} />}整批取消
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  )}
                <tr className="hover:bg-surface-2/40">
                  <td className="td"><span className="inline-grid place-items-center w-6 h-6 rounded-full bg-primary-soft text-primary font-semibold text-[12px]">{j.index ?? i + 1}</span></td>
                  <td className="td max-w-[280px]"><Link to={`/books/${j.book_id}`} className="font-medium hover:text-primary truncate block" title={j.book?.title}>{j.book?.title || j.book_id}</Link></td>
                  <td className="td whitespace-nowrap"><Badge tone="blue">{JOB_TYPE_LABEL[j.type] || j.type}</Badge>{j.batch_id && <Badge tone="violet" className="ml-1">批次</Badge>}</td>
                  <td className="td text-ink-muted whitespace-nowrap text-xs">{paramSummary(j.params)}</td>
                  <td className="td text-ink-muted whitespace-nowrap">{fmtTime(j.created_at)}</td>
                  <td className="td whitespace-nowrap">
                    <div className="inline-flex items-center gap-0.5">
                      <button className="p-1.5 rounded-sm text-ink-muted hover:text-primary hover:bg-surface-2 disabled:opacity-30" title="置顶" disabled={i === 0 || !!busy} onClick={() => move(j.id, 'top')}><ArrowUpToLine size={15} /></button>
                      <button className="p-1.5 rounded-sm text-ink-muted hover:text-primary hover:bg-surface-2 disabled:opacity-30" title="上移" disabled={i === 0 || !!busy} onClick={() => move(j.id, 'up')}><ArrowUp size={15} /></button>
                      <button className="p-1.5 rounded-sm text-ink-muted hover:text-primary hover:bg-surface-2 disabled:opacity-30" title="下移" disabled={i === data.queued.length - 1 || !!busy} onClick={() => move(j.id, 'down')}><ArrowDown size={15} /></button>
                      <button className="p-1.5 rounded-sm text-ink-muted hover:text-primary hover:bg-surface-2 disabled:opacity-30" title="置底" disabled={i === data.queued.length - 1 || !!busy} onClick={() => move(j.id, 'bottom')}><ArrowDownToLine size={15} /></button>
                      <span className="w-px h-4 bg-line mx-1" />
                      <button className="p-1.5 rounded-sm text-ink-muted hover:text-danger hover:bg-danger-soft" title="取消" disabled={!!busy} onClick={() => cancelJob(j.id)}><XCircle size={15} /></button>
                    </div>
                  </td>
                </tr>
                </Fragment>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* 批次（docs/14） */}
      {(data.batches || []).length > 0 && (
        <div className="card">
          <div className="px-4 h-11 flex items-center justify-between border-b border-line">
            <div className="font-semibold text-[14px] flex items-center gap-2"><Layers size={15} className="text-primary" />批次 <span className="text-ink-muted font-normal text-[12.5px]">一次批量入队 = 一个批次；入队时已存配置快照，可按批取消或重试未完成项</span></div>
          </div>
          <div className="divide-y divide-line/70">
            {(data.batches || []).map((b) => {
              const c = b.counts || {}
              const done = (c.succeeded || 0) + (c.failed || 0) + (c.canceled || 0) + (c.interrupted || 0)
              const active = (c.queued || 0) + (c.running || 0)
              const bad = (c.failed || 0) + (c.canceled || 0) + (c.interrupted || 0)
              const open = openBatch[b.id] ?? active > 0
              return (
                <div key={b.id} className="px-4 py-2.5">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                    <button className="p-0.5 rounded text-ink-muted hover:text-primary hover:bg-surface-2" onClick={() => setOpenBatch((o) => ({ ...o, [b.id]: !open }))} title={open ? '收起明细' : '展开明细'} aria-label="展开/收起批次">
                      {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                    </button>
                    <span className="font-semibold text-[13.5px]">{b.name}</span>
                    <Badge tone="gray">配方 {b.recipe_name || '各书自身方案'}{b.recipe_version ? ` v${b.recipe_version}` : ''}</Badge>
                    <span className="text-[12px] text-ink-muted tabular-nums">进度 {done}/{b.total}</span>
                    {c.running ? <Badge tone="blue">{c.running} 运行中</Badge> : null}
                    {c.queued ? <Badge tone="amber">{c.queued} 排队</Badge> : null}
                    {c.succeeded ? <Badge tone="green">{c.succeeded} 成功</Badge> : null}
                    {c.failed ? <Badge tone="red">{c.failed} 失败</Badge> : null}
                    {(c.canceled || c.interrupted) ? <Badge tone="gray">{(c.canceled || 0) + (c.interrupted || 0)} 未完成</Badge> : null}
                    <span className="text-[11.5px] text-ink-muted">{fmtTime(b.created_at)}</span>
                    <div className="flex-1" />
                    {active > 0 && (
                      <button className="btn-ghost btn-sm text-danger hover:bg-danger-soft" onClick={() => cancelBatch(b)} disabled={busy === `bcancel:${b.id}`}>
                        {busy === `bcancel:${b.id}` ? <Spinner size={13} /> : <XCircle size={13} />}取消整批
                      </button>
                    )}
                    {bad > 0 && active < b.total && (
                      <button className="btn-ghost btn-sm" onClick={() => retryBatch(b)} disabled={busy === `bretry:${b.id}`} title="用同一份配置快照重新提交失败 / 取消 / 被中断的任务">
                        {busy === `bretry:${b.id}` ? <Spinner size={13} /> : <RotateCw size={13} />}重试未完成（{bad}）
                      </button>
                    )}
                  </div>
                  {open && (
                    <div className="mt-2 ml-6 rounded-sm border border-line/80 overflow-hidden">
                      {b.jobs.map((j) => (
                        <div key={j.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5 text-[12.5px] border-b border-line/60 last:border-b-0 odd:bg-surface-2/20">
                          <Link to={`/books/${j.book_id}`} className="font-medium hover:text-primary truncate max-w-[260px]" title={j.book?.title}>{j.book?.title || j.book_id}</Link>
                          <span className="text-ink-muted">{JOB_TYPE_LABEL[j.type] || j.type}</span>
                          <StatusBadge status={j.status} />
                          {j.status === 'running' && <span className="text-primary tabular-nums">{Math.round((j.progress ?? 0) * 100)}% · {stageLabelRunning(j.stage) || '运行中'}</span>}
                          {j.status === 'queued' && <span className="text-ink-muted">等待前面的任务完成</span>}
                          {j.error && (j.status === 'failed' || j.status === 'interrupted') && <span className="text-danger truncate max-w-[420px]" title={j.error}>{j.error}</span>}
                          <div className="flex-1" />
                          {j.log_abs && <CopyPath text={j.log_abs} label="日志" />}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* 最近结束 */}
      <div className="card">
        <div className="px-4 h-11 flex items-center justify-between gap-2 border-b border-line">
          <div className="font-semibold text-[14px] flex items-center gap-2"><CheckCircle2 size={15} className="text-primary" />最近结束</div>
          {data.recent.length > 0 && (
            <button className="btn-ghost btn-sm" onClick={clearHistory} disabled={busy === 'history'} title="删除全部已结束的任务记录及其日志（不影响成品）">
              {busy === 'history' ? <Spinner size={13} /> : <Trash2 size={13} />}清空历史
            </button>
          )}
        </div>
        <div className="overflow-auto">
          <table className="w-full text-[13px]">
            <thead><tr><th className="th">图书</th><th className="th">任务</th><th className="th">结果</th><th className="th">耗时</th><th className="th">结束时间</th><th className="th">说明</th><th className="th w-[124px]"></th></tr></thead>
            <tbody>
              {data.recent.length === 0 && <tr><td colSpan={7} className="td py-8 text-center text-ink-muted">还没有执行过的任务。</td></tr>}
              {data.recent.map((j) => (
                <tr key={j.id} className="hover:bg-surface-2/40">
                  <td className="td max-w-0 w-[22%]"><Link to={`/books/${j.book_id}`} className="hover:text-primary truncate block" title={j.book?.title}>{j.book?.title || j.book_id}</Link></td>
                  <td className="td whitespace-nowrap">{JOB_TYPE_LABEL[j.type] || j.type}</td>
                  <td className="td whitespace-nowrap"><StatusBadge status={j.status} /></td>
                  <td className="td text-ink-muted whitespace-nowrap tabular-nums" title={j.started_at && !j.finished_at ? '任务未正常结束（被中断），没有结束时间' : undefined}>{j.finished_at ? fmtDur(durSeconds(j.started_at, j.finished_at)) : '未完成'}</td>
                  <td className="td text-ink-muted whitespace-nowrap">{fmtTime(j.finished_at || j.created_at)}</td>
                  <td className="td text-ink-muted text-xs max-w-[280px]">
                    <div className="truncate" title={j.error || ''}>{j.status === 'failed' || j.status === 'interrupted' || j.status === 'canceled' ? (j.error || '') : (j.params && Object.keys(j.params).length ? paramSummary(j.params) : '')}</div>
                    {j.status === 'failed' && j.ai_diag && (diagOpen === j.id
                      ? <div className="mt-1 rounded-sm bg-primary-soft/60 border border-primary/20 px-2 py-1.5 text-[12px] leading-5 text-ink whitespace-normal">
                          <div className="font-medium text-primary">AI 诊断：{j.ai_diag.summary}</div>
                          {j.ai_diag.cause && <div><span className="text-ink-muted">根因：</span>{j.ai_diag.cause}</div>}
                          {j.ai_diag.suggestion && <div><span className="text-ink-muted">建议：</span>{j.ai_diag.suggestion}</div>}
                          <button className="text-ink-muted hover:text-primary mt-0.5" onClick={() => setDiagOpen('')}>收起</button>
                        </div>
                      : <button className="mt-1 text-left text-[12px] text-primary hover:underline whitespace-normal" onClick={() => setDiagOpen(j.id)} title="展开 AI 失败诊断">AI 诊断：{j.ai_diag.summary}</button>)}
                    {j.log_abs && <CopyPath text={j.log_abs} label={`日志 ${j.log_rel || j.log_abs}`} className="mt-0.5" />}
                  </td>
                  <td className="td whitespace-nowrap">
                    <div className="inline-flex items-center gap-1">
                      {(j.status === 'failed' || j.status === 'canceled' || j.status === 'interrupted') && (
                        <button className="btn-ghost btn-sm" onClick={() => retryJob(j.id)} disabled={busy === `retry:${j.id}`} title="重新提交到队列">
                          {busy === `retry:${j.id}` ? <Spinner size={13} /> : <RotateCw size={13} />}重试
                        </button>
                      )}
                      <button className="btn-icon hover:!text-danger hover:!bg-danger-soft" onClick={() => deleteJob(j)} disabled={busy === `del:${j.id}`} title="删除任务记录（同时删除日志文件）" aria-label="删除任务记录">
                        {busy === `del:${j.id}` ? <Spinner size={13} /> : <Trash2 size={15} />}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      {node}
    </div>
  )
}
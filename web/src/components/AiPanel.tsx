import { useEffect, useMemo, useState } from 'react'
import {
  Sparkles, Play, Trash2, RefreshCw, MessageSquareText, ListTree, Tags, FileWarning, Bot, Send, Search, CheckCircle2, AlertTriangle, XCircle, Save, RotateCw, ArrowRight,
} from 'lucide-react'
import { api, fmtTime, JOB_TYPE_LABEL } from '../api'
import { Badge, Spinner, toast } from '../components/ui'
import type {
  AiArtifacts, BookDetail as BD, CleanItem, CleanPatch, FormulaData, Job, JoinPatch, MetaData, QaReviewData, VisionData,
} from '../types'

type AiTask = 'clean' | 'join' | 'review' | 'vision' | 'meta' | 'summary' | 'formula' | 'index'

const VERDICT: Record<string, { l: string; tone: 'green' | 'amber' | 'red' }> = {
  pass: { l: '通过', tone: 'green' },
  review: { l: '需人工复核', tone: 'amber' },
  fail: { l: '不通过', tone: 'red' },
}

/** 运行一个 ai_* 任务并轮询到结束；成功返回 true */
async function runAiTask(bookId: string, task: AiTask, params: Record<string, any>, onProgress?: (j: Job) => void): Promise<Job | null> {
  const j = await api.post<Job>(`/api/books/${bookId}/ai/${task}`, params)
  let cur = j
  const t0 = Date.now()
  while ((cur.status === 'queued' || cur.status === 'running') && Date.now() - t0 < 10 * 60 * 1000) {
    onProgress?.(cur)
    await new Promise((r) => setTimeout(r, 1200))
    cur = await api.get<Job>(`/api/jobs/${j.id}`)
  }
  onProgress?.(cur)
  return cur
}

function Section({ icon, title, hint, children, right }: { icon: React.ReactNode; title: string; hint?: string; children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div className="border border-line rounded-md overflow-hidden">
      <div className="px-3.5 py-2.5 bg-surface-2/50 border-b border-line flex flex-wrap items-center gap-2">
        <span className="text-primary">{icon}</span>
        <span className="text-[13.5px] font-semibold">{title}</span>
        {hint && <span className="text-[11.5px] text-ink-muted">{hint}</span>}
        <div className="ml-auto flex flex-wrap items-center gap-1.5">{right}</div>
      </div>
      <div className="p-3.5 space-y-3">{children}</div>
    </div>
  )
}

const EMPTY_HINT = '还没有结果。点击右侧按钮运行；功能开关在「系统设置 → AI 功能开关」中管理。'

// ============================================================ 主面板

export function AiTab({ d, onReload, onRun, submitting }: {
  d: BD; onReload: () => void; onRun: (t: string, p?: any) => void; submitting: string | null
}) {
  const art: AiArtifacts = d.ai_artifacts || {}
  const [busy, setBusy] = useState<string | null>(null)
  const [stage, setStage] = useState('')
  const disabled = !!d.ai_disabled

  async function run(task: AiTask, params: Record<string, any> = {}, label?: string) {
    setBusy(task); setStage('提交中…')
    try {
      const cur = await runAiTask(d.id, task, params, (j) => {
        const p = j.progress != null ? ` ${Math.round((j.progress || 0) * 100)}%` : ''
        setStage(`${j.status === 'queued' ? '排队中' : '运行中'}${p}`)
      })
      if (!cur) return
      if (cur.status === 'succeeded') { toast(`${label || JOB_TYPE_LABEL[cur.type] || 'AI 任务'}完成`, 'success'); onReload() }
      else toast(`${label || 'AI 任务'}未完成：${cur.error || cur.status}`, 'error')
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null); setStage('') }
  }

  async function discard(kind: 'clean' | 'join') {
    if (!window.confirm(`确定丢弃这份${kind === 'clean' ? '清洗' : '断段合并'}补丁？重排时将不再应用。`)) return
    try { await api.del(`/api/books/${d.id}/ai/patch/${kind}`); toast('补丁已丢弃', 'success'); onReload() } catch (e: any) { toast(e.message, 'error') }
  }

  const running = (k: string) => busy === k

  return (
    <div className="space-y-4">
      {disabled && (
        <div className="rounded-md border border-warning/30 bg-warning-soft px-3.5 py-2.5 text-[13px] text-warning flex items-center gap-2">
          <AlertTriangle size={15} />本书已停用 AI 辅助：所有 AI 任务（含自动钩子）都会被拒绝。可在页面顶部点击「启用本书 AI」恢复。
        </div>
      )}

      {/* AI-03 / AI-08 行级补丁 */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <CleanPanel d={d} patch={art.clean || null} busy={running('clean') || running('apply')} stage={stage} disabled={disabled || !!d.active_job}
          onRun={() => run('clean', {}, '可疑行清洗')} onDiscard={() => discard('clean')}
          onApply={() => onRun('build', { ai_patch: true })} applying={submitting === 'build'} />
        <JoinPanel d={d} patch={art.join || null} busy={running('join')} stage={stage} disabled={disabled || !!d.active_job}
          onRun={() => run('join', {}, '断段合并')} />
      </div>

      {/* AI-04 质检解读 */}
      <ReviewPanel d={d} data={art.review || null} busy={running('review')} stage={stage} disabled={disabled || !!d.active_job}
        onRun={() => run('review', {}, '质检解读')} />

      {/* AI-05 版面视觉审查 */}
      <VisionPanel d={d} data={art.vision || null} busy={running('vision')} stage={stage} disabled={disabled || !!d.active_job}
        onRun={() => run('vision', {}, '版面视觉审查')} />

      {/* AI-07 元数据与章节目录 */}
      <MetaPanel d={d} data={art.toc || null} busy={running('meta')} stage={stage} disabled={disabled || !!d.active_job}
        onRun={() => run('meta', {}, '元数据与目录抽取')} onReload={onReload} />

      {/* AI-11 摘要与标签 */}
      <SummaryPanel d={d} busy={running('summary')} stage={stage} disabled={disabled || !!d.active_job}
        onRun={(force) => run('summary', force ? { force: true } : {}, '摘要与标签')} onReload={onReload} />

      {/* AI-09 书内语义问答 + 索引 */}
      <QaPanel d={d} indexInfo={art.index || null} busy={running('index')} disabled={disabled}
        onRebuild={() => run('index', {}, '语义索引重建')} />

      {/* AI-14 公式异常检查 */}
      <FormulaPanel d={d} data={art.formula || null} busy={running('formula')} stage={stage} disabled={disabled || !!d.active_job}
        onRun={() => run('formula', {}, '公式异常检查')} />
    </div>
  )
}

// ============================================================ AI-03 可疑行清洗

function CleanPanel({ d, patch, busy, applying, stage, disabled, onRun, onDiscard, onApply }: {
  d: BD; patch: CleanPatch | null; busy: boolean; applying: boolean; stage: string; disabled: boolean
  onRun: () => void; onDiscard: () => void; onApply: () => void
}) {
  const items = patch?.items || []
  const reflow = d.plan?.layout === 'reflow'
  const [adopting, setAdopting] = useState(false)
  const [adopted, setAdopted] = useState<Record<number, boolean>>({})
  const toRule = (it: CleanItem) => it.action === 'drop'
    ? { find: it.original.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), replace: '', mode: 'drop' as const }
    : { find: it.original, replace: it.new_text || '', mode: 'replace' as const }
  async function adopt(list: CleanItem[]) {
    if (list.length === 0) return
    setAdopting(true)
    try {
      const r = await api.post<{ added: number; skipped: number }>(`/api/books/${d.id}/ai/rules/apply`, { rules: list.map(toRule) })
      setAdopted((a) => { const n = { ...a }; list.forEach((it) => { n[it.line_no] = true }); return n })
      toast(`已采纳为全局规则 ${r.added} 条${r.skipped ? `（${r.skipped} 条已存在，已跳过）` : ''}；重新「仅排版」或「重新处理」后生效`, 'success')
    } catch (e: any) { toast(e.message, 'error') } finally { setAdopting(false) }
  }
  return (
    <Section icon={<Sparkles size={15} />} title="AI-03 可疑行清洗"
      hint="规则标记乱码/广告可疑行 → 模型逐行裁决 保留/替换/删除 → 生成补丁，不自动生效"
      right={<>
        {patch && items.length > 0 && <button className="btn-ghost btn-sm text-danger hover:bg-danger-soft" onClick={onDiscard} disabled={busy || applying}><Trash2 size={13} />丢弃补丁</button>}
        <button className="btn-primary btn-sm" onClick={onRun} disabled={busy || disabled || !d.stage.parsed}>{busy ? <Spinner size={13} /> : <Play size={13} />}{busy ? (stage || '运行中…') : patch ? '重新清洗' : '运行清洗'}</button>
      </>}>
      {!patch ? <div className="text-[12.5px] text-ink-muted">{EMPTY_HINT}</div> : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
            <Badge tone="blue">扫描 {patch.total_lines} 行</Badge>
            <Badge tone="amber">可疑 {patch.suspect_count} 行</Badge>
            <Badge tone="red">建议删除 {patch.stats?.drop ?? 0}</Badge>
            <Badge tone="amber">建议替换 {patch.stats?.replace ?? 0}</Badge>
            <Badge tone="green">保留 {patch.kept + (patch.stats?.kept ?? 0) > 0 ? patch.stats?.kept ?? patch.kept : 0}</Badge>
            <span className="text-ink-muted ml-auto">{fmtTime(patch.generated_at)} · {patch.model || '—'}</span>
          </div>
          {items.length === 0 ? <div className="text-[12.5px] text-success">模型认为可疑行都是正常正文，无需修改。</div> : (
            <div className="overflow-auto border border-line rounded-sm max-h-[260px]">
              <table className="w-full text-[12px]">
                <thead className="sticky top-0"><tr><th className="th">行号</th><th className="th">动作</th><th className="th">原文</th><th className="th">替换为 / 理由</th></tr></thead>
                <tbody>
                  {items.map((it) => (
                    <tr key={it.line_no} className="hover:bg-surface-2/40 align-top">
                      <td className="td whitespace-nowrap tabular-nums text-ink-muted">L{it.line_no}</td>
                      <td className="td whitespace-nowrap"><Badge tone={it.action === 'drop' ? 'red' : 'amber'}>{it.action === 'drop' ? '删除' : '替换'}</Badge></td>
                      <td className="td break-all max-w-[260px]"><div className="line-clamp-2" title={it.original}>{it.original}</div></td>
                      <td className="td break-all max-w-[260px]">
                        {it.action === 'replace' && <div className="text-primary" title={it.new_text}>{it.new_text}</div>}
                        <div className="text-ink-muted flex items-center gap-1.5 flex-wrap">
                          <span>{it.reason}{it.confidence != null ? ` · ${Math.round(it.confidence * 100)}%` : ''}</span>
                          {adopted[it.line_no] ? <span className="text-success text-[11px]">已采纳为规则</span>
                            : <button className="text-[11px] text-primary hover:underline" disabled={adopting} onClick={() => adopt([it])} title="把这一行的修改沉淀为全局文本规则，以后其他书排版时自动应用">采纳为规则</button>}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn-primary btn-sm" onClick={onApply} disabled={items.length === 0 || busy || applying || disabled || !reflow}><RotateCw size={13} />{applying ? '正在提交重排…' : '应用补丁并重新排版'}</button>
            {!reflow && <span className="text-[12px] text-warning">仅「重排流式 reflow」方案支持应用补丁（当前方案：{d.plan?.layout || '未生成'}）</span>}
            {reflow && <span className="text-[12px] text-ink-muted">应用时按「行号 + 原文」精确匹配，只改补丁列出的行，并写入重排日志</span>}
            <a className="btn-ghost btn-sm ml-auto" href={`/rules?book=${d.id}`} title="把补丁里重复出现的噪声沉淀成全局规则，下次排版自动生效">清洗规则页<ArrowRight size={13} /></a>
          </div>
        </>
      )}
    </Section>
  )
}

// ============================================================ AI-08 断段合并

function JoinPanel({ d, patch, busy, stage, disabled, onRun }: {
  d: BD; patch: JoinPatch | null; busy: boolean; stage: string; disabled: boolean; onRun: () => void
}) {
  const items = patch?.items || []
  return (
    <Section icon={<Sparkles size={15} />} title="AI-08 跨页断段合并"
      hint="找「上一行没说完、下一行接着写」的候选 → 模型确认 → 只拼接原文，不改写"
      right={<button className="btn-primary btn-sm" onClick={onRun} disabled={busy || disabled || !d.stage.parsed}>{busy ? <Spinner size={13} /> : <Play size={13} />}{busy ? (stage || '运行中…') : patch ? '重新检查' : '检查断段'}</button>}>
      {!patch ? <div className="text-[12.5px] text-ink-muted">{EMPTY_HINT}</div> : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
            <Badge tone="blue">总行数 {patch.total_lines}</Badge>
            <Badge tone="amber">候选 {patch.candidate_count}</Badge>
            <Badge tone="green">建议合并 {items.length}</Badge>
            <span className="text-ink-muted ml-auto">{fmtTime(patch.generated_at)} · {patch.model || '—'}</span>
          </div>
          {patch.candidate_count === 0 ? <div className="text-[12.5px] text-ink-muted">没有发现符合特征的断段候选（上一行未以句末标点结束且下一行以小写/引号承接）。</div>
            : items.length === 0 ? <div className="text-[12.5px] text-success">有 {patch.candidate_count} 处候选，模型判断均不需要合并。</div> : (
              <div className="overflow-auto border border-line rounded-sm max-h-[260px] divide-y divide-line/60">
                {items.map((it) => (
                  <div key={it.line_no} className="px-2.5 py-2 text-[12px]">
                    <div className="text-ink-muted mb-1">L{it.line_no} + L{it.next_line_no} {it.reason ? `· ${it.reason}` : ''}{it.confidence != null ? ` · ${Math.round(it.confidence * 100)}%` : ''}</div>
                    <div className="break-all"><span className="bg-warning-soft rounded px-0.5">{it.original}</span><span className="text-primary mx-1">＋</span><span className="bg-primary-soft rounded px-0.5">{it.next_original}</span></div>
                  </div>
                ))}
              </div>
            )}
          <div className="text-[12px] text-ink-muted">断段补丁与清洗补丁一起在左侧「应用补丁并重新排版」时生效，丢弃清洗补丁不会影响断段补丁。</div>
        </>
      )}
    </Section>
  )
}

// ============================================================ AI-04 质检解读

function ReviewPanel({ d, data, busy, stage, disabled, onRun }: {
  d: BD; data: QaReviewData | null; busy: boolean; stage: string; disabled: boolean; onRun: () => void
}) {
  const v = data ? VERDICT[data.verdict] || { l: data.verdict, tone: 'amber' as const } : null
  return (
    <Section icon={<Search size={15} />} title="AI-04 质检解读"
      hint="质检报告摘要 + 原书均匀抽样对照成品文本，给出漏段/错序/乱码残留等结论（只读）"
      right={<>
        {data && <a className="btn-ghost btn-sm" href={`/api/books/${d.id}/files/ai_review_md`} download><FileWarning size={13} />解读报告.md</a>}
        <button className="btn-primary btn-sm" onClick={onRun} disabled={busy || disabled || !d.stage.built}>{busy ? <Spinner size={13} /> : <Play size={13} />}{busy ? (stage || '运行中…') : data ? '重新解读' : '运行质检解读'}</button>
      </>}>
      {!data ? <div className="text-[12.5px] text-ink-muted">{EMPTY_HINT}{!d.stage.built && ' 需要先有成品 PDF。'}</div> : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {v && <Badge tone={v.tone}>{v.l}</Badge>}
            <span className="text-[13px] leading-6">{data.summary}</span>
            <span className="text-[11.5px] text-ink-muted ml-auto whitespace-nowrap">{fmtTime(data.generated_at)} · {data.model || '—'}</span>
          </div>
          {(data.issues || []).length > 0 && (
            <div className="overflow-auto border border-line rounded-sm max-h-[300px]">
              <table className="w-full text-[12.5px]">
                <thead className="sticky top-0"><tr><th className="th">严重度</th><th className="th">类型</th><th className="th">原书页 / 成品页</th><th className="th">问题</th><th className="th">建议</th></tr></thead>
                <tbody>
                  {data.issues.map((it, i) => (
                    <tr key={i} className="hover:bg-surface-2/40 align-top">
                      <td className="td whitespace-nowrap"><Badge tone={it.severity === 'high' ? 'red' : it.severity === 'medium' ? 'amber' : 'blue'}>{it.severity}</Badge></td>
                      <td className="td whitespace-nowrap">{it.type}</td>
                      <td className="td whitespace-nowrap tabular-nums">{it.src_page ?? '—'} / {it.out_page ?? '—'}</td>
                      <td className="td break-all"><div>{it.detail}</div>{it.quote && <div className="text-ink-muted mt-0.5">“{it.quote}”</div>}</td>
                      <td className="td break-all text-ink-muted max-w-[260px]">{it.suggestion}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {(data.actions || []).length > 0 && (
            <div className="rounded-sm bg-surface-2/50 px-3 py-2 text-[12.5px] leading-6">
              <span className="font-medium">建议动作：</span>
              <ol className="list-decimal pl-5 mt-0.5">{data.actions!.map((a, i) => <li key={i}>{a}</li>)}</ol>
            </div>
          )}
        </>
      )}
    </Section>
  )
}

// ============================================================ AI-05 版面视觉审查

function VisionPanel({ d, data, busy, stage, disabled, onRun }: {
  d: BD; data: VisionData | null; busy: boolean; stage: string; disabled: boolean; onRun: () => void
}) {
  const rows = data ? ((data.pages || []).flatMap((pg) => (pg.issues || []).map((it) => ({ ...it, src_page: pg.src_page, out_page: pg.out_page }))) ) : []
  const groups = data?.pairs?.length ?? data?.pages?.length ?? data?.total_sampled ?? 0
  const nIssues = data?.issue_count ?? rows.length
  return (
    <Section icon={<Sparkles size={15} />} title="AI-05 版面视觉审查"
      hint="原书页与成品页渲染成对送视觉模型，发现溢出/截断/错位/空白页（deepseek-flash 原生支持看图，视觉模型填同一名称即可）"
      right={<button className="btn-primary btn-sm" onClick={onRun} disabled={busy || disabled || !d.stage.built}>{busy ? <Spinner size={13} /> : <Play size={13} />}{busy ? (stage || '运行中…') : data ? '重新审查' : '运行视觉审查'}</button>}>
      {!data ? <div className="text-[12.5px] text-ink-muted">{EMPTY_HINT} 未配置视觉模型时点击会提示「请先配置视觉模型」；可在系统设置把视觉模型留空以关闭，或在 AI 功能开关中设为「关闭」。</div> : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
            <Badge tone={nIssues === 0 ? 'green' : 'amber'}>抽查 {groups} 组 · 发现异常 {nIssues} 条</Badge>
            {data.note && <span className="text-ink-muted text-[12px]">{data.note}</span>}
            <span className="text-ink-muted ml-auto">{fmtTime(data.generated_at)} · {data.vision_model || data.model || '—'}{data.latency_ms ? ` · ${(data.latency_ms / 1000).toFixed(1)}s` : ''}</span>
          </div>
          {rows.length > 0 && (
            <div className="overflow-auto border border-line rounded-sm max-h-[260px] divide-y divide-line/60">
              {rows.map((it, i) => (
                <div key={i} className="px-2.5 py-2 text-[12.5px] flex items-start gap-2">
                  <Badge tone={it.severity === 'high' ? 'red' : it.severity === 'medium' ? 'amber' : 'blue'}>{it.severity || 'low'}</Badge>
                  <div className="flex-1 min-w-0"><div><b>{it.type}</b> · 原书 p{it.src_page} → 成品 p{it.out_page} · {it.detail}</div></div>
                </div>
              ))}
            </div>
          )}
          {(data.pages || []).length > 0 && (
            <div className="text-[12px] text-ink-muted">已审页对：{(data.pages || []).map((pg) => `原 p${pg.src_page}→成 p${pg.out_page}（把握 ${pg.confidence}）`).join('；')}</div>
          )}
        </>
      )}
    </Section>
  )
}

// ============================================================ AI-07 元数据与目录

function MetaPanel({ d, data, busy, stage, disabled, onRun, onReload }: {
  d: BD; data: MetaData | null; busy: boolean; stage: string; disabled: boolean; onRun: () => void; onReload: () => void
}) {
  const [titleDraft, setTitleDraft] = useState('')
  useEffect(() => { if (data?.meta?.title) setTitleDraft(data.meta.title) }, [data?.meta?.title])
  async function apply() {
    try {
      await api.post(`/api/books/${d.id}/ai/meta/apply`, { title: titleDraft.trim() || undefined })
      toast('书名已更新', 'success'); onReload()
    } catch (e: any) { toast(e.message, 'error') }
  }
  const meta = data?.meta || {}
  const toc = data?.toc || []
  const rows: [string, string | undefined][] = [['书名', meta.title], ['作者', meta.author], ['出版社', meta.publisher], ['版次', meta.edition], ['年份', meta.year], ['ISBN', meta.isbn], ['目录页', meta.toc_pages]]
  return (
    <Section icon={<ListTree size={15} />} title="AI-07 元数据与章节目录"
      hint="从扉页与正文标题抽取书目信息和章节目录树（写入 toc.ai.json，只读）"
      right={<>
        <button className="btn-ghost btn-sm" onClick={onRun} disabled={busy || disabled || !d.stage.parsed}>{busy ? <Spinner size={13} /> : <RefreshCw size={13} />}{busy ? (stage || '运行中…') : data ? '重新抽取' : '抽取元数据'}</button>
      </>}>
      {!data ? <div className="text-[12.5px] text-ink-muted">{EMPTY_HINT}</div> : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="space-y-2">
            <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12.5px]">
              {rows.map(([k, v]) => <div key={k} className="flex gap-2"><span className="text-ink-muted w-16 shrink-0">{k}</span><span className={v ? 'break-all' : 'text-ink-muted/60'}>{v || '未识别'}</span></div>)}
            </div>
            <div className="flex items-center gap-2 pt-1">
              <input className="input h-8 text-[12.5px] flex-1 max-w-[260px]" placeholder="要写回 books.title 的书名" value={titleDraft} onChange={(e) => setTitleDraft(e.target.value)} />
              <button className="btn-primary btn-sm" onClick={apply} disabled={disabled || !titleDraft.trim() || titleDraft.trim() === d.title}><Save size={13} />应用书名</button>
            </div>
            {data.notes && <div className="text-[12px] text-ink-muted leading-5">备注：{data.notes}</div>}
            <div className="text-[11.5px] text-ink-muted">置信度 {data.confidence != null ? Math.round(data.confidence * 100) + '%' : '—'} · {fmtTime(data.generated_at)} · {data.model || '—'}</div>
          </div>
          <div className="border border-line rounded-sm overflow-auto max-h-[280px]">
            {toc.length === 0 ? <div className="p-3 text-[12.5px] text-ink-muted">未识别到目录条目</div> : (
              <div className="py-1">
                {toc.map((t, i) => (
                  <div key={i} className="px-2.5 py-[3px] text-[12.5px] flex items-baseline gap-2 hover:bg-surface-2/40" style={{ paddingLeft: 10 + (Math.max(1, t.level) - 1) * 16 }}>
                    <span className={t.level === 1 ? 'font-medium' : 'text-ink-muted'}>{t.title}</span>
                    <span className="flex-1 border-b border-dotted border-line/70" />
                    <span className="tabular-nums text-ink-muted">{t.page ?? '—'}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </Section>
  )
}

// ============================================================ AI-11 摘要与标签

function SummaryPanel({ d, busy, stage, disabled, onRun, onReload }: {
  d: BD; busy: boolean; stage: string; disabled: boolean; onRun: (force: boolean) => void; onReload: () => void
}) {
  const data = d.ai_artifacts?.summary || null
  const [summary, setSummary] = useState('')
  const [tags, setTags] = useState('')
  const [saving, setSaving] = useState(false)
  useEffect(() => { setSummary(data?.summary || ''); setTags((data?.tags || []).join('，')) }, [data?.summary, JSON.stringify(data?.tags || [])])
  const dirty = !!data && (summary !== (data.summary || '') || tags !== (data.tags || []).join('，'))
  async function save() {
    setSaving(true)
    try {
      const list = tags.split(/[,，、;；\s]+/).map((s) => s.trim()).filter(Boolean)
      const r = await api.put<BD>(`/api/books/${d.id}/ai/summary`, { summary: summary.trim(), tags: list })
      void r; toast('简介与标签已保存', 'success'); onReload()
    } catch (e: any) { toast(e.message, 'error') } finally { setSaving(false) }
  }
  return (
    <Section icon={<Tags size={15} />} title="AI-11 自动摘要与标签"
      hint="生成一句话简介、3–6 个主题标签与按章摘要（写入 ai-summary.json 与 books.ai_meta），可手工修订"
      right={<>
        <button className="btn-ghost btn-sm" onClick={() => onRun(true)} disabled={busy || disabled || !d.stage.parsed}>{busy ? <Spinner size={13} /> : <RefreshCw size={13} />}{busy ? (stage || '运行中…') : data ? '重新生成' : '生成摘要'}</button>
      </>}>
      {!data ? <div className="text-[12.5px] text-ink-muted">{EMPTY_HINT}{d.plan?.layout === 'reflow' && ' 重排排版成功后若开关为「自动 + 手动」会自动生成。'}</div> : (
        <div className="space-y-3">
          <div className="grid grid-cols-1 lg:grid-cols-[1fr_280px] gap-3">
            <label className="block">
              <div className="label mb-1">一句话简介 {data.edited && <span className="text-warning font-normal">（已手工修订）</span>}</div>
              <textarea className="input w-full text-[13px] leading-6 min-h-[76px]" value={summary} onChange={(e) => setSummary(e.target.value)} />
            </label>
            <label className="block">
              <div className="label mb-1">主题标签（逗号或换行分隔）</div>
              <textarea className="input w-full text-[13px] leading-6 min-h-[76px]" value={tags} onChange={(e) => setTags(e.target.value)} />
              <div className="text-[11.5px] text-ink-muted mt-1">{fmtTime(data.generated_at)} · {data.model || '—'}</div>
            </label>
          </div>
          <div className="flex items-center gap-2">
            <button className="btn-primary btn-sm" onClick={save} disabled={!dirty || saving}><Save size={13} />{saving ? '保存中…' : dirty ? '保存修订' : '未修改'}</button>
            <span className="text-[12px] text-ink-muted">保存后会更新书库卡片与列表里展示的简介/标签</span>
          </div>
          {(data.chapter_summaries || []).length > 0 && (
            <div className="border border-line rounded-sm overflow-auto max-h-[240px] divide-y divide-line/60">
              {(data.chapter_summaries || []).map((c, i) => (
                <div key={i} className="px-3 py-1.5 text-[12.5px]"><span className="font-medium">{c.title}</span><span className="text-ink-muted"> — {c.summary}</span></div>
              ))}
            </div>
          )}
        </div>
      )}
    </Section>
  )
}

// ============================================================ AI-09 书内问答

function QaPanel({ d, indexInfo, busy, disabled, onRebuild }: {
  d: BD; indexInfo: { indexed: boolean; chunks: number; at: string | null } | null; busy: boolean; disabled: boolean; onRebuild: () => void
}) {
  const [q, setQ] = useState('')
  const [asking, setAsking] = useState(false)
  const [history, setHistory] = useState<any[]>([])
  const indexed = !!indexInfo?.indexed
  async function ask() {
    const text = q.trim()
    if (text.length < 2) { toast('请输入至少 2 个字的问题', 'warn'); return }
    setAsking(true)
    try {
      const r = await api.post<any>(`/api/books/${d.id}/ai/qa`, { question: text })
      setHistory((h) => [{ ...r, question: text, at: new Date().toISOString() }, ...h].slice(0, 8))
      setQ('')
    } catch (e: any) { toast(e.message, 'error') } finally { setAsking(false) }
  }
  const previewHref = (page: number) => `/books/${d.id}?tab=preview&pv=paged&page=${page}`
  return (
    <Section icon={<MessageSquareText size={15} />} title="AI-09 书内语义问答"
      hint="本地向量索引检索相关片段 → 模型只依据书中内容回答，并给出可核对页码（建索引不花钱，提问才调用模型）"
      right={<>
        <span className="text-[11.5px] text-ink-muted">{indexed ? `索引 ${indexInfo?.chunks} 块 · ${fmtTime(indexInfo?.at)}` : '尚未建索引'}</span>
        <button className="btn-ghost btn-sm" onClick={onRebuild} disabled={busy || disabled || !d.stage.parsed}>{busy ? <Spinner size={13} /> : <RefreshCw size={13} />}{busy ? '重建中…' : indexed ? '重建索引' : '建索引'}</button>
      </>}>
      <div className="flex items-center gap-2">
        <input className="input flex-1" placeholder="例如：这本书如何解释初恋难以忘怀？" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !asking) ask() }} disabled={disabled} />
        <button className="btn-primary btn-sm" onClick={ask} disabled={asking || disabled || !d.stage.parsed}>{asking ? <Spinner size={13} /> : <Send size={13} />}{asking ? '检索并作答中…' : '提问'}</button>
      </div>
      {!indexed && <div className="text-[12px] text-ink-muted">首次提问会自动先建索引（也可以点右上角「建索引」提前建好）。</div>}
      {history.length === 0 && <div className="text-[12.5px] text-ink-muted">还没有提问。回答仅基于本书内容；找不到时会明确说“书中没有找到”。</div>}
      <div className="space-y-3">
        {history.map((h, i) => (
          <div key={i} className="border border-line rounded-md p-3 space-y-2">
            <div className="text-[13px] font-medium flex items-center gap-2"><Bot size={14} className="text-primary" />{h.question}</div>
            {h.found === false ? <div className="text-[13px] text-ink-muted flex items-center gap-1.5"><AlertTriangle size={14} className="text-warning" />{h.answer}</div> : <div className="text-[13px] leading-6 whitespace-pre-wrap">{h.answer}</div>}
            {(h.citations || []).length > 0 && (
              <div className="space-y-1">
                <div className="text-[11.5px] text-ink-muted">引用出处（点击跳转逐页对比核对）：</div>
                {h.citations.map((c: any, k: number) => (
                  <a key={k} href={previewHref(c.page)} className="block rounded-sm bg-surface-2/50 hover:bg-primary-soft px-2.5 py-1.5 text-[12px] leading-5">
                    <span className="text-primary font-medium">第 {c.page} 页</span><span className="text-ink-muted"> · “{c.quote}”</span>
                  </a>
                ))}
              </div>
            )}
            <div className="text-[11px] text-ink-muted text-right">{fmtTime(h.at)} · {h.model || '—'}{h.prompt_tokens ? ` · ${h.prompt_tokens}+${h.completion_tokens} token` : ''}</div>
          </div>
        ))}
      </div>
    </Section>
  )
}

// ============================================================ AI-14 公式异常

function FormulaPanel({ d, data, busy, stage, disabled, onRun }: {
  d: BD; data: FormulaData | null; busy: boolean; stage: string; disabled: boolean; onRun: () => void
}) {
  return (
    <Section icon={<FileWarning size={15} />} title="AI-14 公式异常检查"
      hint="扫描 $…$ / $$…$$ 公式，规则标出乱码、括号不配对、残缺命令等可疑项，再由模型给修复建议（只读报告）"
      right={<>
        {data && <a className="btn-ghost btn-sm" href={`/api/books/${d.id}/files/ai_formula_md`} download><FileWarning size={13} />报告.md</a>}
        <button className="btn-primary btn-sm" onClick={onRun} disabled={busy || disabled || !d.stage.parsed}>{busy ? <Spinner size={13} /> : <Play size={13} />}{busy ? (stage || '运行中…') : data ? '重新检查' : '运行检查'}</button>
      </>}>
      {!data ? <div className="text-[12.5px] text-ink-muted">{EMPTY_HINT}</div> : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
            <Badge tone="blue">共 {data.total_formulas} 个公式</Badge>
            <Badge tone={(data.items || []).length === 0 ? 'green' : 'amber'}>可疑 {data.suspect_count}</Badge>
            {data.note && <span className="text-ink-muted">{data.note}</span>}
            <span className="text-ink-muted ml-auto">{fmtTime(data.generated_at)} · {data.model || '—'}</span>
          </div>
          {(data.items || []).length > 0 && (
            <div className="overflow-auto border border-line rounded-sm max-h-[260px]">
              <table className="w-full text-[12.5px]">
                <thead className="sticky top-0"><tr><th className="th">行号</th><th className="th">公式</th><th className="th">问题</th><th className="th">建议</th></tr></thead>
                <tbody>
                  {data.items.map((it, i) => (
                    <tr key={i} className="hover:bg-surface-2/40 align-top">
                      <td className="td whitespace-nowrap tabular-nums text-ink-muted">L{it.line_no}</td>
                      <td className="td font-mono text-[12px] break-all max-w-[240px]">{it.formula}</td>
                      <td className="td break-all">{it.reason}{it.confidence != null ? <span className="text-ink-muted"> · {Math.round(it.confidence * 100)}%</span> : ''}</td>
                      <td className="td break-all text-ink-muted max-w-[240px]">{it.suggestion || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Section>
  )
}

// ============================================================ 失败任务 AI 诊断

export function FailedDiagCard({ job, onReload }: { job: Job; onReload: () => void }) {
  const [busy, setBusy] = useState(false)
  const [diag, setDiag] = useState(job.ai_diag || null)
  useEffect(() => { setDiag(job.ai_diag || null) }, [job.id, job.ai_diag])
  const ACTION_LABEL: Record<string, string> = {
    retry: '重试', rebuild: '重新排版', rerun_parse: '重新解析', check_plan: '检查方案', close_file: '关闭占用文件的程序', check_log: '查看日志', manual_check: '人工核对',
  }
  async function diagnose(force = false) {
    setBusy(true)
    try {
      const r = await api.post<{ job?: Job } & Record<string, any>>(`/api/jobs/${job.id}/ai/diagnose`, force ? { force: true } : {})
      const dg = (r as any).ai_diag || (r.job && (r.job as any).ai_diag) || r
      setDiag(dg); toast('AI 诊断完成', 'success'); onReload()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <div className="rounded-md border border-danger/25 bg-danger-soft/40 px-3.5 py-3 text-[13px] space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <XCircle size={15} className="text-danger" />
        <span className="font-medium">{JOB_TYPE_LABEL[job.type] || job.type} 任务失败</span>
        <span className="text-ink-muted text-[12.5px]">· {fmtTime(job.created_at)}</span>
        <div className="flex-1" />
        <button className="btn-ghost btn-sm" onClick={() => diagnose(!!diag)} disabled={busy}>{busy ? <Spinner size={13} /> : <Sparkles size={13} />}{busy ? 'AI 诊断中…' : diag ? '重新诊断' : 'AI 诊断失败原因'}</button>
      </div>
      <div className="font-mono text-[12px] text-danger break-all">{job.error || '（无错误信息）'}</div>
      {diag && (
        <div className="rounded-sm bg-white/70 border border-line px-3 py-2 space-y-1 leading-6">
          <div className="flex items-center gap-1.5 font-medium"><Bot size={14} className="text-primary" />AI 诊断：{diag.summary}</div>
          {diag.cause && <div><span className="text-ink-muted">根因：</span>{diag.cause}</div>}
          {diag.suggestion && <div><span className="text-ink-muted">建议：</span>{diag.suggestion}</div>}
          {(diag.actions || []).length > 0 && <div className="flex flex-wrap gap-1.5 pt-0.5">{diag.actions.map((a, i) => <Badge key={i} tone="blue">{ACTION_LABEL[a] || a}</Badge>)}</div>}
        </div>
      )}
    </div>
  )
}
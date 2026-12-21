import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Search, Trash2, FileText, ChevronRight, RefreshCw, ListPlus, X } from 'lucide-react'
import { api, fmtBytes, fmtTime, PHASE_LABEL } from '../api'
import { Badge, CopyPath, ProgressBar, Spinner, toast, useConfirm } from '../components/ui'
import { stageLabelRunning } from '../logfmt'
import type { BookListItem, BookSearchHit, RecipeList} from '../types'

const PHASE_TONE: Record<string, any> = {
  uploaded: 'gray', profiled: 'blue', planned: 'blue', partial: 'amber', parsed: 'blue', running: 'blue', built: 'green',
}

export default function Books() {
  const [books, setBooks] = useState<BookListItem[] | null>(null)
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('')
  const [phase, setPhase] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [sel, setSel] = useState<Set<string>>(new Set())
  const [batching, setBatching] = useState(false)
  // 配方（docs/14）：批量排队/套用配方时选用
  const [recipeList, setRecipeList] = useState<{ items: { id: string; name: string; is_default?: boolean; summaries?: string[]; rules_count?: number }[]; defaultName: string }>({ items: [], defaultName: '默认配方' })
  const [batchRecipe, setBatchRecipe] = useState('')
  const [applying, setApplying] = useState(false)
  const [est, setEst] = useState<{ total_bytes: number; free_bytes: number | null; ok: boolean } | null>(null)
  const loadRecipes = useCallback(() => {
    api.get<RecipeList>('/api/recipes').then((r) => {
      const items = r.items || []
      setRecipeList({ items, defaultName: items.find((x) => x.is_default)?.name || '默认配方' })
    }).catch(() => {})
  }, [])
  useEffect(() => { loadRecipes() }, [loadRecipes])
  // AI-10 跨书库语义搜索
  const [sem, setSem] = useState(false)
  const [semBusy, setSemBusy] = useState(false)
  const [semRes, setSemRes] = useState<BookSearchHit[] | null>(null)
  const [semErr, setSemErr] = useState('')
  async function runSem() {
    const text = q.trim()
    if (text.length < 2) { toast('请输入至少 2 个字再语义搜索', 'warn'); return }
    setSemBusy(true); setSemErr('')
    try {
      const r = await api.get<{ query: string; results: BookSearchHit[] }>(`/api/ai/search?q=${encodeURIComponent(text)}`)
      setSemRes(r.results || [])
    } catch (e: any) { setSemErr(e.message); setSemRes([]) } finally { setSemBusy(false) }
  }
  function toggleSem() {
    const next = !sem
    setSem(next); setSemRes(null); setSemErr('')
    if (next && q.trim().length >= 2) setTimeout(runSem, 0)
  }
  const nav = useNavigate()
  const { confirm, node } = useConfirm()

  const load = useCallback(() => {
    api.get<BookListItem[]>('/api/books').then(setBooks).catch((e) => { toast(e.message, 'error'); setBooks([]) })
  }, [])
  useEffect(() => { load() }, [load])
  // 自适应轮询：有任务在跑时 3 秒刷新；空闲时 20 秒；页面不可见时不请求
  const anyActive = (books || []).some((b) => !!b.active_job)
  const activeRef = useRef(false); activeRef.current = anyActive
  useEffect(() => {
    let last = Date.now()
    const t = window.setInterval(() => {
      if (document.hidden) return
      if (Date.now() - last < (activeRef.current ? 3000 : 20000)) return
      last = Date.now(); load()
    }, 1000)
    return () => window.clearInterval(t)
  }, [load])

  // 选中配方摘要 + 入队前磁盘预估（防抖 350ms）
  const selRecipe = batchRecipe === '__default__'
    ? recipeList.items.find((r) => r.is_default)
    : recipeList.items.find((r) => r.id === batchRecipe)
  const selRecipeSummary = selRecipe ? [...(selRecipe.summaries || []), `规则 ${selRecipe.rules_count ?? 0} 条`].join(' · ') : ''
  useEffect(() => {
    const ids = Array.from(sel)
    if (ids.length === 0) { setEst(null); return }
    const t = window.setTimeout(() => {
      api.post<{ total_bytes: number; free_bytes: number | null; ok: boolean }>('/api/queue/estimate', { book_ids: ids }).then(setEst).catch(() => setEst(null))
    }, 350)
    return () => window.clearTimeout(t)
  }, [sel])

  const kinds = useMemo(() => Array.from(new Set((books || []).map((b) => b.kind).filter(Boolean))) as string[], [books])
  const shown = (books || []).filter((b) => {
    if (q && !b.title.toLowerCase().includes(q.toLowerCase()) && !b.filename.toLowerCase().includes(q.toLowerCase())) return false
    if (kind && b.kind !== kind) return false
    if (phase && b.phase !== phase) return false
    return true
  })

  const selectable = shown.filter((b) => !b.active_job)
  const allSelected = selectable.length > 0 && selectable.every((b) => sel.has(b.id))

  function toggleSel(id: string) {
    setSel((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n })
  }
  function toggleAll() {
    setSel((s) => { if (allSelected) return new Set(); return new Set(selectable.map((b) => b.id)) })
  }

  async function batchQueue() {
    const ids = Array.from(sel)
    if (ids.length === 0) return
    setBatching(true)
    try {
      const r = await api.post<{ batch: { name: string } | null; submitted: { title: string }[]; skipped: { title: string | null; reason: string }[]; ai_hint?: string }>('/api/queue/batch', { book_ids: ids, type: 'pipeline', recipe_id: batchRecipe || undefined })
      setSel(new Set())
      const hint = r.ai_hint ? `；${r.ai_hint}` : ''
      if (r.submitted.length > 0 && r.skipped.length === 0) toast(`已把 ${r.submitted.length} 本书加入队列（${r.batch?.name || '一键流水线'}）${hint}`, 'success')
      else if (r.submitted.length > 0) toast(`已入队 ${r.submitted.length} 本；跳过 ${r.skipped.length} 本：${r.skipped.slice(0, 2).map((s) => `${s.title || '?'}（${s.reason}）`).join('、')}${r.skipped.length > 2 ? ' 等' : ''}${hint}`, 'warn')
      else toast(`没有图书入队：${r.skipped.slice(0, 2).map((s) => `${s.title || '?'}（${s.reason}）`).join('、')}`, 'warn')
      if (r.submitted.length > 0) nav('/queue')
      load()
    } catch (e: any) { toast(e.message, 'error') } finally { setBatching(false) }
  }

  async function applyRecipe() {
    const rid = batchRecipe && batchRecipe !== '__default__' ? batchRecipe : ''
    if (!rid) return
    const ids = Array.from(sel)
    const rname = recipeList.items.find((x) => x.id === rid)?.name || '配方'
    confirm('套用配方', `把配方「${rname}」套用到所选 ${ids.length} 本书？\n它们将改为跟随该配方（方案按配方重算）；有任务在排队的书会被跳过。`, async () => {
      setApplying(true)
      try {
        const r = await api.post<{ applied: { title: string }[] }>(`/api/recipes/${rid}/apply`, { book_ids: ids })
        toast(`已把配方「${rname}」套用到 ${r.applied.length} 本书${ids.length > r.applied.length ? `（${ids.length - r.applied.length} 本因有任务跳过）` : ''}`, 'success')
        setSel(new Set()); load()
      } catch (e: any) { toast(e.message, 'error') } finally { setApplying(false) }
    }, false)
  }

  function remove(b: BookListItem) {
    confirm('删除图书', `确定删除《${b.title}》吗？\n会同时删除它的输入 PDF、输出目录（含所有 chunk、成品、日志）和任务记录，不可恢复。`, async () => {
      setBusy(b.id)
      try {
        await api.del(`/api/books/${b.id}`)
        toast('已删除', 'success'); load()
      } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
    })
  }

  return (
    <div className="max-w-[1400px] mx-auto space-y-4">
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="relative">
          <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-soft" />
          <input className="input pl-9 w-[280px]" placeholder={sem ? '输入自然语言问题，回车语义搜索' : '搜索书名 / 文件名'} value={q}
            onChange={(e) => { setQ(e.target.value); if (sem) setSemRes(null) }}
            onKeyDown={(e) => { if (e.key === 'Enter' && sem) runSem() }} />
        </div>
        <button className={`btn-sm ${sem ? 'btn-primary' : 'btn-ghost'}`} onClick={toggleSem} title="AI-10：按内容语义在书库中找书（本地向量检索，不调用模型、不花钱）"><Search size={13} />语义搜索{sem ? '：开' : ''}</button>
        {sem && q.trim().length >= 2 && <button className="btn-ghost btn-sm" onClick={runSem} disabled={semBusy}>{semBusy ? <Spinner size={13} /> : <Search size={13} />}{semBusy ? '检索中…' : '搜索'}</button>}
        <select className="input min-w-[118px]" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="按类型筛选">
          <option value="">全部类型</option>
          {kinds.map((k) => <option key={k} value={k}>{k}</option>)}
        </select>
        <select className="input min-w-[118px]" value={phase} onChange={(e) => setPhase(e.target.value)} aria-label="按阶段筛选">
          <option value="">全部阶段</option>
          {Object.entries(PHASE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <div className="flex-1" />
        <span className="chip">共 <b className="text-ink font-semibold tabular-nums">{shown.length}</b> 本</span>
        <button className="btn-ghost btn-sm" onClick={load}><RefreshCw size={13} />刷新</button>
      </div>

      {sem && (semErr || semRes !== null) && (
        <div className="card p-4 space-y-3 border-violet/20">
          <div className="flex items-center gap-2 text-[13px] font-semibold"><Search size={15} className="text-violet" />语义搜索结果 <span className="font-normal text-[12px] text-ink-muted">按段落内容相似度排序，展示每本书得分最高的片段</span></div>
          {semErr && <div className="text-[13px] text-danger rounded-sm bg-danger-soft px-3 py-2">{semErr}</div>}
          {semRes !== null && semRes.length === 0 && !semErr && <div className="text-[13px] text-ink-muted">没有找到相关内容。{books && books.length > 0 ? '可到「系统设置 → 版式模板库」点击「重建全部向量索引」后再试。' : ''}</div>}
          {(semRes || []).map((r) => (
            <div key={r.book_id} className="rounded-md border border-line px-3 py-2.5 hover:border-primary/40 transition-colors cursor-pointer" onClick={() => nav(`/books/${r.book_id}`)}>
              <div className="flex items-center gap-2">
                <span className="font-medium text-[13.5px] hover:text-primary">{r.title}</span>
                <Badge tone="blue">相关度 {(r.score * 100).toFixed(0)}%</Badge>
                <span className="ml-auto text-[11.5px] text-ink-muted">命中 {r.hits.length} 处 · 点击进入图书</span>
              </div>
              <div className="mt-1.5 space-y-1">
                {r.hits.map((h, i) => (
                  <div key={i} className="text-[12.5px] leading-5 text-ink-muted"><span className="text-primary font-medium">第 {h.page} 页</span> · {h.text}</div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {sel.size > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-md border border-primary/25 bg-gradient-to-r from-primary-soft/80 via-sky-50 to-white px-4 py-2.5 text-[13px] shadow-[0_1px_2px_rgba(3,105,161,.06)] animate-fade-up">
          <span>已选 <b className="text-primary text-[15px] tabular-nums">{sel.size}</b> 本</span>
          <select className="input h-8 py-0 text-[12.5px] w-auto max-w-[240px]" value={batchRecipe} onChange={(e) => setBatchRecipe(e.target.value)} aria-label="批量使用的配方"
            title="入队时会把配方配置存成快照，之后改配方不影响已入队的任务">
            <option value="">各书自身配置（跟随配方 / 自定义）</option>
            <option value="__default__">全部用默认配方（{recipeList.defaultName}）</option>
            {recipeList.items.filter((r) => !r.is_default).map((r) => <option key={r.id} value={r.id}>全部用配方：{r.name}</option>)}
          </select>
          {selRecipeSummary && <span className="text-[11.5px] text-ink-muted max-w-[300px] truncate" title={selRecipeSummary}>{selRecipeSummary}</span>}
          <button className="btn-primary btn-sm" onClick={batchQueue} disabled={batching || applying}>
            {batching ? <Spinner size={13} /> : <ListPlus size={14} />}批量排队 · 一键流水线
          </button>
          {batchRecipe && batchRecipe !== '__default__' && (
            <button className="btn-ghost btn-sm" onClick={applyRecipe} disabled={applying || batching} title="不只本次入队：把这些书永久改为跟随所选配方，以后单独跑也用它">
              {applying ? <Spinner size={13} /> : null}套用配方给所选书
            </button>
          )}
          {est && (
            <span className={`text-[11.5px] ${est.ok ? 'text-ink-muted' : 'text-danger font-medium'}`} title="粗略估算：未解析的书按源文件约 1.25 倍（OCR/图片/中间产物）+ 排版产物；仅作参考">
              预计占用磁盘约 {fmtBytes(est.total_bytes)}{est.free_bytes != null ? `（可用 ${fmtBytes(est.free_bytes)}）` : ''}{est.ok ? '' : ' · 空间可能不足'}
            </span>
          )}
          <span className="text-xs text-ink-muted">入队即存快照 · 批次不覆盖原文件 · 自动跳过已有任务的书</span>
          <div className="flex-1" />
          <button className="text-xs text-ink-muted hover:text-ink inline-flex items-center gap-0.5" onClick={() => setSel(new Set())}><X size={13} />取消选择</button>
        </div>
      )}

      <div className="card overflow-hidden">
        <div className="overflow-auto">
          <table className="w-full text-[13px] [&_.th]:!px-2.5 [&_.td]:!px-2.5">
            <thead>
              <tr>
                <th className="th w-9"><input type="checkbox" aria-label="全选" className="align-middle accent-[#0369A1]" checked={allSelected} disabled={selectable.length === 0} onChange={toggleAll} /></th>
                <th className="th">图书</th><th className="th w-[56px]">页数</th><th className="th w-[88px]">大小</th><th className="th w-[118px]">类型</th>
                <th className="th w-[108px]">阶段</th><th className="th w-[88px]">方案</th><th className="th w-[150px]">成品 PDF</th><th className="th w-[104px]">更新</th><th className="th w-[68px]"></th>
              </tr>
            </thead>
            <tbody>
              {books === null && <tr><td colSpan={10} className="td py-10 text-center text-ink-muted"><Spinner className="inline mr-2" />加载中…</td></tr>}
              {books !== null && shown.length === 0 && (
                <tr><td colSpan={10} className="py-14 text-center text-ink-muted border-b-0">
                  <span className="mx-auto mb-3 w-12 h-12 rounded-[14px] bg-surface-2 text-ink-soft grid place-items-center"><FileText size={22} /></span>
                  <div className="text-[14px] font-medium text-ink">{books.length === 0 ? '书库为空' : '没有符合筛选条件的图书'}</div>
                  <div className="text-xs mt-1">{books.length === 0 ? '点击右上角「上传图书」（支持 PDF / Word / Markdown / 多张图片）或「导入文件夹」添加图书' : '试试调整搜索关键词或筛选条件'}</div>
                </td></tr>
              )}
              {shown.map((b) => (
                <tr key={b.id} className={`trow cursor-pointer group ${sel.has(b.id) ? 'bg-primary-soft/40' : ''}`} onClick={() => nav(`/books/${b.id}`)}>
                  <td className="td" onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" aria-label={`选择 ${b.title}`} className="align-middle accent-[#0369A1]" checked={sel.has(b.id)} disabled={!!b.active_job}
                      title={b.active_job ? '任务运行中，不能加入批量队列' : '选中后可批量排队'} onChange={() => toggleSel(b.id)} />
                  </td>
                  <td className="td w-[26%] min-w-[190px] max-w-[340px]">
                    <div className="font-medium truncate group-hover:text-primary" title={b.title}>{b.title}</div>
                    <div className="text-[11.5px] text-ink-muted truncate" title={b.filename}>{b.filename}</div>
                    {b.paths && (
                      <div className="mt-0.5 flex items-center gap-1 min-w-0">
                        <span className="text-[10.5px] text-ink-soft shrink-0">位置</span>
                        <CopyPath text={b.paths.source_abs} label={b.paths.source_rel} />
                      </div>
                    )}
                  </td>
                  <td className="td tabular-nums whitespace-nowrap">{b.pages ?? '—'}</td>
                  <td className="td tabular-nums text-ink-muted whitespace-nowrap">{fmtBytes(b.size_bytes)}</td>
                  <td className="td text-ink-muted whitespace-nowrap truncate" title={b.kind || ''}>{b.kind || '—'}</td>
                  <td className="td">
                    {b.active_job ? (
                      <div className="min-w-[100px]">
                        <div className="flex items-center gap-1.5 text-[12px] text-primary font-medium whitespace-nowrap"><Spinner size={12} />{b.active_job.status === 'queued' ? '排队中' : (stageLabelRunning(b.active_job.stage) || '运行中')}</div>
                        <ProgressBar value={(b.active_job.progress ?? 0) * 100} className="mt-1 !h-1.5" />
                      </div>
                    ) : (
                      <div className="space-y-1 whitespace-nowrap">
                        <Badge tone={PHASE_TONE[b.phase]}>{PHASE_LABEL[b.phase]}</Badge>
                        {b.stage.chunk_total > 0 && b.phase !== 'built' && <div className="text-[11px] text-ink-muted">chunk {b.stage.chunk_done}/{b.stage.chunk_total}</div>}
                      </div>
                    )}
                  </td>
                  <td className="td text-ink-muted whitespace-nowrap">{b.layout ? (b.layout === 'preserve' ? '保真版式' : '重排流式') : '—'}</td>
                  <td className="td whitespace-nowrap">
                    {b.output_pdf ? <span className="tabular-nums">{b.output_pdf.pages ?? '?'} 页 · {fmtBytes(b.output_pdf.bytes)}</span> : <span className="text-ink-muted">—</span>}
                  </td>
                  <td className="td text-ink-muted whitespace-nowrap tabular-nums">{fmtTime(b.updated_at)}</td>
                  <td className="td whitespace-nowrap text-right">
                    <Link to={`/books/${b.id}`} className="btn-icon" title="打开" onClick={(e) => e.stopPropagation()}><ChevronRight size={16} /></Link>
                    <button className="btn-icon hover:!text-danger hover:!bg-danger-soft" title="删除" disabled={busy === b.id} onClick={(e) => { e.stopPropagation(); remove(b) }}><Trash2 size={15} /></button>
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
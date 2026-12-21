import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CheckCircle2, Sparkles, Plus, Trash2, Save, Type, LayoutTemplate as TplIcon, Database, Layers as LayoutIcon } from 'lucide-react'
import { api, fmtTime } from '../api'
import { Badge, Spinner, toast } from '../components/ui'
import type { AiConfig, BookListItem, IndexAllResult, Job, LayoutTemplate, RecipeList, RulesAi, Settings, TextRule } from '../types'

const RULE_MODE_OPTS: { v: TextRule['mode']; l: string; d: string }[] = [
  { v: 'replace', l: '替换 / 删除文字', d: '普通查找替换；「替换为」留空 = 把这段文字删掉' },
  { v: 'regex', l: '正则替换', d: '按正则表达式替换（Python re 语法）；「替换为」留空 = 删掉匹配段' },
  { v: 'drop', l: '删除整块', d: '命中则该文字块/整行整块不输出（水印斜行、页脚广告行等）' },
]

export default function Rules() {
  const [params, setParams] = useSearchParams()
  const [rules, setRules] = useState<TextRule[]>([])
  const [savedRules, setSavedRules] = useState<TextRule[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  const [ai, setAi] = useState<AiConfig | null>(null)
  const [books, setBooks] = useState<BookListItem[]>([])
  const [aiBook, setAiBook] = useState('')
  const [aiRulesBusy, setAiRulesBusy] = useState(false)
  const [sug, setSug] = useState<RulesAi | null>(null)
  const [sugSel, setSugSel] = useState<boolean[]>([])
  const [sugApplying, setSugApplying] = useState(false)
  const [indexBusy, setIndexBusy] = useState(false)

  const [tpls, setTpls] = useState<LayoutTemplate[]>([])
  const [recipeData, setRecipeData] = useState<RecipeList | null>(null)
  const [recipeBusy, setRecipeBusy] = useState('')
  const loadRecipes = useCallback(() => { api.get<RecipeList>('/api/recipes').then(setRecipeData).catch(() => {}) }, [])
  const [tplName, setTplName] = useState('')
  const [tplDesc, setTplDesc] = useState('')
  const [tplBusy, setTplBusy] = useState(false)
  const [tplSuggestBusy, setTplSuggestBusy] = useState(false)
  const [tplApplyBook, setTplApplyBook] = useState('')

  const autoRan = useRef(false)

  const loadRules = useCallback(() => {
    setLoading(true)
    api.get<Settings>('/api/settings').then((s) => {
      const rs = s.text_rules || []
      setRules(rs); setSavedRules(rs)
    }).catch((e) => toast(e.message, 'error')).finally(() => setLoading(false))
  }, [])
  const loadAi = useCallback(() => {
    api.get<AiConfig>('/api/ai/config').then(setAi).catch(() => {})
    api.get<{ templates: LayoutTemplate[] }>('/api/ai/templates').then((r) => setTpls(r.templates || [])).catch(() => {})
  }, [])
  const loadBooks = useCallback(() => {
    api.get<BookListItem[]>('/api/books').then((bs) => {
      setBooks(bs)
      const want = params.get('book')
      setAiBook((cur) => cur || (want && bs.some((b) => b.id === want) ? want : (bs.find((b) => b.stage.parsed)?.id || bs[0]?.id || '')))
    }).catch(() => {})
  }, [params])

  useEffect(() => { loadRules(); loadAi(); loadBooks(); loadRecipes() }, [loadRules, loadAi, loadBooks, loadRecipes])

  useEffect(() => {
    if (!aiBook) return
    api.get<{ available: boolean; data: RulesAi | null }>(`/api/books/${aiBook}/ai/rules/latest`).then((r) => {
      if (r.available && r.data) { setSug(r.data); setSugSel(r.data.rules.map(() => true)) }
      else { setSug(null); setSugSel([]) }
    }).catch(() => {})
  }, [aiBook])

  // 从图书详情带 ?book=xx&ai=1 进来：自动发起一次 AI 找规则
  useEffect(() => {
    if (autoRan.current) return
    if (params.get('ai') !== '1') return
    if (!aiBook || books.length === 0) return
    autoRan.current = true
    const next = new URLSearchParams(params); next.delete('ai'); setParams(next, { replace: true })
    runAiRules(aiBook)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [aiBook, books])

  const rulesDirty = JSON.stringify(rules) !== JSON.stringify(savedRules)
  function addRule() { setRules([...rules, { find: '', replace: '', mode: 'replace', enabled: true }]) }
  function patchRule(i: number, patch: Partial<TextRule>) { setRules(rules.map((r, k) => k === i ? { ...r, ...patch } : r)) }
  function removeRule(i: number) { setRules(rules.filter((_, k) => k !== i)) }

  async function saveRules() {
    setSaving(true)
    try {
      const r = await api.put<Settings>('/api/settings', { text_rules: rules })
      const rs = r.text_rules || []
      setRules(rs); setSavedRules(rs); toast('规则已保存，下一次排版 / 重新处理自动生效', 'success')
    } catch (e: any) { toast(e.message, 'error') } finally { setSaving(false) }
  }

  async function rebuildAllIndex() {
    setIndexBusy(true)
    try {
      const r = await api.post<IndexAllResult>('/api/ai/index/all', {})
      toast(`已为 ${r.indexed ?? 0} 本书重建向量索引${r.failed && r.failed.length ? `，${r.failed.length} 本失败` : ''}`, r.failed && r.failed.length ? 'warn' : 'success')
    } catch (e: any) { toast(e.message, 'error') } finally { setIndexBusy(false) }
  }

  async function runAiRules(bookId: string = aiBook) {
    if (!bookId) { toast('请先选择一本书', 'warn'); return }
    setAiRulesBusy(true)
    try {
      const j = await api.post<Job>(`/api/books/${bookId}/ai/rules`, {})
      let cur = j
      for (let i = 0; i < 160 && (cur.status === 'queued' || cur.status === 'running'); i++) {
        await new Promise((r) => setTimeout(r, 1500))
        cur = await api.get<Job>(`/api/jobs/${j.id}`)
      }
      if (cur.status === 'succeeded') {
        const r = await api.get<{ available: boolean; data: RulesAi | null }>(`/api/books/${bookId}/ai/rules/latest`)
        if (r.available && r.data) { setSug(r.data); setSugSel(r.data.rules.map(() => true)); toast(`AI 给出 ${r.data.rules.length} 条候选规则，请逐条确认后采纳`, 'success') }
        else toast('任务完成但没有找到建议规则', 'warn')
      } else toast(`AI 找规则未完成：${cur.error || cur.status}`, 'error')
    } catch (e: any) { toast(e.message, 'error') } finally { setAiRulesBusy(false) }
  }

  async function applySug() {
    if (!sug) return
    const picked = sug.rules.filter((_, i) => sugSel[i]).map((r) => ({ find: r.find, replace: r.replace, mode: r.mode }))
    if (picked.length === 0) { toast('请至少勾选一条规则', 'warn'); return }
    setSugApplying(true)
    try {
      const r = await api.post<{ text_rules: TextRule[]; added: number; skipped: number }>(`/api/books/${aiBook}/ai/rules/apply`, { rules: picked })
      const rs = r.text_rules || []
      setRules(rs); setSavedRules(rs)
      toast(`已采纳 ${r.added} 条规则${r.skipped ? `（${r.skipped} 条已存在，已跳过）` : ''}；重新「仅排版」或「重新处理」后生效`, 'success')
    } catch (e: any) { toast(e.message, 'error') } finally { setSugApplying(false) }
  }

  async function saveTemplate() {
    if (!aiBook) { toast('请先选择来源书', 'warn'); return }
    if (!tplName.trim()) { toast('请填写模板名称', 'warn'); return }
    setTplBusy(true)
    try {
      const r = await api.post<{ template: LayoutTemplate }>('/api/ai/templates', { book_id: aiBook, name: tplName.trim(), description: tplDesc.trim() })
      toast(`模板「${r.template.name}」已保存（规则 ${r.template.rules_count ?? r.template.rules?.length ?? 0} 条）`, 'success')
      setTplName(''); setTplDesc(''); loadAi(); loadRules(); loadBooks()
    } catch (e: any) { toast(e.message, 'error') } finally { setTplBusy(false) }
  }
  async function suggestTemplateName() {
    if (!aiBook) { toast('请先选择书', 'warn'); return }
    setTplSuggestBusy(true)
    try {
      const r = await api.post<{ name: string; description: string }>('/api/ai/templates/suggest', { book_id: aiBook })
      setTplName(r.name || ''); setTplDesc(r.description || '')
      toast('AI 已给出模板名称和说明，可修改后保存', 'success')
    } catch (e: any) { toast(e.message, 'error') } finally { setTplSuggestBusy(false) }
  }
  async function applyTemplate(t: LayoutTemplate) {
    if (!tplApplyBook) { toast('请先选择要套用的目标书', 'warn'); return }
    setTplBusy(true)
    try {
      const r = await api.post<any>(`/api/ai/templates/${encodeURIComponent(t.name)}/apply`, { book_id: tplApplyBook })
      toast(`已套用到目标书：新增规则 ${r.rules_added ?? 0} 条（全局共 ${r.rules_total ?? 0} 条）；方案参数${r.plan_changed ? '已写入 plan.json' : '未改动（该书还没有方案）'}`, 'success')
      loadRules(); loadBooks()
    } catch (e: any) { toast(e.message, 'error') } finally { setTplBusy(false) }
  }
  async function deleteTemplate(t: LayoutTemplate) {
    if (!window.confirm(`确定删除模板「${t.name}」？`)) return
    try { await api.del(`/api/ai/templates/${encodeURIComponent(t.name)}`); toast('模板已删除', 'success'); loadAi() } catch (e: any) { toast(e.message, 'error') }
  }

  const curBook = books.find((b) => b.id === aiBook)
  const enabledCount = rules.filter((r) => r.enabled).length

  return (
    <div className="max-w-[1100px] mx-auto space-y-5">
      {/* 文本替换 / 删除规则 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line">
          <Type size={16} className="text-primary" />
          <span className="font-semibold">文本替换 / 删除规则</span>
          <span className="text-xs text-ink-muted font-normal ml-1">全局生效：每次「排版 / 一键流水线 / 重新处理」自动按顺序应用，无需重启</span>
          {rules.length > 0 && <Badge tone={rulesDirty ? 'amber' : 'gray'}>{enabledCount} / {rules.length} 条启用{rulesDirty ? ' · 有未保存修改' : ''}</Badge>}
        </div>
        <div className="p-4 space-y-3">
          {loading ? <div className="text-sm text-ink-muted flex items-center gap-2"><Spinner />加载中…</div> : rules.length === 0 ? (
            <div className="text-[13px] text-ink-muted border border-dashed border-line rounded-sm px-3 py-4 text-center">
              还没有规则。典型用法：把 OCR 噪声「生活7 kc5中」替换成「生活中」；把「微信:sm99878」替换为空（删除文字）；用「删除整块」去掉页脚广告行 / 斜向水印。
            </div>
          ) : (
            <div className="space-y-2">
              <div className="hidden md:grid md:grid-cols-[36px_150px_1fr_1fr_36px] gap-2 px-1 text-[12px] text-ink-muted">
                <span>启用</span><span>方式</span><span>查找内容（drop 支持正则）</span><span>替换为（留空 = 删除）</span><span />
              </div>
              {rules.map((r, i) => (
                <div key={i} className="grid grid-cols-1 md:grid-cols-[36px_150px_1fr_1fr_36px] gap-2 items-center rounded-sm border border-line/80 bg-surface-2/30 px-2 py-2">
                  <label className="flex items-center gap-1.5 text-[12.5px] text-ink-muted md:justify-center">
                    <input type="checkbox" checked={r.enabled} onChange={(e) => patchRule(i, { enabled: e.target.checked })} />
                    <span className="md:hidden">启用</span>
                  </label>
                  <select className="input h-8 text-[12.5px]" value={r.mode} onChange={(e) => patchRule(i, { mode: e.target.value as TextRule['mode'] })} title={RULE_MODE_OPTS.find((o) => o.v === r.mode)?.d}>
                    {RULE_MODE_OPTS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
                  </select>
                  <input className="input h-8 text-[12.5px] font-mono" placeholder={r.mode === 'regex' || r.mode === 'drop' ? '例如 微信[:：]\\s*\\w+' : '例如 生活7 kc5中'} value={r.find} onChange={(e) => patchRule(i, { find: e.target.value })} />
                  <input className="input h-8 text-[12.5px] font-mono" placeholder={r.mode === 'drop' ? '（整块删除时不用填）' : '留空 = 删除这段文字'} value={r.replace} disabled={r.mode === 'drop'} onChange={(e) => patchRule(i, { replace: e.target.value })} />
                  <button className="btn-ghost btn-sm !px-2 text-danger hover:bg-danger-soft" title="删除这条规则" onClick={() => removeRule(i)}><Trash2 size={14} /></button>
                </div>
              ))}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn-ghost btn-sm" onClick={addRule}><Plus size={13} />添加规则</button>
            <button className="btn-primary btn-sm" onClick={saveRules} disabled={!rulesDirty || saving}><Save size={13} />{saving ? '保存中…' : rulesDirty ? '保存规则' : '规则已保存'}</button>
            {rulesDirty && <button className="btn-ghost btn-sm" onClick={() => setRules(savedRules)}>放弃修改</button>}
            <span className="text-xs text-ink-muted">按列表从上到下依次执行；「替换 / 正则」只改文字，「删除整块」连块/行一起去掉（保真版式删整块，重排版式删整行）。修改后对下一次排版生效，不会改动已解析的 middle_json。</span>
          </div>
        </div>
      </div>

      {/* AI 找规则 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line">
          <Sparkles size={16} className="text-primary" />
          <span className="font-semibold">AI 找规则</span>
          <span className="text-xs text-ink-muted font-normal ml-1">从一本书抽样的 Markdown 里归纳候选规则，服务端全文回放统计命中，逐条勾选后才写入上方规则列表</span>
        </div>
        <div className="p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <select className="input h-8 text-[12.5px] max-w-[380px]" value={aiBook} onChange={(e) => setAiBook(e.target.value)} disabled={aiRulesBusy}>
              {books.length === 0 && <option value="">（书库为空）</option>}
              {books.map((b) => <option key={b.id} value={b.id}>{b.title}（{b.pages ?? '?'} 页{b.stage.parsed ? '' : ' · 未解析'}）</option>)}
            </select>
            <button className="btn-primary btn-sm" onClick={() => runAiRules()} disabled={aiRulesBusy || !aiBook}>
              {aiRulesBusy ? <Spinner size={13} /> : <Sparkles size={13} />}{aiRulesBusy ? 'AI 分析中（推理模型约 1 分钟）…' : '让 AI 找候选规则'}
            </button>
            {curBook && !curBook.stage.parsed && <span className="text-xs text-warning">这本书还没解析，AI 找规则需要先有 Markdown 产物</span>}
          </div>
          {sug ? (
            <div className="rounded-sm border border-primary/25 bg-primary-soft/25 p-3 space-y-2">
              <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
                <span className="font-medium">AI 候选规则 · {sug.rules.length} 条</span>
                <span className="text-ink-muted">模型 {sug.model} · {fmtTime(sug.generated_at)} · 抽样 {sug.sampled_lines}/{sug.total_lines} 行 · {sug.cached ? '命中缓存' : `耗时 ${(sug.latency_ms / 1000).toFixed(1)}s`}{sug.rejected.length > 0 ? ` · 回放丢弃 ${sug.rejected.length} 条` : ''}</span>
              </div>
              {sug.rules.length === 0 && <div className="text-[13px] text-ink-muted">AI 没有给出通过全文回放的规则。</div>}
              {sug.rules.map((r, i) => (
                <label key={i} className="flex items-start gap-2 rounded-sm bg-white border border-line/80 px-2.5 py-2 cursor-pointer">
                  <input type="checkbox" className="mt-0.5" checked={!!sugSel[i]} onChange={(e) => setSugSel((a) => a.map((v, k) => k === i ? e.target.checked : v))} />
                  <div className="flex-1 min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5 text-[12.5px]">
                      <Badge tone={r.mode === 'drop' ? 'amber' : r.mode === 'regex' ? 'blue' : 'gray'}>{RULE_MODE_OPTS.find((o) => o.v === r.mode)?.l || r.mode}</Badge>
                      <code className="font-mono text-[12px] bg-surface-2 px-1 rounded break-all">{r.find}</code>
                      <span className="text-ink-muted">→</span>
                      <code className="font-mono text-[12px] bg-surface-2 px-1 rounded break-all">{r.replace ? r.replace : '（空）'}</code>
                      <span className="text-ink-muted">· 全文命中 {r.hits} 行</span>
                    </div>
                    {r.reason && <div className="text-[12px] text-ink-muted leading-5">{r.reason}</div>}
                  </div>
                </label>
              ))}
              {sug.rejected.length > 0 && (
                <details className="text-[12px] text-ink-muted"><summary className="cursor-pointer">查看被全文回放丢弃的候选（{sug.rejected.length}）</summary>
                  <ul className="list-disc pl-5 mt-1 space-y-0.5">{sug.rejected.map((r, i) => <li key={i}><span className="font-mono">{r.find}</span>：{r.reason}</li>)}</ul>
                </details>
              )}
              {sug.rules.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <button className="btn-primary btn-sm" onClick={applySug} disabled={sugApplying || !sugSel.some(Boolean)}>{sugApplying ? <Spinner size={13} /> : <CheckCircle2 size={13} />}采纳所选（{sugSel.filter(Boolean).length} 条）</button>
                  <button className="btn-ghost btn-sm" onClick={() => setSugSel(sug.rules.map(() => true))}>全部勾选</button>
                  <button className="btn-ghost btn-sm" onClick={() => setSugSel(sug.rules.map(() => false))}>全部取消</button>
                  <span className="text-xs text-ink-muted">采纳后规则进入上方列表并保存；对已生成的成品不生效，需重新「仅排版」或「重新处理」</span>
                </div>
              )}
            </div>
          ) : (
            <div className="text-[12.5px] text-ink-muted">当前书还没有 AI 候选规则。点击上面的按钮从该书抽样分析；也可以去图书详情「AI 助手 → AI-03 可疑行清洗」逐行裁决后采纳为全局规则。</div>
          )}
        </div>
      </div>

      {/* 配方库（docs/14） */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line">
          <LayoutIcon size={16} className="text-primary" />
          <span className="font-semibold">配方库</span>
          <span className="text-xs text-ink-muted font-normal ml-1">配方 = 任务基参数 + 版式外观 + 页眉页脚水印 + 清洗规则；书默认跟随「默认配方」，在图书详情页改过方案才变为自定义</span>
        </div>
        <div className="p-4 space-y-2.5">
          {!recipeData || recipeData.items.length === 0 ? <div className="text-[13px] text-ink-muted">还没有配方。</div> : recipeData.items.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-md border border-line px-3 py-2.5">
              <div className="flex-1 min-w-[260px]">
                <div className="text-[13px] font-medium flex items-center gap-2">
                  {r.name}
                  {r.is_default && <Badge tone="green">默认配方</Badge>}
                  <span className="text-[11px] font-normal text-ink-muted">v{r.version} · {fmtTime(r.updated_at)}</span>
                </div>
                <div className="text-[12px] text-ink-muted mt-0.5">{r.description || '（无说明）'}</div>
                <div className="text-[11.5px] text-ink-muted mt-0.5">
                  {(r.summaries || []).join(' · ') || '全部跟随推荐'} · 清洗规则 {r.rules_count ?? 0} 条
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                {!r.is_default && r.id !== recipeData.default_id && (
                  <button className="btn-primary btn-sm" disabled={recipeBusy === `def:${r.id}`} onClick={async () => {
                    setRecipeBusy(`def:${r.id}`)
                    try { await api.post(`/api/recipes/${r.id}/default`); toast(`已把「${r.name}」设为默认配方：所有跟随默认的书将按它重算`, 'success'); loadRecipes(); loadRules() }
                    catch (e: any) { toast(e.message, 'error') } finally { setRecipeBusy('') }
                  }}>设为默认</button>
                )}
                {r.id !== recipeData.default_id && (
                  <button className="btn-ghost btn-sm text-danger hover:bg-danger-soft" disabled={recipeBusy === `del:${r.id}`} onClick={async () => {
                    setRecipeBusy(`del:${r.id}`)
                    try { await api.del(`/api/recipes/${r.id}`); toast(`已删除配方「${r.name}」，原本跟随它的书改为跟随默认配方`, 'info'); loadRecipes() }
                    catch (e: any) { toast(e.message, 'error') } finally { setRecipeBusy('') }
                  }}><Trash2 size={13} />删除</button>
                )}
              </div>
            </div>
          ))}
          <div className="text-[12px] text-ink-muted">新建配方：到「书库 → 某本书的详情页 → ② 排版方案」点「存为配方…」，即把该书已保存的方案 + 当前全局清洗规则存成可复用配方；批量排队时可在书库顶部选区直接选用配方。</div>
        </div>
      </div>

      {/* 版式模板库 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line">
          <TplIcon size={16} className="text-primary" />
          <span className="font-semibold">版式模板库（AI-13）</span>
          <span className="text-xs text-ink-muted font-normal ml-1">把一本书的文本规则 + 方案参数（版式/精度/OCR/清理项）存成模板，其他书一键套用</span>
          <button className="btn-ghost btn-sm ml-auto" onClick={rebuildAllIndex} disabled={indexBusy}><Database size={13} />{indexBusy ? '重建中…' : '重建全部向量索引'}</button>
        </div>
        <div className="p-4 space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-[1fr_1.2fr_auto] gap-2 items-end">
            <label className="block">
              <div className="label mb-1">来源书（取其文本规则与方案参数）</div>
              <select className="input w-full" value={aiBook} onChange={(e) => setAiBook(e.target.value)}>
                {books.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
              </select>
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="block"><div className="label mb-1">模板名称</div><input className="input w-full" placeholder="如：中文社科重排标准版" value={tplName} onChange={(e) => setTplName(e.target.value)} /></label>
              <label className="block"><div className="label mb-1">说明（可选）</div><input className="input w-full" placeholder="适用书籍与要点" value={tplDesc} onChange={(e) => setTplDesc(e.target.value)} /></label>
            </div>
            <div className="flex items-center gap-2">
              <button className="btn-ghost btn-sm" onClick={suggestTemplateName} disabled={tplSuggestBusy || !aiBook || !(ai?.ai_enabled && ai?.ai_has_key)}>{tplSuggestBusy ? <Spinner size={13} /> : <Sparkles size={13} />}{tplSuggestBusy ? 'AI 起名中…' : 'AI 起名与说明'}</button>
              <button className="btn-primary btn-sm" onClick={saveTemplate} disabled={tplBusy || !aiBook || !tplName.trim()}><Plus size={13} />保存为模板</button>
            </div>
          </div>
          <div className="flex items-end gap-2">
            <label className="block">
              <div className="label mb-1">套用目标书</div>
              <select className="input min-w-[220px]" value={tplApplyBook} onChange={(e) => setTplApplyBook(e.target.value)}>
                <option value="">选择目标书…</option>
                {books.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
              </select>
            </label>
            <span className="text-[12px] text-ink-muted pb-2">套用后会合并去重文本规则，并把模板的版式/精度/OCR/清理项写入目标书的 plan.json</span>
          </div>
          {tpls.length === 0 ? <div className="text-[13px] text-ink-muted py-3 border-t border-line/70">还没有模板。先在「来源书」选一本已配置好书，起个名字保存即可。</div> : (
            <div className="border border-line rounded-md overflow-hidden divide-y divide-line/70">
              {tpls.map((t) => (
                <div key={t.file} className="px-3 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5">
                  <div className="flex-1 min-w-[220px]">
                    <div className="text-[13px] font-medium flex items-center gap-2">{t.name}<span className="text-[11px] font-normal text-ink-muted">已套用 {t.used_count} 次 · {fmtTime(t.created_at)}</span></div>
                    <div className="text-[12px] text-ink-muted mt-0.5">{t.description || '（无说明）'}</div>
                    <div className="text-[11.5px] text-ink-muted mt-0.5">规则 {t.rules_count ?? t.rules?.length ?? 0} 条 · 版式 {t.layout || '—'} · 精度 {t.tier || '—'} · OCR {t.ocr_mode || '—'}</div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button className="btn-ghost btn-sm" onClick={() => applyTemplate(t)} disabled={tplBusy || !tplApplyBook}>套用</button>
                    <button className="btn-ghost btn-sm text-danger hover:bg-danger-soft" onClick={() => deleteTemplate(t)}><Trash2 size={13} />删除</button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
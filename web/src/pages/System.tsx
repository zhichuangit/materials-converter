import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { RefreshCw, CheckCircle2, XCircle, AlertTriangle, Settings2, RotateCcw, Save, SlidersHorizontal, Sparkles, Zap, Eraser, ArrowRight, Type, Trash2, HardDrive, FolderOpen } from 'lucide-react'
import { api } from '../api'
import { Badge, Spinner, toast } from '../components/ui'
import type { AiConfig, AiFeature, AiUsage, PreflightCheck, Settings, StorageInfo } from '../types'

const FEATURE_MODES: { v: AiFeature['mode']; l: string; d: string; cls: string }[] = [
  { v: 'auto', l: '自动 + 手动', d: '任务进行时自动触发，也可在图书详情手动运行', cls: 'bg-primary text-white border-primary' },
  { v: 'manual', l: '仅手动', d: '不自动触发，只在图书详情点击按钮运行', cls: 'bg-ink text-white border-ink' },
  { v: 'off', l: '关闭', d: '接口与任务都会拒绝（403 AI_FEATURE_OFF）', cls: 'bg-danger-soft text-danger border-danger/40' },
]
const FEATURE_GROUP_ORDER = ['方案与规则', '清洗与排版', '质检与诊断', '书籍信息', '检索与问答', '交互']

function featureSig(list?: AiFeature[]): string {
  return (list || []).map((f) => `${f.key}:${f.mode}`).join('|')
}

const EMPTY_SETTINGS: Settings = { default_layout: 'preserve', default_tier: '', default_ocr_mode: '', default_chunk_pages: '', text_rules: [], queue_paused: false }

const LAYOUT_OPTS = [
  ['preserve', '保真版式 preserve — 还原原书版面，适合教材/公式多的书（默认）'],
  ['reflow', '重排流式 reflow — 单栏重排，适合阅读/打印'],
] as const
const TIER_OPTS = [
  ['', '跟随脚本推荐'],
  ['flash', 'flash — 最快，最低精度（仅纯文字）'],
  ['basic', 'basic — 基础精度'],
  ['standard', 'standard — 标准精度'],
  ['advanced', 'advanced — 最高精度，最慢'],
] as const
const OCR_OPTS = [
  ['', '跟随脚本推荐'],
  ['auto', 'auto — 按页面是否有文字层自动切换'],
  ['txt', 'txt — 强制文本层抽取'],
  ['ocr', 'ocr — 强制 OCR（扫描件）'],
] as const

export default function System() {
  const [checks, setChecks] = useState<PreflightCheck[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [saved, setSaved] = useState<Settings | null>(null)
  const [form, setForm] = useState<Settings>(EMPTY_SETTINGS)
  const [saving, setSaving] = useState(false)

  // ---------------- 存储位置（input / output） ----------------
  const [storage, setStorage] = useState<StorageInfo | null>(null)
  const [inDir, setInDir] = useState('')
  const [outDir, setOutDir] = useState('')
  const [migrate, setMigrate] = useState(true)
  const [stSaving, setStSaving] = useState(false)
  const loadStorage = useCallback(() => {
    api.get<StorageInfo>('/api/storage').then((r) => { setStorage(r); setInDir(r.input.path); setOutDir(r.output.path) }).catch(() => {})
  }, [])
  useEffect(() => { loadStorage() }, [loadStorage])
  const stDirty = !!storage && (inDir.trim() !== storage.input.path || outDir.trim() !== storage.output.path)

  async function saveStorage() {
    setStSaving(true)
    try {
      const r = await api.post<StorageInfo>('/api/storage', { input_dir: inDir.trim(), output_dir: outDir.trim(), migrate })
      setStorage(r); setInDir(r.input.path); setOutDir(r.output.path)
      const moved = r.migrated ? Object.entries(r.migrated).map(([k, v]) => `${k === 'input' ? '输入' : '输出'} ${v} 项`).join('、') : ''
      if (r.warnings && r.warnings.length) toast(`存储位置已更新，但有提示：${r.warnings.join('；')}`, 'warn')
      else toast(moved ? `存储位置已更新，并迁移了已有文件（${moved}）` : '存储位置已更新', 'success')
    } catch (e: any) { toast(e.message, 'error') } finally { setStSaving(false) }
  }

  // ---------------- AI 辅助 ----------------
  const [ai, setAi] = useState<AiConfig | null>(null)
  const [aiForm, setAiForm] = useState<AiConfig | null>(null)
  const [keyInput, setKeyInput] = useState('')
  const [aiSaving, setAiSaving] = useState(false)
  const [aiTesting, setAiTesting] = useState(false)
  const [aiTest, setAiTest] = useState<{ ok: boolean; text: string } | null>(null)
  const [usage, setUsage] = useState<AiUsage | null>(null)

  const loadAi = useCallback(() => {
    api.get<AiConfig>('/api/ai/config').then((c) => { setAi(c); setAiForm(c) }).catch(() => {})
    api.get<AiUsage>('/api/ai/usage').then(setUsage).catch(() => {})
  }, [])
  useEffect(() => { loadAi() }, [loadAi])

  const aiDirty = !!ai && !!aiForm && (
    aiForm.ai_enabled !== ai.ai_enabled || aiForm.ai_base_url !== ai.ai_base_url || aiForm.ai_model !== ai.ai_model ||
    aiForm.ai_vision_model !== ai.ai_vision_model || Number(aiForm.ai_timeout_s) !== Number(ai.ai_timeout_s) ||
    Number(aiForm.ai_max_tokens) !== Number(ai.ai_max_tokens) || Number(aiForm.ai_monthly_budget) !== Number(ai.ai_monthly_budget) ||
    Number(aiForm.ai_price_in) !== Number(ai.ai_price_in) || Number(aiForm.ai_price_out) !== Number(ai.ai_price_out) || !!keyInput.trim() ||
    featureSig(aiForm.ai_features) !== featureSig(ai.ai_features)
  )
  function patchAi(patch: Partial<AiConfig>) { if (aiForm) setAiForm({ ...aiForm, ...patch }) }
  function setFeatureMode(key: string, mode: AiFeature['mode']) {
    if (!aiForm?.ai_features) return
    patchAi({ ai_features: aiForm.ai_features.map((f) => f.key === key ? { ...f, mode } : f) })
  }
  function resetFeatureDefaults() {
    if (!aiForm?.ai_features) return
    patchAi({ ai_features: aiForm.ai_features.map((f) => ({ ...f, mode: f.default })) })
  }

  async function saveAi(extra: Record<string, any> = {}) {
    if (!aiForm) return
    setAiSaving(true)
    try {
      const body: Record<string, any> = {
        ai_enabled: aiForm.ai_enabled, ai_base_url: aiForm.ai_base_url, ai_model: aiForm.ai_model, ai_vision_model: aiForm.ai_vision_model,
        ai_timeout_s: Number(aiForm.ai_timeout_s), ai_max_tokens: Number(aiForm.ai_max_tokens), ai_monthly_budget: Number(aiForm.ai_monthly_budget),
        ai_price_in: Number(aiForm.ai_price_in), ai_price_out: Number(aiForm.ai_price_out), ...extra,
      }
      if (aiForm.ai_features) body.ai_features = Object.fromEntries(aiForm.ai_features.map((f) => [f.key, f.mode]))
      if (keyInput.trim()) body.ai_api_key = keyInput.trim()
      const r = await api.put<AiConfig>('/api/ai/config', body)
      setAi(r); setAiForm(r); setKeyInput(''); toast('AI 配置已保存', 'success')
      if (extra.clear_key || keyInput.trim()) loadAi()
    } catch (e: any) { toast(e.message, 'error') } finally { setAiSaving(false) }
  }

  async function testAi() {
    if (!aiForm) return
    setAiTesting(true); setAiTest(null)
    try {
      const body: Record<string, any> = { ai_base_url: aiForm.ai_base_url, ai_model: aiForm.ai_model, ai_timeout_s: Number(aiForm.ai_timeout_s) }
      if (keyInput.trim()) body.ai_api_key = keyInput.trim()
      const r = await api.post<any>('/api/ai/test', body)
      if (r.ok) { setAiTest({ ok: true, text: `连接成功 · 模型 ${r.model} · 延迟 ${r.latency_ms} ms · 端点 ${r.endpoint}` }); loadAi() }
      else setAiTest({ ok: false, text: r.error || '连接失败' })
    } catch (e: any) { setAiTest({ ok: false, text: e.message }) } finally { setAiTesting(false) }
  }

  async function clearAiCache() {
    try { const r = await api.del<{ removed: number }>('/api/ai/cache'); toast(`已清空 AI 缓存 ${r.removed} 条`, 'success') } catch (e: any) { toast(e.message, 'error') }
  }

  const loadPf = useCallback(() => {
    setLoading(true)
    api.get<{ checks: PreflightCheck[] }>('/api/system/preflight').then((r) => setChecks(r.checks)).catch((e) => toast(e.message, 'error')).finally(() => setLoading(false))
  }, [])
  useEffect(() => {
    loadPf()
    api.get<Settings>('/api/settings').then((s) => { const v = { ...s, default_layout: s.default_layout || 'preserve' }; setSaved(v); setForm(v) }).catch(() => {})
  }, [loadPf])

  const dirty = !!saved && (
    form.default_layout !== saved.default_layout || form.default_tier !== saved.default_tier ||
    form.default_ocr_mode !== saved.default_ocr_mode || String(form.default_chunk_pages ?? '') !== String(saved.default_chunk_pages ?? '')
  )

  async function save(payload: Settings = form) {
    setSaving(true)
    try {
      // 只提交新书默认方案字段；text_rules 由「清洗规则」页单独维护
      const r = await api.put<Settings>('/api/settings', {
        default_layout: payload.default_layout, default_tier: payload.default_tier,
        default_ocr_mode: payload.default_ocr_mode, default_chunk_pages: payload.default_chunk_pages === '' ? '' : Number(payload.default_chunk_pages),
      })
      setSaved(r); setForm(r); toast('设置已保存', 'success')
    } catch (e: any) { toast(e.message, 'error') } finally { setSaving(false) }
  }

  function restore() {
    const empty = { ...EMPTY_SETTINGS, text_rules: form.text_rules || [], queue_paused: saved?.queue_paused ?? false }
    setForm(empty)
    save(empty)
  }

  const icon = (s: string) => s === 'ok' ? <CheckCircle2 size={18} className="text-success" /> : s === 'warn' ? <AlertTriangle size={18} className="text-warning" /> : <XCircle size={18} className="text-danger" />

  return (
    <div className="max-w-[1100px] mx-auto space-y-5">
      {/* 新书默认方案 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line">
          <SlidersHorizontal size={16} className="text-primary" />
          <span className="font-semibold">新书默认方案</span>
          <span className="text-xs text-ink-muted font-normal ml-1">脚本生成推荐方案后，用这里的值覆盖；留「跟随脚本推荐」则不改</span>
        </div>
        <div className="p-4 grid grid-cols-1 md:grid-cols-2 gap-4">
          <label className="block">
            <div className="label mb-1">默认排版路线 layout</div>
            <select className="input w-full" value={form.default_layout} onChange={(e) => setForm({ ...form, default_layout: e.target.value })}>
              {LAYOUT_OPTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="block">
            <div className="label mb-1">默认解析精度 tier</div>
            <select className="input w-full" value={form.default_tier} onChange={(e) => setForm({ ...form, default_tier: e.target.value })}>
              {TIER_OPTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="block">
            <div className="label mb-1">默认 OCR 模式 ocr_mode</div>
            <select className="input w-full" value={form.default_ocr_mode} onChange={(e) => setForm({ ...form, default_ocr_mode: e.target.value })}>
              {OCR_OPTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="block">
            <div className="label mb-1">默认每块页数 chunk_pages</div>
            <input type="number" min={0} max={1000} placeholder="留空 = 跟随脚本推荐（0 表示整本不分块）" className="input w-full" value={form.default_chunk_pages} onChange={(e) => setForm({ ...form, default_chunk_pages: e.target.value })} />
            <div className="text-[11.5px] text-ink-muted mt-1">0 = 整本一起解析；填入正整数如 20 = 每 20 页一个断点（可续跑，适合大书）</div>
          </label>
        </div>
        <div className="px-4 py-3 border-t border-line flex flex-wrap items-center gap-2">
          <button className="btn-primary btn-sm" onClick={() => save()} disabled={!dirty || saving}><Save size={13} />{saving ? '保存中…' : dirty ? '保存设置' : '已保存'}</button>
          <button className="btn-ghost btn-sm" onClick={restore} disabled={saving}><RotateCcw size={13} />全部恢复「跟随脚本推荐」</button>
          <span className="text-xs text-ink-muted">只影响：上传时自动生成的方案、以及以后点「生成方案」/流水线里首次生成的方案；已存在的书不受影响，书详情页里仍可单独修改。</span>
        </div>
      </div>

      {/* 清洗规则入口提示 */}
      <div className="card px-4 py-3 flex flex-wrap items-center gap-3 text-[13px]">
        <Type size={16} className="text-primary" />
        <span className="font-medium">文本替换 / 删除规则、AI 找规则、版式模板库</span>
        <span className="text-ink-muted text-[12.5px]">已迁到独立页面维护：这些是高频的清洗配置，和这里的低频环境设置分开，各自一套保存按钮。</span>
        <Link to="/rules" className="btn-ghost btn-sm ml-auto">去清洗规则<ArrowRight size={13} /></Link>
      </div>

      {/* AI 辅助 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line">
          <Sparkles size={16} className="text-primary" />
          <span className="font-semibold">AI 辅助（DeepSeek / OpenAI 兼容）</span>
          <span className="text-xs text-ink-muted font-normal ml-1">AI 只出建议不直接改产物；关闭或调用失败时自动退回纯规则流程</span>
          <span className="ml-auto">{ai && (ai.ai_enabled && ai.ai_has_key ? <Badge tone="green">已启用</Badge> : <Badge tone="gray">未启用</Badge>)}</span>
        </div>
        <div className="p-4 space-y-3">
          {!aiForm ? <div className="text-sm text-ink-muted flex items-center gap-2"><Spinner />加载中…</div> : (
            <>
              <label className="flex items-start gap-2 text-[13px] cursor-pointer select-none">
                <input type="checkbox" className="mt-1" checked={aiForm.ai_enabled} onChange={(e) => patchAi({ ai_enabled: e.target.checked })} />
                <span><span className="font-medium">启用 AI 辅助</span><span className="block text-xs text-ink-muted mt-0.5">开启后「AI 复核方案」「AI 找候选规则」可用；生成方案时若规则存在不确定点（公式/临界指标/图文混排）会自动追加一次 AI 复核（只写 plan.ai.json 建议文件，不改方案）。按量计费，文本样张会发送到下方地址；填本地模型地址可完全不出网。</span></span>
              </label>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <label className="block md:col-span-2">
                  <div className="label mb-1">服务地址 base_url</div>
                  <input className="input w-full font-mono text-[12.5px]" placeholder="https://api.deepseek.com 或 http://127.0.0.1:11434/v1" value={aiForm.ai_base_url} onChange={(e) => patchAi({ ai_base_url: e.target.value })} />
                  <div className="text-[11.5px] text-ink-muted mt-1">可直接粘贴完整 …/chat/completions 地址（保存时自动规范化）；当前调用端点：<span className="font-mono">{ai?.ai_endpoint || '—'}</span></div>
                </label>
                <label className="block">
                  <div className="label mb-1">API Key</div>
                  <input type="password" autoComplete="off" className="input w-full font-mono text-[12.5px]" placeholder={ai?.ai_has_key ? `已保存 ${ai.ai_key_mask}（留空 = 不修改）` : 'sk-…'} value={keyInput} onChange={(e) => setKeyInput(e.target.value)} />
                </label>
                <label className="block">
                  <div className="label mb-1">模型 model</div>
                  <input className="input w-full font-mono text-[12.5px]" placeholder="deepseek-flash" value={aiForm.ai_model} onChange={(e) => patchAi({ ai_model: e.target.value })} />
                  <div className="text-[11.5px] text-ink-muted mt-1">推理模型（如 deepseek-flash）会先消耗「思考 token」，输出额度不够时已自动翻倍重试</div>
                </label>
                <label className="block">
                  <div className="label mb-1">视觉模型 vision_model（AI-05 看图用）</div>
                  <input className="input w-full font-mono text-[12.5px]" placeholder="deepseek-flash（留空 = 未配置，AI-05 不可用）" value={aiForm.ai_vision_model} onChange={(e) => patchAi({ ai_vision_model: e.target.value })} />
                  <div className="text-[11.5px] text-ink-muted mt-1">deepseek-flash 已支持图片输入（OpenAI 兼容 image_url/base64），填同一模型名即可做版面视觉审查</div>
                </label>
                <label className="block">
                  <div className="label mb-1">超时（秒）</div>
                  <input type="number" className="input w-full" min={5} max={600} value={aiForm.ai_timeout_s} onChange={(e) => patchAi({ ai_timeout_s: Number(e.target.value) })} />
                </label>
                <label className="block">
                  <div className="label mb-1">最大输出 token</div>
                  <input type="number" className="input w-full" min={64} max={32768} value={aiForm.ai_max_tokens} onChange={(e) => patchAi({ ai_max_tokens: Number(e.target.value) })} />
                </label>
                <label className="block">
                  <div className="label mb-1">月预算上限（元，0 = 不限）</div>
                  <input type="number" className="input w-full" min={0} step={0.5} value={aiForm.ai_monthly_budget} onChange={(e) => patchAi({ ai_monthly_budget: Number(e.target.value) })} />
                </label>
                <div className="grid grid-cols-2 gap-3">
                  <label className="block"><div className="label mb-1">输入单价（元/百万 token）</div><input type="number" className="input w-full" min={0} step={0.1} value={aiForm.ai_price_in} onChange={(e) => patchAi({ ai_price_in: Number(e.target.value) })} /></label>
                  <label className="block"><div className="label mb-1">输出单价（元/百万 token）</div><input type="number" className="input w-full" min={0} step={0.1} value={aiForm.ai_price_out} onChange={(e) => patchAi({ ai_price_out: Number(e.target.value) })} /></label>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button className="btn-primary btn-sm" onClick={() => saveAi()} disabled={!aiDirty || aiSaving}><Save size={13} />{aiSaving ? '保存中…' : aiDirty ? '保存 AI 配置' : '已保存'}</button>
                <button className="btn-ghost btn-sm" onClick={testAi} disabled={aiTesting || !aiForm.ai_base_url || !aiForm.ai_model}>{aiTesting ? <Spinner size={13} /> : <Zap size={13} />}{aiTesting ? '测试中…' : '测试连接'}</button>
                {ai?.ai_has_key && <button className="btn-ghost btn-sm text-danger hover:bg-danger-soft" onClick={() => { if (window.confirm('确定清除已保存的 API Key？')) saveAi({ clear_key: true }) }} disabled={aiSaving}><Trash2 size={13} />清除 Key</button>}
                <button className="btn-ghost btn-sm" onClick={clearAiCache}><Eraser size={13} />清空 AI 缓存</button>
                <span className="text-xs text-ink-muted">相同输入命中缓存，不重复计费</span>
              </div>
              {aiTest && <div className={`text-[12.5px] rounded-sm px-3 py-2 border break-all ${aiTest.ok ? 'border-success/30 bg-success-soft/50 text-success' : 'border-danger/30 bg-danger-soft/50 text-danger'}`}>{aiTest.text}</div>}
              {usage && (
                <div className="text-[12.5px] text-ink-muted rounded-sm bg-surface-2/50 px-3 py-2 leading-5">
                  本月调用 <b className="text-ink">{usage.month.calls}</b> 次（缓存命中 {usage.month.cached} 次）· 输入 {usage.month.prompt_tokens.toLocaleString()} / 输出 {usage.month.completion_tokens.toLocaleString()} token · 估算费用 <b className="text-ink">¥{usage.month.cost.toFixed(3)}</b>
                  {Object.keys(usage.by_task || {}).length > 0 && <span>（{Object.entries(usage.by_task).map(([k, v]) => `${k} ${v.calls}次 ¥${v.cost.toFixed(3)}`).join(' · ')}）</span>}
                  <span className="ml-1">· 今日 {usage.today.calls} 次 ¥{usage.today.cost.toFixed(3)}</span>
                </div>
              )}

              {/* 功能开关矩阵 */}
              <div className="border border-line rounded-md overflow-hidden">
                <div className="px-3 py-2 bg-surface-2/40 flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-semibold">AI 功能开关</span>
                  <span className="text-[11.5px] text-ink-muted">每个能力可独立设为「自动 + 手动 / 仅手动 / 关闭」；修改后需点击上方「保存 AI 配置」生效</span>
                  <div className="ml-auto flex items-center gap-1.5">
                    <button className="btn-ghost btn-sm" onClick={resetFeatureDefaults}><RotateCcw size={12} />恢复默认</button>
                    <button className="btn-primary btn-sm" onClick={() => saveAi()} disabled={!aiDirty || aiSaving}><Save size={12} />{aiSaving ? '保存中…' : aiDirty ? '保存开关' : '已保存'}</button>
                  </div>
                </div>
                <div className="px-3 py-2 text-[11.5px] text-ink-muted flex flex-wrap gap-x-4 gap-y-1 bg-surface-2/25 border-b border-line/70">
                  {FEATURE_MODES.map((m) => <span key={m.v}><b className="text-ink">{m.l}</b>：{m.d}</span>)}
                  <span>总开关「启用 AI 辅助」关闭时，所有 AI 能力一律不可用；另可在每本书详情页单独「停用本书 AI」。</span>
                </div>
                {(aiForm.ai_features || []).length === 0 && <div className="px-3 py-4 text-sm text-ink-muted">后端未返回功能列表，请确认服务已更新。</div>}
                {FEATURE_GROUP_ORDER.filter((g) => (aiForm.ai_features || []).some((f) => f.group === g)).map((g) => (
                  <div key={g}>
                    <div className="px-3 py-1.5 text-[12px] font-medium text-ink-muted bg-surface-2/40 border-b border-line/60">{g}</div>
                    <div className="divide-y divide-line/60">
                      {(aiForm.ai_features || []).filter((f) => f.group === g).map((f) => (
                        <div key={f.key} className="px-3 py-2.5 flex flex-col lg:flex-row lg:items-center gap-2 lg:gap-4">
                          <div className="flex-1 min-w-0">
                            <div className="text-[13px] font-medium flex items-center gap-1.5">
                              {f.name}
                              {f.mode !== f.default && <span className="text-[11px] font-normal text-warning">已偏离默认（默认 {f.default === 'auto' ? '自动' : f.default === 'manual' ? '仅手动' : '关闭'}）</span>}
                            </div>
                            <div className="text-[12px] text-ink-muted leading-5 mt-0.5">{f.desc}</div>
                          </div>
                          <div className="flex items-center gap-1 shrink-0 self-start lg:self-auto">
                            {FEATURE_MODES.map((m) => (
                              <button key={m.v} title={m.d} onClick={() => setFeatureMode(f.key, m.v)}
                                className={`px-2.5 h-7 rounded-sm border text-[12px] transition-colors ${f.mode === m.v ? m.cls : 'border-line text-ink-muted hover:bg-surface-2'}`}>{m.l}</button>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>

      {/* 存储位置 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line">
          <HardDrive size={16} className="text-primary" />
          <span className="font-semibold">存储位置（input / output 目录）</span>
          <span className="text-xs text-ink-muted font-normal ml-1">改完保存即生效、无需重启；有任务排队或运行中时不可修改</span>
          {storage?.busy && <span className="ml-auto"><Badge tone="amber">队列忙，暂不可改</Badge></span>}
        </div>
        <div className="p-4 space-y-3">
          {!storage ? <div className="text-sm text-ink-muted flex items-center gap-2"><Spinner />加载中…</div> : (
            <>
              <div className="grid grid-cols-1 gap-3">
                {([
                  ['输入目录 input', '存上传的原始 PDF 副本（每本书一个子文件夹）', inDir, setInDir, storage.input],
                  ['输出目录 output', '存解析中间产物、方案、成品 PDF、质检与 AI 产物（体积大头）', outDir, setOutDir, storage.output],
                ] as const).map(([label, hint, val, setter, info]) => (
                  <div key={label}>
                    <div className="flex items-center gap-2 mb-1">
                      <span className="label mb-0">{label}</span>
                      {info.is_default ? <Badge tone="gray">默认位置</Badge> : <Badge tone="blue">自定义位置</Badge>}
                      <span className="text-[11.5px] text-ink-muted truncate">{hint}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="relative flex-1 min-w-[280px]">
                        <FolderOpen size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-muted" />
                        <input className="input w-full pl-8 font-mono text-[12.5px]" value={val} spellCheck={false}
                          onChange={(e) => setter(e.target.value)} placeholder={info.default} disabled={stSaving || !!storage.busy} />
                      </div>
                      <button type="button" className="btn-ghost btn-sm" disabled={stSaving || !!storage.busy || val.trim() === info.default}
                        onClick={() => setter(info.default)} title="恢复为项目内的默认目录"><RotateCcw size={13} />默认</button>
                    </div>
                    <div className="text-[11.5px] text-ink-muted mt-1">默认：<span className="font-mono">{info.default}</span></div>
                  </div>
                ))}
              </div>
              <label className="flex items-start gap-2 text-[13px] cursor-pointer select-none">
                <input type="checkbox" className="mt-1" checked={migrate} onChange={(e) => setMigrate(e.target.checked)} disabled={stSaving || !!storage.busy} />
                <span>
                  <span className="font-medium">同时把现有 input / output 里的文件迁移到新位置</span>
                  <span className="block text-xs text-ink-muted mt-0.5">
                    推荐勾选：旧书已解析的产物和上传的源文件会整体移动过去，已有书籍无需重新处理；目标文件夹里若有同名内容会提示冲突并拒绝迁移。不勾选则仅对新上传 / 新任务生效，旧书产物仍留在原目录、应用不再读取。
                  </span>
                </span>
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <button className="btn-primary btn-sm" onClick={saveStorage} disabled={!stDirty || stSaving || !!storage.busy}>
                  <Save size={13} />{stSaving ? '保存并迁移中…' : '保存位置'}{stDirty ? ' *' : ''}
                </button>
                <button className="btn-ghost btn-sm" onClick={() => { setInDir(storage.input.path); setOutDir(storage.output.path) }} disabled={!stDirty || stSaving}>放弃修改</button>
                <span className="text-[12px] text-ink-muted">当前 {storage.books} 本书；路径请填绝对路径，如 <span className="font-mono">D:\BookForge\output</span></span>
              </div>
            </>
          )}
        </div>
      </div>

      {/* 队列说明 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center gap-2 border-b border-line font-semibold"><Settings2 size={16} className="text-primary" />任务队列</div>
        <div className="p-4 text-[13px] text-ink-muted leading-6 flex flex-wrap items-center justify-between gap-3">
          <div>
            单并发（GPU 互斥）· 队列状态 <b className="text-ink">{saved?.queue_paused ? '已暂停' : '运行中'}</b>。<br />
            暂停/继续、调整排队顺序、清空排队、批量排队都在「任务队列」页面操作。
          </div>
          <a className="btn-ghost btn-sm" href="/queue">打开任务队列</a>
        </div>
      </div>

      {/* 环境自检 */}
      <div className="card">
        <div className="px-4 h-12 flex items-center justify-between border-b border-line">
          <div className="font-semibold">运行环境自检</div>
          <button className="btn-ghost btn-sm" onClick={loadPf} disabled={loading}>{loading ? <Spinner size={14} /> : <RefreshCw size={14} />}重新检测</button>
        </div>
        {!checks && <div className="p-8 text-sm text-ink-muted flex items-center gap-2"><Spinner />检测中（GPU 探测首次可能需要几秒）…</div>}
        <div className="divide-y divide-line/70">
          {(checks || []).map((c) => (
            <div key={c.id} className="px-4 py-3 flex items-start gap-3">
              <span className="mt-0.5">{icon(c.status)}</span>
              <div className="flex-1 min-w-0">
                <div className="text-sm font-medium">{c.name}</div>
                <div className="text-[12.5px] text-ink-muted break-all font-mono leading-5 mt-0.5">{c.detail}</div>
                {c.status !== 'ok' && c.fix_hint && <div className="text-[12.5px] text-warning mt-1">建议修复：{c.fix_hint}</div>}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card p-4 text-[12.5px] text-ink-muted leading-6">
        <div className="font-semibold text-ink text-sm mb-1.5">部署信息</div>
        <div>后端：FastAPI + SQLite（<span className="font-mono">data\bookforge.db</span>，设置存 <span className="font-mono">settings</span> 表，保存即生效、无需重启），默认监听 <span className="font-mono">127.0.0.1:8765</span>，同时托管前端构建产物 <span className="font-mono">web\dist</span>。</div>
        <div>MinerU 使用独立配置 <span className="font-mono">data\runtime\mineru-config.yaml</span>（通过 MINERU_CONFIG 注入，每次启动自动重新生成），不会修改主目录 <span className="font-mono">~/.mineru/config.yaml</span>。</div>
        <div>输出目录：<span className="font-mono">output\&lt;书名&gt;\</span>；上传的源文件：<span className="font-mono">input\&lt;书名&gt;\</span>；任务日志：<span className="font-mono">logs\jobs\</span>。</div>
        <div>接口文档：<a className="text-primary hover:underline" href="/docs" target="_blank" rel="noreferrer">/docs</a>（FastAPI 自动生成的 Swagger）。</div>
      </div>
    </div>
  )
}
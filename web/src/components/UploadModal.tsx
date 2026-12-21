import { useMemo, useRef, useState } from 'react'
import {
  FileText, FileType, FileCode, FileImage, UploadCloud, CheckCircle2, XCircle, X, ArrowUp, ArrowDown, Images,
} from 'lucide-react'
import { Modal, ProgressBar, toast } from './ui'
import { fmtBytes, uploadWithProgress } from '../api'
import type { BookDetail } from '../types'

type Mode = 'pdf' | 'word' | 'image' | 'md'

const PDF_EXTS = ['.pdf']
const WORD_EXTS = ['.docx', '.doc']
const IMAGE_EXTS = ['.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif']
const MD_EXTS = ['.md', '.markdown', '.mdown', '.mkd']
const MAX_IMAGES = 300
const MAX_MD_FILES = 300
const MAX_BYTES = 1024 ** 3

const MODES: { key: Mode; label: string; icon: typeof FileText; accept: string; drop: string; hint: string }[] = [
  {
    key: 'pdf', label: 'PDF 文档', icon: FileText, accept: '.pdf,application/pdf',
    drop: '把 PDF 拖到这里，或', hint: '单个 PDF，最大 1 GB。上传后自动体检并生成方案。',
  },
  {
    key: 'word', label: 'Word 文档', icon: FileType,
    accept: '.docx,.doc,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/msword',
    drop: '把 Word 文档拖到这里，或', hint: '单个 .docx / .doc，最大 1 GB。上传后自动转成 PDF，再体检并生成方案。',
  },
  {
    key: 'image', label: '图片（多选）', icon: FileImage,
    accept: `${IMAGE_EXTS.join(',')},image/*`,
    drop: '把一张或多张图片拖到这里，或', hint: '可一次选多张（最多 300 张），按文件名自然顺序合并成「一本书」，每张图片一页。',
  },
  {
    key: 'md', label: 'Markdown 文档', icon: FileCode,
    accept: `${MD_EXTS.join(',')},.md,.markdown,text/markdown,text/x-markdown`,
    drop: '把一个或多个 Markdown 拖到这里，或', hint: '可一次选多个 .md / .markdown（最多 300 个），按文件名自然顺序合并成「一本书」，再转成 PDF。',
  },
]

const extOf = (name: string) => {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i).toLowerCase() : ''
}
// 自然排序：第2页 排在 第10页 前面
const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })
const sortNatural = (list: File[]) => [...list].sort((a, b) => collator.compare(a.name, b.name))
const sameFile = (a: File, b: File) => a.name === b.name && a.size === b.size && a.lastModified === b.lastModified

export default function UploadModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: (bookId: string) => void }) {
  const [mode, setMode] = useState<Mode>('pdf')
  const [picked, setPicked] = useState<File[]>([])
  const [title, setTitle] = useState('')
  const [drag, setDrag] = useState(false)
  const [stage, setStage] = useState<'idle' | 'uploading' | 'profiling' | 'done' | 'error'>('idle')
  const [pct, setPct] = useState(0)
  const [err, setErr] = useState('')
  const [result, setResult] = useState<BookDetail | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  const meta = MODES.find((m) => m.key === mode)!
  const isMulti = mode === 'image' || mode === 'md'
  const unit = mode === 'image' ? '张图片' : '个 Markdown 文件'
  const busy = stage === 'uploading' || stage === 'profiling'
  const totalBytes = useMemo(() => picked.reduce((n, f) => n + f.size, 0), [picked])
  const defaultTitle = useMemo(() => {
    if (!picked.length) return ''
    return picked[0].name.replace(/\.[^.]+$/, '')
  }, [picked])

  function reset() {
    setPicked([]); setTitle(''); setStage('idle'); setPct(0); setErr(''); setResult(null); setDrag(false)
  }
  function close() { if (busy) return; reset(); onClose() }
  function switchMode(m: Mode) {
    if (busy || m === mode) return
    setMode(m); setPicked([]); setTitle(''); setErr(''); setStage('idle'); setPct(0); setResult(null); setDrag(false)
  }

  function fail(msg: string) { setErr(msg); setStage('error') }

  function pick(list: FileList | File[] | null | undefined) {
    const arr = Array.from(list || [])
    if (!arr.length) return
    if (isMulti) {
      const okExts = mode === 'image' ? IMAGE_EXTS : MD_EXTS
      const maxN = mode === 'image' ? MAX_IMAGES : MAX_MD_FILES
      const bad = arr.find((f) => !okExts.includes(extOf(f.name)))
      if (bad) return fail(mode === 'image'
        ? `不支持的图片格式：${bad.name}。仅支持 png / jpg / jpeg / webp / bmp / tif / tiff / gif`
        : `不支持的文件：${bad.name}。Markdown 仅支持 .md / .markdown / .mdown / .mkd`)
      const merged: File[] = [...picked]
      for (const f of arr) if (!merged.some((x) => sameFile(x, f))) merged.push(f)
      if (merged.length > maxN) return fail(`一次最多合并 ${maxN} ${unit}（当前已选 ${merged.length} 个）`)
      const sorted = sortNatural(merged)  // 始终按文件名自然排序；之后可在「合并顺序」里手动上移/下移
      const total = sorted.reduce((n, f) => n + f.size, 0)
      if (total > MAX_BYTES) return fail(`${mode === 'image' ? '图片' : 'Markdown'}总大小 ${fmtBytes(total)} 超过 1 GB 上限`)
      setErr(''); setStage('idle'); setPicked(sorted)
      return
    }
    if (arr.length > 1) {
      return fail(mode === 'pdf'
        ? 'PDF 一次只能上传一个文件；批量导入请用「导入文件夹」'
        : 'Word 一次只能上传一个文档；多个 Markdown 或多张图片请切到对应标签后一次选中')
    }
    const f = arr[0]
    const okExts = mode === 'pdf' ? PDF_EXTS : WORD_EXTS
    if (!okExts.includes(extOf(f.name))) {
      return fail(mode === 'pdf' ? '只支持 .pdf 文件' : '只支持 .docx / .doc 格式的 Word 文档')
    }
    if (f.size > MAX_BYTES) return fail('文件超过 1 GB 上限')
    setErr(''); setStage('idle'); setPicked([f])
  }

  function move(i: number, dir: -1 | 1) {
    const j = i + dir
    if (j < 0 || j >= picked.length) return
    const next = [...picked]
    ;[next[i], next[j]] = [next[j], next[i]]
    setPicked(next)
  }
  function removeAt(i: number) {
    setPicked(picked.filter((_, k) => k !== i)); setErr(''); if (stage === 'error') setStage('idle')
  }

  async function start() {
    if (!picked.length) return
    setStage('uploading'); setPct(0); setErr('')
    try {
      const payload = isMulti ? picked : picked[0]
      const fields: Record<string, string> = isMulti ? { title: title.trim() } : {}
      const res = await uploadWithProgress<BookDetail>('/api/books/upload', payload, (p) => setPct(p), fields)
      setResult(res); setStage('done')
      const n = picked.length
      const doneMsg = isMulti && n > 1
        ? (mode === 'image' ? `已把 ${n} 张图片合并为一本书并完成体检` : `已把 ${n} 个 Markdown 合并为一本书并完成体检`)
        : (mode === 'md' ? 'Markdown 已转为图书并完成体检' : '上传并体检完成')
      if (res.profile_error) toast('上传成功，但体检失败：' + res.profile_error, 'warn')
      else toast(res.duplicate ? '这本书库里已有，已定位到原书' : doneMsg, 'success')
    } catch (e: any) {
      setErr(e?.message || '上传失败'); setStage('error')
    }
  }

  const workingText = mode === 'word'
    ? '上传完成，正在把 Word 转成 PDF 并体检（读取页数/页面尺寸/判定图书类型）…'
    : mode === 'image'
      ? `上传完成，正在把 ${picked.length} 张图片合并为 PDF 并体检（读取页数/页面尺寸/判定图书类型）…`
      : mode === 'md'
        ? `上传完成，正在把 ${picked.length > 1 ? `${picked.length} 个 Markdown 合并并` : 'Markdown '}转成 PDF、体检（读取页数/页面尺寸/判定图书类型）…`
        : '上传完成，正在体检（读取页数/页面尺寸/判定图书类型）…'
  const startLabel = stage === 'uploading' ? (pct === 100 ? '处理中…' : '上传中…')
    : isMulti && picked.length > 1 ? `合并上传（${picked.length} ${mode === 'image' ? '张' : '个'}）` : '开始上传'

  return (
    <Modal open={open} onClose={close} title="上传图书" width={640}
      footer={stage === 'done' && result ? (
        <>
          <button className="btn-ghost" onClick={() => { reset() }}>继续上传</button>
          <button className="btn-primary" onClick={() => { const id = result.id; reset(); onDone(id) }}>进入图书详情</button>
        </>
      ) : (
        <>
          <button className="btn-ghost" onClick={close} disabled={busy}>取消</button>
          <button className="btn-primary" onClick={start} disabled={!picked.length || busy}>
            {startLabel}
          </button>
        </>
      )}>
      {stage === 'done' && result ? (
        <div className="flex items-start gap-3">
          <CheckCircle2 className="text-success mt-0.5 shrink-0" size={22} />
          <div className="text-sm leading-6 space-y-1">
            <div className="font-semibold text-[15px]">{result.title}</div>
            <div className="text-ink-muted">
              {result.pages ? `${result.pages} 页 · ${fmtBytes(result.size_bytes)}` : fmtBytes(result.size_bytes)}
              {result.plan ? ` · 方案：${result.plan.layout === 'preserve' ? '保真版式' : '重排流式'} / ${result.plan.tier}` : ' · 已生成方案'}
            </div>
            {result.upload_note && <div className="text-[13px] text-ink-muted">{result.upload_note}</div>}
            {result.duplicate && <div className="text-warning text-[13px]">书库里已存在同内容图书（按 SHA-256 判重），已定位到原书，未重复占用空间。</div>}
            {result.profile_error && <div className="text-danger text-[13px]">体检失败：{result.profile_error}</div>}
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {/* 素材类型切换 */}
          <div className="grid grid-cols-4 gap-1 p-1 rounded-md bg-surface-2" role="tablist" aria-label="上传类型">
            {MODES.map((m) => {
              const Icon = m.icon
              const active = m.key === mode
              return (
                <button key={m.key} type="button" role="tab" aria-selected={active} disabled={busy}
                  onClick={() => switchMode(m.key)}
                  title={m.label}
                  className={`flex items-center justify-center gap-1.5 h-8 px-1 rounded-[6px] text-[13px] whitespace-nowrap transition-all disabled:opacity-60 ${active ? 'bg-white text-primary font-semibold shadow-[0_1px_2px_rgba(0,0,0,.08)]' : 'text-ink-muted hover:text-ink'}`}>
                  <Icon size={15} className="shrink-0" /><span className="truncate">{m.label}</span>
                </button>
              )
            })}
          </div>

          <div
            onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files) }}
            onClick={() => inputRef.current?.click()}
            className={`border-2 border-dashed rounded-md px-5 py-7 text-center cursor-pointer transition-colors ${drag ? 'border-primary bg-primary-soft/60' : 'border-line hover:border-primary/50 hover:bg-surface-2/50'}`}>
            <input ref={inputRef} type="file" accept={meta.accept} multiple={isMulti} className="hidden"
              onChange={(e) => { pick(e.target.files); e.target.value = '' }} />

            {isMulti && picked.length > 0 ? (
              <div className="flex flex-col items-center gap-1.5 text-sm">
                {mode === 'image' ? <Images size={24} className="text-primary" /> : <FileCode size={24} className="text-primary" />}
                <div><span className="font-medium">已选 {picked.length} {unit}</span><span className="text-ink-muted"> · 共 {fmtBytes(totalBytes)}</span></div>
                <div className="text-xs text-ink-muted">点击或拖入可继续添加；下方可调整顺序</div>
              </div>
            ) : picked.length > 0 ? (
              <div className="flex items-center justify-center gap-2 text-sm">
                {mode === 'pdf' ? <FileText size={18} className="text-primary" /> : <FileType size={18} className="text-primary" />}
                <span className="font-medium truncate max-w-[320px]">{picked[0].name}</span>
                <span className="text-ink-muted">{fmtBytes(picked[0].size)}</span>
              </div>
            ) : (
              <>
                <UploadCloud size={28} className="mx-auto text-primary/70" />
                <div className="mt-2 text-sm">{meta.drop} <span className="text-primary font-medium">点击选择文件</span></div>
                <div className="text-xs text-ink-muted mt-1">{meta.hint}</div>
              </>
            )}
          </div>

          {/* 多文件（图片 / Markdown）：书名 + 合并顺序 */}
          {isMulti && picked.length > 0 && (
            <>
              <div>
                <label className="label">合成后的书名（可选）</label>
                <input className="input w-full mt-1" value={title} maxLength={80}
                  placeholder={defaultTitle ? `留空则用第一个文件名：${defaultTitle}` : '留空则用第一个文件名'}
                  onChange={(e) => setTitle(e.target.value)} />
                <div className="text-[11.5px] text-ink-muted mt-1">
                  {mode === 'image'
                    ? '所有图片会合并成「一本书」：按下面顺序，每张图片一页，后续体检 / 解析 / 重建都只针对这一个结果。'
                    : '所有 Markdown 会按下面顺序拼接成一份文档，再转成 PDF 成为「一本书」，后续体检 / 解析 / 重建都只针对这一个结果。'}
                </div>
              </div>
              <div className="border border-line rounded-md overflow-hidden">
                <div className="flex items-center justify-between px-3 py-2 bg-surface-2 text-xs text-ink-muted">
                  <span>{mode === 'image' ? '合并顺序（默认按文件名自然排序）' : '合并顺序（按文件名自然排序后依次拼接）'}</span>
                  <span className="font-mono">{picked.length} {mode === 'image' ? '页' : '个文件'}</span>
                </div>
                <ul className="max-h-44 overflow-auto divide-y divide-line/60">
                  {picked.map((f, i) => (
                    <li key={`${f.name}-${f.size}-${f.lastModified}`} className="flex items-center gap-2 px-3 py-1.5 text-[13px]">
                      <span className="w-7 shrink-0 text-center font-mono text-[11.5px] text-ink-muted rounded bg-surface-2 py-0.5">{i + 1}</span>
                      <span className="flex-1 truncate" title={f.name}>{f.name}</span>
                      <span className="shrink-0 text-[11.5px] text-ink-muted font-mono">{fmtBytes(f.size)}</span>
                      <button type="button" className="btn-icon !w-6 !h-6" title="上移" aria-label="上移" disabled={i === 0 || busy} onClick={() => move(i, -1)}><ArrowUp size={13} /></button>
                      <button type="button" className="btn-icon !w-6 !h-6" title="下移" aria-label="下移" disabled={i === picked.length - 1 || busy} onClick={() => move(i, 1)}><ArrowDown size={13} /></button>
                      <button type="button" className="btn-icon !w-6 !h-6 hover:!text-danger" title="移除" aria-label="移除" disabled={busy} onClick={() => removeAt(i)}><X size={13} /></button>
                    </li>
                  ))}
                </ul>
              </div>
            </>
          )}

          {stage === 'uploading' && (
            <div className="space-y-1.5">
              <div className="flex justify-between text-xs text-ink-muted"><span>正在上传…</span><span className="font-mono">{pct}%</span></div>
              <ProgressBar value={pct} />
            </div>
          )}
          {(stage === 'profiling' || (stage === 'uploading' && pct === 100)) && (
            <div className="text-xs text-ink-muted animate-pulse-soft">{workingText}</div>
          )}
          {stage === 'error' && (
            <div className="flex items-start gap-2 text-sm text-danger bg-danger-soft rounded-sm px-3 py-2"><XCircle size={16} className="mt-0.5 shrink-0" /><span>{err}</span></div>
          )}
        </div>
      )}
    </Modal>
  )
}
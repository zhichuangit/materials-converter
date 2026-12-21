import { useRef, useState } from 'react'
import { FileText, UploadCloud, CheckCircle2, XCircle } from 'lucide-react'
import { Modal, ProgressBar, toast } from './ui'
import { fmtBytes, uploadWithProgress } from '../api'
import type { BookDetail } from '../types'

export default function UploadModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: (bookId: string) => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [drag, setDrag] = useState(false)
  const [stage, setStage] = useState<'idle' | 'uploading' | 'profiling' | 'done' | 'error'>('idle')
  const [pct, setPct] = useState(0)
  const [err, setErr] = useState('')
  const [result, setResult] = useState<BookDetail | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  function reset() {
    setFile(null); setStage('idle'); setPct(0); setErr(''); setResult(null); setDrag(false)
  }
  function close() { if (stage === 'uploading' || stage === 'profiling') return; reset(); onClose() }

  function pick(f: File | null | undefined) {
    if (!f) return
    if (!f.name.toLowerCase().endsWith('.pdf')) { setErr('只支持 .pdf 文件'); setStage('error'); return }
    if (f.size > 1024 ** 3) { setErr('文件超过 1 GB 上限'); setStage('error'); return }
    setErr(''); setStage('idle'); setFile(f)
  }

  async function start() {
    if (!file) return
    setStage('uploading'); setPct(0); setErr('')
    try {
      const res = await uploadWithProgress<BookDetail>('/api/books/upload', file, (p) => setPct(p))
      setResult(res); setStage('done')
      if (res.profile_error) toast('上传成功，但体检失败：' + res.profile_error, 'warn')
      else toast(res.duplicate ? '这本书库里已有，已定位到原书' : '上传并体检完成', 'success')
    } catch (e: any) {
      setErr(e?.message || '上传失败'); setStage('error')
    }
  }

  return (
    <Modal open={open} onClose={close} title="上传 PDF 图书" width={520}
      footer={stage === 'done' && result ? (
        <>
          <button className="btn-ghost" onClick={() => { reset() }}>继续上传</button>
          <button className="btn-primary" onClick={() => { const id = result.id; reset(); onDone(id) }}>进入图书详情</button>
        </>
      ) : (
        <>
          <button className="btn-ghost" onClick={close} disabled={stage === 'uploading' || stage === 'profiling'}>取消</button>
          <button className="btn-primary" onClick={start} disabled={!file || stage === 'uploading' || stage === 'profiling'}>
            {stage === 'uploading' ? '上传中…' : stage === 'profiling' ? '体检中…' : '开始上传'}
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
            {result.duplicate && <div className="text-warning text-[13px]">书库里已存在同内容图书（按 SHA-256 判重），已定位到原书，未重复占用空间。</div>}
            {result.profile_error && <div className="text-danger text-[13px]">体检失败：{result.profile_error}</div>}
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          <div
            onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files?.[0]) }}
            onClick={() => inputRef.current?.click()}
            className={`border-2 border-dashed rounded-md px-5 py-8 text-center cursor-pointer transition-colors ${drag ? 'border-primary bg-primary-soft/60' : 'border-line hover:border-primary/50 hover:bg-surface-2/50'}`}>
            <input ref={inputRef} type="file" accept=".pdf,application/pdf" className="hidden" onChange={(e) => { pick(e.target.files?.[0]); e.target.value = '' }} />
            {file ? (
              <div className="flex items-center justify-center gap-2 text-sm">
                <FileText size={18} className="text-primary" />
                <span className="font-medium truncate max-w-[320px]">{file.name}</span>
                <span className="text-ink-muted">{fmtBytes(file.size)}</span>
              </div>
            ) : (
              <>
                <UploadCloud size={28} className="mx-auto text-primary/70" />
                <div className="mt-2 text-sm">把 PDF 拖到这里，或 <span className="text-primary font-medium">点击选择文件</span></div>
                <div className="text-xs text-ink-muted mt-1">单个 PDF，最大 1 GB。上传后自动体检并生成方案。</div>
              </>
            )}
          </div>

          {stage === 'uploading' && (
            <div className="space-y-1.5">
              <div className="flex justify-between text-xs text-ink-muted"><span>正在上传…</span><span className="font-mono">{pct}%</span></div>
              <ProgressBar value={pct} />
            </div>
          )}
          {(stage === 'profiling' || (stage === 'uploading' && pct === 100)) && (
            <div className="text-xs text-ink-muted animate-pulse-soft">上传完成，正在体检（读取页数/页面尺寸/判定图书类型）…</div>
          )}
          {stage === 'error' && (
            <div className="flex items-start gap-2 text-sm text-danger bg-danger-soft rounded-sm px-3 py-2"><XCircle size={16} className="mt-0.5 shrink-0" /><span>{err}</span></div>
          )}
        </div>
      )}
    </Modal>
  )
}
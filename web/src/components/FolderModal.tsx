import { useEffect, useState } from 'react'
import { FolderInput, Search, CheckCircle2, XCircle, FolderOpen, ListOrdered, Library } from 'lucide-react'
import { Modal, Spinner, toast } from './ui'
import { api, fmtBytes } from '../api'

interface ScanItem { path: string; relpath: string; name: string; size: number; already: boolean }
interface ScanResult {
  folder: string; recursive: boolean; count: number; new_count: number; total_bytes: number
  files: ScanItem[]; truncated: boolean
}
interface ImportResult {
  folder: string
  imported: { id: string; title: string; relpath: string; job_id: string | null }[]
  skipped: { file: string; relpath: string; reason: string }[]
  queued: number
  writeback: { enabled: boolean; mode?: string; suffix?: string }
}

const LS_KEY = 'bf_folder_import'

function loadPrefs() {
  try { return JSON.parse(localStorage.getItem(LS_KEY) || '{}') } catch { return {} }
}

export default function FolderModal({ open, onClose, onGo }: {
  open: boolean
  onClose: () => void
  onGo: (dest: 'queue' | 'books') => void
}) {
  const prefs = loadPrefs()
  const [path, setPath] = useState<string>(prefs.path || '')
  const [recursive, setRecursive] = useState<boolean>(prefs.recursive ?? true)
  const [autoQueue, setAutoQueue] = useState<boolean>(prefs.autoQueue ?? true)
  const [wbEnabled, setWbEnabled] = useState<boolean>(prefs.wbEnabled ?? true)
  const [wbMode, setWbMode] = useState<'new' | 'replace'>(prefs.wbMode || 'new')
  const [suffix, setSuffix] = useState<string>(prefs.suffix || '_数字化')
  const [scanning, setScanning] = useState(false)
  const [importing, setImporting] = useState(false)
  const [scan, setScan] = useState<ScanResult | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (open) {
      // 每次打开都从 localStorage 恢复上次的参数（沿用上次文件夹与勾选项）
      const p = loadPrefs()
      setPath(p.path || '')
      setRecursive(p.recursive ?? true)
      setAutoQueue(p.autoQueue ?? true)
      setWbEnabled(p.wbEnabled ?? true)
      setWbMode(p.wbMode === 'replace' ? 'replace' : 'new')
      setSuffix(p.suffix || '_数字化')
      setScan(null); setResult(null); setErr('')
    }
  }, [open])

  function savePrefs() {
    localStorage.setItem(LS_KEY, JSON.stringify({ path, recursive, autoQueue, wbEnabled, wbMode, suffix }))
  }

  function resetScan() { setScan(null); setResult(null); setErr('') }

  async function doScan() {
    if (!path.trim()) { setErr('请先填写本机文件夹的完整路径，例如 D:\\scans\\books'); return }
    setScanning(true); setErr(''); setResult(null); setScan(null)
    try {
      const r = await api.post<ScanResult>('/api/folders/scan', { path, recursive, suffix: suffix || '_数字化' })
      setScan(r)
      savePrefs()
    } catch (e: any) {
      setErr(e?.message || '扫描失败')
    } finally {
      setScanning(false)
    }
  }

  async function doImport() {
    if (!scan) return
    setImporting(true); setErr('')
    try {
      const r = await api.post<ImportResult>('/api/folders/import', {
        path, recursive, auto_queue: autoQueue,
        writeback: { enabled: wbEnabled, mode: wbMode, suffix: suffix || '_数字化' },
      })
      setResult(r); savePrefs()
      toast(`已导入 ${r.imported.length} 本${r.queued ? `，排队 ${r.queued} 个任务` : ''}${r.skipped.length ? `，跳过 ${r.skipped.length} 个` : ''}`, 'success')
    } catch (e: any) {
      setErr(e?.message || '导入失败')
    } finally {
      setImporting(false)
    }
  }

  const cleanSuffix = (suffix || '_数字化').replace(/[\\/:*?"<>|]+/g, '_') || '_数字化'
  const busy = scanning || importing

  return (
    <Modal open={open} onClose={() => { if (!busy) onClose() }} title="导入文件夹（批量）" width={640}
      footer={result ? (
        <>
          <button className="btn-ghost" onClick={() => { setResult(null); setScan(null) }}>再导一批</button>
          {result.imported.length > 0 && (
            <>
              <button className="btn-ghost" onClick={() => { onClose(); onGo('books') }}><Library size={14} /> 去书库</button>
              {result.queued > 0 && <button className="btn-primary" onClick={() => { onClose(); onGo('queue') }}><ListOrdered size={14} /> 查看任务队列</button>}
            </>
          )}
          {result.imported.length === 0 && <button className="btn-primary" onClick={onClose}>关闭</button>}
        </>
      ) : (
        <>
          <button className="btn-ghost" onClick={onClose} disabled={busy}>取消</button>
          <button className="btn-primary" onClick={doImport} disabled={!scan || scan.new_count === 0 || busy}>
            {importing ? <><Spinner size={14} /> 导入中…</> : scan ? `导入 ${scan.new_count} 本${autoQueue ? '并加入队列' : ''}` : '开始导入'}
          </button>
        </>
      )}>
      {result ? (
        <div className="space-y-3 text-sm">
          <div className="flex items-start gap-2.5">
            <CheckCircle2 className="text-success mt-0.5 shrink-0" size={20} />
            <div className="leading-6">
              <div className="font-semibold text-[15px]">导入完成</div>
              <div className="text-ink-muted">
                已导入 <b className="text-ink">{result.imported.length}</b> 本 · 已排队 <b className="text-ink">{result.queued}</b> 个任务 · 跳过 <b className="text-ink">{result.skipped.length}</b> 个
              </div>
              <div className="text-xs text-ink-muted mt-0.5 break-all">文件夹：{result.folder}</div>
            </div>
          </div>
          <div className={`rounded-sm px-3 py-2 text-[12.5px] ${result.writeback.enabled ? 'bg-primary-soft/60 text-ink' : 'bg-surface-2 text-ink-muted'}`}>
            {result.writeback.enabled
              ? (result.writeback.mode === 'replace'
                ? '自动回写：已启用 · 替换原文件（首次替换前会把原文件备份到 data\\backups\\<图书ID>\\）'
                : `自动回写：已启用 · 另存为新文件「原文件名${result.writeback.suffix || '_数字化'}.pdf」到原文件夹`)
              : '自动回写：未启用（成品只保存在 output 目录，可在详情页下载）'}
          </div>
          {result.imported.length > 0 && (
            <div className="border border-line rounded-sm max-h-52 overflow-auto">
              <table className="w-full text-[12.5px]">
                <thead><tr><th className="th">已导入（相对文件夹路径）</th><th className="th w-28">任务</th></tr></thead>
                <tbody>
                  {result.imported.map((it) => (
                    <tr key={it.id}>
                      <td className="td break-all">{it.relpath}</td>
                      <td className="td whitespace-nowrap">{it.job_id ? <span className="text-primary">已排队</span> : <span className="text-ink-muted">未排队</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {result.skipped.length > 0 && (
            <details open className="text-[12.5px] border border-line rounded-sm px-3 py-2">
              <summary className="cursor-pointer select-none text-ink-muted">跳过的文件（{result.skipped.length}）</summary>
              <ul className="mt-1.5 space-y-1">
                {result.skipped.map((s, i) => (
                  <li key={i} className="break-all"><span className="font-mono text-[11.5px]">{s.relpath}</span><span className="text-ink-muted"> — {s.reason}</span></li>
                ))}
              </ul>
            </details>
          )}
        </div>
      ) : (
        <div className="space-y-3.5">
          <div>
            <label className="label mb-1.5">本机文件夹路径（绝对路径；相对路径按项目根目录解析）</label>
            <div className="flex gap-2">
              <input className="input flex-1 font-mono text-[13px]" placeholder="例如 D:\scans\books 或 E:\ProjectsMonth202612\materials-converter\samples"
                value={path} onChange={(e) => { setPath(e.target.value); resetScan() }}
                onKeyDown={(e) => { if (e.key === 'Enter' && !busy) doScan() }} disabled={busy} />
              <button className="btn-primary btn-sm shrink-0" onClick={doScan} disabled={busy || !path.trim()}>
                {scanning ? <Spinner size={14} /> : <Search size={14} />} 扫描
              </button>
            </div>
            <div className="text-xs text-ink-muted mt-1.5 flex items-start gap-1.5">
              <FolderOpen size={13} className="mt-0.5 shrink-0" />
              <span>服务运行在这台电脑上，直接填写文件夹路径即可，无需把文件上传到浏览器。文件夹里的 PDF 会被复制一份进书库（input\），原文件保持不动，除非你启用下面的自动回写。</span>
            </div>
          </div>

          <div className="space-y-2 text-[13px]">
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input type="checkbox" checked={recursive} onChange={(e) => { setRecursive(e.target.checked); resetScan() }} disabled={busy} />
              包含子文件夹（递归扫描）
            </label>
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input type="checkbox" checked={autoQueue} onChange={(e) => setAutoQueue(e.target.checked)} disabled={busy} />
              导入后自动加入队列，逐本执行「一键流水线」
            </label>
          </div>

          <div className={`rounded-md border px-3.5 py-3 space-y-2.5 ${wbEnabled ? 'border-primary/50 bg-primary-soft/40' : 'border-line bg-surface-2/40'}`}>
            <label className="flex items-center gap-2 cursor-pointer select-none text-[13.5px] font-medium">
              <input type="checkbox" checked={wbEnabled} onChange={(e) => setWbEnabled(e.target.checked)} disabled={busy} />
              <FolderInput size={15} className="text-primary" />
              处理完成后自动回写结果到原文件夹
            </label>
            {wbEnabled && (
              <div className="pl-6 space-y-2 text-[13px]">
                <label className="flex items-start gap-2 cursor-pointer select-none">
                  <input type="radio" className="mt-1" name="wb-mode" checked={wbMode === 'new'} onChange={() => setWbMode('new')} disabled={busy} />
                  <div>
                    <div>另存为新文件 <span className="text-ink-muted">（不动原文件，推荐）</span></div>
                    <div className="flex items-center gap-1.5 mt-1 text-[12.5px] text-ink-muted">
                      <span>后缀</span>
                      <input className="input h-7 w-32 font-mono text-[12.5px]" value={suffix} onChange={(e) => { setSuffix(e.target.value); resetScan() }} disabled={busy} placeholder="_数字化" />
                      <span className="break-all">→ 原目录下生成「原文件名{cleanSuffix}.pdf」</span>
                    </div>
                  </div>
                </label>
                <label className="flex items-start gap-2 cursor-pointer select-none">
                  <input type="radio" className="mt-1" name="wb-mode" checked={wbMode === 'replace'} onChange={() => setWbMode('replace')} disabled={busy} />
                  <div>
                    <div>替换原文件</div>
                    <div className="text-[12.5px] text-ink-muted mt-0.5">处理成功后用成品 PDF 覆盖原路径的 PDF；首次替换前会把原文件备份到 data\backups\&lt;图书ID&gt;\，书库里的原件副本也会保留，可随时恢复。</div>
                  </div>
                </label>
                <div className="text-[12px] text-ink-muted">
                  回写只在「一键流水线 / 仅排版」任务成功并生成了成品 PDF 后触发；失败或被取消不会动原文件。回写结果会记在任务日志和图书详情页。
                </div>
              </div>
            )}
          </div>

          {err && (
            <div className="flex items-start gap-2 text-sm text-danger bg-danger-soft rounded-sm px-3 py-2">
              <XCircle size={16} className="mt-0.5 shrink-0" /><span className="break-all">{err}</span>
            </div>
          )}

          {scan && (
            <div className="border border-line rounded-sm overflow-hidden">
              <div className="px-3 py-2 bg-surface-2/60 text-[12.5px] flex flex-wrap gap-x-4 gap-y-0.5">
                <span>找到 <b className="text-ink">{scan.count}</b> 个 PDF</span>
                <span>可导入（新）<b className="text-primary">{scan.new_count}</b> 个</span>
                <span>已在书库 <b className="text-ink">{scan.count - scan.new_count}</b> 个</span>
                <span>合计 <b className="text-ink">{fmtBytes(scan.total_bytes)}</b></span>
              </div>
              {scan.count === 0 ? (
                <div className="px-3 py-4 text-[13px] text-ink-muted">
                  没有找到可导入的 PDF。会跳过：隐藏文件、以「{cleanSuffix}」结尾的回写产物、以及项目自己的 input / output 目录。
                </div>
              ) : (
                <div className="max-h-52 overflow-auto">
                  <table className="w-full text-[12.5px]">
                    <thead className="sticky top-0"><tr><th className="th">相对路径</th><th className="th w-24">大小</th><th className="th w-24">状态</th></tr></thead>
                    <tbody>
                      {scan.files.map((f) => (
                        <tr key={f.path}>
                          <td className="td break-all font-mono text-[11.5px]" title={f.path}>{f.relpath}</td>
                          <td className="td font-mono whitespace-nowrap">{fmtBytes(f.size)}</td>
                          <td className="td whitespace-nowrap">{f.already ? <span className="text-ink-muted">已在书库</span> : <span className="text-primary">新</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {scan.truncated && <div className="px-3 py-1.5 text-[12px] text-ink-muted border-t border-line">列表只显示前 200 个，导入时会处理全部。</div>}
                </div>
              )}
              <div className="px-3 py-1.5 text-[12px] text-ink-muted border-t border-line break-all bg-surface-2/30">解析后的文件夹：{scan.folder}</div>
            </div>
          )}
        </div>
      )}
    </Modal>
  )
}
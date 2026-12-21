import { useCallback, useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { LayoutDashboard, Library, Settings2, UploadCloud, BookMarked, ListOrdered, PauseCircle, Loader2, FolderInput, ChevronRight, ListFilter } from 'lucide-react'
import UploadModal from './UploadModal'
import FolderModal from './FolderModal'
import { Toaster, useInterval } from './ui'
import { api, JOB_TYPE_LABEL } from '../api'

const NAV = [
  { to: '/', label: '工作台', desc: '总览与自检', icon: LayoutDashboard, end: true },
  { to: '/books', label: '书库', desc: '图书与流水线', icon: Library, end: false },
  { to: '/rules', label: '清洗规则', desc: '文本规则与模板', icon: ListFilter, end: false },
  { to: '/queue', label: '任务队列', desc: '排队与调度', icon: ListOrdered, end: false },
  { to: '/system', label: '系统设置', desc: '默认方案与自检', icon: Settings2, end: false },
]

function pageMeta(path: string): { title: string; sub: string } {
  if (path === '/') return { title: '工作台', sub: '运行状态、环境自检与最近任务' }
  if (path.startsWith('/books/')) return { title: '图书详情', sub: '体检 · 方案 · 解析 · 成品' }
  if (path.startsWith('/books')) return { title: '书库', sub: '全部图书与批量操作' }
  if (path.startsWith('/rules')) return { title: '清洗规则', sub: '文本替换 / 删除规则 · AI 找规则 · 版式模板库' }
  if (path.startsWith('/queue')) return { title: '任务队列', sub: '排队顺序、并发与执行记录' }
  if (path.startsWith('/system')) return { title: '系统设置', sub: '新书默认方案与环境自检' }
  return { title: '', sub: '' }
}

export default function Layout() {
  const [uploadOpen, setUploadOpen] = useState(false)
  const [folderOpen, setFolderOpen] = useState(false)
  const [status, setStatus] = useState<any>(null)
  const nav = useNavigate()
  const loc = useLocation()
  const meta = pageMeta(loc.pathname)

  const poll = useCallback(() => {
    api.get('/api/system/status').then(setStatus).catch(() => {})
  }, [])
  useEffect(() => { poll() }, [poll])
  useInterval(poll, 5000)

  const queued = status?.queue?.queued ?? 0
  const running = status?.queue?.running ?? 0

  return (
    <div className="h-full flex bg-bg">
      {/* 侧栏 */}
      <aside className="w-[228px] shrink-0 flex flex-col text-sidebar-text bg-[#0A3553] bg-gradient-to-b from-[#0B3E60] via-[#0C4A6E] to-[#072B44]">
        <div className="px-4 h-16 flex items-center gap-2.5 border-b border-white/[0.08]">
          <span className="w-9 h-9 rounded-[10px] bg-white/[0.12] ring-1 ring-white/15 grid place-items-center shadow-[inset_0_1px_0_rgba(255,255,255,.12)]">
            <BookMarked size={18} className="text-sky-200" />
          </span>
          <div className="leading-tight">
            <div className="text-white font-semibold text-[15.5px] tracking-wide">BookForge</div>
            <div className="text-[10.5px] text-sky-200/65 mt-0.5">PDF 图书数字化工作台</div>
          </div>
        </div>

        <nav className="px-2.5 pt-4 pb-2 flex-1 space-y-1 overflow-auto">
          <div className="px-2.5 pb-1.5 text-[10.5px] font-semibold tracking-[0.18em] text-sky-200/45">导航</div>
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}
              className={({ isActive }) => `group flex items-center gap-2.5 px-3 h-10 rounded-[10px] text-[13.5px] transition-all duration-150 ${isActive ? 'bg-white text-[#0C4A6E] font-semibold shadow-[0_4px_14px_rgba(0,0,0,.22)]' : 'text-sky-100/80 hover:bg-white/[0.08] hover:text-white'}`}>
              {({ isActive }) => (
                <>
                  <n.icon size={16} className={isActive ? 'text-[#0369A1]' : 'text-sky-200/70 group-hover:text-sky-200'} />
                  <span className="flex-1">{n.label}</span>
                  {n.to === '/queue' && queued > 0 && (
                    <span className={`text-[11px] leading-[18px] px-1.5 rounded-full font-mono ${isActive ? 'bg-primary text-white' : 'bg-sky-400/80 text-white'}`}>{queued}</span>
                  )}
                  {n.to === '/queue' && status?.queue?.paused && <PauseCircle size={14} className={isActive ? 'text-warning' : 'text-amber-300'} />}
                </>
              )}
            </NavLink>
          ))}

          <div className="px-2.5 pt-5 pb-1.5 text-[10.5px] font-semibold tracking-[0.18em] text-sky-200/45">快捷入口</div>
          <button onClick={() => setUploadOpen(true)}
            className="w-full flex items-center gap-2.5 px-3 h-9 rounded-[10px] text-[13px] text-sky-100/80 hover:bg-white/[0.08] hover:text-white transition-colors">
            <UploadCloud size={15} className="text-sky-200/70" /><span className="flex-1 text-left">上传 PDF</span>
            <ChevronRight size={13} className="opacity-40" />
          </button>
          <button onClick={() => setFolderOpen(true)}
            className="w-full flex items-center gap-2.5 px-3 h-9 rounded-[10px] text-[13px] text-sky-100/80 hover:bg-white/[0.08] hover:text-white transition-colors">
            <FolderInput size={15} className="text-sky-200/70" /><span className="flex-1 text-left">导入文件夹</span>
            <ChevronRight size={13} className="opacity-40" />
          </button>
        </nav>

        <div className="mx-3 mb-3 rounded-[12px] bg-white/[0.06] ring-1 ring-white/[0.08] px-3.5 py-3 text-[11.5px] space-y-1.5">
          <div className="flex items-center gap-1.5 text-sky-100/85">
            <span className={`w-1.5 h-1.5 rounded-full ${status?.gpu?.ok ? 'bg-emerald-400 shadow-[0_0_0_3px_rgba(52,211,153,.18)]' : 'bg-amber-400 shadow-[0_0_0_3px_rgba(251,191,36,.18)]'}`} />
            <span className="truncate">{status?.gpu?.ok ? (status.gpu.name || 'GPU 就绪').replace('NVIDIA ', '') : 'GPU 未就绪'}</span>
          </div>
          <div className="text-sky-200/60 flex items-center justify-between">
            <span>队列 {running} 运行 · {queued} 排队</span>
            {status?.queue?.paused && <span className="text-amber-300">已暂停</span>}
          </div>
          <div className="text-sky-200/40 font-mono text-[10.5px] pt-1 border-t border-white/[0.07]">v0.1.0 · 127.0.0.1:8765</div>
        </div>
      </aside>

      {/* 主区 */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-16 shrink-0 bg-white/90 backdrop-blur-md border-b border-line/80 flex items-center justify-between px-6 z-10">
          <div className="min-w-0">
            <div className="text-[16px] font-semibold text-ink leading-tight">{meta.title}</div>
            <div className="text-[11.5px] text-ink-muted mt-0.5 truncate hidden sm:block">{meta.sub}</div>
          </div>
          <div className="flex items-center gap-2">
            {status?.current && (
              <span className="hidden lg:inline-flex items-center gap-2 text-xs text-ink bg-primary-soft/70 border border-primary/15 rounded-full pl-2.5 pr-3 py-1">
                <Loader2 size={12} className="animate-spin text-primary" />
                <span>正在运行：{JOB_TYPE_LABEL[status.current.type] || status.current.type}</span>
                <span className="font-mono text-primary font-medium">{status.current.progress != null ? `${Math.round(status.current.progress * 100)}%` : ''}</span>
              </span>
            )}
            <span className="hidden lg:block w-px h-5 bg-line mx-1" />
            <button className="btn-ghost btn-sm" onClick={() => setFolderOpen(true)}>
              <FolderInput size={15} /> 导入文件夹
            </button>
            <button className="btn-primary btn-sm" onClick={() => setUploadOpen(true)}>
              <UploadCloud size={15} /> 上传 PDF
            </button>
          </div>
        </header>
        <main className="flex-1 min-h-0 overflow-auto px-6 py-5">
          <Outlet />
        </main>
      </div>

      <UploadModal open={uploadOpen} onClose={() => setUploadOpen(false)}
        onDone={(id) => { setUploadOpen(false); nav(`/books/${id}`); poll() }} />
      <FolderModal open={folderOpen} onClose={() => { setFolderOpen(false); poll() }}
        onGo={(dest) => { nav(dest === 'queue' ? '/queue' : '/books'); poll() }} />
      <Toaster />
    </div>
  )
}
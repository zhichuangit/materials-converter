export type JobType = 'profile' | 'plan' | 'probe' | 'pipeline' | 'parse' | 'merge' | 'build' | 'quality'
  | 'ai_plan' | 'ai_rules' | 'ai_clean' | 'ai_join' | 'ai_review' | 'ai_vision' | 'ai_meta' | 'ai_summary' | 'ai_index' | 'ai_formula' | 'ai_diagnose'
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'canceled' | 'interrupted'

export interface Job {
  id: string
  book_id: string
  type: JobType
  status: JobStatus
  stage: string | null
  progress: number | null
  eta_seconds: number | null
  error: string | null
  ai_diag?: JobAiDiag | null
  params: Record<string, any>
  created_at: string
  started_at: string | null
  finished_at: string | null
  batch_id?: string | null
  log_rel?: string
  log_abs?: string
  book?: { id: string; title: string; slug: string }
  chunks?: Chunk[]
}

export interface Chunk {
  idx: number
  page_from: number
  page_to: number
  status: 'pending' | 'running' | 'done' | 'failed'
  duration_s: number | null
  error: string | null
  zip_exists?: boolean
}

export interface Profile {
  pages: number
  page_pt: number[]
  kind: string
  formula_hint?: number | string | null
  [k: string]: any
}

export interface Plan {
  book_class: string
  pages: number
  page_pt: number[]
  tier: string
  ocr_mode: string
  layout: 'preserve' | 'reflow'
  engine: string
  chunk_pages: number
  header?: { enabled?: boolean; left?: string; right?: string }
  footer?: { enabled?: boolean; left?: string; center?: string; right?: string }
  watermark?: { enabled?: boolean; text?: string; style?: string; strength?: string }
  theme?: string
  cover?: { enabled?: boolean; style?: string; title?: string; subtitle?: string; author?: string; publisher?: string; badge?: string; note?: string }
  toc?: { enabled?: boolean; title?: string; depth?: number }
  back?: { kind?: string; title?: string; text?: string }
  cleanup?: boolean
  metrics?: Record<string, any>
  reasons?: string[]
  notes?: string[]
  [k: string]: any
}

export interface BookStage {
  profiled: boolean
  planned: boolean
  parsed: boolean
  merged?: boolean
  whole?: boolean
  built: boolean
  quality: boolean
  chunk_total: number
  chunk_done: number
}

export interface BookPaths {
  source_rel: string
  source_abs: string
  output_rel: string
  output_abs: string
  input_dir_abs: string
  root_abs?: string
  origin_abs: string | null
}

export interface BookListItem {
  id: string
  slug: string
  title: string
  filename: string
  paths?: BookPaths
  pages: number | null
  size_bytes: number
  kind: string | null
  layout: string | null
  phase: 'uploaded' | 'profiled' | 'planned' | 'partial' | 'parsed' | 'running' | 'built'
  stage: BookStage
  active_job: Job | null
  last_job: Job | null
  output_pdf: { pages: number | null; bytes: number; url: string } | null
  ai_disabled?: boolean
  ai_meta?: AiSummaryData | null
  created_at: string
  updated_at: string
}

export interface BookDetail extends Omit<BookListItem, 'phase'> {
  page_pt: number[] | null
  profile: Profile | null
  plan: Plan | null
  chunks: Chunk[]
  output_pdf: { bytes: number; pages: number | null; page_pt: number[] | null; url: string } | null
  stale_build: boolean
  quality_summary: { error: number; warn: number; info: number } | null
  md_available: boolean
  checklist_available: boolean
  duplicate?: boolean
  profile_error?: string
  upload_kind?: 'pdf' | 'word' | 'image' | 'md'
  upload_note?: string
  origin_path?: string | null
  writeback?: { enabled: boolean; mode: 'replace' | 'new'; suffix: string } | null
  writeback_result?: { ok: boolean; at?: string; mode?: string; target?: string | null; error?: string | null } | null
  plan_ai?: PlanAi | null
  rules_ai?: RulesAi | null
  ai_artifacts?: AiArtifacts
  recipe?: RecipeInfo | null
}

export interface AiArtifacts {
  clean?: CleanPatch | null
  join?: JoinPatch | null
  review?: QaReviewData | null
  vision?: VisionData | null
  toc?: MetaData | null
  summary?: AiSummaryData | null
  formula?: FormulaData | null
  index?: { indexed: boolean; chunks: number; at: string | null } | null
}
export interface CleanItem { line_no: number; original: string; action: 'keep' | 'replace' | 'drop'; new_text?: string; reason?: string; confidence?: number }
export interface CleanPatch {
  generated_at: string
  model?: string
  cached?: boolean
  total_lines: number
  suspect_count: number
  sent_lines?: number
  batches?: number
  items: CleanItem[]
  kept: number
  rejected: { line_no?: any; reason: string }[]
  stats: { drop: number; replace: number; kept: number }
}
export interface JoinItem { line_no: number; next_line_no: number; original: string; next_original: string; reason?: string; confidence?: number }
export interface JoinPatch {
  generated_at: string
  model?: string
  cached?: boolean
  total_lines: number
  candidate_count: number
  items: JoinItem[]
  skipped?: number
  rejected?: { line_no?: any; reason: string }[]
  stats: { join: number }
}
export interface QaIssue { type: string; severity: 'high' | 'medium' | 'low'; src_page: number | null; out_page: number | null; quote: string; detail: string; suggestion: string }
export interface QaReviewData { generated_at: string; model?: string; cached?: boolean; verdict: 'pass' | 'review' | 'fail'; summary: string; issues: QaIssue[]; actions?: string[]; [k: string]: any }
export interface VisionIssue { pages: [number, number]; type: string; severity: string; detail: string; suggestion?: string; confidence?: number }
export interface VisionPage { src_page: number; out_page: number; confidence: number; issues: VisionIssue[] }
export interface VisionData { generated_at: string; model?: string; vision_model?: string; note?: string; pairs?: { src_page: number; out_page: number }[]; pages?: VisionPage[]; issue_count?: number; latency_ms?: number; verdict?: string; summary?: string; pages_sampled?: [number, number][]; issues?: VisionIssue[]; total_sampled?: number }
export interface MetaData { generated_at: string; model?: string; meta: { title?: string; author?: string; publisher?: string; edition?: string; year?: string; isbn?: string; toc_pages?: string }; toc: { level: number; title: string; page: number | null }[]; confidence?: number; notes?: string }
export interface AiSummaryData {
  generated_at?: string; model?: string; edited?: boolean
  summary: string
  tags: string[]
  chapter_summaries?: { title: string; summary: string }[]
  [k: string]: any
}
export interface FormulaIssue { line_no: number; formula: string; reason?: string; severity?: string; suggestion?: string; confidence?: number }
export interface FormulaData { generated_at: string; model?: string; total_formulas: number; suspect_count: number; items: FormulaIssue[]; note?: string }
export interface JobAiDiag { summary: string; cause: string; suggestion: string; actions: string[]; model?: string; generated_at?: string; [k: string]: any }
export interface NluResult {
  intent: 'job' | 'clarify'
  needs_confirm: boolean
  title: string
  explanation: string
  question?: string
  proposal?: { book_id: string; book_title: string; job_type: JobType; job_label: string; params: Record<string, any> } | null
  model?: string
  cached?: boolean
}
export interface AiFeature {
  key: string
  name: string
  group: string
  desc: string
  default: 'auto' | 'manual' | 'off'
  mode: 'auto' | 'manual' | 'off'
  job?: string | null
  artifact?: string | null
}
export interface LayoutTemplate {
  name: string
  file: string
  description: string
  created_at: string
  used_count: number
  rules: TextRule[]
  rules_count?: number
  layout?: string | null
  tier?: string | null
  ocr_mode?: string | null
  cleanup?: Record<string, any> | null
}
export interface BookSearchHit { book_id: string; title: string; slug: string; score: number; hits: { page: number; text: string; score: number }[] }
export interface IndexAllResult { ok: boolean; indexed?: number; failed?: { book_id: string; title?: string; error: string }[]; skipped?: any[] }

export interface PlanAi {
  generated_at: string
  model: string
  cached: boolean
  latency_ms: number
  prompt_tokens: number
  completion_tokens: number
  triggers: string[]
  sample_pages: number[]
  base_plan: { layout?: string; tier?: string; ocr_mode?: string; cleanup?: Record<string, any> }
  suggestion: { layout: 'preserve' | 'reflow'; tier: string; ocr_mode: string }
  cleanup: Record<string, boolean>
  changed_fields: string[]
  confidence: number
  reasons: string[]
  risks: string[]
  evidence_pages: number[]
}

export interface SuggestedRule extends TextRule {
  reason?: string
  hits?: number
  sample_lines?: number[]
  enabled: boolean
}
export interface RulesAi {
  generated_at: string
  model: string
  cached: boolean
  latency_ms: number
  prompt_tokens: number
  completion_tokens: number
  source_md: string
  total_lines: number
  sampled_lines: number
  rules: SuggestedRule[]
  rejected: { mode: string; find: string; reason: string }[]
}

export interface AiConfig {
  ai_enabled: boolean
  ai_base_url: string
  ai_api_key: string
  ai_key_mask?: string
  ai_has_key?: boolean
  ai_endpoint?: string
  ai_model: string
  ai_vision_model: string
  ai_timeout_s: number
  ai_max_tokens: number
  ai_temperature: number
  ai_monthly_budget: number
  ai_price_in: number
  ai_price_out: number
  ai_features?: AiFeature[]
}

export interface AiUsage {
  today: { calls: number; cached: number; prompt_tokens: number; completion_tokens: number; cost: number }
  month: { calls: number; cached: number; prompt_tokens: number; completion_tokens: number; cost: number }
  by_task: Record<string, { calls: number; prompt_tokens: number; completion_tokens: number; cost: number }>
  total_calls: number
  total_cost: number
}

export interface Quality {
  available: boolean
  summary: { error: number; warn: number; info: number }
  issues: { file: string | null; level: string; type: string; detail: string }[]
  markdown: string
  checklist_available?: boolean
}

export interface PreflightCheck {
  id: string
  name: string
  status: 'ok' | 'warn' | 'fail'
  ok: boolean
  detail: string
  fix_hint: string
}

export interface BookFile {
  artifact: string
  name: string
  bytes: number
  mtime: number
  url: string
  path?: string
  abs?: string
}

export interface JobWithBook extends Omit<Job, 'book'> {
  book?: { id: string; title: string; slug: string } | null
  index?: number
}

export interface QueueData {
  paused: boolean
  concurrency: number
  running: JobWithBook | null
  queued: JobWithBook[]
  recent: JobWithBook[]
  batches?: BatchInfo[]
}

export interface RecipeItem {
  id: string
  name: string
  description: string
  config: Record<string, any>
  version: number
  created_at: string
  updated_at: string
  summaries?: string[]
  rules_count?: number
  is_default?: boolean
}
export interface RecipeList { items: RecipeItem[]; default_id: string }
export interface RecipeInfo { mode: 'default' | 'recipe' | 'custom'; id: string | null; name: string; is_self: boolean }
export interface BatchInfo {
  id: string
  name: string
  type: string
  recipe_id: string | null
  recipe_name: string | null
  recipe_version: number | null
  total: number
  counts: Record<string, number>
  created_at: string
  jobs: JobWithBook[]
}

export interface TextRule {
  find: string
  replace: string
  mode: 'replace' | 'regex' | 'drop'
  enabled: boolean
}
export interface Settings {
  default_layout: string
  default_tier: string
  default_ocr_mode: string
  default_chunk_pages: string | number
  text_rules: TextRule[]
  queue_paused: boolean
}
export interface StorageDirInfo { path: string; default: string; is_default: boolean; exists: boolean }
export interface StorageInfo { input: StorageDirInfo; output: StorageDirInfo; books: number; busy: boolean; migrated?: Record<string, number>; source_path_rewritten?: number; warnings?: string[] }

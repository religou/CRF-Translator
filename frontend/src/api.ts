import axios from 'axios'

/**
 * 应用所在的路径前缀：部署在 /translator/ 下时为 "/translator"，在根路径下时为 ""。
 * 页面路由用 HashRouter，地址栏的路径部分就是应用根路径，所以从当前页面地址推出前缀，
 * 同一份构建产物在根路径和子路径下都能用。
 */
export const basePath = new URL('.', window.location.href).pathname.replace(/\/$/, '')

/** 给 /api/... 这类以 / 开头的路径加上前缀，用于下载链接。 */
export const withBase = (path: string) => `${basePath}${path}`

export const http = axios.create({ baseURL: basePath })

export type ApplicableDirection = 'both' | 'en2zh' | 'zh2en'
export type TranslationDirection = 'en2zh' | 'zh2en'
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'

export const APPLICABLE_DIRECTION_OPTIONS: { value: ApplicableDirection; label: string }[] = [
  { value: 'both', label: '双向' },
  { value: 'en2zh', label: '仅英译中' },
  { value: 'zh2en', label: '仅中译英' },
]

export interface Page<T> {
  items: T[]
  total: number
}

export interface Term {
  id: number
  zh: string
  en: string
  applicable_direction: ApplicableDirection
  applicable_direction_label: string
  note: string | null
  updated_at: string
}

export interface TermInput {
  zh: string
  en: string
  applicable_direction: ApplicableDirection
  note: string | null
}

export interface Conflict {
  direction: string
  direction_label: string
  source_text: string
  row: number | null
  term_id: number | null
  conflict_with: { row: number | null; term_id: number | null; zh: string; en: string }
}

export interface Job {
  id: number
  filename: string
  direction: TranslationDirection
  direction_label: string
  status: JobStatus
  status_label: string
  queue_position: number | null
  progress: number
  stage_label: string | null
  error_message: string | null
  translate_table_text: boolean
  auto_extract_terms: boolean
  created_at: string
  started_at: string | null
  finished_at: string | null
  has_dual_pdf: boolean
  has_mono_pdf: boolean
  has_snapshot: boolean
  files_purged: boolean
}

export interface Candidate {
  id: number
  zh: string
  en: string
  source_job_id: number | null
  source_filename: string | null
  created_at: string
}

export interface ApproveItem {
  id: number
  zh?: string
  en?: string
  applicable_direction: ApplicableDirection
  note?: string | null
}

export interface ApproveResult {
  approved: number[]
  conflicts: { id: number; conflicts: Conflict[] }[]
  missing: number[]
}

export interface ListParams {
  q?: string
  page?: number
  page_size?: number
}

/** 取后端错误说明：detail 为字符串，或 detail.message。 */
export function errorMessage(err: unknown): string {
  if (axios.isAxiosError(err)) {
    const detail = err.response?.data?.detail
    if (typeof detail === 'string') return detail
    if (detail && typeof detail.message === 'string') return detail.message
    if (Array.isArray(detail)) return '请求参数有误'
    // 没有 detail（网关返回的 HTML 错误页、断网、超时等）：按状态码给中文说明
    const status = err.response?.status
    if (status === undefined) {
      return err.code === 'ECONNABORTED' || err.code === 'ETIMEDOUT'
        ? '请求超时，请稍后重试'
        : '网络连接失败，请检查网络后重试'
    }
    if (status === 413) return '文件过大，超过上传大小上限'
    if (status === 502 || status === 503 || status === 504) return `服务暂时不可用（${status}），请稍后重试`
    if (status >= 500) return `服务器内部错误（${status}），请稍后重试`
    return `请求失败（${status}）`
  }
  return String(err)
}

export async function getConfig(): Promise<{ max_upload_mb: number; app_version: string }> {
  return (await http.get('/api/config')).data
}

// 术语库
export async function listTerms(
  params: ListParams & { applicable_direction?: ApplicableDirection },
): Promise<Page<Term>> {
  return (await http.get('/api/terms', { params })).data
}

export async function createTerm(body: TermInput): Promise<Term> {
  return (await http.post('/api/terms', body)).data
}

export async function updateTerm(id: number, body: TermInput): Promise<Term> {
  return (await http.put(`/api/terms/${id}`, body)).data
}

export async function deleteTerm(id: number): Promise<void> {
  await http.delete(`/api/terms/${id}`)
}

export async function importTerms(file: File): Promise<{ imported: number }> {
  const form = new FormData()
  form.append('file', file)
  return (await http.post('/api/terms/import', form)).data
}

export const termsExportUrl = () => withBase('/api/terms/export')
export const termsTemplateUrl = () => withBase('/api/terms/template')

// 翻译任务
export async function listJobs(params: ListParams): Promise<Page<Job>> {
  return (await http.get('/api/jobs', { params })).data
}

export async function uploadJob(form: FormData, onProgress?: (percent: number) => void): Promise<Job> {
  return (
    await http.post('/api/jobs', form, {
      onUploadProgress: (e) => {
        if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100))
      },
    })
  ).data
}

export async function cancelJob(id: number): Promise<Job> {
  return (await http.post(`/api/jobs/${id}/cancel`)).data
}

export async function retryJob(id: number): Promise<Job> {
  return (await http.post(`/api/jobs/${id}/retry`)).data
}

export const jobDualUrl = (id: number) => withBase(`/api/jobs/${id}/dual`)
export const jobMonoUrl = (id: number) => withBase(`/api/jobs/${id}/mono`)
export const jobSnapshotUrl = (id: number) => withBase(`/api/jobs/${id}/snapshot`)

// 候选术语
export async function listCandidates(params: ListParams): Promise<Page<Candidate>> {
  return (await http.get('/api/candidates', { params })).data
}

export async function approveCandidates(items: ApproveItem[]): Promise<ApproveResult> {
  return (await http.post('/api/candidates/approve', { items })).data
}

export async function rejectCandidates(ids: number[]): Promise<{ rejected: number }> {
  return (await http.post('/api/candidates/reject', { ids })).data
}

export const candidatesExportUrl = (q?: string) =>
  withBase(q ? `/api/candidates/export?q=${encodeURIComponent(q)}` : '/api/candidates/export')

export async function importCandidateReview(
  file: File,
): Promise<{ approved: number; rejected: number; updated: number }> {
  const form = new FormData()
  form.append('file', file)
  return (await http.post('/api/candidates/import', form)).data
}

/** 把一条冲突写成中文说明。 */
export function describeConflict(c: Conflict): string {
  const other = c.conflict_with
  const where = other.term_id != null ? `术语库中已有术语（${other.zh} / ${other.en}）` : `第 ${other.row} 行（${other.zh} / ${other.en}）`
  const prefix = c.row != null ? `第 ${c.row} 行：` : ''
  return `${prefix}${c.direction_label}方向原文“${c.source_text}”与${where}冲突`
}

/** 后端时间为 UTC naive，按 UTC 解析后用本地时间显示。 */
export function formatTime(value: string | null): string {
  if (!value) return ''
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`
  return new Date(iso).toLocaleString('zh-CN')
}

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
export type TermOrigin = 'global' | 'auto' | 'manual'
export type TermCategory = 'form' | 'variable' | 'option' | 'cover' | 'other'

export const TERM_CATEGORY_OPTIONS: { value: TermCategory; label: string }[] = [
  { value: 'form', label: '表单名称' },
  { value: 'variable', label: '变量名称' },
  { value: 'option', label: '选项' },
  { value: 'cover', label: '封面标题' },
  { value: 'other', label: '其他' },
]

export const TERM_ORIGIN_OPTIONS: { value: TermOrigin; label: string }[] = [
  { value: 'global', label: '全局' },
  { value: 'auto', label: 'AI翻译' },
  { value: 'manual', label: '人工' },
]

export const APPLICABLE_DIRECTION_OPTIONS: { value: ApplicableDirection; label: string }[] = [
  { value: 'both', label: '双向' },
  { value: 'en2zh', label: '仅英译中' },
  { value: 'zh2en', label: '仅中译英' },
]

export interface Page<T> {
  items: T[]
  total: number
}

/** 全局术语库中的一条术语（项目术语列表里引用）。 */
export interface GlobalTermRef {
  id: number
  zh: string
  en: string
  applicable_direction_label: string
}

export interface Term {
  id: number
  zh: string
  en: string
  applicable_direction: ApplicableDirection
  applicable_direction_label: string
  /** 英文为空的全局术语：补上英文之前不参与翻译 */
  pending_en: boolean
  category: TermCategory
  category_label: string
  /** 同一术语库里原文相同的其他记录（不同分类）译法和它不一样 */
  inconsistent: boolean
  created_at: string
  updated_at: string
  /** 以下只对项目术语有意义：来源和写入它的翻译任务 */
  origin: TermOrigin
  origin_label: string
  source_job_id: number | null
  source_filename: string | null
  /** 与之完全相同的全局术语 */
  same_as_global: GlobalTermRef | null
  /** 只对项目术语有值：被它覆盖的全局术语 */
  overrides_global: GlobalTermRef[]
}

export interface Project {
  id: number
  code: string
  /** 研究名称：封面标题和源语言研究名称相同时，整段译成目标语言的研究名称 */
  name_zh: string | null
  name_en: string | null
  job_count: number
  /** 排队中和运行中的翻译任务数 */
  active_job_count: number
  term_count: number
  created_at: string
}

export interface ProjectInput {
  code: string
  name_zh: string | null
  name_en: string | null
}

export interface TermInput {
  zh: string
  en: string
  applicable_direction: ApplicableDirection
  category: TermCategory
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
  project_id: number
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
  /** 翻译成功、但封面标题没有按研究名称翻译时的提示 */
  cover_title_notice: string | null
  /** 按术语翻译的任务成功后有术语清单：每一项用的译法和出处 */
  has_term_list: boolean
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

export type Role = 'admin' | 'user' | 'anonymous' | 'unavailable'

/** 当前是谁（ADR 0008）：系统管理员、已登录的其他员工、未登录，或问不到 OneLogin。 */
export async function getRole(): Promise<Role> {
  return (await http.get('/api/me')).data.role
}

// 项目
export async function listProjects(params: ListParams): Promise<Page<Project>> {
  return (await http.get('/api/projects', { params })).data
}

export async function getProject(id: number): Promise<Project> {
  return (await http.get(`/api/projects/${id}`)).data
}

export async function createProject(body: ProjectInput): Promise<Project> {
  return (await http.post('/api/projects', body)).data
}

export async function updateProject(id: number, body: ProjectInput): Promise<Project> {
  return (await http.put(`/api/projects/${id}`, body)).data
}

export async function deleteProject(id: number): Promise<void> {
  await http.delete(`/api/projects/${id}`)
}

// 全局术语库与项目术语库：projectId 为 null 时是全局术语库
const termsPath = (projectId: number | null) =>
  projectId == null ? '/api/terms' : `/api/projects/${projectId}/terms`

/** 术语列表可以按哪一列排序；不传时按修改时间从新到旧 */
export type TermSortField = 'en' | 'zh' | 'created_at' | 'updated_at'

export async function listTerms(
  projectId: number | null,
  params: ListParams & {
    sort?: TermSortField
    order?: 'asc' | 'desc'
    applicable_direction?: ApplicableDirection
    origin?: TermOrigin
    category?: TermCategory
    pending_en?: boolean
  },
): Promise<Page<Term>> {
  return (await http.get(termsPath(projectId), { params })).data
}

export async function createTerm(projectId: number | null, body: TermInput): Promise<Term> {
  return (await http.post(termsPath(projectId), body)).data
}

export async function updateTerm(projectId: number | null, id: number, body: TermInput): Promise<Term> {
  return (await http.put(`${termsPath(projectId)}/${id}`, body)).data
}

export async function deleteTerm(projectId: number | null, id: number): Promise<void> {
  await http.delete(`${termsPath(projectId)}/${id}`)
}

export async function deleteTerms(projectId: number | null, ids: number[]): Promise<{ deleted: number }> {
  return (await http.post(`${termsPath(projectId)}/delete`, { ids })).data
}

/** 项目术语库按筛选条件删除全部。expected_count 是确认时看到的条数，和删除时不同就不删。 */
export async function deleteAllTerms(
  projectId: number,
  body: {
    q?: string
    applicable_direction?: ApplicableDirection
    origin?: TermOrigin
    category?: TermCategory
    expected_count: number
    confirm_code: string
  },
): Promise<{ deleted: number }> {
  return (await http.post(`${termsPath(projectId)}/delete-all`, body)).data
}

/** 原文相同的几条记录（不同分类）一起移动，返回移动的全部记录。 */
export async function moveTermToGlobal(projectId: number, id: number): Promise<Term[]> {
  return (await http.post(`${termsPath(projectId)}/${id}/move-to-global`)).data
}

export async function importTerms(projectId: number | null, file: File): Promise<{ imported: number }> {
  const form = new FormData()
  form.append('file', file)
  return (await http.post(`${termsPath(projectId)}/import`, form)).data
}

export const termsExportUrl = (projectId: number | null) => withBase(`${termsPath(projectId)}/export`)
export const termsTemplateUrl = (projectId: number | null) => withBase(`${termsPath(projectId)}/template`)

// 翻译任务：在项目里上传和列出，其余按任务 id 操作
export async function listJobs(projectId: number, params: ListParams): Promise<Page<Job>> {
  return (await http.get(`/api/projects/${projectId}/jobs`, { params })).data
}

export async function uploadJob(
  projectId: number,
  form: FormData,
  onProgress?: (percent: number) => void,
): Promise<Job> {
  return (
    await http.post(`/api/projects/${projectId}/jobs`, form, {
      onUploadProgress: (e) => {
        if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100))
      },
    })
  ).data
}

export async function cancelJob(id: number): Promise<Job> {
  return (await http.post(`/api/jobs/${id}/cancel`)).data
}

export const jobDualUrl = (id: number) => withBase(`/api/jobs/${id}/dual`)
export const jobMonoUrl = (id: number) => withBase(`/api/jobs/${id}/mono`)
export const jobSnapshotUrl = (id: number) => withBase(`/api/jobs/${id}/snapshot`)
export const jobTermListUrl = (id: number) => withBase(`/api/jobs/${id}/term-list`)

/** 把一条冲突写成中文说明。 */
export function describeConflict(c: Conflict): string {
  const other = c.conflict_with
  const prefix = c.row != null ? `第 ${c.row} 行：` : ''
  const where = other.term_id != null ? `术语库中已有术语（${other.zh} / ${other.en}）` : `第 ${other.row} 行（${other.zh} / ${other.en}）`
  return `${prefix}${c.direction_label}方向原文“${c.source_text}”与${where}冲突`
}

/** 后端时间为 UTC naive，按 UTC 解析后用本地时间显示。 */
export function formatTime(value: string | null): string {
  if (!value) return ''
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`
  return new Date(iso).toLocaleString('zh-CN')
}

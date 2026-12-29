import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import axios from 'axios'
import { Alert, App, Button, Card, Form, Input, Modal, Select, Space, Table, Tag, Tooltip, Typography, Upload } from 'antd'
import type { TableColumnsType } from 'antd'
import { DownloadOutlined, PlusOutlined, UploadOutlined } from '@ant-design/icons'
import {
  APPLICABLE_DIRECTION_OPTIONS,
  TERM_CATEGORY_OPTIONS,
  TERM_ORIGIN_OPTIONS,
  createTerm,
  deleteAllTerms,
  deleteTerm,
  deleteTerms,
  describeConflict,
  errorMessage,
  formatTime,
  getProject,
  getRole,
  importTerms,
  listTerms,
  moveTermToGlobal,
  termsExportUrl,
  termsTemplateUrl,
  updateTerm,
} from '../api'
import type {
  ApplicableDirection,
  Conflict,
  Project,
  Role,
  Term,
  TermCategory,
  TermInput,
  TermOrigin,
  TermSortField,
} from '../api'

interface TermForm {
  zh: string
  en: string
  applicable_direction: ApplicableDirection
  category: TermCategory
}

/** “删除全部”确认框的内容：打开时列表生效的筛选条件和条数。 */
interface DeleteAllState {
  project: Project
  count: number
  q?: string
  applicable_direction?: ApplicableDirection
  origin?: TermOrigin
  category?: TermCategory
}

const labelOf = <T extends string>(options: { value: T; label: string }[], value: T) =>
  options.find((o) => o.value === value)?.label ?? value

/** 筛选条件写成一句中文，没有筛选条件时为空字符串。 */
function describeFilters(s: DeleteAllState): string {
  const parts: string[] = []
  if (s.q) parts.push(`中文或英文包含“${s.q}”`)
  if (s.applicable_direction) parts.push(`适用方向为${labelOf(APPLICABLE_DIRECTION_OPTIONS, s.applicable_direction)}`)
  if (s.category) parts.push(`分类为${labelOf(TERM_CATEGORY_OPTIONS, s.category)}`)
  if (s.origin) parts.push(`来源为${labelOf(TERM_ORIGIN_OPTIONS, s.origin)}`)
  return parts.join('，')
}

const sameCode = (input: string, code: string) => input.trim().toLowerCase() === code.trim().toLowerCase()

const EMPTY_FORM: TermForm = { zh: '', en: '', applicable_direction: 'both', category: 'other' }

/** 不是系统管理员时，全局术语库页面在按钮位置显示的说明。CDSC 应用门户和本应用同域名，在根路径。 */
const READ_ONLY_NOTES: Record<Exclude<Role, 'admin'>, ReactNode> = {
  user: '仅系统管理员可以维护',
  anonymous: (
    <>
      登录 <a href="/">CDSC 应用门户</a>后，系统管理员可以维护
    </>
  ),
  unavailable: '暂时无法确认身份，请稍后重试',
}

/** projectId 缺省时是全局术语库；传入时是该项目的项目术语库（嵌在项目详情里，不带外框）。 */
export default function TermsView({ projectId }: { projectId?: number }) {
  const { message, modal } = App.useApp()
  const scope = projectId ?? null
  const isProject = scope != null

  // 全局术语库只有系统管理员能维护（ADR 0008）；项目术语库人人可以维护，只有“移到全局”要管理员
  const [role, setRole] = useState<Role | null>(null)
  useEffect(() => {
    getRole()
      .then(setRole)
      .catch(() => setRole('unavailable'))
  }, [])
  const isAdmin = role === 'admin'
  const canMaintain = isProject || isAdmin

  const [terms, setTerms] = useState<Term[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [directionFilter, setDirectionFilter] = useState<ApplicableDirection | undefined>()
  const [originFilter, setOriginFilter] = useState<TermOrigin | undefined>()
  const [categoryFilter, setCategoryFilter] = useState<TermCategory | undefined>()
  const [pendingFilter, setPendingFilter] = useState<boolean | undefined>()
  const [loading, setLoading] = useState(false)
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  // 点表头排序；为空时按修改时间从新到旧（后端默认）
  const [sort, setSort] = useState<{ field: TermSortField; order: 'asc' | 'desc' } | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await listTerms(scope, {
        q: query || undefined,
        applicable_direction: directionFilter,
        origin: originFilter,
        category: categoryFilter,
        pending_en: pendingFilter,
        page,
        page_size: pageSize,
        sort: sort?.field,
        order: sort?.order,
      })
      setTerms(data.items)
      setTotal(data.total)
      setSelectedIds([])
    } catch (err) {
      message.error(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }, [message, scope, query, directionFilter, originFilter, categoryFilter, pendingFilter, page, pageSize, sort])

  useEffect(() => {
    load()
  }, [load])

  function search() {
    setPage(1)
    setQuery(q.trim())
  }

  // 新增 / 编辑
  const [form] = Form.useForm<TermForm>()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [saving, setSaving] = useState(false)
  const [formConflicts, setFormConflicts] = useState<Conflict[]>([])

  function openCreate() {
    setEditingId(null)
    form.setFieldsValue(EMPTY_FORM)
    setFormConflicts([])
    setDialogOpen(true)
  }

  function openEdit(term: Term) {
    setEditingId(term.id)
    form.setFieldsValue({
      zh: term.zh,
      en: term.en,
      applicable_direction: term.applicable_direction,
      category: term.category,
    })
    setFormConflicts([])
    setDialogOpen(true)
  }

  async function save() {
    let values: TermForm
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    const body: TermInput = {
      zh: values.zh,
      en: values.en,
      applicable_direction: values.applicable_direction,
      category: values.category,
    }
    setSaving(true)
    setFormConflicts([])
    try {
      if (editingId == null) {
        await createTerm(scope, body)
        message.success('已新增术语')
      } else {
        await updateTerm(scope, editingId, body)
        message.success('已保存术语')
      }
      setDialogOpen(false)
      await load()
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 409) {
        setFormConflicts(err.response.data?.detail?.conflicts ?? [])
      }
      message.error(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  function onDelete(term: Term) {
    modal.confirm({
      title: '删除术语',
      content: `确定删除术语“${term.zh} / ${term.en}”吗？`,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await deleteTerm(scope, term.id)
          message.success('已删除术语')
          await load()
        } catch (err) {
          message.error(errorMessage(err))
        }
      },
    })
  }

  function onDeleteSelected() {
    if (!selectedIds.length) {
      message.warning('请先选择术语')
      return
    }
    modal.confirm({
      title: '删除术语',
      content: `确定删除选中的 ${selectedIds.length} 条术语吗？`,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          const result = await deleteTerms(scope, selectedIds)
          message.success(`已删除 ${result.deleted} 条术语`)
          await load()
        } catch (err) {
          message.error(errorMessage(err))
        }
      },
    })
  }

  // 删除全部：删列表当前生效的筛选条件下的全部术语，不限当前页
  const [deleteAll, setDeleteAll] = useState<DeleteAllState | null>(null)
  const [confirmCode, setConfirmCode] = useState('')
  const [deletingAll, setDeletingAll] = useState(false)

  async function openDeleteAll() {
    if (projectId == null) return
    try {
      const project = await getProject(projectId)
      setConfirmCode('')
      setDeleteAll({
        project,
        count: total,
        q: query || undefined,
        applicable_direction: directionFilter,
        origin: originFilter,
        category: categoryFilter,
      })
    } catch (err) {
      message.error(errorMessage(err))
    }
  }

  async function reloadFromFirstPage() {
    if (page === 1) await load()
    else setPage(1)
  }

  async function confirmDeleteAll() {
    if (projectId == null || !deleteAll) return
    const { project, count, ...filters } = deleteAll
    setDeletingAll(true)
    try {
      const result = await deleteAllTerms(projectId, { ...filters, expected_count: count, confirm_code: confirmCode })
      message.success(`已删除 ${result.deleted} 条术语`)
      setDeleteAll(null)
      await reloadFromFirstPage()
    } catch (err) {
      message.error(errorMessage(err))
      // 条数有变化：关掉确认框并刷新列表，用户看到新的条数后再决定
      if (axios.isAxiosError(err) && err.response?.status === 409) {
        setDeleteAll(null)
        await load()
      }
    } finally {
      setDeletingAll(false)
    }
  }

  function onMoveToGlobal(term: Term) {
    if (projectId == null) return
    modal.confirm({
      title: '移到全局术语库',
      content: `“${term.zh} / ${term.en}”以及原文相同的其他分类记录，将一起从本项目术语库移到全局术语库，对所有项目生效。确定移动吗？`,
      okText: '移动',
      cancelText: '取消',
      onOk: async () => {
        try {
          const moved = await moveTermToGlobal(projectId, term.id)
          message.success(`已移到全局术语库（${moved.length} 条）`)
          await load()
        } catch (err) {
          const detail = axios.isAxiosError(err) ? err.response?.data?.detail : undefined
          if (detail?.conflicts?.length) {
            message.error(`${detail.message}：${(detail.conflicts as Conflict[]).map(describeConflict).join('；')}`)
          } else {
            message.error(errorMessage(err))
          }
        }
      },
    })
  }

  // 导入
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState<{ title: string; items: string[] } | null>(null)

  async function onImport(raw: File) {
    if (!raw.name.toLowerCase().endsWith('.xlsx')) {
      message.error('只接受 .xlsx 文件')
      return false
    }
    setImporting(true)
    try {
      const result = await importTerms(scope, raw)
      message.success(`已导入 ${result.imported} 条术语`)
      if (page === 1 && query === q.trim()) await load()
      else search()
    } catch (err) {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined
      const detail = axios.isAxiosError(err) ? err.response?.data?.detail : undefined
      if (status === 409 && detail?.conflicts) {
        setImportError({ title: detail.message, items: (detail.conflicts as Conflict[]).map(describeConflict) })
      } else if (status === 422 && detail?.invalid_rows) {
        setImportError({
          title: detail.message,
          items: (detail.invalid_rows as { row: number; reason: string }[]).map((r) => `第 ${r.row} 行：${r.reason}`),
        })
      } else {
        message.error(errorMessage(err))
      }
    } finally {
      setImporting(false)
    }
    return false // 已自行上传，阻止 Upload 组件再次上传
  }

  const globalColumn: TableColumnsType<Term>[number] = {
    title: '与全局术语库',
    width: 220,
    render: (_, term) => {
      if (term.same_as_global)
        return (
          <Tooltip title="全局术语库里有一条完全相同的术语">
            <Tag color="default">与全局相同</Tag>
          </Tooltip>
        )
      if (!term.overrides_global.length) return null
      return (
        <Space orientation="vertical" size={2}>
          <Tag color="orange">覆盖全局</Tag>
          {term.overrides_global.map((g) => (
            <span key={g.id} className="secondary">
              全局译法：{g.zh} / {g.en}（{g.applicable_direction_label}）
            </span>
          ))}
        </Space>
      )
    },
  }

  /** 可以点表头排序的列：由后端排序，排序状态受控 */
  const sortable = (field: TermSortField) => ({
    sorter: true,
    sortDirections: ['ascend', 'descend'] as ('ascend' | 'descend')[],
    sortOrder: sort?.field === field ? (sort.order === 'asc' ? ('ascend' as const) : ('descend' as const)) : null,
  })

  const columns: TableColumnsType<Term> = [
    { title: <Tooltip title="中文按字符编码排序，不按拼音">中文</Tooltip>, dataIndex: 'zh', key: 'zh', ...sortable('zh') },
    {
      title: '英文',
      key: 'en',
      ...sortable('en'),
      render: (_, term) =>
        term.pending_en ? (
          <Tooltip title="补上英文之前不参与翻译">
            <Tag color="gold">待补英文</Tag>
          </Tooltip>
        ) : (
          term.en
        ),
    },
    {
      title: '分类',
      width: 120,
      render: (_, term) => (
        <Space orientation="vertical" size={2}>
          <span>{term.category_label}</span>
          {term.inconsistent && (
            <Tooltip title="原文相同的其他分类记录译法和这条不一样；翻译时只用分类排在最前的那条">
              <Tag color="red">译法不一致</Tag>
            </Tooltip>
          )}
        </Space>
      ),
    },
    { title: '适用方向', dataIndex: 'applicable_direction_label', width: 110 },
    ...(isProject ? [globalColumn] : []),
    ...(isProject
      ? ([
          { title: '来源', dataIndex: 'origin_label', width: 90 },
          { title: '来源翻译任务', dataIndex: 'source_filename', ellipsis: true },
        ] as TableColumnsType<Term>)
      : []),
    { title: '创建时间', key: 'created_at', width: 180, ...sortable('created_at'), render: (_, term) => formatTime(term.created_at) },
    { title: '修改时间', key: 'updated_at', width: 180, ...sortable('updated_at'), render: (_, term) => formatTime(term.updated_at) },
    ...(canMaintain
      ? ([
          {
            title: '操作',
            width: isProject && isAdmin ? 220 : 140,
            render: (_, term) => (
              <Space size={0}>
                <Button type="link" size="small" onClick={() => openEdit(term)}>
                  编辑
                </Button>
                {isProject && isAdmin && term.origin !== 'global' && (
                  <Button type="link" size="small" onClick={() => onMoveToGlobal(term)}>
                    移到全局
                  </Button>
                )}
                <Button type="link" size="small" danger onClick={() => onDelete(term)}>
                  删除
                </Button>
              </Space>
            ),
          },
        ] as TableColumnsType<Term>)
      : []),
  ]

  const content = (
    <>
      <div className="toolbar">
        <Input
          placeholder="搜索中文或英文"
          allowClear
          style={{ width: 240 }}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onPressEnter={search}
        />
        <Select
          placeholder="适用方向"
          allowClear
          style={{ width: 140 }}
          options={APPLICABLE_DIRECTION_OPTIONS}
          value={directionFilter}
          onChange={(v) => {
            setPage(1)
            setDirectionFilter(v)
          }}
        />
        <Select
          placeholder="分类"
          allowClear
          style={{ width: 120 }}
          options={TERM_CATEGORY_OPTIONS}
          value={categoryFilter}
          onChange={(v) => {
            setPage(1)
            setCategoryFilter(v)
          }}
        />
        {!isProject && (
          <Select
            placeholder="状态"
            allowClear
            style={{ width: 120 }}
            options={[
              { value: 'pending', label: '待补英文' },
              { value: 'ready', label: '已有英文' },
            ]}
            value={pendingFilter == null ? undefined : pendingFilter ? 'pending' : 'ready'}
            onChange={(v) => {
              setPage(1)
              setPendingFilter(v == null ? undefined : v === 'pending')
            }}
          />
        )}
        {isProject && (
          <Select
            placeholder="来源"
            allowClear
            style={{ width: 120 }}
            options={TERM_ORIGIN_OPTIONS}
            value={originFilter}
            onChange={(v) => {
              setPage(1)
              setOriginFilter(v)
            }}
          />
        )}
        <Button onClick={search}>搜索</Button>
        <span className="spacer" />
        {canMaintain ? (
          <>
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
              新增术语
            </Button>
            <Upload accept=".xlsx" showUploadList={false} beforeUpload={onImport}>
              <Button icon={<UploadOutlined />} loading={importing}>
                导入
              </Button>
            </Upload>
            <Button icon={<DownloadOutlined />} href={termsTemplateUrl(scope)}>
              下载模板
            </Button>
            <Button icon={<DownloadOutlined />} href={termsExportUrl(scope)}>
              导出
            </Button>
          </>
        ) : (
          // 身份还没查到时什么都不显示，避免说明文字一闪而过
          role != null && <Typography.Text type="secondary">{READ_ONLY_NOTES[role]}</Typography.Text>
        )}
        {/* 会删除数据的按钮放在最后，和其他按钮隔开，减少误点 */}
        {isProject && (
          <Button danger className="toolbar-danger-start" onClick={onDeleteSelected}>
            删除所选
          </Button>
        )}
        {isProject && (
          <Button danger disabled={total === 0} onClick={openDeleteAll}>
            删除全部
          </Button>
        )}
      </div>
      <Table<Term>
        rowKey="id"
        bordered
        loading={loading}
        columns={columns}
        dataSource={terms}
        onChange={(_pagination, _filters, sorter) => {
          // 分页由下面的 pagination.onChange 处理，这里只管排序
          const s = Array.isArray(sorter) ? sorter[0] : sorter
          const next = s?.order ? { field: s.columnKey as TermSortField, order: s.order === 'ascend' ? ('asc' as const) : ('desc' as const) } : null
          if (next?.field !== sort?.field || next?.order !== sort?.order) {
            setSort(next)
            setPage(1)
          }
        }}
        rowSelection={
          isProject
            ? { selectedRowKeys: selectedIds, onChange: (keys) => setSelectedIds(keys as number[]) }
            : undefined
        }
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          pageSizeOptions: [10, 20, 50, 100],
          showTotal: (n) => `共 ${n} 条`,
          onChange: (p, size) => {
            if (size !== pageSize) {
              setPageSize(size)
              setPage(1)
            } else {
              setPage(p)
            }
          },
        }}
      />

      <Modal
        title={editingId == null ? '新增术语' : '编辑术语'}
        open={dialogOpen}
        width={520}
        okText="保存"
        cancelText="取消"
        confirmLoading={saving}
        onOk={save}
        onCancel={() => setDialogOpen(false)}
        forceRender
      >
        <Form form={form} labelCol={{ flex: '90px' }} initialValues={EMPTY_FORM}>
          <Form.Item
            label="中文"
            name="zh"
            rules={[{ required: true, whitespace: true, message: '请输入中文' }]}
          >
            <Input maxLength={500} />
          </Form.Item>
          <Form.Item
            label="英文"
            name="en"
            rules={isProject ? [{ required: true, whitespace: true, message: '请输入英文' }] : []}
            extra={isProject ? undefined : '可以暂时留空（待补英文），这时适用方向只能是“仅中译英”，补上英文之前不参与翻译'}
          >
            <Input maxLength={500} />
          </Form.Item>
          <Form.Item label="适用方向" name="applicable_direction">
            <Select options={APPLICABLE_DIRECTION_OPTIONS} />
          </Form.Item>
          <Form.Item label="分类" name="category">
            <Select options={TERM_CATEGORY_OPTIONS} />
          </Form.Item>
        </Form>
        {formConflicts.length > 0 && (
          <Alert
            type="error"
            title="无法保存"
            description={formConflicts.map((c, i) => (
              <div key={i}>{describeConflict(c)}</div>
            ))}
          />
        )}
      </Modal>

      <Modal
        title="删除全部"
        open={deleteAll != null}
        width={560}
        okText="删除"
        cancelText="取消"
        okButtonProps={{ danger: true, disabled: !deleteAll || !sameCode(confirmCode, deleteAll.project.code) }}
        confirmLoading={deletingAll}
        onOk={confirmDeleteAll}
        onCancel={() => setDeleteAll(null)}
        destroyOnHidden
      >
        {deleteAll && (
          <Space orientation="vertical" size={12} style={{ width: '100%' }}>
            <div>
              {describeFilters(deleteAll)
                ? `将删除符合以下条件的 ${deleteAll.count} 条术语：${describeFilters(deleteAll)}。`
                : `将删除本项目术语库的全部 ${deleteAll.count} 条术语。`}
            </div>
            <Alert
              type="warning"
              title={
                <span>
                  删除后无法恢复，建议先<a href={termsExportUrl(scope)}>导出项目术语库</a>。
                </span>
              }
            />
            {deleteAll.project.active_job_count > 0 && (
              <div>本项目有 {deleteAll.project.active_job_count} 个翻译任务尚未结束，它们成功后会再补入术语。</div>
            )}
            <div>
              请输入方案编号 <Typography.Text code>{deleteAll.project.code}</Typography.Text> 确认：
            </div>
            <Input
              value={confirmCode}
              placeholder={deleteAll.project.code}
              onChange={(e) => setConfirmCode(e.target.value)}
              onPressEnter={() => {
                if (sameCode(confirmCode, deleteAll.project.code) && !deletingAll) confirmDeleteAll()
              }}
            />
          </Space>
        )}
      </Modal>

      <Modal
        title="导入失败"
        open={importError != null}
        width={640}
        onCancel={() => setImportError(null)}
        footer={
          <Button type="primary" onClick={() => setImportError(null)}>
            知道了
          </Button>
        }
      >
        <p>{importError?.title}</p>
        <ul style={{ maxHeight: 400, overflow: 'auto' }}>
          {importError?.items.map((text, i) => (
            <li key={i}>{text}</li>
          ))}
        </ul>
      </Modal>
    </>
  )

  if (isProject) return content
  return <Card title="全局术语库">{content}</Card>
}

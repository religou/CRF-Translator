import { useCallback, useEffect, useState } from 'react'
import axios from 'axios'
import { App, Button, Input, Modal, Popover, Select, Space, Table, Typography, Upload } from 'antd'
import type { TableColumnsType } from 'antd'
import { DownloadOutlined, QuestionCircleOutlined, UploadOutlined } from '@ant-design/icons'
import {
  APPLICABLE_DIRECTION_OPTIONS,
  approveCandidates,
  candidatesExportUrl,
  describeConflict,
  errorMessage,
  importCandidateReview,
  listCandidates,
  rejectCandidates,
} from '../api'
import type { ApplicableDirection, Candidate, Conflict } from '../api'

const RULES = (
  <ul style={{ maxWidth: 420, margin: 0, paddingLeft: 20, lineHeight: 1.8 }}>
    <li>来源：开启“自动术语抽取”的翻译任务完成后，自动加入本列表。</li>
    <li>通过：进入本项目的项目术语库，之后本项目的翻译按它执行；可先修改再通过。</li>
    <li>和全局术语库原文相同、译法不同的，通过后覆盖全局译法；和全局术语完全相同的不能通过。</li>
    <li>要对所有项目生效：通过后在项目术语库里“移到全局”。</li>
    <li>驳回：直接删除。</li>
    <li>批量审核：导出 Excel，在“审核结果”列填“通过”或“驳回”后导入。</li>
  </ul>
)

interface Row extends Candidate {
  applicable_direction: ApplicableDirection
  note: string
  conflicts: string[]
}

export default function CandidatesView({ projectId }: { projectId: number }) {
  const { message, modal } = App.useApp()

  const [rows, setRows] = useState<Row[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)
  const [selectedIds, setSelectedIds] = useState<number[]>([])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await listCandidates(projectId, { q: query || undefined, page, page_size: pageSize })
      setRows(data.items.map((c) => ({ ...c, applicable_direction: 'both', note: '', conflicts: [] })))
      setTotal(data.total)
      setSelectedIds([])
    } catch (err) {
      message.error(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }, [message, projectId, query, page, pageSize])

  useEffect(() => {
    load()
  }, [load])

  function search() {
    setPage(1)
    setQuery(q.trim())
  }

  function patchRow(id: number, patch: Partial<Row>) {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...patch } : r)))
  }

  function removeRows(ids: Set<number>) {
    setRows((prev) => prev.filter((r) => !ids.has(r.id)))
    setSelectedIds((prev) => prev.filter((id) => !ids.has(id)))
    setTotal((prev) => Math.max(prev - ids.size, 0))
  }

  async function approve(targets: Row[]) {
    if (!targets.length) {
      message.warning('请先选择候选术语')
      return
    }
    if (targets.some((r) => !r.zh.trim() || !r.en.trim())) {
      message.warning('中文和英文不能为空')
      return
    }
    try {
      const result = await approveCandidates(
        projectId,
        targets.map((r) => ({
          id: r.id,
          zh: r.zh.trim(),
          en: r.en.trim(),
          applicable_direction: r.applicable_direction,
          note: r.note.trim() ? r.note.trim() : null,
        })),
      )
      const conflictMap = new Map(result.conflicts.map((c) => [c.id, c.conflicts.map(describeConflict)]))
      const targetIds = new Set(targets.map((r) => r.id))
      setRows((prev) =>
        prev.map((r) => (targetIds.has(r.id) ? { ...r, conflicts: conflictMap.get(r.id) ?? [] } : r)),
      )
      removeRows(new Set([...result.approved, ...result.missing]))
      if (result.approved.length) message.success(`已通过 ${result.approved.length} 条`)
      if (result.conflicts.length) message.error(`${result.conflicts.length} 条与项目术语库冲突或与全局术语相同，未通过`)
    } catch (err) {
      message.error(errorMessage(err))
    }
  }

  function reject(targets: Row[]) {
    if (!targets.length) {
      message.warning('请先选择候选术语')
      return
    }
    modal.confirm({
      title: '驳回候选术语',
      content: `确定驳回选中的 ${targets.length} 条候选术语吗？`,
      okText: '驳回',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          const result = await rejectCandidates(projectId, targets.map((r) => r.id))
          removeRows(new Set(targets.map((r) => r.id)))
          message.success(`已驳回 ${result.rejected} 条`)
        } catch (err) {
          message.error(errorMessage(err))
        }
      },
    })
  }

  const selectedRows = () => rows.filter((r) => selectedIds.includes(r.id))

  // 线下审核：导出 Excel，填写“审核结果”后导入
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState<{ title: string; items: string[] } | null>(null)

  async function onImport(raw: File) {
    if (!raw.name.toLowerCase().endsWith('.xlsx')) {
      message.error('只接受 .xlsx 文件')
      return false
    }
    setImporting(true)
    try {
      const r = await importCandidateReview(projectId, raw)
      message.success(`导入完成：通过 ${r.approved} 条，驳回 ${r.rejected} 条，更新 ${r.updated} 条`)
      await load()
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

  const columns: TableColumnsType<Row> = [
    {
      title: '中文',
      render: (_, row) => (
        <Input value={row.zh} maxLength={500} onChange={(e) => patchRow(row.id, { zh: e.target.value })} />
      ),
    },
    {
      title: '英文',
      render: (_, row) => (
        <Input value={row.en} maxLength={500} onChange={(e) => patchRow(row.id, { en: e.target.value })} />
      ),
    },
    {
      title: '适用方向',
      width: 130,
      render: (_, row) => (
        <Select
          style={{ width: '100%' }}
          options={APPLICABLE_DIRECTION_OPTIONS}
          value={row.applicable_direction}
          onChange={(v) => patchRow(row.id, { applicable_direction: v })}
        />
      ),
    },
    {
      title: '备注',
      render: (_, row) => (
        <Input value={row.note} maxLength={1000} onChange={(e) => patchRow(row.id, { note: e.target.value })} />
      ),
    },
    { title: '来源翻译任务', dataIndex: 'source_filename', ellipsis: true },
    {
      title: '操作',
      width: 130,
      render: (_, row) => (
        <Space size={0}>
          <Button type="link" size="small" onClick={() => approve([row])}>
            通过
          </Button>
          <Button type="link" size="small" danger onClick={() => reject([row])}>
            驳回
          </Button>
        </Space>
      ),
    },
  ]

  return (
    <>
      <Space size={12} wrap style={{ marginBottom: 12 }}>
        <Typography.Text type="secondary">
          由本项目开启“自动术语抽取”的翻译任务产生，审核通过后进入项目术语库，驳回则删除
        </Typography.Text>
        <Popover title="候选术语规则" content={RULES} placement="bottomLeft">
          <Typography.Link>
            <QuestionCircleOutlined /> 查看规则
          </Typography.Link>
        </Popover>
      </Space>
      <div className="toolbar">
        <Input
          placeholder="搜索中文或英文"
          allowClear
          style={{ width: 240 }}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onPressEnter={search}
        />
        <Button onClick={search}>搜索</Button>
        <span className="spacer" />
        <Button type="primary" onClick={() => approve(selectedRows())}>
          通过所选
        </Button>
        <Button danger onClick={() => reject(selectedRows())}>
          驳回所选
        </Button>
        <Upload accept=".xlsx" showUploadList={false} beforeUpload={onImport}>
          <Button icon={<UploadOutlined />} loading={importing}>
            导入
          </Button>
        </Upload>
        <Button icon={<DownloadOutlined />} href={candidatesExportUrl(projectId, query)}>
          导出
        </Button>
      </div>
      <Table<Row>
        rowKey="id"
        bordered
        loading={loading}
        columns={columns}
        dataSource={rows}
        rowSelection={{
          selectedRowKeys: selectedIds,
          onChange: (keys) => setSelectedIds(keys as number[]),
        }}
        expandable={{
          showExpandColumn: false,
          expandedRowKeys: rows.filter((r) => r.conflicts.length).map((r) => r.id),
          expandedRowRender: (row) =>
            row.conflicts.map((text, i) => (
              <div key={i} className="conflict">
                {text}
              </div>
            )),
        }}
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
}

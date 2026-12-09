import { useCallback, useEffect, useState } from 'react'
import axios from 'axios'
import { App, Button, Card, Input, Modal, Popover, Select, Space, Table, Typography, Upload } from 'antd'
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
  <div style={{ maxWidth: 520, lineHeight: 1.8 }}>
    <Typography.Text strong>从哪里来</Typography.Text>
    <ul style={{ margin: '4px 0 8px', paddingLeft: 20 }}>
      <li>上传 PDF 时打开“自动术语抽取”，翻译过程中由大模型从文档里抽取术语和译法。</li>
      <li>翻译任务成功完成后自动加入本列表；“来源翻译任务”列是抽取它的文件。</li>
      <li>术语库或本列表里已有的中英文组合不会重复加入（不区分大小写，忽略多余空格）。</li>
    </ul>
    <Typography.Text strong>怎么审核</Typography.Text>
    <ul style={{ margin: '4px 0 8px', paddingLeft: 20 }}>
      <li>通过：进入术语库，之后的翻译任务会按它翻译；中文、英文、适用方向、备注可先修改再通过。</li>
      <li>通过时适用方向默认“双向”；若同一翻译方向上的原文与术语库已有术语重复，会提示冲突，不能通过。</li>
      <li>驳回：从列表删除，不进入术语库。</li>
      <li>候选术语本身不参与翻译，只有通过后才生效。</li>
    </ul>
    <Typography.Text strong>Excel 线下审核</Typography.Text>
    <ul style={{ margin: '4px 0 0', paddingLeft: 20 }}>
      <li>导出：下载当前搜索条件下的全部候选术语。</li>
      <li>在“审核结果”列填“通过”或“驳回”，留空表示暂不处理；留空行改过的中英文会保存，适用方向和备注不保存。</li>
      <li>导入：整批处理；只要有一行无效、编号不存在或与术语库冲突，整份文件都不导入，并列出原因。</li>
      <li>导入不会新增候选术语。</li>
    </ul>
  </div>
)

interface Row extends Candidate {
  applicable_direction: ApplicableDirection
  note: string
  conflicts: string[]
}

export default function CandidatesView() {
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
      const data = await listCandidates({ q: query || undefined, page, page_size: pageSize })
      setRows(data.items.map((c) => ({ ...c, applicable_direction: 'both', note: '', conflicts: [] })))
      setTotal(data.total)
      setSelectedIds([])
    } catch (err) {
      message.error(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }, [message, query, page, pageSize])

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
      if (result.conflicts.length) message.error(`${result.conflicts.length} 条与术语库中已有术语冲突，未通过`)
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
          const result = await rejectCandidates(targets.map((r) => r.id))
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
      const r = await importCandidateReview(raw)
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

  const title = (
    <Space size={12} wrap>
      <span>候选术语</span>
      <Typography.Text type="secondary" style={{ fontWeight: 'normal', fontSize: 13 }}>
        由开启“自动术语抽取”的翻译任务产生，审核通过后进入术语库，驳回则删除
      </Typography.Text>
      <Popover title="候选术语规则" content={RULES} placement="bottomLeft">
        <Typography.Link style={{ fontWeight: 'normal', fontSize: 13 }}>
          <QuestionCircleOutlined /> 查看规则
        </Typography.Link>
      </Popover>
    </Space>
  )

  return (
    <Card title={title}>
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
        <Button icon={<DownloadOutlined />} href={candidatesExportUrl(query)}>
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
    </Card>
  )
}

import { useCallback, useEffect, useState } from 'react'
import { App, Button, Card, Input, Select, Space, Table } from 'antd'
import type { TableColumnsType } from 'antd'
import {
  APPLICABLE_DIRECTION_OPTIONS,
  approveCandidates,
  describeConflict,
  errorMessage,
  listCandidates,
  rejectCandidates,
} from '../api'
import type { ApplicableDirection, Candidate } from '../api'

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
    <Card title="候选术语">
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
    </Card>
  )
}

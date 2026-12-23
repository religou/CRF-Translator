import { useCallback, useEffect, useState } from 'react'
import { App, Button, Card, Form, Input, Modal, Space, Table } from 'antd'
import type { TableColumnsType } from 'antd'
import { PlusOutlined } from '@ant-design/icons'
import { Link } from 'react-router'
import { createProject, deleteProject, errorMessage, formatTime, listProjects, updateProject } from '../api'
import type { Project } from '../api'

interface ProjectForm {
  code: string
  name_zh?: string
  name_en?: string
}

/** 项目表单弹窗：新建或编辑项目。保存成功后调用 onSaved。 */
export function ProjectDialog({
  project,
  open,
  onClose,
  onSaved,
}: {
  project: Project | null
  open: boolean
  onClose: () => void
  onSaved: (project: Project) => void
}) {
  const { message } = App.useApp()
  const [form] = Form.useForm<ProjectForm>()
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (open)
      form.setFieldsValue({ code: project?.code ?? '', name_zh: project?.name_zh ?? '', name_en: project?.name_en ?? '' })
  }, [open, project, form])

  async function save() {
    let values: ProjectForm
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    const body = {
      code: values.code.trim(),
      name_zh: values.name_zh?.trim() || null,
      name_en: values.name_en?.trim() || null,
    }
    setSaving(true)
    try {
      const saved = project ? await updateProject(project.id, body) : await createProject(body)
      message.success(project ? '已保存项目' : '已新建项目')
      onSaved(saved)
    } catch (err) {
      message.error(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      title={project ? '编辑项目' : '新建项目'}
      open={open}
      width={640}
      okText="保存"
      cancelText="取消"
      confirmLoading={saving}
      onOk={save}
      onCancel={onClose}
      forceRender
    >
      <Form form={form} labelCol={{ flex: '110px' }}>
        <Form.Item
          label="方案编号"
          name="code"
          rules={[{ required: true, whitespace: true, message: '请输入方案编号' }]}
          extra="一个项目对应一个临床研究，如 SHR-A1811-310"
        >
          <Input maxLength={100} />
        </Form.Item>
        <Form.Item label="中文研究名称" name="name_zh">
          <Input.TextArea maxLength={500} autoSize={{ minRows: 1, maxRows: 4 }} />
        </Form.Item>
        <Form.Item
          label="英文研究名称"
          name="name_en"
          extra="两种研究名称都填写后，文档封面标题和源语言研究名称相同（不区分大小写、忽略空白）时，整段译成另一种研究名称。请按 CRF 封面上的写法填写。"
        >
          <Input.TextArea maxLength={500} autoSize={{ minRows: 1, maxRows: 4 }} />
        </Form.Item>
      </Form>
    </Modal>
  )
}

export default function ProjectsView() {
  const { message, modal } = App.useApp()

  const [projects, setProjects] = useState<Project[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)
  const [editing, setEditing] = useState<Project | null>(null)
  const [dialogOpen, setDialogOpen] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await listProjects({ q: query || undefined, page, page_size: pageSize })
      setProjects(data.items)
      setTotal(data.total)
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

  function onDelete(project: Project) {
    modal.confirm({
      title: '删除项目',
      content: `确定删除项目“${project.code}”吗？它的项目术语库（${project.term_count} 条术语）会一起删除。`,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await deleteProject(project.id)
          message.success('已删除项目')
          await load()
        } catch (err) {
          message.error(errorMessage(err))
        }
      },
    })
  }

  const columns: TableColumnsType<Project> = [
    {
      title: '方案编号',
      render: (_, project) => <Link to={`/projects/${project.id}`}>{project.code}</Link>,
    },
    { title: '中文研究名称', dataIndex: 'name_zh', ellipsis: true },
    { title: '英文研究名称', dataIndex: 'name_en', ellipsis: true },
    { title: '翻译任务', dataIndex: 'job_count', width: 100 },
    { title: '项目术语', dataIndex: 'term_count', width: 100 },
    { title: '创建时间', width: 180, render: (_, project) => formatTime(project.created_at) },
    {
      title: '操作',
      width: 140,
      render: (_, project) => (
        <Space size={0}>
          <Button
            type="link"
            size="small"
            onClick={() => {
              setEditing(project)
              setDialogOpen(true)
            }}
          >
            编辑
          </Button>
          {project.job_count === 0 && (
            <Button type="link" size="small" danger onClick={() => onDelete(project)}>
              删除
            </Button>
          )}
        </Space>
      ),
    },
  ]

  return (
    <Card title="项目">
      <div className="toolbar">
        <Input
          placeholder="搜索方案编号或研究名称"
          allowClear
          style={{ width: 280 }}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onPressEnter={search}
        />
        <Button onClick={search}>搜索</Button>
        <span className="spacer" />
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            setEditing(null)
            setDialogOpen(true)
          }}
        >
          新建项目
        </Button>
      </div>
      <Table<Project>
        rowKey="id"
        bordered
        loading={loading}
        columns={columns}
        dataSource={projects}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          pageSizeOptions: [10, 20, 50, 100],
          showTotal: (n) => `共 ${n} 个`,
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
      <ProjectDialog
        project={editing}
        open={dialogOpen}
        onClose={() => setDialogOpen(false)}
        onSaved={async () => {
          setDialogOpen(false)
          await load()
        }}
      />
    </Card>
  )
}

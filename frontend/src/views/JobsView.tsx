import { useCallback, useEffect, useRef, useState } from 'react'
import { App, Button, Card, Form, Input, Progress, Radio, Space, Switch, Table, Typography, Upload } from 'antd'
import type { TableColumnsType } from 'antd'
import { UploadOutlined } from '@ant-design/icons'
import {
  cancelJob,
  errorMessage,
  formatTime,
  getConfig,
  jobDualUrl,
  jobMonoUrl,
  jobSnapshotUrl,
  listJobs,
  retryJob,
  uploadJob,
} from '../api'
import type { Job, TranslationDirection } from '../api'

const REFRESH_INTERVAL_MS = 3000

const isActive = (job: Job) => job.status === 'queued' || job.status === 'running'
const canRetry = (job: Job) => !isActive(job) && !job.files_purged

export default function JobsView() {
  const { message } = App.useApp()

  const [maxUploadMb, setMaxUploadMb] = useState(500)
  const [file, setFile] = useState<File | null>(null)
  const [direction, setDirection] = useState<TranslationDirection | null>(null)
  const [translateTableText, setTranslateTableText] = useState(true)
  const [autoExtractTerms, setAutoExtractTerms] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadPercent, setUploadPercent] = useState(0)

  const [jobs, setJobs] = useState<Job[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)

  // 定时刷新要读到最新的分页和搜索条件
  const paramsRef = useRef({ q: query, page, pageSize })
  paramsRef.current = { q: query, page, pageSize }

  const fetchJobs = useCallback(
    async (silent: boolean) => {
      const { q: keyword, page: current, pageSize: size } = paramsRef.current
      if (!silent) setLoading(true)
      try {
        const data = await listJobs({ q: keyword || undefined, page: current, page_size: size })
        setJobs(data.items)
        setTotal(data.total)
      } catch (err) {
        // 定时刷新失败时静默，下次再试
        if (!silent) message.error(errorMessage(err))
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [message],
  )

  useEffect(() => {
    getConfig()
      .then((cfg) => setMaxUploadMb(cfg.max_upload_mb))
      .catch((err) => message.error(errorMessage(err)))
  }, [message])

  useEffect(() => {
    fetchJobs(false)
  }, [fetchJobs, query, page, pageSize])

  useEffect(() => {
    const timer = setInterval(() => fetchJobs(true), REFRESH_INTERVAL_MS)
    return () => clearInterval(timer)
  }, [fetchJobs])

  function onSelectFile(raw: File) {
    if (!raw.name.toLowerCase().endsWith('.pdf')) {
      message.error('只接受 PDF 文件')
      setFile(null)
    } else if (raw.size > maxUploadMb * 1024 * 1024) {
      message.error(`文件超过 ${maxUploadMb} MB 上限`)
      setFile(null)
    } else {
      setFile(raw)
    }
    return false // 阻止 Upload 组件自动上传，由“上传并翻译”按钮提交
  }

  async function submit() {
    if (!file) {
      message.warning('请选择 PDF 文件')
      return
    }
    if (!direction) {
      message.warning('请选择翻译方向')
      return
    }
    const form = new FormData()
    form.append('file', file)
    form.append('direction', direction)
    form.append('translate_table_text', String(translateTableText))
    form.append('auto_extract_terms', String(autoExtractTerms))
    setUploading(true)
    setUploadPercent(0)
    try {
      await uploadJob(form, setUploadPercent)
      message.success('已创建翻译任务')
      setFile(null)
      await fetchJobs(false)
    } catch (err) {
      message.error(errorMessage(err))
    } finally {
      setUploading(false)
    }
  }

  function search() {
    setPage(1)
    setQuery(q.trim())
  }

  async function onCancel(job: Job) {
    try {
      await cancelJob(job.id)
      message.success('已取消翻译任务')
      await fetchJobs(false)
    } catch (err) {
      message.error(errorMessage(err))
    }
  }

  async function onRetry(job: Job) {
    try {
      await retryJob(job.id)
      message.success('已重新创建翻译任务')
      await fetchJobs(false)
    } catch (err) {
      message.error(errorMessage(err))
    }
  }

  const columns: TableColumnsType<Job> = [
    { title: '文件名', dataIndex: 'filename', ellipsis: true },
    { title: '翻译方向', dataIndex: 'direction_label', width: 100 },
    {
      title: '状态',
      width: 280,
      render: (_, job) => {
        if (job.status === 'queued') return `排队中（第 ${job.queue_position} 位）`
        if (job.status === 'running')
          return (
            <div>
              <div>运行中</div>
              <Progress percent={Math.round(job.progress)} size="small" />
              {job.stage_label && <Typography.Text type="secondary">{job.stage_label}</Typography.Text>}
            </div>
          )
        if (job.status === 'failed') return <Typography.Text type="danger">失败（{job.error_message}）</Typography.Text>
        return job.status_label
      },
    },
    { title: '创建时间', width: 180, render: (_, job) => formatTime(job.created_at) },
    {
      title: '操作',
      width: 420,
      render: (_, job) => (
        <Space wrap size={[12, 0]}>
          {isActive(job) && (
            <Button type="link" danger size="small" onClick={() => onCancel(job)}>
              取消
            </Button>
          )}
          {job.has_dual_pdf && <a href={jobDualUrl(job.id)}>下载双语对照 PDF</a>}
          {job.has_mono_pdf && <a href={jobMonoUrl(job.id)}>下载纯译文 PDF</a>}
          {job.has_snapshot && <a href={jobSnapshotUrl(job.id)}>下载术语快照</a>}
          {canRetry(job) && (
            <Button type="link" size="small" onClick={() => onRetry(job)}>
              重试
            </Button>
          )}
        </Space>
      ),
    },
  ]

  return (
    <Space orientation="vertical" size={16} style={{ width: '100%' }}>
      <Card title="上传 PDF 文件">
        <Form labelCol={{ flex: '120px' }} labelAlign="right">
          <Form.Item label="PDF 文件">
            <Space>
              <Upload accept=".pdf,application/pdf" showUploadList={false} beforeUpload={onSelectFile}>
                <Button icon={<UploadOutlined />}>选择文件</Button>
              </Upload>
              <span>{file ? file.name : `未选择文件（最大 ${maxUploadMb} MB）`}</span>
            </Space>
          </Form.Item>
          <Form.Item label="翻译方向" required>
            <Radio.Group value={direction} onChange={(e) => setDirection(e.target.value)}>
              <Radio value="en2zh">英译中</Radio>
              <Radio value="zh2en">中译英</Radio>
            </Radio.Group>
          </Form.Item>
          <Form.Item label="表格文字翻译">
            <Switch checked={translateTableText} onChange={setTranslateTableText} />
          </Form.Item>
          <Form.Item label="自动术语抽取">
            <Switch checked={autoExtractTerms} onChange={setAutoExtractTerms} />
          </Form.Item>
          <Form.Item label=" " colon={false}>
            <Button type="primary" loading={uploading} onClick={submit}>
              上传并翻译
            </Button>
          </Form.Item>
          {uploading && (
            <Form.Item label="上传进度">
              <Progress percent={uploadPercent} style={{ width: 400 }} />
            </Form.Item>
          )}
        </Form>
      </Card>

      <Card title="翻译任务">
        <div className="toolbar">
          <Input.Search
            placeholder="按文件名搜索"
            allowClear
            enterButton="搜索"
            style={{ width: 320 }}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onSearch={search}
          />
        </div>
        <Table<Job>
          rowKey="id"
          bordered
          loading={loading}
          columns={columns}
          dataSource={jobs}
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
    </Space>
  )
}

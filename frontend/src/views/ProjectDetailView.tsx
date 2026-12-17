import { useCallback, useEffect, useState } from 'react'
import { App, Breadcrumb, Button, Card, Result, Spin, Tabs, Typography } from 'antd'
import { Link, useParams, useSearchParams } from 'react-router'
import axios from 'axios'
import { errorMessage, getProject } from '../api'
import type { Project } from '../api'
import JobsView from './JobsView'
import TermsView from './TermsView'
import CandidatesView from './CandidatesView'
import { ProjectDialog } from './ProjectsView'

const TABS = ['jobs', 'terms', 'candidates'] as const
type TabKey = (typeof TABS)[number]

export default function ProjectDetailView() {
  const { message } = App.useApp()
  const params = useParams()
  const projectId = Number(params.projectId)
  const [searchParams, setSearchParams] = useSearchParams()
  const tab: TabKey = TABS.includes(searchParams.get('tab') as TabKey) ? (searchParams.get('tab') as TabKey) : 'jobs'

  const [project, setProject] = useState<Project | null>(null)
  const [notFound, setNotFound] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)

  const load = useCallback(async () => {
    try {
      setProject(await getProject(projectId))
      setNotFound(false)
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 404) setNotFound(true)
      else message.error(errorMessage(err))
    }
  }, [message, projectId])

  useEffect(() => {
    load()
  }, [load])

  if (notFound || !Number.isInteger(projectId))
    return (
      <Result
        status="404"
        title="项目不存在"
        extra={
          <Link to="/projects">
            <Button type="primary">返回项目列表</Button>
          </Link>
        }
      />
    )
  if (!project) return <Spin style={{ display: 'block', marginTop: 80 }} />

  return (
    <Card
      title={
        <div>
          <Breadcrumb items={[{ title: <Link to="/projects">项目</Link> }, { title: project.code }]} />
          <div style={{ marginTop: 4 }}>
            {project.code}
            {project.name && (
              <Typography.Text type="secondary" style={{ fontWeight: 'normal', marginLeft: 12 }}>
                {project.name}
              </Typography.Text>
            )}
          </div>
        </div>
      }
      extra={<Button onClick={() => setDialogOpen(true)}>编辑项目</Button>}
    >
      <Tabs
        activeKey={tab}
        onChange={(key) => setSearchParams({ tab: key }, { replace: true })}
        destroyOnHidden
        items={[
          { key: 'jobs', label: '翻译任务', children: <JobsView projectId={projectId} /> },
          { key: 'terms', label: '项目术语库', children: <TermsView projectId={projectId} /> },
          { key: 'candidates', label: '候选术语', children: <CandidatesView projectId={projectId} /> },
        ]}
      />
      <ProjectDialog
        project={project}
        open={dialogOpen}
        onClose={() => setDialogOpen(false)}
        onSaved={(saved) => {
          setDialogOpen(false)
          setProject(saved)
        }}
      />
    </Card>
  )
}

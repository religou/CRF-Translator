import { useEffect, useState } from 'react'
import { Layout, Menu } from 'antd'
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import { getConfig } from './api'
import ProjectsView from './views/ProjectsView'
import ProjectDetailView from './views/ProjectDetailView'
import TermsView from './views/TermsView'

const MENU_ITEMS = [
  { key: '/projects', label: '项目' },
  { key: '/terms', label: '全局术语库' },
]

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const [version, setVersion] = useState('')

  useEffect(() => {
    getConfig()
      .then((cfg) => setVersion(cfg.app_version))
      .catch(() => setVersion(''))
  }, [])

  // 项目详情页也高亮“项目”
  const selected = MENU_ITEMS.find((item) => location.pathname.startsWith(item.key))?.key

  return (
    <Layout className="layout">
      <Layout.Header className="header">
        <div className="brand">
          <img src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" className="brand-logo" />
          CRF 翻译
        </div>
        <Menu
          mode="horizontal"
          className="top-menu"
          items={MENU_ITEMS}
          selectedKeys={selected ? [selected] : []}
          onClick={({ key }) => navigate(key)}
          style={{ flex: 1, minWidth: 0 }}
        />
      </Layout.Header>
      <Layout.Content className="page">
        <Routes>
          <Route path="/" element={<Navigate to="/projects" replace />} />
          <Route path="/projects" element={<ProjectsView />} />
          <Route path="/projects/:projectId" element={<ProjectDetailView />} />
          <Route path="/terms" element={<TermsView />} />
          <Route path="*" element={<Navigate to="/projects" replace />} />
        </Routes>
      </Layout.Content>
      <Layout.Footer className="footer">{version}</Layout.Footer>
    </Layout>
  )
}

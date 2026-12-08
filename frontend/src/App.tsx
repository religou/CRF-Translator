import { Layout, Menu } from 'antd'
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import JobsView from './views/JobsView'
import TermsView from './views/TermsView'
import CandidatesView from './views/CandidatesView'

const MENU_ITEMS = [
  { key: '/jobs', label: '翻译任务' },
  { key: '/candidates', label: '候选术语' },
  { key: '/terms', label: '术语库' },
]

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()

  return (
    <Layout className="layout">
      <Layout.Header className="header">
        <div className="brand">PDF 术语翻译</div>
        <Menu
          theme="dark"
          mode="horizontal"
          items={MENU_ITEMS}
          selectedKeys={[location.pathname]}
          onClick={({ key }) => navigate(key)}
          style={{ flex: 1, minWidth: 0 }}
        />
      </Layout.Header>
      <Layout.Content className="page">
        <Routes>
          <Route path="/" element={<Navigate to="/jobs" replace />} />
          <Route path="/jobs" element={<JobsView />} />
          <Route path="/terms" element={<TermsView />} />
          <Route path="/candidates" element={<CandidatesView />} />
          <Route path="*" element={<Navigate to="/jobs" replace />} />
        </Routes>
      </Layout.Content>
    </Layout>
  )
}

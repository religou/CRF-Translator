import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter } from 'react-router'
import { App as AntApp, ConfigProvider } from 'antd'
import type { ThemeConfig } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import App from './App'
import './styles.css'

const PAGE_BG = '#f5f5f5'
const TEXT = 'rgba(0, 0, 0, 0.88)'

// 顶部导航与页面同底色，菜单文字黑色加粗，当前页用底部横线标出
const THEME: ThemeConfig = {
  components: {
    Layout: { headerBg: PAGE_BG, bodyBg: PAGE_BG, headerColor: TEXT },
    Menu: {
      itemBg: 'transparent',
      itemColor: TEXT,
      itemHoverColor: '#000',
      horizontalItemHoverColor: '#000',
      itemSelectedColor: '#000',
      horizontalItemSelectedColor: '#000',
      activeBarHeight: 3,
    },
  },
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ConfigProvider locale={zhCN} theme={THEME}>
      <AntApp>
        <HashRouter>
          <App />
        </HashRouter>
      </AntApp>
    </ConfigProvider>
  </StrictMode>,
)

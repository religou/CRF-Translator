import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import App from './App.vue'
import JobsView from './views/JobsView.vue'
import TermsView from './views/TermsView.vue'
import CandidatesView from './views/CandidatesView.vue'

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', redirect: '/jobs' },
    { path: '/jobs', component: JobsView },
    { path: '/terms', component: TermsView },
    { path: '/candidates', component: CandidatesView },
  ],
})

createApp(App).use(router).use(ElementPlus, { locale: zhCn }).mount('#app')

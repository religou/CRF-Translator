import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // 资源用相对路径引用，同一份构建产物部署在根路径或 /translator/ 这类子路径下都能用（见 deploy/deploy.md）。
  base: './',
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
  build: {
    outDir: 'dist',
  },
})

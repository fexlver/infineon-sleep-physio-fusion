import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      // Windows 下部分 Vite/Rollup 组合会把默认 HTML 入口解析成绝对路径，
      // 显式使用相对入口可避免构建产物名称非法。
      input: 'index.html',
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: false,
  },
})

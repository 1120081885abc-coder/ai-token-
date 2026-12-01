import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发期把 /api 代理到 FastAPI 后端（后端默认 http://127.0.0.1:8000）
export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1', // 显式绑定 IPv4，避免 localhost 只绑 ::1 导致的连接问题
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})

import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 开发态：/api 代理到本机 FastAPI（8765）；构建产物 web/dist 由后端 StaticFiles 托管
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: true },
    },
  },
  build: { outDir: 'dist', emptyOutDir: true, sourcemap: false },
})
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// 모드별 .env : 로컬 개발 = development(.env.development), 개발 서버 빌드 = dev(.env.dev), 운영 = production(.env.production)
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  return {
    plugins: [vue()],
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
    server: {
      port: 5173,
      // 로컬 : /api 를 ai-chat 으로 (같은 Origin 이라 CORS·쿠키 걱정 없음). SSE 는 버퍼링 없이 그대로 전달
      proxy: { '/api': { target: env.VITE_PROXY_TARGET || 'http://localhost:18000', changeOrigin: true } },
    },
  }
})

import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 开发时把 /ask 与 /ask/stream 代理到本地 web_ui.py（默认 127.0.0.1:8765）
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/ask': { target: 'http://127.0.0.1:8765', changeOrigin: true },
    },
  },
});

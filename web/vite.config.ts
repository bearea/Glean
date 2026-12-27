import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('/src/echo/')) return 'echo';
          if (id.includes('/locales/')) return 'messages';
          if (!id.includes('node_modules')) return;
          if (id.includes('/lucide-react/')) return 'icons';
          if (/\/(react|react-dom|scheduler)\//.test(id)) return 'react';
          return 'markdown';
        },
      },
    },
  },
  server: {
    port: 5178,
    proxy: {
      '/api': {
        target: loadEnv(mode, '.', 'GLEAN_').GLEAN_API_TARGET || 'http://127.0.0.1:8787',
        ws: true,
      },
    },
  },
}));

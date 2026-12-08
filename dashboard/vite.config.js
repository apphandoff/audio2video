import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  // The browser and API are both local. Docker overrides the target with the
  // backend service name; host installs can set VITE_PROXY_TARGET in .env.local.
  const backend = env.VITE_PROXY_TARGET || `http://${env.VITE_API_HOST || '127.0.0.1'}:${env.VITE_API_PORT || '8000'}`;
  const frontendHost = env.VITE_DEV_HOST || 'localhost';
  const frontendPort = Number(env.VITE_DEV_PORT || '5189');

  return {
    plugins: [react()],
    resolve: {
      alias: {
        '@': path.resolve(import.meta.dirname, './src'),
      },
    },
    server: {
      host: frontendHost,
      port: frontendPort,
      strictPort: true,
      watch: {
        ignored: [
          '**/.audio2video/**',
          '**/jobs/**',
          '**/*.sqlite3',
          '**/*-token.json',
          '**/*-state.json',
          '**/output/**',
          '**/temp_*/**',
        ],
      },
      proxy: {
        '/api': { target: backend, changeOrigin: true },
        '/health': { target: backend, changeOrigin: true },
      },
    },
  };
});

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

const backend = process.env.STUDIO_BACKEND_URL ?? 'http://localhost:8080'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The browser talks only to the Vite dev server; API calls are proxied to the backend.
    proxy: {
      '/api': backend,
      '/actuator': backend,
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
  },
})

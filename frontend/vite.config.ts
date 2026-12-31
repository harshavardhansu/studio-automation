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
    // The standard of 5 s is too short for the longer tests on a busy or slow computer.
    testTimeout: 20_000,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
  },
})

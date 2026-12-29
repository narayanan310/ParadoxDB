import { defineConfig } from 'vite'

export default defineConfig({
  server: {
    proxy: Object.fromEntries([
      '/health', '/domains', '/schemas', '/contracts', '/replicas', '/events', '/snapshots',
      '/decisions', '/evidence', '/replay', '/simulator', '/metrics', '/provenance', '/benchmarks',
    ].map(path => [path, 'http://127.0.0.1:8000'])),
  },
})

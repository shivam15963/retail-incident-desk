import { fileURLToPath } from 'node:url'
import { defineConfig, searchForWorkspaceRoot } from 'vite'

export default defineConfig(({ mode }) => ({
  base: mode === 'pages' ? './' : '/',
  server: {
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), fileURLToPath(new URL('../config', import.meta.url))] },
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
}))

import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

export function resolveAppVersion(env, versionFile = new URL('../VERSION', import.meta.url)) {
  const explicit = env.VITE_APP_VERSION?.trim()
  if (env.VITE_RELEASE_BUILD === '1' && (!explicit || !env.VITE_GIT_COMMIT?.trim())) {
    throw new Error('Release build requires VITE_APP_VERSION and VITE_GIT_COMMIT')
  }
  if (explicit) return explicit
  try {
    const version = readFileSync(versionFile, 'utf8').trim()
    return /^\d+\.\d+\.\d+$/.test(version) ? version : ''
  } catch {
    return ''
  }
}

process.env.VITE_TEST_AGENT ??= '1'

export default defineConfig(({ mode }) => ({
  define: {
    'import.meta.env.VITE_APP_VERSION': JSON.stringify(
      resolveAppVersion(loadEnv(mode, fileURLToPath(new URL('.', import.meta.url)), 'VITE_'))
    )
  },
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      ...(process.env.VITE_TEST_AGENT === '1' ? {
        '/api/v1/automation': { target: 'http://127.0.0.1:8011', changeOrigin: true }
      } : {}),
      '/api': {
        target: process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true
      }
    }
  }
}))

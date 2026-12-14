import { defineConfig } from '@playwright/test'
import config from './playwright.config'

export default defineConfig({
  ...config,
  testMatch: '**/auth-proxy.live.spec.ts',
  testIgnore: [],
  workers: 1,
  timeout: 120_000,
  use: { ...config.use, trace: 'off', screenshot: 'off', video: 'off' },
  outputDir: './live-results/auth/proxy-check',
})

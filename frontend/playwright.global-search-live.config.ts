import { defineConfig } from '@playwright/test'
import config from './playwright.config'

export default defineConfig({
  ...config,
  testMatch: '**/global-search.live.spec.ts',
  testIgnore: [],
  workers: 1,
  outputDir: './live-results/global-search/live',
  timeout: 120_000,
  use: { ...config.use, trace: 'off', screenshot: 'off', video: 'off' },
})

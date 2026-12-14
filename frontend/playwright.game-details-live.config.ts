import { defineConfig } from '@playwright/test'
import config from './playwright.config'

export default defineConfig({
  ...config,
  testMatch: '**/game-details.live.spec.ts',
  testIgnore: [],
  workers: 1,
  outputDir: './live-results/game-details/live',
  timeout: 120_000,
  use: { ...config.use, trace: 'off', screenshot: 'off', video: 'off' },
})

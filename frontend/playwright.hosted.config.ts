import { defineConfig } from '@playwright/test'
import config from './playwright.config'

export default defineConfig({
  ...config,
  testMatch: '**/hosted.production.spec.ts',
  testIgnore: [],
  outputDir: './live-results/hosted',
  use: {
    ...config.use,
    baseURL: process.env.PLAYWRIGHT_BASE_URL || 'http://127.0.0.1:5175',
  },
})

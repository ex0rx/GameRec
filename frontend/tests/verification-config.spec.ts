/** A live suite must not clean sibling evidence when Playwright resets outputDir. */
import { expect, test } from '@playwright/test'
import path from 'node:path'
import discovery from '../playwright.live.config'
import authentication from '../playwright.auth-live.config'
import production from '../playwright.production.config'
import globalSearch from '../playwright.global-search-live.config'
import gameDetails from '../playwright.game-details-live.config'

test('live verification outputs are isolated descendants and never contain another suite', () => {
  const root = path.resolve('live-results')
  const outputs = [discovery, authentication, production, globalSearch, gameDetails].map((config) =>
    path.resolve(config.outputDir!),
  )
  for (const output of outputs) {
    const relative = path.relative(root, output)
    expect(relative).not.toBe('')
    expect(relative.startsWith('..')).toBe(false)
    expect(path.isAbsolute(relative)).toBe(false)
    for (const other of outputs.filter((entry) => entry !== output)) {
      const distance = path.relative(output, other)
      expect(distance === '' || (!distance.startsWith('..') && !path.isAbsolute(distance))).toBe(false)
    }
  }
  expect(new Set(outputs).size).toBe(outputs.length)
})

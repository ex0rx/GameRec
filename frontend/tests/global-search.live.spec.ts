/** Public live catalogue/semantic integration; no Steam login or account data. */
import { expect, test } from '@playwright/test'
import { writeFile } from 'node:fs/promises'

test('real global title suggestions and explicit semantic submission work through Vite', async ({ page }, info) => {
  const unexpected: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/') && /\/explanations|\/library\/sync$|\/preferences/.test(path)) unexpected.push(path)
  })
  await page.goto('/discover')
  const input = page.getByRole('combobox', { name: 'Global game search' })
  const titles = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/search/games/suggest')
  await input.fill('Cyberpunk')
  const response = await titles
  expect(response.status()).toBe(200)
  const body = await response.json()
  expect(body.suggestions.length).toBeGreaterThan(0)
  expect(body.suggestions.length).toBeLessThanOrEqual(8)
  expect(body.suggestions.some((game: { steam_app_id: number }) => game.steam_app_id === 1091500)).toBe(true)
  await expect(page.getByRole('listbox').getByRole('option').first()).toBeVisible()
  const query = 'Open-world RPG with deep character progression and a strong story'
  await input.fill(query)
  const semantic = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/search/games')
  await page.keyboard.press('Enter')
  const result = await semantic
  expect(result.status()).toBe(200)
  expect(new URL(page.url()).searchParams.get('query')).toBe(query)
  await expect(page.getByLabel('What would you like to play?')).toHaveValue(query)
  const data = await result.json()
  expect(Array.isArray(data.games)).toBe(true)
  expect(unexpected).toEqual([])
  await writeFile(info.outputPath('verification.json'), JSON.stringify({
    title_status: response.status(), suggestion_count: body.suggestions.length,
    expected_public_app_present: true, semantic_status: result.status(),
    semantic_returned_count: data.games.length, unexpected_private_or_explanation_calls: unexpected,
    steam_login_performed: false,
  }, null, 2))
})

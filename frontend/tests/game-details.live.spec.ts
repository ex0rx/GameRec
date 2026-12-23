/** Real public metadata/navigation only; no Steam login or private writes. */
import { expect, test } from '@playwright/test'
import { writeFile } from 'node:fs/promises'

test('real autocomplete resolves to public game metadata through the Vite proxy', async ({ page }, info) => {
  const unwanted: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/') && /\/users\/|\/explanations|\/recommendations/.test(path)) unwanted.push(path)
  })
  await page.goto('/games/1091500')
  await expect(page.getByRole('heading', { name: 'Cyberpunk 2077', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'View on Steam', exact: true })).toHaveAttribute('href', 'https://store.steampowered.com/app/1091500/')
  await page.getByRole('combobox', { name: 'Global game search' }).fill('Cyberpunk')
  const option = page.getByRole('option', { name: 'Cyberpunk 2077', exact: true })
  await expect(option).toBeVisible()
  await option.click()
  await expect(page).toHaveURL('/games/1091500')
  await expect(page.getByRole('heading', { name: 'Cyberpunk 2077', exact: true })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Cyberpunk 2077', exact: true })).toBeVisible()
  expect(unwanted).toEqual([])
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 })
    await expect(page.getByRole('heading', { name: 'Cyberpunk 2077', exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: info.outputPath(`public-${width}.png`), fullPage: true, animations: 'disabled' })
  }
  await writeFile(info.outputPath('verification.json'), JSON.stringify({ public_game: 1091500, direct_details: true, autocomplete_navigation: true, refresh: true, no_private_or_explanation_calls: unwanted.length === 0, steam_login_performed: false }, null, 2))
})

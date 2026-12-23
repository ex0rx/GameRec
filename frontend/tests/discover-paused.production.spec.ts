import { expect, test } from '@playwright/test'
import { mockCurrentUser } from './auth-fixtures'
import { mockGameDetails } from './game-details-fixtures'

test('paused Discover skips saved queries and keeps keyboard title search', async ({ page }) => {
  await mockCurrentUser(page, null)
  await mockGameDetails(page, { 1091500: 'Cyberpunk 2077' })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  const semanticRequests: string[] = []
  await page.route('**/api/search/games?**', (route) => {
    semanticRequests.push(route.request().url())
    return route.abort()
  })
  await page.route('**/api/search/games/suggest?**', (route) =>
    route.fulfill({ json: { suggestions: [{ steam_app_id: 1091500, name: 'Cyberpunk 2077' }] } }),
  )

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Find your next game' })).toBeVisible()
  await expect(page.getByLabel('What would you like to play?')).toHaveCount(0)

  const savedSearch = '/discover?query=story+driven+RPG'
  await page.goto(savedSearch)
  const navigation = page.getByRole('navigation', { name: 'Primary navigation' })
  await expect(navigation.getByRole('link', { name: 'Discover' })).toHaveCount(0)
  await expect(page.getByText(/Natural-language search is paused/)).toBeVisible()
  await expect(page.getByLabel('What would you like to play?')).toHaveCount(0)
  const search = page.getByRole('combobox', { name: 'Global game search' })
  await expect(search).toHaveAttribute('placeholder', 'Find a game by title')
  await search.fill('cyberpunk')
  await expect(page.getByRole('option', { name: 'Cyberpunk 2077' })).toBeVisible()
  await expect(page.getByRole('button', { name: /Search Discover/ })).toHaveCount(0)
  await search.press('Enter')
  await expect(page).toHaveURL(new RegExp('/discover\\?query=story\\+driven\\+RPG$'))
  await search.press('ArrowDown')
  await search.press('Enter')
  await expect(page).toHaveURL(/\/games\/1091500$/)
  expect(semanticRequests).toEqual([])
})

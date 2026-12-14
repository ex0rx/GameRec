import { mockGameDetails } from './game-details-fixtures'
import { expect, test } from '@playwright/test'
import { libraryResponse } from './library-fixtures'
import { mockCurrentUser } from './auth-fixtures'
import { game, USER_A } from './recommendation-fixtures'

test('production bundle exposes owner controls without automatic mutations', async ({
  page,
}) => {
  await mockCurrentUser(page, '76561190000000001')
  let mutations = 0
  page.on('request', (request) => {
    if (request.method() !== 'GET') mutations++
  })
  await page.route('**/api/users/*/library?**', (route) =>
    route.fulfill({
      json: libraryResponse(undefined, { syncAllowed: true, preferencesAllowed: true }),
    }),
  )
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.goto('/library')
  await expect(page.locator('article.library-game-row')).toHaveCount(3)
  await expect(page.getByRole('button', { name: 'Sync Library', exact: true })).toBeVisible()
  await expect(page.getByRole('group', { name: /^Preference for / })).toHaveCount(3)
  expect(mutations).toBe(0)
})


test('production bundle hides owner controls when signed out', async ({ page }) => {
  await mockCurrentUser(page, null)
  await page.goto('/library')
  await expect(page.getByRole('heading', { name: 'Sign in to continue' })).toBeVisible()
  await expect(page.getByRole('button', { name: /Sync Library|Syncing/ })).toHaveCount(0)
  await expect(page.getByRole('group', { name: /^Preference for / })).toHaveCount(0)
})

test('production root shows Home with bounded requests and no automatic writes', async ({ page }) => {
  await mockCurrentUser(page, USER_A)
  const unexpected: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (/\/library\/sync$|\/explanations|\/preferences/.test(path)) unexpected.push(path)
  })
  await page.route('**/api/users/*/library?**', (route) => {
    const url = new URL(route.request().url())
    expect(url.searchParams.get('limit')).toBe('1')
    expect(url.searchParams.get('offset')).toBe('0')
    return route.fulfill({ json: { ...libraryResponse([], { total: 65, syncAllowed: true }), limit: 1 } })
  })
  await page.route('**/api/recommendations', (route) => {
    expect(route.request().postDataJSON()).toEqual({ steamid64: USER_A, limit: 20 })
    return route.fulfill({ json: { total: 1, limit: 20, games: [game] } })
  })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Welcome back', exact: true })).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.getByRole('button', { name: 'Sync Library', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Home', exact: true })).toHaveAttribute('aria-current', 'page')
  expect(unexpected).toEqual([])
})

test('production recommendations generate a personalised explanation only on demand', async ({ page }) => {
  await mockCurrentUser(page, USER_A)
  let explanations = 0
  await page.route('**/api/recommendations', (route) => route.fulfill({
    json: { total: 1, limit: 20, games: [game] },
  }))
  await page.route('**/api/recommendations/explanations', (route) => {
    explanations++
    expect(route.request().postDataJSON()).toEqual({ steam_app_id: game.steam_app_id })
    return route.fulfill({ json: {
      steam_app_id: game.steam_app_id,
      game_name: game.name,
      explanation: 'A comparison with your stored adventure history.',
      matching_features: ['Exploration'],
      related_games: [{ steam_app_id: 40, name: 'Stored adventure' }],
    } })
  })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.goto('/recommendations')
  await expect(page.getByRole('article')).toHaveCount(1)
  expect(explanations).toBe(0)
  expect(explanations).toBe(0)
  await page.getByRole('button', { name: 'Why this game?', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('A comparison with your stored adventure history.')
  await expect(page.getByRole('heading', { name: 'Related games' })).toBeVisible()
  expect(explanations).toBe(1)
})

test('production global search preserves public semantic navigation', async ({ page }) => {
  await mockCurrentUser(page, null)
  await page.route('**/api/search/games/suggest?**', (route) => route.fulfill({
    json: { suggestions: [{ steam_app_id: 1091500, name: 'Cyberpunk 2077' }] },
  }))
  await page.route('**/api/search/games?**', (route) => route.fulfill({
    json: { query: 'cooperative crafting', total: 0, limit: 20, games: [] },
  }))
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.goto('/discover')
  const global = page.getByRole('combobox', { name: 'Global game search' })
  await global.fill('cooperative crafting')
  await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(1)
  await page.keyboard.press('Enter')
  expect(new URL(page.url()).searchParams.get('query')).toBe('cooperative crafting')
  await expect(page.getByRole('heading', { name: 'No games found for this search' })).toBeVisible()
})


test('production game details are public and independent of private library state', async ({ page }) => {
  await mockCurrentUser(page, null)
  await mockGameDetails(page, { 20: 'Stored adventure' })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  let privateCalls = 0
  page.on('request', (request) => {
    if (new URL(request.url()).pathname.startsWith('/api/users/')) privateCalls++
  })
  await page.goto('/games/20')
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'View on Steam', exact: true })).toHaveAttribute('href', 'https://store.steampowered.com/app/20/')
  expect(privateCalls).toBe(0)
})

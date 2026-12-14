import { mockGameDetails } from './game-details-fixtures'
import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { mockCurrentUser } from './auth-fixtures'
import { libraryResponse } from './library-fixtures'
import { game, USER_A } from './recommendation-fixtures'

const suggestRoute = '**/api/search/games/suggest?**'
const input = (page: Page) => page.getByRole('combobox', { name: 'Global game search' })
const list = (page: Page) => page.getByRole('listbox')
const options = (page: Page) => list(page).getByRole('option')
const suggestions = [
  { steam_app_id: 1091500, name: 'Cyberpunk 2077' },
  { steam_app_id: 1229240, name: 'Cyber Shadow' },
  { steam_app_id: 1130410, name: 'Cyber Hook' },
]

function deferred() {
  let release!: () => void
  const held = new Promise<void>((resolve) => { release = resolve })
  return { held, release }
}

async function setup(page: Page, signedIn = false) {
  await mockGameDetails(page, Object.fromEntries(suggestions.map((entry) => [entry.steam_app_id, entry.name])))
  await mockCurrentUser(page, signedIn ? USER_A : null)
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.route('**/api/users/*/library?**', (route) => route.fulfill({ json: libraryResponse() }))
  await page.route('**/api/recommendations', (route) => route.fulfill({
    json: { total: 1, limit: route.request().postDataJSON().limit, games: [game] },
  }))
  await page.route('**/api/search/games?**', (route) => route.fulfill({ json: {
    query: new URL(route.request().url()).searchParams.get('query'),
    total: 1, limit: 20, games: [game],
  } }))
  const queries: string[] = []
  await page.route(suggestRoute, (route) => {
    const url = new URL(route.request().url())
    queries.push(url.searchParams.get('q')!)
    expect(url.searchParams.get('limit')).toBe('8')
    return route.fulfill({ json: { suggestions } })
  })
  return queries
}

for (const path of ['/', '/library', '/recommendations', '/discover']) {
  test(`global search is available on signed-in ${path} without automatic suggestions`, async ({ page }) => {
    const queries = await setup(page, true)
    await page.goto(path)
    await expect(input(page)).toBeVisible()
    await expect(input(page)).toHaveAttribute('placeholder', 'Search games or describe what you want to play…')
    await expect(input(page)).toHaveAttribute('aria-expanded', 'false')
    expect(queries).toEqual([])
  })
}

test('anonymous and authentication-outage pages retain public title search', async ({ page }) => {
  await setup(page)
  await page.route('**/api/auth/me', (route) => route.fulfill({ status: 503 }))
  await page.goto('/library')
  await expect(page.getByRole('alert').first()).toBeVisible()
  await input(page).fill('cyber')
  await expect(options(page)).toContainText(suggestions.map((entry) => entry.name))
  await expect(page.getByRole('article')).toHaveCount(0)
})

test('debounce suppresses short and non-indexable input, then sends one bounded request', async ({ page }) => {
  const queries = await setup(page)
  await page.clock.install()
  await page.goto('/discover')
  for (const value of ['', 'c', 'cy', 'a b', '---']) {
    await input(page).fill(value)
    await page.clock.runFor(300)
    expect(queries).toEqual([])
  }
  await input(page).fill('cyb')
  await page.clock.runFor(150)
  await input(page).fill('cyber')
  await page.clock.runFor(249)
  expect(queries).toEqual([])
  await page.clock.runFor(1)
  await expect(options(page)).toHaveCount(3)
  expect(queries).toEqual(['cyber'])
})

test('Ctrl+K and Cmd+K open/refocus search, Escape restores the activating control', async ({ page }) => {
  await setup(page)
  await page.goto('/discover')
  const trigger = page.getByRole('link', { name: 'Discover', exact: true })
  await trigger.focus()
  await page.keyboard.press('Control+k')
  await expect(input(page)).toBeFocused()
  await expect(input(page)).toHaveAttribute('aria-expanded', 'true')
  await page.keyboard.press('Meta+k')
  await expect(input(page)).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(input(page)).toHaveAttribute('aria-expanded', 'false')
  await expect(trigger).toBeFocused()
})

test('shortcuts do not hijack other editable controls or modal drawers', async ({ page }) => {
  await setup(page)
  await page.goto('/discover')
  const query = page.getByLabel('What would you like to play?')
  await query.focus()
  await page.keyboard.press('Control+k')
  await expect(input(page)).toHaveAttribute('aria-expanded', 'false')
  await mockCurrentUser(page, USER_A)
  await page.route('**/api/recommendations/explanations', (route) => route.fulfill({ json: {
    steam_app_id: 20, game_name: 'Synthetic recommendation', explanation: 'An explicit comparison.',
    matching_features: [], related_games: [],
  } }))
  await page.goto('/recommendations')
  await page.getByRole('button', { name: 'Why this game?', exact: true }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Control+k')
  await expect(page.locator('input[aria-label="Global game search"]')).toHaveAttribute('aria-expanded', 'false')
  await expect(page.getByRole('button', { name: 'Close game details' })).toBeFocused()

})

test('closing during debounce suppresses requests and IME Enter does not submit', async ({ page }) => {
  const queries = await setup(page)
  let semanticCalls = 0
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/search/games') semanticCalls++
  })
  await page.clock.install()
  await page.goto('/discover')
  await input(page).fill('cyber')
  await page.keyboard.press('Escape')
  await page.clock.runFor(400)
  expect(queries).toEqual([])
  await input(page).dispatchEvent('keydown', { key: 'Enter', isComposing: true })
  expect(semanticCalls).toBe(0)
  await expect(page).toHaveURL('/discover')
})

test('keyboard navigation announces active titles and selects the correct ID without inference', async ({ page }) => {
  await setup(page)
  const unexpected: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/') && /\/explanations|\/search\/games$|\/library\/sync$/.test(path)) unexpected.push(path)
  })
  await page.goto('/discover')
  await input(page).fill('cyber')
  await expect(options(page)).toHaveCount(3)
  await expect(input(page)).not.toHaveAttribute('aria-activedescendant', /.+/)
  await page.keyboard.press('ArrowDown')
  await expect(options(page).nth(0)).toHaveAttribute('aria-selected', 'true')
  expect(await input(page).getAttribute('aria-activedescendant')).toBe(await options(page).nth(0).getAttribute('id'))
  await page.keyboard.press('ArrowUp')
  await expect(options(page).nth(2)).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/games/1130410')
  await expect(page.getByRole('heading', { name: 'Cyber Hook', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'View on Steam', exact: true })).toHaveAttribute('href', 'https://store.steampowered.com/app/1130410/')
  expect(unexpected).toEqual([])
  await expect(input(page)).toHaveAttribute('aria-expanded', 'false')
})

test('mouse selection preserves duplicate title identity and click-outside does not trap focus', async ({ page }) => {
  await setup(page)
  await page.route(suggestRoute, (route) => route.fulfill({ json: { suggestions: [
    { steam_app_id: 10, name: 'Same title' }, { steam_app_id: 20, name: 'Same title' },
  ] } }))
  await page.goto('/discover')
  await input(page).fill('same')
  await expect(options(page)).toHaveCount(2)
  await options(page).nth(1).click()
  await expect(page).toHaveURL('/games/20')
  await expect(page.getByRole('link', { name: 'View on Steam', exact: true })).toHaveAttribute('href', 'https://store.steampowered.com/app/20/')
  await page.goBack()
  await input(page).click()
  await expect(input(page)).toHaveAttribute('aria-expanded', 'true')
  await page.getByRole('heading', { name: 'Search games.', exact: true }).click()
  await expect(input(page)).toHaveAttribute('aria-expanded', 'false')
})

test('Enter without selection submits the full semantic query and URL survives reload and history', async ({ page }) => {
  await setup(page)
  const semantic: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname === '/api/search/games') semantic.push(url.searchParams.get('query')!)
  })
  await page.goto('/discover')
  const text = 'Open-world RPG with crafting & progression?'
  await input(page).fill(text)
  await expect(options(page)).toHaveCount(3)
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/discover\?query=/)
  expect(new URL(page.url()).searchParams.get('query')).toBe(text)
  await expect(page.getByLabel('What would you like to play?')).toHaveValue(text)
  await expect(page.getByRole('article')).toHaveCount(1)
  expect(semantic).toEqual([text])
  await page.reload()
  await expect(page.getByRole('article')).toHaveCount(1)
  expect(semantic).toEqual([text, text])
  await input(page).fill('relaxing simulations')
  await page.keyboard.press('Enter')
  await expect(page.getByLabel('What would you like to play?')).toHaveValue('relaxing simulations')
  await page.goBack()
  await expect(page.getByLabel('What would you like to play?')).toHaveValue(text)
  await page.goForward()
  await expect(page.getByLabel('What would you like to play?')).toHaveValue('relaxing simulations')
})

test('semantic submission preserves Discover filters and short queries need no title request', async ({ page }) => {
  const queries = await setup(page)
  await page.goto('/discover?query=old&limit=50&genres=Action&genres=RPG&categories=Co-op&release_year_from=2020&min_reviews=700')
  await expect(page.getByRole('article')).toHaveCount(1)
  await input(page).fill('VR')
  await page.keyboard.press('Enter')
  const params = new URL(page.url()).searchParams
  expect(params.get('query')).toBe('VR')
  expect(params.get('limit')).toBe('50')
  expect(params.getAll('genres')).toEqual(['Action', 'RPG'])
  expect(params.get('categories')).toBe('Co-op')
  expect(params.get('release_year_from')).toBe('2020')
  expect(params.get('min_reviews')).toBe('700')
  expect(queries).toEqual([])
})

test('the explicit semantic action works with a selected title and identical URLs do not refetch', async ({ page }) => {
  await setup(page)
  let calls = 0
  await page.route('**/api/search/games?**', (route) => {
    calls++
    return route.fulfill({ json: { query: 'cyber', total: 0, limit: 20, games: [] } })
  })
  await page.goto('/discover')
  await input(page).fill('cyber')
  await expect(options(page)).toHaveCount(3)
  await page.keyboard.press('ArrowDown')
  await page.getByRole('button', { name: /Search Discover for/ }).click()
  await expect(page.getByRole('heading', { name: 'No games found for this search' })).toBeVisible()
  expect(calls).toBe(1)
  await input(page).fill('cyber')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'No games found for this search' })).toBeVisible()
  expect(calls).toBe(1)
})

test('superseded responses cannot replace new suggestions and loading hides old titles', async ({ page }) => {
  await setup(page)
  const pending = deferred()
  let started = false
  await page.route(suggestRoute, async (route) => {
    const q = new URL(route.request().url()).searchParams.get('q')
    if (q === 'cyber') {
      started = true
      await pending.held
      await route.fulfill({ json: { suggestions } }).catch(() => {})
    } else await route.fulfill({ json: { suggestions: [{ steam_app_id: 570, name: 'Dota 2' }] } })
  })
  await page.goto('/discover')
  await input(page).fill('cyber')
  await expect.poll(() => started).toBe(true)
  await expect(page.getByRole('status').filter({ hasText: /loading|searching|finding/i }).first()).toBeVisible()
  await input(page).fill('dota')
  await expect(page.getByText('Cyberpunk 2077', { exact: true })).toHaveCount(0)
  await expect(options(page)).toContainText(['Dota 2'])
  pending.release()
  await expect(options(page)).toContainText(['Dota 2'])
})

for (const status of [503, 0]) {
  test(`autocomplete failure ${status} preserves input, explicit retry and semantic search`, async ({ page }) => {
    await setup(page)
    let calls = 0
    await page.route(suggestRoute, (route) => {
      calls++
      return status ? route.fulfill({ status }) : route.abort()
    })
    await page.goto('/discover')
    await input(page).fill('crafting exploration')
    await expect(page.getByRole('button', { name: 'Retry suggestions' })).toBeVisible()
    expect(calls).toBe(1)
    await expect(input(page)).toHaveValue('crafting exploration')
    await page.getByRole('button', { name: 'Retry suggestions' }).click()
    await expect.poll(() => calls).toBe(2)
    await page.getByRole('button', { name: /Search Discover for/ }).click()
    expect(new URL(page.url()).searchParams.get('query')).toBe('crafting exploration')
  })
}

test('no title matches remain a valid descriptive search and no fake initial titles appear', async ({ page }) => {
  await setup(page)
  await page.route(suggestRoute, (route) => route.fulfill({ json: { suggestions: [] } }))
  await page.goto('/discover')
  await input(page).click()
  await expect(options(page)).toHaveCount(0)
  await input(page).fill('relaxing exploration with friends')
  await expect(page.getByText('No matching titles found.', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: /Search Discover for/ }).click()
  await expect(page.getByLabel('What would you like to play?')).toHaveValue('relaxing exploration with friends')
})

for (const width of [320, 390, 768, 1440]) {
  test(`global search fits ${width}px with long titles, touch targets and reduced motion`, async ({ page }) => {
    await setup(page)
    await page.route(suggestRoute, (route) => route.fulfill({ json: { suggestions: [
      { steam_app_id: 10, name: 'An unusually long game title with another adventure and an exceptionally lengthy chapter subtitle' },
      suggestions[0], suggestions[1],
    ] } }))
    await page.setViewportSize({ width, height: width < 768 ? 844 : 1000 })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/discover')
    await expect(input(page)).toBeVisible()
    if (width === 1440) await page.screenshot({ path: 'live-results/global-search/desktop-closed.png', animations: 'disabled' })
    await input(page).fill('cyber')
    await expect(options(page)).toHaveCount(3)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const bounds = await list(page).boundingBox()
    expect(bounds!.x).toBeGreaterThanOrEqual(0)
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width)
    if (width === 390 || width === 1440)
      await page.screenshot({ path: `live-results/global-search/${width === 390 ? 'mobile' : 'desktop'}-suggestions.png`, animations: 'disabled' })
    await page.keyboard.press('Escape')
    await expect(input(page)).toHaveAttribute('aria-expanded', 'false')
  })
}

test('empty title state screenshot retains the semantic action', async ({ page }) => {
  await setup(page)
  await page.route(suggestRoute, (route) => route.fulfill({ json: { suggestions: [] } }))
  await page.setViewportSize({ width: 1440, height: 1000 })
  await page.goto('/discover')
  await input(page).fill('a thoughtful cooperative space adventure')
  await expect(page.getByText('No matching titles found.', { exact: true })).toBeVisible()
  await page.screenshot({ path: 'live-results/global-search/desktop-empty.png', animations: 'disabled' })
})

test.describe('touch-enabled mobile selection', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } })

  test('a touch tap opens the suggestion’s canonical game page', async ({ page }) => {
    await setup(page)
    await page.goto('/discover')
    await input(page).tap()
    await input(page).fill('cyber')
    await expect(options(page)).toHaveCount(3)
    await options(page).nth(1).tap()
    await expect(page).toHaveURL('/games/1229240')
    await expect(page.getByRole('heading', { name: 'Cyber Shadow', exact: true })).toBeVisible()
    await expect(page.getByRole('link', { name: 'View on Steam', exact: true }))
      .toHaveAttribute('href', 'https://store.steampowered.com/app/1229240/')
    await expect(input(page)).toHaveAttribute('aria-expanded', 'false')
  })
})

test('an emulated keyboard viewport keeps the semantic action above the visible bottom', async ({ page }) => {
  await setup(page)
  await page.route(suggestRoute, (route) => route.fulfill({ json: {
    suggestions: Array.from({ length: 8 }, (_, index) => ({
      steam_app_id: 1000 + index, name: `Cyber adventure with a longer subtitle ${index + 1}`,
    })),
  } }))
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/discover')
  await input(page).fill('cyber')
  await expect(options(page)).toHaveCount(8)
  // This emulates VisualViewport resize events, not an actual OS soft keyboard.
  await page.evaluate(() => {
    Object.defineProperty(window.visualViewport!, 'height', { configurable: true, value: 330 })
    window.visualViewport!.dispatchEvent(new Event('resize'))
  })
  const panel = page.locator('.global-search-panel')
  const action = page.getByRole('button', { name: /Search Discover for/ })
  await expect.poll(async () => {
    const box = await panel.boundingBox()
    return box!.y + box!.height
  }).toBeLessThanOrEqual(330)
  const box = await action.boundingBox()
  expect(box!.y + box!.height).toBeLessThanOrEqual(330)
  await expect(action).toBeVisible()
  await page.screenshot({ path: 'live-results/global-search/mobile-keyboard-emulated.png', animations: 'disabled' })
  await action.click()
  await expect(page.getByLabel('What would you like to play?')).toHaveValue('cyber')
})

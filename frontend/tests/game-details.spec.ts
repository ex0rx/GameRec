import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { changeCurrentUser, mockCurrentUser } from './auth-fixtures'
import { details, mockGameDetails } from './game-details-fixtures'
import { libraryResponse, libraryGames } from './library-fixtures'
import { game, USER_A, USER_B } from './recommendation-fixtures'

const contextRoute = '**/api/users/*/library/20'
const like = (page: Page) => page.getByRole('button', { name: 'Like Stored adventure', exact: true })

function deferred() {
  let release!: () => void
  const held = new Promise<void>((resolve) => { release = resolve })
  return { held, release }
}

async function setup(page: Page, signedIn = false) {
  const session = await mockCurrentUser(page, signedIn ? USER_A : null)
  await mockGameDetails(page, { 20: 'Stored adventure' })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  const state = { owned: true, preference: null as 'liked' | 'disliked' | 'neutral' | null }
  const contextReads: string[] = []
  const writes: string[] = []
  await page.route(contextRoute, (route) => {
    const identity = new URL(route.request().url()).pathname.split('/')[3]
    contextReads.push(identity)
    const owned = identity === USER_A && state.owned
    return route.fulfill({ json: {
      steam_app_id: 20, owned,
      playtime_forever_minutes: owned ? 90 : null,
      playtime_2weeks_minutes: owned ? 0 : null,
      preference: owned ? state.preference : null,
      preference_writes_allowed: owned,
    } })
  })
  await page.route('**/api/users/*/preferences/20', (route) => {
    writes.push(route.request().method())
    state.preference = route.request().method() === 'DELETE' ? null : route.request().postDataJSON().preference
    return state.preference === null ? route.fulfill({ status: 204 }) : route.fulfill({ json: {
      steamid64: USER_A, steam_app_id: 20, preference: state.preference,
      preference_last_updated_at: '2026-11-16T10:00:00Z',
    } })
  })
  await page.route('**/api/users/*/library?**', (route) => route.fulfill({ json: libraryResponse([
    { ...libraryGames[1], name: 'Stored adventure', preference: state.preference },
  ], { preferencesAllowed: true, syncAllowed: true }) }))
  await page.route('**/api/recommendations', (route) => route.fulfill({ json: {
    total: 1, limit: route.request().postDataJSON().limit, games: [game],
  } }))
  return { session, state, contextReads, writes }
}

test('direct public details expose stored metadata and safe Steam action without protected reads', async ({ page }) => {
  const data = await setup(page)
  const calls: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/')) calls.push(path)
  })
  await page.goto('/games/20')
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  await expect(page.getByText(details().short_description, { exact: true })).toBeVisible()
  await expect(page.getByText('Example developer', { exact: true })).toBeVisible()
  await expect(page.getByText('Example publisher', { exact: true })).toBeVisible()
  await expect(page.getByText(/Very Positive/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'View on Steam', exact: true })).toHaveAttribute('href', 'https://store.steampowered.com/app/20/')
  await expect(page.getByRole('link', { name: 'View on Steam', exact: true })).toHaveAttribute('rel', /noreferrer/)
  await expect(page.getByRole('img', { name: 'Stored adventure: artwork unavailable' })).toBeVisible()
  expect(data.contextReads).toEqual([])
  expect(data.writes).toEqual([])
  expect(calls.filter((path) => /\/library|\/preferences|\/explanations|\/recommendations/.test(path))).toEqual([])
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
})

for (const invalid of ['0', '-1', 'abc', '2147483648', '1.5']) {
  test(`invalid app ID ${invalid} displays a local not-found state without game requests`, async ({ page }) => {
    await setup(page)
    let calls = 0
    page.on('request', (request) => { if (/\/api\/games\//.test(request.url())) calls++ })
    await page.goto(`/games/${invalid}`)
    await expect(page.getByRole('heading', { name: 'Game not found', exact: true })).toBeVisible()
    expect(calls).toBe(0)
  })
}

test('leading zeroes resolve to a single canonical URL before loading', async ({ page }) => {
  await setup(page)
  const ids: string[] = []
  page.on('request', (request) => { const path = new URL(request.url()).pathname; if (path.startsWith('/api/games/')) ids.push(path) })
  await page.goto('/games/00020')
  await expect(page).toHaveURL('/games/20')
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  expect(ids).toEqual(['/api/games/20'])
})

for (const status of [404, 503, 0]) {
  test(`public detail error ${status} is safe and recoverable`, async ({ page }) => {
    await setup(page)
    let calls = 0
    let recovered = false
    await page.route('**/api/games/20', (route) => {
      calls++
      return recovered ? route.fulfill({ json: details() }) : status ? route.fulfill({ status }) : route.abort()
    })
    await page.goto('/games/20')
    await expect(page.getByRole('heading', { name: status === 404 ? 'Game not found' : 'Game details couldn’t be loaded', exact: true })).toBeVisible()
    expect(calls).toBe(1)
    if (status !== 404) {
      recovered = true
      await page.getByRole('button', { name: 'Try again' }).click()
      await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
      expect(calls).toBe(2)
    } else await expect(page.getByRole('link', { name: /Discover|Search/ }).last()).toBeVisible()
  })
}

test('public loading and sparse metadata do not fabricate fields or whole-library requests', async ({ page }) => {
  const data = await setup(page)
  const pending = deferred()
  await page.route('**/api/games/20', async (route) => {
    await pending.held
    await route.fulfill({ json: { ...details(), short_description: null, genres: [], categories: [], developers: [], publishers: [], release_date: null, total_reviews: null, review_score_desc: null } })
  })
  await page.goto('/games/20')
  await expect(page.getByLabel('Loading game details')).toBeVisible()
  pending.release()
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  await expect(page.getByText(/description.*(unavailable|stored)|no.*description/i)).toBeVisible()
  await expect(page.getByText('Example developer')).toHaveCount(0)
  await expect(page.getByText('Very Positive')).toHaveCount(0)
  expect(data.contextReads).toEqual([])
})

test('description strings cannot create HTML elements or execute stored instructions', async ({ page }) => {
  await setup(page)
  await page.route('**/api/games/20', (route) => route.fulfill({ json: {
    ...details(), short_description: 'Safe text <img src="https://untrusted.invalid/pixel" onerror="window.bad=true">',
  } }))
  let unsafe = 0
  page.on('request', (request) => { if (request.url().includes('untrusted.invalid')) unsafe++ })
  await page.goto('/games/20')
  await expect(page.getByText(/Safe text/)).toBeVisible()
  expect(await page.evaluate(() => 'bad' in window)).toBe(false)
  expect(unsafe).toBe(0)
})

test('owned context uses targeted lookup and shared preference switch/clear controls', async ({ page }) => {
  const data = await setup(page, true)
  const fullLibrary: string[] = []
  page.on('request', (request) => { if (/\/library\?/.test(request.url())) fullLibrary.push(request.url()) })
  await page.goto('/games/20')
  await expect(page.getByText('In your stored library', { exact: true })).toBeVisible()
  await expect(page.getByText('1.5 hrs', { exact: true })).toBeVisible()
  await expect(page.getByText('Not played', { exact: true })).toBeVisible()
  await expect(like(page)).toHaveAttribute('aria-pressed', 'false')
  await like(page).click()
  await expect(like(page)).toHaveAttribute('aria-pressed', 'true')
  await expect(page).toHaveURL('/games/20')
  await page.getByRole('button', { name: 'Dislike Stored adventure', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Dislike Stored adventure', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Dislike Stored adventure', exact: true }).click()
  await expect(like(page)).toHaveAttribute('aria-pressed', 'false')
  expect(data.state.preference).toBeNull()
  expect(data.writes).toEqual(['PUT', 'PUT', 'DELETE'])
  expect(fullLibrary).toEqual([])
  expect(data.contextReads.every((identity) => identity === USER_A)).toBe(true)
})

test('legacy neutral, unowned status and private errors remain separate from public metadata', async ({ page }) => {
  const data = await setup(page, true)
  data.state.preference = 'neutral'
  await page.goto('/games/20')
  await expect(page.getByText('Neutral (legacy)', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: /Clear legacy neutral preference/ }).click()
  await expect(like(page)).toHaveAttribute('aria-pressed', 'false')
  data.state.owned = false
  await page.reload()
  await expect(page.getByText('Not in your stored library', { exact: true })).toBeVisible()
  await expect(like(page)).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
})

test('private lookup failures offer independent retry while public metadata remains usable', async ({ page }) => {
  await setup(page, true)
  let reads = 0
  let recovered = false
  await page.route(contextRoute, (route) => {
    reads++
    return recovered ? route.fulfill({ json: { steam_app_id: 20, owned: false, preference: null, playtime_forever_minutes: null, playtime_2weeks_minutes: null, preference_writes_allowed: false } }) : route.fulfill({ status: 503 })
  })
  await page.goto('/games/20')
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry library context' })).toBeVisible()
  recovered = true
  await page.getByRole('button', { name: 'Retry library context' }).click()
  await expect(page.getByText('Not in your stored library', { exact: true })).toBeVisible()
  expect(reads).toBe(2)
})

test('authentication outage never blocks public details or guesses ownership', async ({ page }) => {
  const data = await setup(page)
  await page.route('**/api/auth/me', (route) => route.fulfill({ status: 503 }))
  await page.goto('/games/20')
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  await expect(page.getByText('In your stored library', { exact: true })).toHaveCount(0)
  expect(data.contextReads).toEqual([])
})

test('Library updates invalidate the matching details context and sync refreshes ownership', async ({ page }) => {
  const data = await setup(page, true)
  data.state.owned = false
  await page.route('**/api/users/*/library/sync', (route) => {
    data.state.owned = true
    return route.fulfill({ json: { steamid64: USER_A, status: 'completed', processed_games: 1, total_games: 1, library_last_synced_at: '2026-11-16T12:00:00Z', metadata_enrichment: 'complete' } })
  })
  await page.goto('/games/20')
  await expect(page.getByText('Not in your stored library', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Library', exact: true }).click()
  await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
  await expect(page.getByText(/Library synced\./)).toBeVisible()
  await page.goBack()
  await expect(like(page)).toBeVisible()
  await page.getByRole('link', { name: 'Library', exact: true }).click()
  await page.getByRole('button', { name: 'Dislike Stored adventure', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Dislike Stored adventure', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.goBack()
  await expect(page.getByRole('button', { name: 'Dislike Stored adventure', exact: true })).toHaveAttribute('aria-pressed', 'true')
})

test('logout removes private context while public metadata remains available on return', async ({ page }) => {
  const data = await setup(page, true)
  await page.route('**/api/search/games?**', (route) => route.fulfill({ json: {
    query: 'adventure', total: 1, limit: 20, games: [{ ...game, name: 'Stored adventure' }],
  } }))
  await page.route('**/api/auth/logout', (route) => { data.session.steamId = null; return route.fulfill({ status: 204 }) })
  await page.goto('/games/20')
  await expect(like(page)).toBeVisible()
  const before = data.contextReads.length
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page).toHaveURL('/discover')
  await page.getByLabel('What would you like to play?').fill('adventure')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await page.getByRole('link', { name: 'View details for Stored adventure', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  await expect(like(page)).toHaveCount(0)
  expect(data.contextReads).toHaveLength(before)
})

for (const status of [200, 401]) {
  test(`a delayed context ${status} cannot restore account A data after A→B→A`, async ({ page }) => {
    const data = await setup(page, true)
    const pending = deferred()
    let first = true
    let started = false
    await page.route(contextRoute, async (route) => {
      if (!first) return route.fallback()
      first = false
      started = true
      await pending.held
      await route.fulfill({ status, json: status === 200 ? { steam_app_id: 20, owned: true, playtime_forever_minutes: 99999, playtime_2weeks_minutes: 0, preference: 'liked', preference_writes_allowed: true } : {} }).catch(() => {})
    })
    await page.goto('/games/20')
    await expect.poll(() => started).toBe(true)
    await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
    await changeCurrentUser(page, data.session, USER_B)
    await expect(page.getByText('Not in your stored library', { exact: true })).toBeVisible()
    await changeCurrentUser(page, data.session, USER_A)
    await expect(like(page)).toHaveAttribute('aria-pressed', 'false')
    pending.release()
    await expect(like(page)).toHaveAttribute('aria-pressed', 'false')
    await expect(page.getByText('Signed in with Steam', { exact: true })).toBeVisible()
  })
}

for (const width of [320, 390, 768, 1440]) {
  test(`details layout at ${width}px supports long text, keyboard links and reduced motion`, async ({ page }) => {
    await setup(page)
    await page.route('**/api/games/20', (route) => route.fulfill({ json: { ...details(), name: 'An unusually long game title with another adventure and an exceptionally lengthy chapter subtitle' } }))
    await page.setViewportSize({ width, height: 1000 })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/games/20')
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const store = page.getByRole('link', { name: 'View on Steam', exact: true })
    await store.focus()
    await expect(store).toBeFocused()
    if (width === 390 || width === 1440) await page.screenshot({ path: `live-results/game-details/${width === 390 ? 'mobile' : 'desktop'}.png`, fullPage: true, animations: 'disabled' })
  })
}

for (const source of ['/discover?query=adventure', '/recommendations', '/', '/library', 'autocomplete']) {
  test(`${source} uses the same canonical details URL`, async ({ page }) => {
    await setup(page, true)
    await page.route('**/api/search/games?**', (route) => route.fulfill({ json: { query: 'adventure', total: 1, limit: 20, games: [game] } }))
    if (source === 'autocomplete') {
      await page.route('**/api/search/games/suggest?**', (route) => route.fulfill({ json: { suggestions: [{ steam_app_id: 20, name: 'Stored adventure' }] } }))
      await page.goto('/discover')
      await page.getByRole('combobox', { name: 'Global game search' }).fill('Stored')
      await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(1)
      await page.keyboard.press('ArrowDown')
      await page.keyboard.press('Enter')
    } else {
      await page.goto(source)
      await expect(page.locator('article')).toHaveCount(1)
      await expect(page.locator('a a, a button, button a, button button')).toHaveCount(0)
      await page.getByRole('link', { name: /^View details for/ }).first().click()
    }
    await expect(page).toHaveURL('/games/20')
    await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
    const previousPage = source === 'autocomplete' ? '/discover' : source
    await page.getByRole('link', { name: /^Back to / }).click()
    await expect(page).toHaveURL(previousPage)
    await page.goForward()
    await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  })
}

test('a late preference write cannot patch or refetch a later same-account session', async ({ page }) => {
  const data = await setup(page, true)
  const pending = deferred()
  let started = false
  await page.route('**/api/users/*/preferences/20', async (route) => {
    started = true
    await pending.held
    await route.fulfill({ json: { steamid64: USER_A, steam_app_id: 20, preference: 'liked', preference_last_updated_at: '2026-11-16T12:00:00Z' } })
  })
  await page.goto('/games/20')
  await expect(like(page)).toBeVisible()
  await like(page).click()
  await expect.poll(() => started).toBe(true)
  await changeCurrentUser(page, data.session, USER_B)
  await expect(page.getByText('Not in your stored library', { exact: true })).toBeVisible()
  await changeCurrentUser(page, data.session, USER_A)
  await expect(like(page)).toHaveAttribute('aria-pressed', 'false')
  const reads = data.contextReads.length
  pending.release()
  await expect(like(page)).toHaveAttribute('aria-pressed', 'false')
  expect(data.contextReads).toHaveLength(reads)
})

for (const sparse of [true, false]) {
  test(`${sparse ? 'sparse metadata' : 'not-found'} screenshot is a truthful fallback`, async ({ page }) => {
    await setup(page)
    await page.route('**/api/games/20', (route) => sparse ? route.fulfill({ json: {
      ...details(), short_description: null, genres: [], categories: [], developers: [], publishers: [], release_date: null, total_reviews: null, review_score_desc: null,
    } }) : route.fulfill({ status: 404 }))
    await page.setViewportSize({ width: 1440, height: 1000 })
    await page.goto('/games/20')
    await expect(page.getByRole('heading', { name: sparse ? 'Stored adventure' : 'Game not found', exact: true })).toBeVisible()
    await page.screenshot({ path: `live-results/game-details/${sparse ? 'sparse' : 'not-found'}.png`, fullPage: true, animations: 'disabled' })
  })
}


for (const source of ['/recommendations', '/discover?query=adventure&genres=RPG&limit=50', '/library?page=2']) {
  test(`details return restores ${source} and its scroll after delayed session validation`, async ({ page }) => {
    await setup(page, true)
    await page.setViewportSize({ width: 1440, height: 800 })
    await page.route('**/api/games/35', (route) => route.fulfill({ json: details(35) }))
    const games = Array.from({ length: 50 }, (_, index) => ({ ...game, steam_app_id: 20 + index, name: `Adventure ${index}` }))
    await page.route('**/api/recommendations', (route) => route.fulfill({ json: { total: games.length, limit: 50, games } }))
    await page.route('**/api/search/games?**', (route) => route.fulfill({ json: { query: 'adventure', total: games.length, limit: 50, games } }))
    await page.route('**/api/users/*/library?**', (route) => route.fulfill({ json: libraryResponse(games.map((entry) => ({
      ...libraryGames[1], steam_app_id: entry.steam_app_id, name: entry.name,
    })), { total: 100, offset: 50 }) }))
    await page.goto(source)
    await expect(page.getByRole('article')).toHaveCount(50)
    const card = page.getByRole('link', { name: 'View details for Adventure 15', exact: true })
    await card.scrollIntoViewIfNeeded()
    const scrollY = await page.evaluate(() => window.scrollY)
    expect(scrollY).toBeGreaterThan(500)
    await card.click()
    await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0)
    // Returning to protected pages briefly replaces their contents while checking the session.
    await page.route('**/api/auth/me', async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 200))
      await route.fulfill({ json: { steamid64: USER_A } })
    })
    await page.getByRole('link', { name: /^Back to / }).click()
    await expect(page).toHaveURL(source)
    await expect(page.getByRole('article')).toHaveCount(50)
    await expect.poll(async () => Math.abs(await page.evaluate(() => window.scrollY) - scrollY)).toBeLessThan(3)
    await expect(card).toBeInViewport()
    await page.goForward()
    await expect(page).toHaveURL('/games/35')
    await expect(page.getByRole('heading', { name: 'Stored adventure', exact: true })).toBeVisible()
  })
}

test('a direct details URL retains the safe Discover fallback', async ({ page }) => {
  await setup(page)
  await page.goto('/games/20')
  await expect(page.getByRole('link', { name: 'Back to Discover', exact: true })).toHaveAttribute('href', '/discover')
  await page.getByRole('link', { name: 'Back to Discover', exact: true }).click()
  await expect(page).toHaveURL('/discover')
})

test('refreshing details preserves the source page and pagination', async ({ page }) => {
  await setup(page, true)
  await page.goto('/library?page=2')
  await page.getByRole('link', { name: 'View details for Stored adventure', exact: true }).click()
  await expect(page).toHaveURL('/games/20')
  await page.reload()
  await expect(page.getByRole('link', { name: 'Back to Library', exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Back to Library', exact: true }).click()
  await expect(page).toHaveURL('/library?page=2')
})

import { mockGameDetails } from './game-details-fixtures'
import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { changeCurrentUser, mockCurrentUser } from './auth-fixtures'
import { libraryGames, libraryResponse } from './library-fixtures'
import { game, USER_A, USER_B } from './recommendation-fixtures'

const libraryRoute = '**/api/users/*/library?**'
const syncRoute = '**/api/users/*/library/sync'
const explanationRoute = '**/api/recommendations/explanations'
const librarySection = (page: Page) => page.locator('section').filter({
  has: page.getByRole('heading', { name: 'Your Steam Library', exact: true }),
})
const cards = (page: Page) => page.locator('article.game-card')

function deferred() {
  let release!: () => void
  const held = new Promise<void>((resolve) => { release = resolve })
  return { held, release: () => release() }
}

async function setup(page: Page) {
  await mockGameDetails(page)
  const session = await mockCurrentUser(page, USER_A)
  const reads: { identity: string; limit: number; offset: number }[] = []
  const requests: { steamid64: string; limit: number }[] = []
  const state = {
    total: 65,
    syncedAt: '2026-11-12T04:30:00Z' as string | null,
    syncAllowed: true,
    emptyRecommendations: false,
    refreshed: false,
  }
  await page.route(libraryRoute, (route) => {
    const url = new URL(route.request().url())
    const identity = url.pathname.split('/')[3]
    const limit = Number(url.searchParams.get('limit'))
    const offset = Number(url.searchParams.get('offset'))
    reads.push({ identity, limit, offset })
    const count = identity === USER_B ? 23 : state.total
    return route.fulfill({ json: {
      ...libraryResponse(count ? libraryGames.slice(0, limit) : [], {
        steamId: identity, total: count, syncedAt: state.syncedAt,
        syncAllowed: state.syncAllowed, preferencesAllowed: true,
      }),
      limit, offset,
    } })
  })
  await page.route('**/api/recommendations', (route) => {
    const body = route.request().postDataJSON() as { steamid64: string; limit: number }
    requests.push(body)
    const account = body.steamid64 === USER_B ? 'B' : 'A'
    const games = state.emptyRecommendations ? [] : Array.from({ length: body.limit }, (_, index) => ({
      ...game,
      steam_app_id: 301 + index,
      name: index === 1 ? null : `${state.refreshed ? 'Updated' : 'Suggested'} ${account} ${index + 1}`,
    }))
    return route.fulfill({ json: { total: games.length, limit: body.limit, games } })
  })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  return { session, reads, requests, state }
}

test('signed-in root shows a generic greeting, compact real summary and six ordered cards', async ({ page }) => {
  const data = await setup(page)
  const unexpected: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (/\/library\/sync$|\/explanations|\/preferences|\/search\/games/.test(path)) unexpected.push(path)
  })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Welcome back', exact: true })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'What would you like to play?' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Home', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(librarySection(page)).toContainText('65')
  await expect(librarySection(page).locator('time')).toHaveAttribute('dateTime', '2026-11-12T04:30:00Z')
  await expect(librarySection(page)).toContainText(/12 Nov 2026.*04:30.*UTC/)
  await expect(cards(page)).toHaveCount(6)
  await expect(page.locator('.recommendation-rank')).toHaveText(['1', '2', '3'])
  await expect(page.locator('.game-title-row h3')).toHaveText([
    'Suggested A 1', 'Steam app 302', 'Suggested A 3', 'Suggested A 4', 'Suggested A 5', 'Suggested A 6',
  ])
  await expect(page.locator('.result-position')).toHaveText(['01', '02', '03', '04', '05', '06'])
  expect(data.reads).toEqual([{ identity: USER_A, limit: 1, offset: 0 }])
  expect(data.requests).toEqual([{ steamid64: USER_A, limit: 20 }])
  expect(unexpected).toEqual([])
  await expect(page.locator('body')).not.toContainText(USER_A)
  await expect(page.locator('article.library-game-row')).toHaveCount(0)
})

test('guest Home and Discover are separate pages without private reads', async ({ page }) => {
  const data = await setup(page)
  data.session.steamId = null
  await page.goto('/')
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { name: 'Find your next game' })).toBeVisible()
  const home = page.getByRole('link', { name: 'Home', exact: true })
  await expect(home).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('link', { name: 'Split Fiction' })).toHaveAttribute('href', '/games/2001120')
  await page.getByRole('link', { name: 'Browse games' }).press('Enter')
  await expect(page).toHaveURL('/discover')
  await expect(page.getByRole('textbox', { name: 'What would you like to play?' })).toBeVisible()
  await home.click()
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { name: 'Find your next game' })).toBeVisible()
  expect(data.reads).toEqual([])
  expect(data.requests).toEqual([])
})

for (const signedIn of [false, true]) {
  test(`Home submits a description through Discover (${signedIn ? 'signed in' : 'guest'})`, async ({ page }) => {
    const data = await setup(page)
    if (!signedIn) data.session.steamId = null
    await page.route('**/api/search/games?**', (route) => route.fulfill({
      json: { query: 'Story-rich co-op', total: 1, limit: 20, games: [game] },
    }))
    await page.goto('/')
    const input = page.getByRole('textbox', { name: 'What would you like to play?' })
    await input.fill('  Story-rich co-op  ')
    await input.press('Enter')
    await expect(page).toHaveURL('/discover?query=Story-rich+co-op&limit=20')
    await expect(input).toHaveValue('Story-rich co-op')
    await expect(page.getByRole('heading', { name: game.name, exact: true })).toBeVisible()
  })
}

for (const path of ['/', '/discover']) {
  test(`sign-in from ${path} returns to the signed-in dashboard`, async ({ page }) => {
    const data = await setup(page)
    data.session.steamId = null
    await page.route('**/api/auth/steam/login', (route) => {
      data.session.steamId = USER_A
      return route.fulfill({ status: 302, headers: { Location: '/' } })
    })
    await page.goto(path)
    const signIn = path === '/' ? page.getByRole('main') : page.getByRole('complementary')
    await signIn.getByRole('link', { name: 'Sign in with Steam', exact: true }).click()
    await expect(page).toHaveURL('/')
    await expect(cards(page)).toHaveCount(6)
    expect(await page.evaluate(() => sessionStorage.getItem('gamerec.auth.returnTo'))).toBeNull()
    await page.reload()
    await expect(page.getByRole('heading', { name: 'Welcome back', exact: true })).toBeVisible()
  })
}

test('root callback consumes a requested Recommendations destination before fetching Home', async ({ page }) => {
  const data = await setup(page)
  data.session.steamId = null
  await page.route('**/api/auth/steam/login', (route) => {
    data.session.steamId = USER_A
    return route.fulfill({ status: 302, headers: { Location: '/' } })
  })
  await page.goto('/recommendations')
  await page.getByRole('link', { name: 'Sign in with Steam', exact: true }).last().click()
  await expect(page).toHaveURL('/recommendations')
  await expect(cards(page)).toHaveCount(20)
  expect(data.requests).toEqual([{ steamid64: USER_A, limit: 20 }])
  expect(data.reads).toEqual([])
  expect(await page.evaluate(() => sessionStorage.getItem('gamerec.auth.returnTo'))).toBeNull()
})

test('authentication loading and retryable outages never expose Home data', async ({ page }) => {
  const data = await setup(page)
  const pending = deferred()
  let recovered = false
  await page.route('**/api/auth/me', async (route) => {
    await pending.held
    return recovered ? route.fulfill({ json: { steamid64: USER_A } }) : route.fulfill({ status: 503 })
  })
  await page.goto('/')
  const guestHeading = page.getByRole('heading', { name: 'Find your next game' })
  await expect(page.getByRole('status', { name: 'Checking your Steam session' })).toBeVisible()
  await expect(guestHeading).toHaveCount(0)
  expect(data.reads).toEqual([])
  expect(data.requests).toEqual([])
  pending.release()
  await expect(page.getByText('Steam sign-in is unavailable.', { exact: true })).toBeVisible()
  await expect(guestHeading).toBeVisible()
  await expect(cards(page)).toHaveCount(0)
  recovered = true
  await page.getByRole('button', { name: /Try again|Retry sign-in status/ }).first().click()
  await expect(cards(page)).toHaveCount(6)
})

test('signed-in navigation to Home never shows guest Home during session revalidation', async ({ page }) => {
  await setup(page)
  await page.goto('/discover')
  await expect(page.getByRole('button', { name: 'Sign out', exact: true })).toBeVisible()

  const pending = deferred()
  await page.route('**/api/auth/me', async (route) => {
    await pending.held
    await route.fulfill({ json: { steamid64: USER_A } })
  })
  await page.getByRole('link', { name: 'Home', exact: true }).click()
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('status', { name: 'Checking your Steam session' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Find your next game' })).toHaveCount(0)
  await expect(cards(page)).toHaveCount(0)
  pending.release()

  await expect(page.getByRole('heading', { name: 'Welcome back', exact: true })).toBeVisible()
  await expect(cards(page)).toHaveCount(6)
})

test('sections load independently and a blocked Library does not hide recommendations', async ({ page }) => {
  await setup(page)
  const pending = deferred()
  await page.route(libraryRoute, async (route) => {
    await pending.held
    await route.fulfill({ json: { ...libraryResponse(libraryGames.slice(0, 1)), limit: 1 } })
  })
  await page.goto('/')
  await expect(cards(page)).toHaveCount(6)
  await expect(librarySection(page).getByRole('status').first()).toBeVisible()
  pending.release()
  await expect(librarySection(page)).toContainText(/stored game/)
})

for (const status of [404, 503, 0]) {
  test(`Library error ${status} leaves recommendations usable and retries explicitly`, async ({ page }) => {
    await setup(page)
    let reads = 0
    await page.route(libraryRoute, (route) => {
      reads++
      return status ? route.fulfill({ status }) : route.abort()
    })
    await page.goto('/')
    await expect(cards(page)).toHaveCount(6)
    await expect(librarySection(page).getByRole('alert')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Sync Library', exact: true })).toHaveCount(0)
    expect(reads).toBe(1)
    await librarySection(page).getByRole('button', { name: 'Try again' }).click()
    await expect.poll(() => reads).toBe(2)
  })
}

test('onboarding, synced empty storage and missing legacy timestamps remain distinct', async ({ page }) => {
  const data = await setup(page)
  data.state.total = 0
  data.state.syncedAt = null
  data.state.emptyRecommendations = true
  await page.goto('/')
  await expect(librarySection(page)).toContainText(/not.*import|no.*import|no games.*stored/i)
  await expect(page.getByRole('button', { name: 'Sync Library', exact: true })).toBeVisible()
  await expect(cards(page)).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'View all recommendations', exact: true })).toBeVisible()
  await page.screenshot({ path: 'live-results/home/desktop-empty.png', animations: 'disabled' })
  data.state.syncedAt = '2026-11-15T04:30:00Z'
  await page.reload()
  await expect(librarySection(page).locator('time')).toHaveAttribute('dateTime', data.state.syncedAt)
  await expect(librarySection(page)).not.toContainText(/hasn.t been imported/)
  data.state.total = 65
  data.state.syncedAt = null
  await page.reload()
  await expect(librarySection(page)).toContainText('65')
  await expect(librarySection(page)).toContainText('Sync time unavailable')
})

test('a failed recommendation request does not break Library or automatically retry', async ({ page }) => {
  await setup(page)
  let calls = 0
  await page.route('**/api/recommendations', (route) => {
    calls++
    return route.fulfill({ status: 503 })
  })
  await page.goto('/')
  await expect(librarySection(page)).toContainText('65')
  await expect(page.getByRole('alert')).toContainText(/recommendations|temporarily unavailable/i)
  expect(calls).toBe(1)
  await page.getByRole('alert').getByRole('button', { name: 'Try again' }).click()
  await expect.poll(() => calls).toBe(2)
})

test('explicit sync survives Home/Library navigation, deduplicates and refreshes both Home sections', async ({ page }) => {
  const data = await setup(page)
  const pending = deferred()
  let syncs = 0
  await page.route(syncRoute, async (route) => {
    syncs++
    expect(new URL(route.request().url()).pathname).toBe(`/api/users/${USER_A}/library/sync`)
    await pending.held
    data.state.total = 66
    data.state.syncedAt = '2026-11-15T04:30:00Z'
    data.state.refreshed = true
    await route.fulfill({ json: {
      steamid64: USER_A, status: 'completed', processed_games: 66, total_games: 66,
      library_last_synced_at: data.state.syncedAt, metadata_enrichment: 'partial',
    } })
  })
  await page.goto('/')
  await expect(cards(page)).toHaveCount(6)
  await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Syncing…', exact: true })).toBeDisabled()
  await expect(librarySection(page)).toContainText('65')
  await page.getByRole('link', { name: 'View Library', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Syncing…', exact: true })).toBeDisabled()
  await page.getByRole('link', { name: 'Home', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Syncing…', exact: true })).toBeDisabled()
  expect(syncs).toBe(1)
  pending.release()
  await expect(librarySection(page)).toContainText(/66.*stored/)
  await expect(librarySection(page)).toContainText('Some game metadata is still pending')
  await expect(page.locator('.game-title-row h3').first()).toHaveText('Updated A 1')
  expect(data.requests.filter((body) => body.limit === 20)).toHaveLength(2)
})

test('successful sync replaces a pending initial recommendation request', async ({ page }) => {
  const data = await setup(page)
  const initial = deferred()
  const initialReply = deferred()
  let initialStarted = false
  await page.route('**/api/recommendations', async (route) => {
    if (initialStarted) return route.fallback()
    initialStarted = true
    await initial.held
    await route.fulfill({ json: { total: 1, limit: 20, games: [
      { ...game, name: 'Obsolete pre-sync suggestion' },
    ] } }).catch(() => {})
    initialReply.release()
  })
  await page.route(syncRoute, (route) => {
    data.state.refreshed = true
    data.state.total = 66
    data.state.syncedAt = '2026-11-15T04:30:00Z'
    return route.fulfill({ json: {
      steamid64: USER_A, status: 'completed', processed_games: 66, total_games: 66,
      library_last_synced_at: data.state.syncedAt, metadata_enrichment: 'complete',
    } })
  })
  await page.goto('/')
  await expect.poll(() => initialStarted).toBe(true)
  await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
  try {
    await expect(page.getByRole('heading', { name: 'Updated A 1', exact: true })).toBeVisible()
  } finally {
    initial.release()
    await initialReply.held
  }
  await expect(page.getByText('Obsolete pre-sync suggestion')).toHaveCount(0)
  expect(data.requests).toEqual([{ steamid64: USER_A, limit: 20 }])
})

test('sync cooldown preserves the summary and a failed post-success refresh retains its snapshot', async ({ page }) => {
  await setup(page)
  await page.route(syncRoute, (route) => route.fulfill({
    status: 429, headers: { 'Retry-After': '34' }, json: { detail: { code: 'sync_cooldown' } },
  }))
  await page.goto('/')
  await expect(librarySection(page)).toContainText('65')
  await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
  await expect(librarySection(page).getByRole('alert')).toContainText('34 seconds')
  await expect(librarySection(page)).toContainText('65')
  await page.route(syncRoute, (route) => route.fulfill({ json: {
    steamid64: USER_A, status: 'completed', processed_games: 66, total_games: 66,
    library_last_synced_at: '2026-11-15T04:30:00Z', metadata_enrichment: 'complete',
  } }))
  await page.route(libraryRoute, (route) => route.fulfill({ status: 503 }))
  await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
  await expect(librarySection(page)).toContainText(/snapshot.*could not be refreshed/i)
  await expect(librarySection(page)).toContainText('65')
  await expect(librarySection(page).getByRole('button', { name: /Refresh stored library/ })).toBeVisible()
})

test('summary capability and empty recommendation states do not fabricate controls or games', async ({ page }) => {
  const data = await setup(page)
  data.state.syncAllowed = false
  data.state.emptyRecommendations = true
  await page.goto('/')
  await expect(cards(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Sync Library', exact: true })).toHaveCount(0)
  await expect(page.getByText(/recommendations.*available|suggestions.*yet/i).first()).toBeVisible()
})

test('Home and Recommendations share one top-20 request while displaying different counts', async ({ page }) => {
  const data = await setup(page)
  await page.goto('/')
  await expect(cards(page)).toHaveCount(6)
  await page.getByRole('link', { name: 'Discover', exact: true }).click()
  await page.getByRole('link', { name: 'Home', exact: true }).click()
  await expect(cards(page)).toHaveCount(6)
  expect(data.reads).toHaveLength(1)
  expect(data.requests).toHaveLength(1)
  await page.getByRole('link', { name: 'View all recommendations', exact: true }).click()
  await expect(page).toHaveURL('/recommendations')
  await expect(cards(page)).toHaveCount(20)
  expect(data.requests.map((body) => body.limit)).toEqual([20])
})

test('inspection is inference-free and Home explanation remains explicitly requested', async ({ page }) => {
  await setup(page)
  let calls = 0
  await page.route(explanationRoute, (route) => {
    calls++
    expect(route.request().postDataJSON()).toEqual({ steam_app_id: 301 })
    return route.fulfill({ json: {
      steam_app_id: 301, game_name: 'Suggested A 1', explanation: 'A comparison with your stored adventure.',
      matching_features: ['Exploration'], related_games: [{ steam_app_id: 40, name: 'A stored adventure' }],
    } })
  })
  await page.goto('/')
  await expect(cards(page)).toHaveCount(6)
  expect(calls).toBe(0)
  await page.getByRole('link', { name: /^View details for/ }).first().click()
  await expect(page).toHaveURL('/games/301')
  expect(calls).toBe(0)
  await page.goBack()
  await page.getByRole('button', { name: 'Why this game?', exact: true }).first().click()
  await expect(page.getByRole('dialog')).toContainText('A comparison with your stored adventure.')
  expect(calls).toBe(1)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Why this game?', exact: true }).first()).toBeFocused()
})

test('expiry and logout remove Home data and signed-out refresh stays public', async ({ page }) => {
  const data = await setup(page)
  await page.route('**/api/auth/logout', (route) => {
    data.session.steamId = null
    return route.fulfill({ status: 204 })
  })
  await page.goto('/')
  await expect(cards(page)).toHaveCount(6)
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page).toHaveURL('/discover')
  await page.getByRole('link', { name: 'Home', exact: true }).click()
  await expect(page).toHaveURL('/')
  await expect(cards(page)).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('main').getByRole('link', { name: 'Sign in with Steam', exact: true })).toBeVisible()
  expect(data.requests).toHaveLength(1)
})

test('a current protected 401 ends Home presentation without a redirect loop', async ({ page }) => {
  const data = await setup(page)
  await page.route(libraryRoute, (route) => {
    data.session.steamId = null
    return route.fulfill({ status: 401 })
  })
  const expired = page.waitForResponse((response) =>
    new URL(response.url()).pathname.endsWith('/library') && response.status() === 401,
  )
  await page.goto('/')
  await expired
  await expect(page.getByRole('complementary').getByRole('link', { name: 'Sign in with Steam' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Find your next game' })).toBeVisible()
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { name: 'Welcome back', exact: true })).toHaveCount(0)
  await expect(cards(page)).toHaveCount(0)
})

for (const status of [200, 401]) {
  test(`delayed account A recommendation ${status} cannot leak through A→B→A`, async ({ page }) => {
    const data = await setup(page)
    const pending = deferred()
    let initial = true
    let started = false
    await page.route('**/api/recommendations', async (route) => {
      if (!initial) return route.fallback()
      initial = false
      started = true
      await pending.held
      await route.fulfill({ status, json: status === 200 ? {
        total: 1, limit: 20, games: [{ ...game, name: 'Obsolete account A suggestion' }],
      } : {} }).catch(() => {})
    })
    await page.goto('/')
    await expect.poll(() => started).toBe(true)
    await changeCurrentUser(page, data.session, USER_B)
    await expect(librarySection(page)).toContainText('23')
    await expect(page.locator('.game-title-row h3').first()).toHaveText('Suggested B 1')
    await changeCurrentUser(page, data.session, USER_A)
    await expect(page.locator('.game-title-row h3').first()).toHaveText('Suggested A 1')
    pending.release()
    await expect(page.getByRole('heading', { name: 'Welcome back', exact: true })).toBeVisible()
    await expect(page.getByText('Obsolete account A suggestion')).toHaveCount(0)
    await expect(page.getByText('Suggested B 1', { exact: true })).toHaveCount(0)
  })
}

for (const width of [320, 390, 768, 1440]) {
  test(`Home fits ${width}px with keyboard controls, long titles and reduced motion`, async ({ page }) => {
    await setup(page)
    await page.route('**/api/recommendations', (route) => route.fulfill({ json: {
      total: 6, limit: 20, games: Array.from({ length: 6 }, (_, index) => ({
        ...game, steam_app_id: 301 + index,
        name: index ? `Suggested adventure ${index + 1}` : 'An unusually long recommendation title with another adventure and an extra chapter',
      })),
    } }))
    await page.setViewportSize({ width, height: width < 768 ? 1000 : 1100 })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/')
    await expect(cards(page)).toHaveCount(6)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await expect(page.getByRole('link', { name: 'Home', exact: true })).toBeVisible()
    await expect(page.getByRole('link', { name: 'Library', exact: true })).toBeVisible()
    const inspect = page.getByRole('link', { name: /^View details for/ }).first()
    await inspect.focus()
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL('/games/301')
    await expect(page.getByRole('heading', { name: 'Stored game 301', exact: true })).toBeVisible()
    await page.goBack()
    await expect(cards(page)).toHaveCount(6)
    if (width === 390 || width === 1440)
      await page.screenshot({ path: `live-results/home/${width === 390 ? 'mobile' : 'desktop'}-populated.png`, fullPage: true, animations: 'disabled' })
  })
}

test('loading overview screenshot uses separate section skeletons without fake data', async ({ page }) => {
  await setup(page)
  const pending = deferred()
  await page.route(libraryRoute, async (route) => { await pending.held; await route.fallback() })
  await page.route('**/api/recommendations', async (route) => { await pending.held; await route.fallback() })
  await page.setViewportSize({ width: 390, height: 1000 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Welcome back', exact: true })).toBeVisible()
  await expect(librarySection(page).getByRole('status').first()).toBeVisible()
  await expect(cards(page)).toHaveCount(0)
  await page.screenshot({ path: 'live-results/home/mobile-loading.png', fullPage: true, animations: 'disabled' })
  pending.release()
  await expect(cards(page)).toHaveCount(6)
})

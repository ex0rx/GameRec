/** Browser contract journey. API state is mocked; PostgreSQL mathematics is tested separately. */
import { expect, test } from '@playwright/test'
import { writeFile } from 'node:fs/promises'
import type { GamePreference } from '../src/api/types'
import { mockCurrentUser } from './auth-fixtures'
import { libraryGames, libraryResponse } from './library-fixtures'
import { game, USER_A } from './recommendation-fixtures'

test('one authenticated journey syncs, persists the feedback lifecycle, refreshes recommendations and logs out', async ({ page, baseURL }, info) => {
  if (!baseURL) throw new Error('Playwright baseURL is required')
  const frontendOrigin = new URL(baseURL).origin
  const session = await mockCurrentUser(page, null)
  const cookie = 'synthetic-phase2d-session'
  let preference: GamePreference | null = null
  let synced = false
  let loginNavigated = false
  let syncCalls = 0
  let libraryCalls = 0
  let recommendationCalls = 0
  const recommendationStages: (GamePreference | null)[] = []
  const writes: { method: string; preference: GamePreference | null }[] = []
  const mutationSecurity: { origin: string; cookie: boolean }[] = []
  const unexpected: string[] = []
  const rows = page.locator('article.library-game-row')
  const target = page.locator('[data-steam-app-id="40"]')

  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/') && /explanations|search\/games/.test(path)) unexpected.push(path)
  })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.route('**/api/auth/steam/login', (route) => {
    loginNavigated = route.request().isNavigationRequest()
    session.steamId = USER_A
    return route.fulfill({
      status: 302,
      headers: {
        Location: '/discover',
        'Set-Cookie': `gamerec_session=${cookie}; Path=/; HttpOnly; SameSite=Lax`,
      },
    })
  })
  await page.route((url) => url.pathname.startsWith('/api/users/'), async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (!session.steamId) return route.fulfill({ status: 401 })
    if (path === '/api/users/me/saved-games/status') {
      expect(request.method()).toBe('GET')
      return route.fallback()
    }
    expect(path.split('/')[3]).toBe(USER_A)
    if (request.method() !== 'GET') {
      const headers = await request.allHeaders()
      mutationSecurity.push({ origin: headers.origin, cookie: headers.cookie?.includes(`gamerec_session=${cookie}`) ?? false })
    }
    if (path.endsWith('/library/sync')) {
      syncCalls++
      synced = true
      return route.fulfill({ json: {
        steamid64: USER_A, status: 'completed', processed_games: 3, total_games: 3,
        library_last_synced_at: '2026-11-15T12:00:00Z', metadata_enrichment: 'partial',
      } })
    }
    if (path.endsWith('/library')) {
      libraryCalls++
      const games = (synced ? libraryGames : [libraryGames[0]])
        .map((entry) => entry.steam_app_id === 40 ? { ...entry, preference } : entry)
      return route.fulfill({ json: libraryResponse(games, {
        steamId: USER_A, syncAllowed: true, preferencesAllowed: true,
        syncedAt: synced ? '2026-11-15T12:00:00Z' : '2026-11-12T04:30:00Z',
      }) })
    }
    if (path.endsWith('/preferences/40')) {
      preference = request.method() === 'DELETE' ? null : request.postDataJSON().preference
      writes.push({ method: request.method(), preference })
      return preference === null
        ? route.fulfill({ status: 204 })
        : route.fulfill({ json: {
          steamid64: USER_A, steam_app_id: 40, preference,
          preference_last_updated_at: '2026-11-15T12:01:00Z',
        } })
    }
    throw new Error('Unexpected account endpoint in the mocked journey')
  })
  await page.route('**/api/recommendations', (route) => {
    const request = route.request()
    expect(request.postDataJSON()).toEqual({ steamid64: USER_A, limit: 20 })
    if (!session.steamId) return route.fulfill({ status: 401 })
    recommendationCalls++
    recommendationStages.push(preference)
    // Deliberately supplied fixtures, not a claim that preference maths ran here.
    return route.fulfill({ json: { total: 2, limit: 20, games: [
      { ...game, name: `Mock first — ${preference ?? 'unrated'}`, hybrid_score: 0.8 },
      { ...game, steam_app_id: 50, name: 'Mock second', hybrid_score: 0.6 },
    ] } })
  })
  await page.route('**/api/auth/logout', (route) => {
    session.steamId = null
    return route.fulfill({ status: 204, headers: { 'Set-Cookie': 'gamerec_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax' } })
  })

  await page.goto('/discover')
  await expect(page.getByRole('heading', { name: 'Discover new games', exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Library', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Sign in to continue' })).toBeVisible()
  expect(libraryCalls).toBe(0)
  expect(syncCalls).toBe(0)
  await page.getByRole('link', { name: 'Sign in with Steam', exact: true }).last().click()
  await expect(page).toHaveURL('/library')
  await expect(rows).toHaveCount(1)
  expect(loginNavigated).toBe(true)
  expect(libraryCalls).toBe(1)
  expect(syncCalls).toBe(0)
  await expect(page.getByLabel('Steam ID64', { exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
  await expect(rows).toHaveCount(3)
  await expect(page.getByText('3 stored games', { exact: true })).toBeVisible()
  await expect(page.locator('time')).toContainText('15 Nov 2026')
  expect(syncCalls).toBe(1)
  expect(libraryCalls).toBe(2)

  async function recommendations(expected: GamePreference | null, refresh = false) {
    const before = recommendationCalls
    await page.getByRole('link', { name: 'Recommendations', exact: true }).click()
    await expect(page.locator('.game-title-row h3')).toHaveText([
      `Mock first — ${expected ?? 'unrated'}`, 'Mock second',
    ])
    expect(recommendationCalls).toBe(before + 1)
    if (refresh) {
      await page.getByRole('button', { name: 'Refresh', exact: true }).click()
      await expect.poll(() => recommendationCalls).toBe(before + 2)
      await expect(page.getByRole('button', { name: 'Refresh', exact: true })).toBeEnabled()
      await expect(page.locator('.game-title-row h3').first()).toHaveText(`Mock first — ${expected ?? 'unrated'}`)
    }
    await page.getByRole('link', { name: 'Library', exact: true }).click()
    await expect(rows).toHaveCount(3)
  }
  await recommendations(null, true)
  for (const value of ['liked', 'disliked', null] as const) {
    const count = writes.length
    const action = value === 'liked' ? /^Like / : /^Dislike /
    await target.getByRole('button', { name: action }).click()
    await expect(target.getByRole('button', { name: /^Like / })).toHaveAttribute('aria-pressed', String(value === 'liked'))
    await expect(target.getByRole('button', { name: /^Dislike / })).toHaveAttribute('aria-pressed', String(value === 'disliked'))
    expect(writes).toHaveLength(count + 1)
    await page.reload()
    await expect(rows).toHaveCount(3)
    await expect(target.getByRole('button', { name: /^Like / })).toHaveAttribute('aria-pressed', String(value === 'liked'))
    await expect(target.getByRole('button', { name: /^Dislike / })).toHaveAttribute('aria-pressed', String(value === 'disliked'))
    await recommendations(value)
  }
  expect(writes).toEqual([
    { method: 'PUT', preference: 'liked' },
    { method: 'PUT', preference: 'disliked' },
    { method: 'DELETE', preference: null },
  ])
  expect(recommendationStages).toEqual([null, null, 'liked', 'disliked', null])
  expect(mutationSecurity).toHaveLength(4)
  expect(mutationSecurity.every((entry) => entry.cookie && entry.origin === frontendOrigin)).toBe(true)
  expect(syncCalls).toBe(1)
  expect(unexpected).toEqual([])
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page).toHaveURL('/discover')
  await expect(page.getByRole('heading', { name: 'Discover new games', exact: true })).toBeVisible()
  const readsBeforeLogout = libraryCalls
  await page.getByRole('link', { name: 'Library', exact: true }).click()
  await expect(rows).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Sign in to continue' })).toBeVisible()
  await page.getByRole('link', { name: 'Recommendations', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Sign in to continue' })).toBeVisible()
  expect(libraryCalls).toBe(readsBeforeLogout)
  expect(libraryCalls).toBe(8) // Initial load, sync refresh, three writes and three reloads.
  expect(recommendationCalls).toBe(5)
  await writeFile(info.outputPath('authenticated-journey.json'), JSON.stringify({
    evidence_kind: 'mocked_browser_contract',
    persistence_store: 'stateful in-memory API mock, not PostgreSQL',
    recommendation_math_executed: false,
    login_used_document_navigation: loginNavigated,
    explicit_sync_requests: syncCalls,
    library_requests: libraryCalls,
    preference_transitions: writes,
    recommendation_requests: recommendationCalls,
    recommendation_stages: recommendationStages,
    mutation_cookies_and_origins_valid: mutationSecurity.every((entry) => entry.cookie && entry.origin === frontendOrigin),
    unexpected_search_or_explanation_requests: unexpected,
    final_preference_restored: preference === null,
    logout_and_protected_reload: 'passed',
  }, null, 2))
})

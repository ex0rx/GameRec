import { mockGameDetails } from './game-details-fixtures'
import { expect, test } from '@playwright/test'
import { USER_A, game } from './recommendation-fixtures'
import { mockCurrentUser } from './auth-fixtures'

function deferred() {
  let resolve!: () => void
  const promise = new Promise<void>((release) => { resolve = release })
  return { promise, resolve }
}

const games = [
  {
    ...game,
    name: 'Z — A very long recommendation title with room for a subtitle and another adventure',
  },
  { ...game, steam_app_id: 30, name: null },
  { ...game, steam_app_id: 40, name: '   ' },
]
test.beforeEach(async ({ page }) => {
  await mockGameDetails(page, Object.fromEntries(games.map((entry) => [entry.steam_app_id, entry.name ?? `Steam app ${entry.steam_app_id}`])))
  await mockCurrentUser(page, USER_A)
  await page.route('**/api/recommendations', (route) =>
    route.fulfill({ json: { total: games.length, limit: 20, games } }),
  )
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
})

test('signed-out Recommendations require sign-in without private requests', async ({ page }) => {
  await mockCurrentUser(page, null)
  const calls: string[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/recommendations') calls.push(request.url())
  })
  await page.goto('/discover')
  await page.getByRole('link', { name: 'Recommendations', exact: true }).click()
  await expect(page).toHaveURL('/recommendations')
  await expect(page.getByRole('link', { name: 'Recommendations', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('link', { name: 'Sign in with Steam' }).last()).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(0)
  expect(calls).toEqual([])
})

test('manual identity controls are absent in the signed-in recommendation journey', async ({ page }) => {
  await page.goto('/recommendations')
  await expect(page.getByRole('article')).toHaveCount(3)
  await expect(page.getByLabel('Development Steam ID')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Load recommendations' })).toHaveCount(0)
})

test('previews real facts for at most the first three matches and offers one detail link per card', async ({ page }) => {
  const suggestions = Array.from({ length: 5 }, (_, index) => ({
    ...game, steam_app_id: game.steam_app_id + index, name: `Suggestion ${index + 1}`,
  }))
  const requestedIds: number[] = []
  await page.route('**/api/recommendations', (route) =>
    route.fulfill({ json: { total: suggestions.length, limit: 20, games: suggestions } }),
  )
  await page.route(/\/api\/games\/[0-9]+$/, (route) => {
    const id = Number(new URL(route.request().url()).pathname.split('/').at(-1))
    requestedIds.push(id)
    return id === suggestions[1].steam_app_id
      ? route.fulfill({ status: 404, json: {} })
      : route.fallback()
  })
  await page.goto('/recommendations')
  const cards = page.getByRole('article')
  await expect(cards).toHaveCount(5)
  await expect(page.locator('.recommendation-rank')).toHaveText(['1', '2', '3'])
  for (const [index, card] of (await cards.all()).entries()) {
    const rank = card.locator('.recommendation-rank')
    if (index < 3) {
      await expect(rank).toBeVisible()
      await expect(rank).toHaveText(String(index + 1))
    } else {
      await expect(rank).toHaveCount(0)
    }
  }
  await expect.poll(() => requestedIds.toSorted()).toEqual(
    suggestions.slice(0, 3).map((entry) => entry.steam_app_id),
  )
  await expect(cards.nth(0).getByText('Adventure · Co-op')).toBeVisible()
  await expect(cards.nth(2).getByText('Adventure · Co-op')).toBeVisible()
  await expect(cards.nth(1).locator('.catalogue-card-facts')).toHaveCount(0)
  await expect(cards.nth(3).locator('.catalogue-card-facts')).toHaveCount(0)
  await expect(cards.first().locator('a[href="/games/20"]')).toHaveCount(1)
  await expect(cards.first().getByRole('link', { name: 'View Suggestion 1 on Steam' })).toHaveText('Steam')
  const firstCard = cards.first()
  const cover = (await firstCard.locator('.catalogue-card-cover').boundingBox())!
  const medal = (await firstCard.locator('.recommendation-rank').boundingBox())!
  expect(medal.y).toBeCloseTo(cover.y, 0)
  expect(cover.x + cover.width - medal.x - medal.width).toBeCloseTo(8, 0)
  const explanation = (await firstCard.getByRole('button', { name: 'Why this game?' }).boundingBox())!
  const steam = (await firstCard.getByRole('link', { name: 'View Suggestion 1 on Steam' }).boundingBox())!
  expect(steam.y).toBeGreaterThanOrEqual(explanation.y + explanation.height)
  expect(steam.y - explanation.y).toBeLessThanOrEqual(28)
  expect(steam.height).toBeGreaterThanOrEqual(24)
  const bookmark = firstCard.getByRole('button', { name: 'Save Suggestion 1' })
  await expect(bookmark.locator('svg')).toHaveCSS('width', '24px')
  expect((await bookmark.boundingBox())!.width).toBeGreaterThanOrEqual(44)
})

test('valid string ID renders server order and sparse metadata without automatic explanations', async ({
  page,
}) => {
  const apiPaths: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/') && !path.startsWith('/api/auth/')) apiPaths.push(path)
  })
  const request = page.waitForRequest('**/api/recommendations')
  await page.goto('/recommendations')
  expect((await request).postDataJSON()).toEqual({ steamid64: USER_A, limit: 20 })
  await expect(page.getByRole('article')).toHaveCount(3)
  await expect(page.locator('.game-title-row h3')).toHaveText([
    games[0].name!,
    'Steam app 30',
    'Steam app 40',
  ])
  await expect(page.locator('.result-position')).toHaveText(['01', '02', '03'])
  await expect(page.getByText('3 games returned')).toBeVisible()
  await expect(page.getByLabel('Development Steam ID')).toHaveCount(0)
  expect(new URL(page.url()).search).toBe('')
  expect(await page.evaluate(() => ({ ...localStorage, ...sessionStorage }))).toEqual({})
  await expect(page.getByRole('button', { name: 'Why this game?' })).toHaveCount(3)
  await expect(page.getByRole('img', { name: 'Steam app 30: artwork unavailable' })).toBeVisible()
  const details = page.getByRole('link', { name: /^View details for/ }).first()
  await details.focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/games/20')
  await expect(page.getByRole('heading', { name: games[0].name!, exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'View on Steam', exact: true })).toHaveAttribute(
    'href', 'https://store.steampowered.com/app/20/',
  )
  await page.goBack()
  await expect(page.getByRole('article')).toHaveCount(3)
  expect(apiPaths).toContain('/api/games/20')
  expect(apiPaths.some((path) => path.includes('/explanations'))).toBe(false)
  await expect(page.getByText(/0\.7|70%|Review quality|Similarity score/)).toHaveCount(0)
})

test('refresh keeps cached recommendations visible and failures allow retry', async ({ page }) => {
  const first = deferred()
  const second = deferred()
  let calls = 0
  await page.route('**/api/recommendations', async (route) => {
    calls++
    if (calls === 1) await first.promise
    if (calls === 2) {
      await second.promise
      return route.fulfill({ status: 503, json: { detail: 'Unavailable' } })
    }
    return route.fulfill({ json: { total: 1, limit: 20, games: [
      calls > 2 ? { ...game, name: 'Updated suggestion' } : game,
    ] } })
  })
  await page.goto('/recommendations')
  await expect(page.getByLabel('Loading recommendations')).toBeVisible()
  const refresh = page.getByRole('button', { name: 'Refresh', exact: true })
  await expect(refresh).toBeDisabled()
  first.resolve()
  await expect(page.getByRole('article')).toHaveCount(1)
  expect(calls).toBe(1)

  await refresh.click()
  await expect(page.getByText('Refreshing recommendations…')).toBeVisible()
  await expect(refresh).toBeDisabled()
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.getByLabel('Loading recommendations')).toHaveCount(0)
  second.resolve()
  await expect(page.getByRole('alert')).toContainText('Showing the last results')
  await expect(page.getByRole('article')).toHaveCount(1)
  expect(calls).toBe(2)

  await refresh.click()
  await expect(page.getByRole('heading', { name: 'Updated suggestion' })).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(calls).toBe(3)
})

test('in-memory recommendations survive fresh revisits and stay visible on stale revisits', async ({ page }) => {
  const fresh = deferred()
  let calls = 0
  await page.clock.install()
  await page.route('**/api/recommendations', async (route) => {
    calls++
    if (calls === 2) await fresh.promise
    return route.fulfill({ json: { total: 1, limit: 20, games: [
      { ...game, name: `Suggestion ${calls}` },
    ] } })
  })
  const discover = page.getByRole('link', { name: 'Discover', exact: true })
  const recommendations = page.getByRole('link', { name: 'Recommendations', exact: true })

  await page.goto('/recommendations')
  await expect(page.getByRole('heading', { name: 'Suggestion 1' })).toBeVisible()
  await discover.click()
  await page.clock.fastForward(31_000)
  await recommendations.click()
  await expect(page.getByRole('heading', { name: 'Suggestion 1' })).toBeVisible()
  expect(calls).toBe(1)

  await discover.click()
  await page.clock.fastForward(90_000)
  await recommendations.click()
  await expect(page.getByText('Refreshing recommendations…')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Suggestion 1' })).toBeVisible()
  expect(calls).toBe(2)
  fresh.resolve()
  await expect(page.getByRole('heading', { name: 'Suggestion 2' })).toBeVisible()

  await page.reload()
  await expect(page.getByRole('heading', { name: 'Suggestion 3' })).toBeVisible()
  expect(calls).toBe(3)
})

test('empty recommendations do not imply an empty library', async ({ page }) => {
  await page.route('**/api/recommendations', (route) =>
    route.fulfill({ json: { total: 0, limit: 20, games: [] } }),
  )
  await page.goto('/recommendations')
  await expect(
    page.getByRole('heading', { name: 'No recommendations available yet' }),
  ).toBeVisible()
  await expect(page.getByText(/does not mean the Steam library is empty/)).toBeVisible()
})

for (const status of [404, 422, 503, 0]) {
  test(`recommendation error ${status} supports an explicit retry`, async ({ page }) => {
    let calls = 0
    await page.route('**/api/recommendations', (route) => {
      calls++
      return status
        ? route.fulfill({ status, json: { detail: 'Synthetic failure' } })
        : route.abort()
    })
    await page.goto('/recommendations')
    const message =
      status === 404
        ? 'No stored user'
        : status === 422
          ? 'Check'
          : status === 0
            ? 'Could not connect'
            : 'temporarily unavailable'
    await expect(page.getByRole('alert')).toContainText(message)
    expect(calls).toBe(1)
    await page.getByRole('button', { name: /Try again/ }).click()
    await expect.poll(() => calls).toBe(2)
    await expect(page.getByRole('article')).toHaveCount(0)
  })
}

for (const width of [320, 390, 768, 1440]) {
  test(`layout at ${width}px supports long titles, details and reduced motion`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 1000 })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/recommendations')
      await expect(page.getByRole('article')).toHaveCount(3)
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true)
    const card = page.getByRole('article').first()
    const bounds = await card.boundingBox()
    expect(bounds!.width).toBeGreaterThan(150)
    expect(await card.evaluate((element) => getComputedStyle(element).animationDuration)).toBe('0s')
    await page
      .getByRole('link', { name: /^View details for/ })
      .first()
      .click()
    await expect(page).toHaveURL('/games/20')
    await expect(page.getByRole('heading', { name: games[0].name!, exact: true })).toBeVisible()
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true)
    await page.goBack()
    await page.getByRole('link', { name: 'Discover', exact: true }).click()
    await page.getByRole('link', { name: width <= 560 ? 'For you' : 'Recommendations', exact: true }).click()
    await expect(page.getByRole('article')).toHaveCount(3)
  })
}

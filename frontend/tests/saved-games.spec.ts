import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { changeCurrentUser, mockCurrentUser } from './auth-fixtures'
import { mockGameDetails } from './game-details-fixtures'
import { game, USER_A, USER_B } from './recommendation-fixtures'

const api = '/api/users/me/saved-games'
const adventure = 'Stored adventure'
const games = [
  { ...game, name: adventure },
  { ...game, steam_app_id: 21, name: 'Quiet expedition' },
]

function save(page: Page, name = adventure) {
  return page.getByRole('button', { name: `Save ${name}`, exact: true })
}

function unsave(page: Page, name = adventure) {
  return page.getByRole('button', { name: `Unsave ${name}`, exact: true })
}

function deferred() {
  let release!: () => void
  const held = new Promise<void>((resolve) => { release = resolve })
  return { held, release }
}

async function setup(page: Page, steamId: string | null = USER_A) {
  const session = await mockCurrentUser(page, steamId)
  const saves = new Map([[USER_A, new Set<number>()], [USER_B, new Set<number>()]])
  const requests = { status: [] as number[][], pages: [] as number[], writes: [] as string[] }
  const state = { writeStatus: 204, listStatus: 200, holdWrite: null as Promise<void> | null }
  await mockGameDetails(page, { 20: adventure, 21: 'Quiet expedition' })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.route('**/api/recommendations', (route) => route.fulfill({
    json: { total: games.length, limit: 20, games },
  }))
  await page.route('**/api/search/games?**', (route) => route.fulfill({
    json: { total: games.length, limit: 20, query: 'adventure', games },
  }))
  await page.route('**/api/auth/logout', (route) => {
    session.steamId = null
    return route.fulfill({ status: 204 })
  })
  await page.route((url) => url.pathname === api || url.pathname.startsWith(`${api}/`), async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const account = session.steamId
    const saved = account ? saves.get(account) : undefined
    if (!saved) return route.fulfill({ status: 401 })
    if (url.pathname === `${api}/status`) {
      const ids = url.searchParams.getAll('app_ids').map(Number)
      requests.status.push(ids)
      return route.fulfill({ json: { saved_app_ids: ids.filter((id) => saved.has(id)) } })
    }
    if (url.pathname === api) {
      const limit = Number(url.searchParams.get('limit') ?? '50')
      const offset = Number(url.searchParams.get('offset') ?? '0')
      requests.pages.push(offset)
      if (state.listStatus !== 200) return route.fulfill({ status: state.listStatus })
      const ordered = Array.from(saved).reverse()
      return route.fulfill({
        json: {
          total: ordered.length, limit, offset,
          games: ordered.slice(offset, offset + limit).map((id) => ({
            steam_app_id: id,
            name: games.find((entry) => entry.steam_app_id === id)?.name ?? `Saved game ${id}`,
            genres: ['Adventure'],
            release_date: '2020-12-10',
            created_at: '2026-11-19T12:00:00Z',
          })),
        },
      })
    }
    const appId = Number(url.pathname.split('/').at(-1))
    requests.writes.push(request.method())
    if (state.holdWrite) await state.holdWrite
    if (state.writeStatus === 204) {
      if (request.method() === 'PUT') saved.add(appId)
      if (request.method() === 'DELETE') saved.delete(appId)
    }
    return route.fulfill({ status: state.writeStatus }).catch(() => {})
  })
  return { session, saves, requests, state }
}

function primaryLink(page: Page, name: string) {
  return page.getByRole('navigation', { name: 'Primary navigation' }).getByRole('link', { name, exact: true })
}

test('an unowned game can be saved on Details, reflected on cards and removed from Saved Games', async ({ page }) => {
  const { requests } = await setup(page)
  const unexpected: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.includes('/preferences/') || path.endsWith('/sync') || path.includes('/explanations')) unexpected.push(path)
  })
  await page.goto('/games/20')
  await expect(page.getByText('Not in your stored library', { exact: true })).toBeVisible()
  await save(page).click()
  await expect(unsave(page)).toBeEnabled()
  await expect(page).toHaveURL('/games/20')

  await primaryLink(page, 'Recommendations').click()
  await expect(unsave(page)).toBeEnabled()
  const bookmark = save(page, 'Quiet expedition')
  await expect(bookmark).toBeEnabled()
  const cover = page.getByRole('link', { name: 'View details for Quiet expedition', exact: true })
  const title = page.getByRole('heading', { name: 'Quiet expedition', exact: true })
  const coverBox = (await cover.boundingBox())!
  const titleBox = (await title.boundingBox())!
  const bookmarkBox = (await bookmark.boundingBox())!
  expect(bookmarkBox.y).toBeGreaterThan(coverBox.y + coverBox.height)
  expect(bookmarkBox.y + bookmarkBox.height / 2).toBeCloseTo(titleBox.y + titleBox.height / 2, 0)
  expect(bookmarkBox.x + bookmarkBox.width).toBeCloseTo(coverBox.x + coverBox.width, 0)
  await bookmark.click()
  await expect(unsave(page, 'Quiet expedition')).toHaveAttribute('aria-pressed', 'true')
  await expect(page).toHaveURL('/recommendations')
  await unsave(page, 'Quiet expedition').click()
  await expect(bookmark).toBeEnabled()
  expect(requests.status).toContainEqual([20, 21])

  await page.goto('/discover?query=adventure')
  await expect(unsave(page)).toBeEnabled()
  await primaryLink(page, 'Saved Games').click()
  await expect(page.getByRole('heading', { name: 'Saved Games', exact: true })).toBeVisible()
  await page.reload()
  await expect(unsave(page)).toBeEnabled()
  await page.getByRole('link', { name: adventure, exact: true }).click()
  await expect(page).toHaveURL('/games/20')
  await page.getByRole('link', { name: 'Back to Saved Games', exact: true }).click()
  await expect(page).toHaveURL('/saved-games')
  await unsave(page).click()
  await expect(page.getByText(/haven[’']t saved any games yet/i)).toBeVisible()
  expect(requests.writes).toEqual(['PUT', 'PUT', 'DELETE', 'DELETE'])
  expect(unexpected).toEqual([])
})

test('signed-out game details offer Steam sign-in without reading or writing saved state', async ({ page }) => {
  const data = await setup(page, null)
  const requests: string[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname.startsWith(api)) requests.push(request.method())
  })
  await page.route('**/api/auth/steam/login', (route) => {
    data.session.steamId = USER_A
    return route.fulfill({ status: 302, headers: { Location: '/' } })
  })
  await page.goto('/games/20')
  await save(page).click()
  const signIn = page.getByRole('main').getByRole('link', { name: 'Sign in with Steam', exact: true })
  await expect(signIn).toBeVisible()
  await expect(page.getByRole('heading', { name: adventure, exact: true })).toBeVisible()
  expect(requests).toEqual([])
  await signIn.click()
  await expect(page).toHaveURL('/games/20')
  await expect(save(page)).toBeEnabled()
  expect(data.requests.writes).toEqual([])
})

test('failing writes retain confirmed state, and a pending retry prevents duplicate saves', async ({ page }) => {
  const data = await setup(page)
  data.state.writeStatus = 503
  await page.goto('/games/20')
  await save(page).click()
  await expect(page.getByRole('main').getByRole('alert')).toBeVisible()
  await expect(save(page)).toBeEnabled()
  expect(data.requests.writes).toEqual(['PUT'])

  const pending = deferred()
  data.state.writeStatus = 204
  data.state.holdWrite = pending.held
  const retry = page.getByRole('main').getByRole('button', { name: /retry|try again/i })
  await retry.click()
  try {
    await expect.poll(() => data.requests.writes).toEqual(['PUT', 'PUT'])
    await expect(save(page)).toBeDisabled()
  } finally {
    pending.release()
  }
  await expect(unsave(page)).toBeEnabled()
  expect(data.requests.writes).toEqual(['PUT', 'PUT'])
})

test('removing the only item on the last page returns to the previous available page', async ({ page }) => {
  const data = await setup(page)
  const saved = data.saves.get(USER_A)!
  for (let id = 20; id <= 70; id++) saved.add(id)
  await page.goto('/saved-games?page=2')
  await expect(unsave(page)).toBeEnabled()
  expect(data.requests.pages).toContain(50)
  await unsave(page).click()
  await expect(page).toHaveURL('/saved-games')
  await expect(unsave(page, 'Saved game 70')).toBeEnabled()
  await expect(unsave(page)).toHaveCount(0)
  expect(data.requests.pages).toContain(0)
})

test('a late save from an earlier session cannot appear after switching accounts and signing out', async ({ page }) => {
  const data = await setup(page)
  await page.goto('/games/20')
  await expect(save(page)).toBeEnabled()
  const pending = deferred()
  data.state.holdWrite = pending.held
  await save(page).click()
  try {
    await expect.poll(() => data.requests.writes).toEqual(['PUT'])
    await changeCurrentUser(page, data.session, USER_B)
    await expect(save(page)).toBeEnabled()
    await primaryLink(page, 'Saved Games').click()
    await expect(page.getByText(/haven[’']t saved any games yet/i)).toBeVisible()
  } finally {
    pending.release()
  }
  await expect.poll(() => data.saves.get(USER_A)?.has(20)).toBe(true)
  await expect(page.getByText(/haven[’']t saved any games yet/i)).toBeVisible()
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page).toHaveURL('/discover')
  await page.goto('/saved-games')
  await expect(page.getByRole('main').getByRole('link', { name: 'Sign in with Steam', exact: true })).toBeVisible()
  await expect(unsave(page)).toHaveCount(0)
})

test('an obsolete status response cannot mark a game saved for a different account', async ({ page }) => {
  const data = await setup(page)
  const pending = deferred()
  const settled = deferred()
  let started = false
  await page.route((url) => url.pathname === `${api}/status`, async (route) => {
    if (data.session.steamId !== USER_A) return route.fallback()
    started = true
    try {
      await pending.held
      await route.fulfill({ json: { saved_app_ids: [20] } }).catch(() => {})
    } finally {
      settled.release()
    }
  })
  await page.goto('/games/20')
  try {
    await expect.poll(() => started).toBe(true)
    await changeCurrentUser(page, data.session, USER_B)
    await expect(save(page)).toBeEnabled()
  } finally {
    pending.release()
  }
  await settled.held
  await expect(save(page)).toBeEnabled()
  await expect(unsave(page)).toHaveCount(0)
})

test('saved list load errors can be retried and populated layouts fit desktop and mobile', async ({ page }) => {
  const data = await setup(page)
  data.saves.get(USER_A)?.add(20).add(21)
  data.state.listStatus = 503
  await page.goto('/saved-games')
  const retry = page.getByRole('main').getByRole('button', { name: /retry|try again/i })
  await expect(retry).toBeVisible()
  data.state.listStatus = 200
  await retry.click()
  await expect(unsave(page)).toBeEnabled()
  await expect(page.getByText('Adventure', { exact: true }).first()).toBeVisible()
  for (const [name, width] of [['desktop', 1440], ['mobile', 390]] as const) {
    await page.setViewportSize({ width, height: 1024 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: `live-results/saved-games/${name}.png`, fullPage: true, animations: 'disabled' })
  }
})

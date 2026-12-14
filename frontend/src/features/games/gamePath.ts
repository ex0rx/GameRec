const MAX_APP_ID = 2 ** 31 - 1

export function parseSteamAppId(value: string | undefined): number | null {
  if (!value || !/^[0-9]+$/.test(value)) return null
  const id = Number(value)
  return Number.isSafeInteger(id) && id > 0 && id <= MAX_APP_ID ? id : null
}

export function gamePath(appId: number): string {
  return `/games/${appId}`
}

const syncFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  timeZone: 'UTC',
  timeZoneName: 'short',
})

export function formatLibrarySyncTime(timestamp: string | null): string {
  if (!timestamp) return 'Sync time unavailable'
  const date = new Date(timestamp)
  return Number.isFinite(date.getTime()) ? syncFormat.format(date) : 'Sync time unavailable'
}

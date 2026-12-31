// A repeating schedule in the words of people. The server knows cron patterns; this translates the usual ones.

export type Rhythm = {
  every: 'WORKDAY' | 'DAY' | 'WEEK' | 'MONTH' | 'HOUR' | 'OTHER'
  /** For example 09:00. Every hour: only its minutes count. */
  time: string
  /** 1 (Monday) to 7 (Sunday) */
  weekday: string
  /** 1 to 31, or L for the last one */
  day: string
  /** The pattern of any other schedule: minute, hour, day of the month, month, weekday */
  cron: string
}

export const EVERY: { value: Rhythm['every']; label: string }[] = [
  { value: 'WORKDAY', label: 'Monday to Friday' },
  { value: 'DAY', label: 'Every day' },
  { value: 'WEEK', label: 'Every week' },
  { value: 'MONTH', label: 'Every month' },
  { value: 'HOUR', label: 'Every hour' },
  { value: 'OTHER', label: 'Another pattern (cron)' },
]
export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].map((label, i) => ({ value: String(i + 1), label }))
export const MONTH_DAYS = [...Array.from({ length: 31 }, (_, i) => ({ value: String(i + 1), label: String(i + 1) })), { value: 'L', label: 'Last day' }]

/** The cron pattern; empty while the time is missing. */
export function cronOf(r: Rhythm): string {
  if (r.every === 'OTHER') return r.cron.trim()
  if (!/^\d\d:\d\d/.test(r.time)) return ''
  const [hour, minute] = r.time.split(':').map(Number)
  if (r.every === 'HOUR') return `${minute} * * * *`
  return `${minute} ${hour} ${r.every === 'MONTH' ? r.day : '*'} * ${{ WORKDAY: '1-5', DAY: '*', WEEK: r.weekday, MONTH: '*' }[r.every]}`
}

export function rhythmOf(cron: string): Rhythm {
  // The server puts the seconds in front, which are always 0.
  const pattern = cron.trim().replace(/^0 (?=\S+ \S+ \S+ \S+ \S+$)/, '')
  const other: Rhythm = { every: 'OTHER', time: '09:00', weekday: '1', day: '1', cron: pattern }
  const [, minute, hour, day, weekday] = pattern.match(/^(\d{1,2}) (\*|\d{1,2}) (\*|L|\d{1,2}) \* (\*|[0-7]|1-5)$/) ?? []
  if (minute === undefined || (hour === '*' && (day !== '*' || weekday !== '*')) || (day !== '*' && weekday !== '*')) return other
  const time = `${(hour === '*' ? '0' : hour).padStart(2, '0')}:${minute.padStart(2, '0')}`
  if (hour === '*') return { ...other, every: 'HOUR', time }
  if (day !== '*') return { ...other, every: 'MONTH', time, day }
  if (weekday === '*') return { ...other, every: 'DAY', time }
  return weekday === '1-5' ? { ...other, every: 'WORKDAY', time } : { ...other, every: 'WEEK', time, weekday: weekday === '0' ? '7' : weekday }
}

export function inWords(cron: string): string {
  const r = rhythmOf(cron)
  switch (r.every) {
    case 'OTHER':
      return `Cron ${r.cron}`
    case 'HOUR':
      return `Every hour at minute ${Number(r.time.slice(3))}`
    case 'WEEK':
      return `Every ${WEEKDAYS[Number(r.weekday) - 1].label} at ${r.time}`
    case 'MONTH':
      return r.day === 'L' ? `On the last day of every month at ${r.time}` : `On day ${r.day} of every month at ${r.time}`
    default:
      return `${EVERY.find((e) => e.value === r.every)!.label} at ${r.time}`
  }
}

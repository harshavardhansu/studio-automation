import { describe, expect, it } from 'vitest'
import { cronOf, inWords, rhythmOf } from './schedule'

const rhythm = { every: 'WORKDAY', time: '09:05', weekday: '1', day: '1', cron: '' } as const

describe('schedules in words', () => {
  it.each([
    [rhythm, '5 9 * * 1-5', 'Monday to Friday at 09:05'],
    [{ ...rhythm, every: 'DAY' } as const, '5 9 * * *', 'Every day at 09:05'],
    [{ ...rhythm, every: 'WEEK', weekday: '7' } as const, '5 9 * * 7', 'Every Sunday at 09:05'],
    [{ ...rhythm, every: 'MONTH', day: '31' } as const, '5 9 31 * *', 'On day 31 of every month at 09:05'],
    [{ ...rhythm, every: 'MONTH', day: 'L' } as const, '5 9 L * *', 'On the last day of every month at 09:05'],
    [{ ...rhythm, every: 'HOUR', time: '00:30' } as const, '30 * * * *', 'Every hour at minute 30'],
    [{ ...rhythm, every: 'OTHER', time: '09:00', cron: '*/10 8-17 * * 1-5' } as const, '*/10 8-17 * * 1-5', 'Cron */10 8-17 * * 1-5'],
  ])('%o', (entered, cron, words) => {
    expect(cronOf(entered)).toBe(cron)
    // As the server returns it, with the seconds.
    expect(rhythmOf(`0 ${cron}`)).toMatchObject({ every: entered.every, time: entered.time })
    expect(cronOf(rhythmOf(`0 ${cron}`))).toBe(cron)
    expect(inWords(`0 ${cron}`)).toBe(words)
  })

  it('leaves alone what has no simple words', () => {
    for (const cron of ['0 9 1 * 1', '5 * 1 * *', '0 9 * 2 *', '0 9,12 * * *', '@daily', '0 9 1W * *']) {
      expect(rhythmOf(cron)).toMatchObject({ every: 'OTHER', cron })
      expect(cronOf(rhythmOf(cron))).toBe(cron)
    }
    expect(rhythmOf('0 9 * * 0')).toMatchObject({ every: 'WEEK', weekday: '7' })
  })

  it('has no pattern while the time is missing', () => expect(cronOf({ ...rhythm, time: '' })).toBe(''))
})

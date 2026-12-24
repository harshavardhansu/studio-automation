import { expect, it } from 'vitest'
import { lastDays, money, seconds, ticks } from './insights'

it('writes times as people say them', () => {
  expect([null, 0.04, 3.24, 42.4, 61, 3600, 7805].map(seconds)).toEqual(['—', '0 s', '3.2 s', '42 s', '1 min 1 s', '1 h', '2 h 10 min'])
})

it('ends the axis at a round number at or above the largest value', () => {
  expect(ticks(0)).toEqual([0, 1])
  expect(ticks(3)).toEqual([0, 1, 2, 3])
  expect(ticks(17)).toEqual([0, 5, 10, 15, 20])
  expect(ticks(930)).toEqual([0, 500, 1000])
})

it('counts the last days in local time, both ends included', () => {
  expect(lastDays(7, new Date(2026, 11, 24, 0, 30))).toEqual(['2026-12-18', '2026-12-24'])
  expect(lastDays(1, new Date(2026, 0, 1, 23, 59))).toEqual(['2026-01-01', '2026-01-01'])
})

it('does not show an unknown amount as zero', () => {
  expect(money(null, 'EUR')).toBe('—')
  expect(money(0, 'EUR')).toContain('0')
})

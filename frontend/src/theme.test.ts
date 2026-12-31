import { DEFAULT_THEME } from '@mantine/core'
import { expect, it } from 'vitest'
import { COLORS, DARK, LIGHT } from './theme'

function light(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
function contrast(a: string, b: string): number {
  const [x, y] = [light(a), light(b)].sort((p, q) => q - p)
  return (x + 0.05) / (y + 0.05)
}
const { gray, dark, blue } = DEFAULT_THEME.colors

it.each(Object.entries(COLORS))('%s can be read as text, on its own light background and under white text', (name, { text, filled }) => {
  for (const surface of ['#ffffff', gray[0], gray[1], DEFAULT_THEME.colors[name][1]]) expect(contrast(text, surface), surface).toBeGreaterThanOrEqual(4.5)
  expect(contrast('#ffffff', filled)).toBeGreaterThanOrEqual(4.5)
})

it('keeps notes, links and errors readable on every surface', () => {
  for (const color of [LIGHT.dimmed, LIGHT.anchor, LIGHT.error]) for (const surface of ['#ffffff', gray[0], gray[1]]) expect(contrast(color, surface), `${color} on ${surface}`).toBeGreaterThanOrEqual(4.5)
  for (const color of [LIGHT.dimmed, LIGHT.anchor]) expect(contrast(color, blue[1]), color).toBeGreaterThanOrEqual(4.5)
  expect(contrast(LIGHT.placeholder, '#ffffff')).toBeGreaterThanOrEqual(4.5)
  for (const color of Object.values(DARK)) for (const surface of [dark[7], dark[6]]) expect(contrast(color, surface), `${color} on ${surface}`).toBeGreaterThanOrEqual(4.5)
})

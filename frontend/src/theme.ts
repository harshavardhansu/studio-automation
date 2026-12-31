import { Badge, createTheme, Drawer, Modal, Notification, Pagination, type CSSVariablesResolver } from '@mantine/core'

/**
 * Some of Mantine's own colors are too pale to read. These reach a contrast of 4.5 (WCAG 2.2, level AA) where the pages
 * use them; `theme.test.ts` checks it.
 */
type Shades = { text: string; filled: string }
export const COLORS: Record<string, Shades> = {
  gray: { text: '#212529', filled: '#5c636a' },
  red: { text: '#b92525', filled: '#d42c2c' },
  pink: { text: '#a61e4d', filled: '#c2255c' },
  grape: { text: '#862e9c', filled: '#9c36b5' },
  violet: { text: '#5f3dc4', filled: '#6741d9' },
  indigo: { text: '#364fc7', filled: '#3b5bdb' },
  blue: { text: '#1864ab', filled: '#1971c2' },
  cyan: { text: '#0b7285', filled: '#0c8093' },
  teal: { text: '#087a57', filled: '#08855f' },
  green: { text: '#267b37', filled: '#28863a' },
  lime: { text: '#4b790b', filled: '#4f810c' },
  yellow: { text: '#a85700', filled: '#aa6300' },
  orange: { text: '#b03a0c', filled: '#c84d0a' },
}
export const LIGHT = { dimmed: '#5c636a', placeholder: '#6f767d', anchor: '#1864ab', error: '#b92525' }
export const DARK = { dimmed: '#a6a6a6', placeholder: '#9a9a9a', error: '#ff8787' }

const darker = (hex: string) => `#${[1, 3, 5].map((i) => Math.round(parseInt(hex.slice(i, i + 2), 16) * 0.88).toString(16).padStart(2, '0')).join('')}`
const own = (names: Record<string, string>) => Object.fromEntries(Object.entries(names).map(([k, v]) => [`--mantine-color-${k}`, v]))
const filled = Object.entries(COLORS).flatMap(([c, s]) => [[`--mantine-color-${c}-filled`, s.filled], [`--mantine-color-${c}-filled-hover`, darker(s.filled)]])

export const cssVariables: CSSVariablesResolver = () => ({
  variables: {},
  light: {
    ...own(LIGHT),
    ...Object.fromEntries(filled),
    ...Object.fromEntries(Object.entries(COLORS).flatMap(([c, s]) => [[`--mantine-color-${c}-light-color`, s.text], [`--mantine-color-${c}-text`, s.text], [`--mantine-color-${c}-outline`, s.filled]])),
  },
  dark: { ...own(DARK), ...Object.fromEntries(filled) },
})

const named = { closeButtonProps: { 'aria-label': 'Close' } }

export const theme = createTheme({
  // The filled buttons and the marks of what is selected; 6, the usual one, is too pale for white text.
  primaryShade: { light: 8, dark: 8 },
  components: {
    // A narrow table must not cut "WAITING FOR APPROVAL" down to "WA...".
    Badge: Badge.extend({ styles: { root: { flexShrink: 0, minWidth: 'max-content' } } }),
    // Buttons that only show a cross or an arrow need a name for screen readers.
    Modal: Modal.extend({ defaultProps: named }),
    Drawer: Drawer.extend({ defaultProps: named }),
    Notification: Notification.extend({ defaultProps: named }),
    Pagination: Pagination.extend({
      defaultProps: {
        getControlProps: (control) => ({ 'aria-label': `${control[0].toUpperCase()}${control.slice(1)} page` }),
        getItemProps: (page) => ({ 'aria-label': `Page ${page}` }),
      },
    }),
  },
})

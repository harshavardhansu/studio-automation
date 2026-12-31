import { MantineProvider } from '@mantine/core'
import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { OwnWord, QueryState } from './common'

it('shows words that people chose as they wrote them', () => {
  render(
    <MantineProvider>
      <OwnWord>iPhone orders</OwnWord>
    </MantineProvider>,
  )
  expect(getComputedStyle(screen.getByText('iPhone orders').parentElement!).textTransform).toBe('none')
})

it('gives a page a title although its content could not be loaded', () => {
  render(
    <MantineProvider>
      <QueryState query={{ isPending: false, error: new Error('Worker not found.'), data: undefined }} page="Worker">
        {() => null}
      </QueryState>
    </MantineProvider>,
  )
  expect(screen.getByRole('heading', { level: 1, name: 'Worker' })).toBeTruthy()
  expect(screen.getByText('Worker not found.')).toBeTruthy()
})

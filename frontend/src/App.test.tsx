import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'

afterEach(() => vi.unstubAllGlobals())

it('shows the product name and the backend status it actually observed', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ json: async () => ({ status: 'UP' }) })))
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <App />
      </QueryClientProvider>
    </MantineProvider>,
  )
  expect(screen.getByText('STUDIO AUTOMATION')).toBeInTheDocument()
  expect(await screen.findByText('UP')).toBeInTheDocument()
})

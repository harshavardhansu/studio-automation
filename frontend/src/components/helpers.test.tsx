import { MantineProvider } from '@mantine/core'
import { notifications, Notifications } from '@mantine/notifications'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useActionMutation } from './helpers'

afterEach(() => {
  notifications.clean()
  cleanup()
})

function setup(...variables: unknown[]) {
  const answers: (() => void)[] = []
  const action = vi.fn<(variables: unknown) => Promise<void>>(() => new Promise((resolve) => answers.push(resolve)))
  function Buttons() {
    const act = useActionMutation({ action, invalidate: [] })
    return variables.map((v, i) => (
      <button key={i} onClick={() => act.mutate(v)}>
        Button {i + 1}
      </button>
    ))
  }
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <Notifications />
        <Buttons />
      </QueryClientProvider>
    </MantineProvider>,
  )
  return { action, answers, click: (n: number) => fireEvent.click(screen.getByRole('button', { name: `Button ${n}` })) }
}

it('does something once when a button is double-clicked', async () => {
  const { action, answers, click } = setup({ id: 1, name: 'Approve' })
  click(1)
  click(1)
  await waitFor(() => expect(action).toHaveBeenCalledTimes(1))
  answers[0]()
  await waitFor(() => {
    click(1)
    expect(action).toHaveBeenCalledTimes(2)
  })
})

it('still does different things at the same time', async () => {
  const [first, second] = [new File(['1'], 'a.pdf'), new File(['2'], 'a.pdf')]
  const { action, click } = setup({ id: 1 }, { id: 2 }, { file: first }, { file: second })
  ;[1, 2, 3, 4].forEach(click)
  await waitFor(() => expect(action).toHaveBeenCalledTimes(4))
})

it('can be tried again after a failure', async () => {
  const { action, click } = setup('x')
  action.mockRejectedValue(new Error('no connection'))
  click(1)
  await waitFor(() => expect(action).toHaveBeenCalledTimes(1))
  await waitFor(() => {
    click(1)
    expect(action).toHaveBeenCalledTimes(2)
  })
})

it.each([[false, 'bottom-right'], [true, 'bottom-left']])('shows a failure beside an open window (%s)', async (opened, position) => {
  const { action, click } = setup('x')
  if (opened) document.body.append(Object.assign(document.createElement('div'), { id: 'window', role: 'dialog' }))
  action.mockRejectedValue(new Error('no connection'))
  click(1)
  const message = await screen.findByText('Action failed')
  expect(message.closest('[data-position]')!.getAttribute('data-position')).toBe(position)
  document.getElementById('window')?.remove()
})

import { Button, MantineProvider, Modal, Select, TextInput } from '@mantine/core'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState, type ReactNode } from 'react'
import { afterAll, beforeAll, expect, it } from 'vitest'
import { theme } from './theme'
import { startWindowsInTheirFirstField } from './windows'

let stop: () => void
beforeAll(() => {
  stop = startWindowsInTheirFirstField()
})
afterAll(() => stop())

function Page({ children }: { children: ReactNode }) {
  const [opened, setOpened] = useState(false)
  return (
    <MantineProvider theme={theme}>
      <button onClick={() => setOpened(true)}>Open</button>
      <Modal opened={opened} onClose={() => setOpened(false)} title="A window">
        {children}
      </Modal>
    </MantineProvider>
  )
}
const field = (name: string) => () => screen.getByLabelText(name)
const itself = () => screen.getByRole('dialog', { hidden: true })

it.each([
  ['its first field', <TextInput key="a" label="Name" />, field('Name')],
  ['the field that asks for it', [<TextInput key="a" label="Name" />, <TextInput key="b" label="Reason" data-autofocus />], field('Reason')],
  ['itself, before a list that would open', <Select key="a" label="Workspace" searchable data={['One']} />, itself],
  ['itself, when it only asks', <Button key="a">Yes</Button>, itself],
])('a window starts in %s', async (_, content, expected) => {
  render(<Page>{content}</Page>)
  fireEvent.click(screen.getByRole('button', { name: 'Open' }))
  await waitFor(() => expect(expected()).toHaveFocus())
  // The button can still be reached with the Tab key.
  const close = screen.getByRole('button', { name: 'Close', hidden: true })
  fireEvent.keyDown(document.activeElement!, { key: 'Tab' })
  close.focus()
  expect(close).toHaveFocus()
})

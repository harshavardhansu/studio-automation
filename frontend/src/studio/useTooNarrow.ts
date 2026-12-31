import { useMediaQuery } from '@mantine/hooks'
import { useState } from 'react'

/**
 * Whether the screen is too narrow to draw on. Once it has been wide enough, the answer stays no: nobody may lose a
 * workflow that is not saved yet because the window gets smaller.
 */
export function useTooNarrow(): boolean {
  const narrow = useMediaQuery('(max-width: 48em)', undefined, { getInitialValueInEffect: false })
  const [opened, setOpened] = useState(!narrow)
  if (!narrow && !opened) setOpened(true)
  return !opened
}

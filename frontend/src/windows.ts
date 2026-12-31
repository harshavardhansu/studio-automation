let tabbing = false

function startInFirstField(event: FocusEvent) {
  const button = event.target as HTMLElement
  const opened = button.closest<HTMLElement>('[role="dialog"]')
  if (tabbing || !opened || !button.matches('.mantine-Modal-close, .mantine-Drawer-close')) return
  const field = opened.querySelector<HTMLInputElement>('input:not([type="hidden"], [type="file"], :disabled), textarea:not(:disabled)')
  // A list that can be searched would open by itself.
  const opens = field?.getAttribute('role') === 'combobox' && !field.readOnly
  ;(field && !opens ? field : opened).focus()
}

function noteTab(event: KeyboardEvent) {
  if (event.key !== 'Tab') return
  tabbing = true
  setTimeout(() => (tabbing = false))
}

/**
 * Every window starts in its first field. By itself it would start on the button that closes it: what somebody types
 * would be lost, and Enter would close the window. With the Tab key, people still reach that button.
 */
export function startWindowsInTheirFirstField() {
  document.addEventListener('keydown', noteTab, true)
  document.addEventListener('focusin', startInFirstField)
  return () => {
    document.removeEventListener('keydown', noteTab, true)
    document.removeEventListener('focusin', startInFirstField)
  }
}

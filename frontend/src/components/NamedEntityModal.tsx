import { Button, Group, Modal, Select, Stack, TextInput, Textarea } from '@mantine/core'
import { useState } from 'react'
import type { Lifecycle } from '../api/types'

export type NamedEntityValues = { name: string; description: string; status: Lifecycle }

/** Create/edit form for entities that have a name, a description and an active/archived status. */
export function NamedEntityModal({
  opened,
  onClose,
  title,
  initial,
  showStatus,
  submitting,
  onSubmit,
  children,
}: {
  opened: boolean
  onClose: () => void
  title: string
  initial?: Partial<NamedEntityValues>
  showStatus?: boolean
  submitting: boolean
  onSubmit: (values: NamedEntityValues) => void
  children?: React.ReactNode
}) {
  return (
    <Modal opened={opened} onClose={onClose} title={title}>
      <NamedEntityForm initial={initial} showStatus={showStatus} submitting={submitting} onSubmit={onSubmit} onClose={onClose}>
        {children}
      </NamedEntityForm>
    </Modal>
  )
}

/** Mounted afresh each time the modal opens, so it starts from {initial}. */
function NamedEntityForm({
  initial,
  showStatus,
  submitting,
  onSubmit,
  onClose,
  children,
}: {
  initial?: Partial<NamedEntityValues>
  showStatus?: boolean
  submitting: boolean
  onSubmit: (values: NamedEntityValues) => void
  onClose: () => void
  children?: React.ReactNode
}) {
  const [values, setValues] = useState<NamedEntityValues>({
    name: initial?.name ?? '',
    description: initial?.description ?? '',
    status: initial?.status ?? 'ACTIVE',
  })
  return (
  <form
    onSubmit={(event) => {
      event.preventDefault()
      onSubmit(values)
    }}
  >
    <Stack>
      <TextInput
        label="Name"
        required
        maxLength={100}
        value={values.name}
        onChange={(e) => setValues({ ...values, name: e.currentTarget.value })}
        data-autofocus
      />
      <Textarea
        label="Description"
        autosize
        minRows={2}
        maxLength={2000}
        value={values.description}
        onChange={(e) => setValues({ ...values, description: e.currentTarget.value })}
      />
      {children}
      {showStatus && (
        <Select
          label="Status"
          data={['ACTIVE', 'ARCHIVED']}
          value={values.status}
          onChange={(value) => value && setValues({ ...values, status: value as Lifecycle })}
          allowDeselect={false}
        />
      )}
      <Group justify="flex-end">
        <Button variant="default" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" loading={submitting} disabled={!values.name.trim()}>
          Save
        </Button>
      </Group>
    </Stack>
  </form>
  )
}

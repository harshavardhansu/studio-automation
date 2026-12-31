import { Button, Group, Select, Stack, TagsInput, TextInput, Textarea } from '@mantine/core'
import { useState } from 'react'
import type { Criticality, Lifecycle, Member } from '../api/types'
import { Row } from './common'
import type { AutomationFormValues } from './helpers'

export type { AutomationFormValues }

/** Metadata form for an automation. Owner choices come from the tenant's members when visible. */
export function AutomationForm({
  initial,
  members,
  showStatus,
  submitting,
  onSubmit,
  onCancel,
  children,
}: {
  initial: AutomationFormValues
  members: Member[] | undefined
  showStatus?: boolean
  submitting: boolean
  onSubmit: (values: AutomationFormValues) => void
  onCancel: () => void
  children?: React.ReactNode
}) {
  const [values, setValues] = useState(initial)
  const set = <K extends keyof AutomationFormValues>(key: K, value: AutomationFormValues[K]) => setValues({ ...values, [key]: value })

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit(values)
      }}
    >
      <Stack>
        {children}
        <TextInput label="Name" required maxLength={150} value={values.name} onChange={(e) => set('name', e.currentTarget.value)} />
        <Textarea
          label="Description"
          autosize
          minRows={2}
          maxLength={4000}
          value={values.description}
          onChange={(e) => set('description', e.currentTarget.value)}
        />
        <TextInput
          label="Business process"
          maxLength={200}
          value={values.businessProcess}
          onChange={(e) => set('businessProcess', e.currentTarget.value)}
        />
        <Row>
          <Select
            label="Criticality"
            data={['LOW', 'MEDIUM', 'HIGH', 'CRITICAL']}
            value={values.criticality}
            onChange={(value) => value && set('criticality', value as Criticality)}
            allowDeselect={false}
          />
          {members ? (
            <Select
              label="Owner"
              clearable
              searchable
              data={members.map((m) => ({ value: m.userId, label: `${m.displayName} (${m.email})` }))}
              value={values.ownerUserId}
              onChange={(value) => set('ownerUserId', value)}
            />
          ) : null}
        </Row>
        <TagsInput label="Tags" maxTags={20} value={values.tags} onChange={(tags) => set('tags', tags)} />
        {showStatus && (
          <Select
            label="Status"
            data={['ACTIVE', 'ARCHIVED']}
            value={values.status}
            onChange={(value) => value && set('status', value as Lifecycle)}
            allowDeselect={false}
          />
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onCancel}>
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

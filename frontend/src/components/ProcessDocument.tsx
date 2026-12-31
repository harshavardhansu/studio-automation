import { Button, Group, Modal, Select, Stack } from '@mantine/core'
import { useNavigate } from 'react-router'
import type { StoredDocument } from '../api/types'
import { useActionMutation } from './helpers'
import { useProcessing } from './processing'

/** The fields for the choice of an automation. */
export function ProcessingFields({ state, optional = false }: { state: ReturnType<typeof useProcessing>; optional?: boolean }) {
  return (
    <>
      <Select
        label="Process it with"
        description="Starts the newest version of an automation that has an input named document."
        placeholder={optional ? 'Only add it' : 'Choose an automation'}
        required={!optional}
        clearable={optional}
        searchable
        disabled={!state.workspaceId}
        data={state.choices}
        value={state.automationId}
        onChange={state.setAutomationId}
        error={state.problem}
      />
      {state.automationId && (
        <Select
          label="Environment"
          placeholder={state.environmentRequired ? 'Choose one' : 'Default configuration'}
          required={state.environmentRequired}
          clearable
          data={state.places}
          value={state.environmentId}
          onChange={state.setEnvironmentId}
        />
      )}
    </>
  )
}

/** Starts an automation for a document that is already there. */
export function ProcessModal({ tenantId, document, onClose }: { tenantId: string; document: StoredDocument; onClose: () => void }) {
  const navigate = useNavigate()
  const processing = useProcessing(tenantId, document.workspaceId)
  const start = useActionMutation({
    action: () => processing.start(document.id),
    invalidate: [['tenant', tenantId, 'documents'], ['tenant', tenantId, 'executions']],
    successMessage: 'Execution started',
    onSuccess: (e) => navigate(`/t/${tenantId}/executions/${e.id}`),
  })
  return (
    <Modal opened onClose={onClose} title={`Process ${document.name}`}>
      <Stack>
        <ProcessingFields state={processing} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!processing.ready} loading={start.isPending} onClick={() => start.mutate(undefined)}>
            Start
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

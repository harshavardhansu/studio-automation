import { Select } from '@mantine/core'
import { Row } from './common'
import type { useProjectChoice } from './places'

/** The fields for a workspace and a project. */
export function ProjectChoice({ state, description }: { state: ReturnType<typeof useProjectChoice>; description?: string }) {
  return (
    <Row>
      <Select label="Workspace" required data={state.workspaces} value={state.workspaceId} onChange={state.setWorkspace} allowDeselect={false} />
      <Select
        label="Project"
        required
        description={description}
        inputWrapperOrder={['label', 'input', 'description', 'error']}
        disabled={!state.workspaceId}
        data={state.projects}
        value={state.projectId}
        onChange={state.setProject}
        allowDeselect={false}
        error={state.empty ? 'This workspace has no active project. Create one there first.' : undefined}
      />
    </Row>
  )
}

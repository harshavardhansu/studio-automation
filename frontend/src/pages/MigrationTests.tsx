import { ActionIcon, Alert, Anchor, Badge, Button, Checkbox, FileButton, Group, Modal, Select, Stack, Table, Text, TextInput, Tooltip } from '@mantine/core'
import { IconPencil, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { saveFile, useApi } from '../api/client'
import { tenantApi, useTenantId } from '../api/hooks'
import { recordingTemplate, type Expected, type MigrationBotDetail, type TestCase } from '../api/migration'
import type { DataType } from '../studio/types'
import type { Environment } from '../api/types'
import { EmptyState, QueryState } from '../components/common'
import { formatDateTime, shown, useActionMutation } from '../components/helpers'
import { parseInput } from '../studio/model'

type Form = { id?: string; version?: number; origin: TestCase['origin']; active: boolean; name: string; inputs: Record<string, string>; known: boolean; status: Expected['status']; outputs: Record<string, string>; parts: string[]; error: string; maxSeconds: string }

const ORIGINS = { ORIGINAL_RUN: 'recorded run', SPECIFICATION: 'by hand', GENERATED: 'suggested' }
const EMPTY: Form = { origin: 'SPECIFICATION', active: true, name: '', inputs: {}, known: true, status: 'SUCCEEDED', outputs: {}, parts: [], error: '', maxSeconds: '' }

const asText = (value: unknown) => (typeof value === 'string' ? value : JSON.stringify(value))
const texts = (values: Record<string, unknown>) => Object.fromEntries(Object.entries(values).map(([k, v]) => [k, asText(v)]))
/** The values of a test in one line. */
const brief = (values: Record<string, unknown>) => Object.entries(values).map(([k, v]) => `${k} = ${v === '' ? 'empty' : asText(v)}`).join(', ')

function toForm(c: TestCase): Form {
  return {
    id: c.id, version: c.version, origin: c.origin, active: c.active, name: c.name, inputs: texts(c.inputs), known: c.expected !== null,
    status: c.expected?.status ?? 'SUCCEEDED', outputs: texts({ ...c.expected?.outputs, ...c.expected?.contains }), error: c.expected?.error ?? '',
    parts: Object.keys(c.expected?.contains ?? {}),
    maxSeconds: c.expected?.maxSeconds ? String(c.expected.maxSeconds) : '',
  }
}

/** Typed values from the texts of a form. An empty field is left out, except for text that was cleared on purpose. */
function values(given: Record<string, string>, types: Record<string, string>) {
  const found: Record<string, unknown> = {}
  const errors: Record<string, string> = {}
  for (const [name, text] of Object.entries(given)) {
    if (!(name in types)) continue
    if (text === '' && types[name] === 'STRING') found[name] = ''
    const parsed = parseInput(text, { type: types[name] as DataType })
    if (parsed.error) errors[name] = parsed.error
    else if (parsed.value !== undefined) found[name] = parsed.value
  }
  return { found, errors }
}

function TestForm({ form, setForm, bot, saving, onSave }: { form: Form; setForm: (f: Form | null) => void; bot: MigrationBotDetail; saving: boolean; onSave: (body: unknown) => void }) {
  const inputs = values(form.inputs, bot.inputs)
  const outputs = values(form.outputs, bot.outputs)
  const wrong = Object.keys(inputs.errors).length > 0 || (form.known && form.status === 'SUCCEEDED' && Object.keys(outputs.errors).length > 0)
  /** The outputs to compare as a whole, or those of which only a part is known. */
  const pick = (part: boolean) => (form.status === 'SUCCEEDED' ? Object.fromEntries(Object.entries(outputs.found).filter(([name]) => form.parts.includes(name) === part)) : {})
  const field = (kind: 'inputs' | 'outputs', name: string, type: string, errors: Record<string, string>) => {
    const { [name]: _, ...others } = form[kind]
    return (
      <Group key={name} gap="xs" align="flex-end" wrap="nowrap">
        <TextInput style={{ flex: 1 }} label={`${name} (${type.toLowerCase()})`} placeholder={kind === 'inputs' ? "The bot's default value" : 'Not compared'} value={form[kind][name] ?? ''} error={errors[name]} onChange={(e) => setForm({ ...form, [kind]: { ...form[kind], [name]: e.currentTarget.value } })} />
        {kind === 'outputs' && type === 'STRING' && (
          <Checkbox pb={8} label="is only a part" checked={form.parts.includes(name)} onChange={(e) => setForm({ ...form, parts: e.currentTarget.checked ? [...form.parts, name] : form.parts.filter((p) => p !== name) })} />
        )}
        {name in form[kind] && (
          <Button size="sm" variant="subtle" onClick={() => setForm({ ...form, [kind]: others })}>
            Clear
          </Button>
        )}
      </Group>
    )
  }
  return (
    <Modal opened onClose={() => setForm(null)} title={form.id ? 'Change the test' : 'New test'} size="lg">
      <Stack>
        <TextInput label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.currentTarget.value })} />
        <Text fw={600} size="sm">
          What the bot gets
        </Text>
        {Object.keys(bot.inputs).length === 0 && <Text size="sm">The bot has no inputs.</Text>}
        {Object.entries(bot.inputs).map(([name, type]) => field('inputs', name, type, inputs.errors))}
        <Text fw={600} size="sm">
          What the bot does
        </Text>
        <Checkbox label="The result of the original bot is known" checked={form.known} onChange={(e) => setForm({ ...form, known: e.currentTarget.checked })} />
        {form.known && (
          <>
            <Select label="It ends" data={[{ value: 'SUCCEEDED', label: 'successfully' }, { value: 'FAILED', label: 'with an error' }]} value={form.status} allowDeselect={false} onChange={(v) => setForm({ ...form, status: v as Expected['status'] })} />
            {form.status === 'SUCCEEDED' ? (
              Object.entries(bot.outputs).map(([name, type]) => field('outputs', name, type, outputs.errors))
            ) : (
              <TextInput label="Its error message contains" value={form.error} onChange={(e) => setForm({ ...form, error: e.currentTarget.value })} />
            )}
            <TextInput label="Longest acceptable duration in seconds" placeholder="Not compared" value={form.maxSeconds} error={form.maxSeconds && !(Number(form.maxSeconds) > 0) ? 'Enter a number.' : undefined} onChange={(e) => setForm({ ...form, maxSeconds: e.currentTarget.value })} />
          </>
        )}
        <Checkbox label="Use this test" checked={form.active} onChange={(e) => setForm({ ...form, active: e.currentTarget.checked })} />
        <Group justify="flex-end">
          <Button variant="default" onClick={() => setForm(null)}>
            Cancel
          </Button>
          <Button
            disabled={!form.name.trim() || wrong}
            loading={saving}
            onClick={() =>
              onSave({
                name: form.name, origin: form.origin, active: form.active, inputs: inputs.found, version: form.version,
                expected: form.known ? { status: form.status, outputs: pick(false), contains: pick(true), error: form.status === 'FAILED' ? form.error : '', maxSeconds: form.maxSeconds ? Number(form.maxSeconds) : null } : null,
              })
            }
          >
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

function LastRun({ run }: { run: TestCase['lastRun'] }) {
  const tenantId = useTenantId()
  if (!run) return <Text size="sm" c="dimmed">not run</Text>
  const [color, text] = run.passed === null ? ['blue', 'running'] : run.passed ? ['green', 'same'] : run.expected ? ['red', 'different'] : ['gray', 'not compared']
  return (
    <Stack gap={2}>
      <Group gap={6} wrap="nowrap">
        <Badge color={color} variant="light">
          {text}
        </Badge>
        <Anchor component={Link} size="xs" to={`/t/${tenantId}/executions/${run.executionId}`}>
          version {run.versionNumber}
        </Anchor>
      </Group>
      {run.expected &&
        (run.differences ?? []).map((d) => (
          <Text key={d.what} size="xs">
            {d.what}: expected {shown(asText(d.expected))}, got {shown(asText(d.actual ?? ''))}
          </Text>
        ))}
    </Stack>
  )
}

export function MigrationTests({ detail, canManage, canAccept }: { detail: MigrationBotDetail; canManage: boolean; canAccept: boolean }) {
  const tenantId = useTenantId()
  const api = useApi()
  const base = tenantApi(tenantId, `/migration-bots/${detail.bot.id}`)
  const [form, setForm] = useState<Form | null>(null)
  const [chosen, setChosen] = useState<string[]>([])
  const [environmentId, setEnvironmentId] = useState<string | null>(null)
  const cases = useQuery({
    queryKey: ['tenant', tenantId, 'migration-bots', detail.bot.id, 'tests'],
    queryFn: () => api.get<TestCase[]>(`${base}/tests`),
    refetchInterval: (q) => (q.state.data?.some((c) => c.lastRun && c.lastRun.passed === null) ? 2000 : 15_000),
  })
  const environments = useQuery({
    queryKey: ['tenant', tenantId, 'environments'],
    queryFn: () => api.get<Environment[]>(tenantApi(tenantId, '/environments')),
  })
  const invalidate = [['tenant', tenantId, 'migration-bots'], ['tenant', tenantId, 'migration-projects']]
  const save = useActionMutation({
    action: (body: unknown) => (form?.id ? api.patch<unknown>(tenantApi(tenantId, `/migration-tests/${form.id}`), body) : api.post<unknown>(`${base}/tests`, body)),
    invalidate,
    onSuccess: () => setForm(null),
  })
  const added = (r: { added: number }) => (r.added ? `${r.added} test(s) added` : 'Nothing new to add')
  const suggest = useActionMutation({ action: () => api.post<{ added: number }>(`${base}/tests/generated`), invalidate, successMessage: added })
  const record = useActionMutation({ action: (f: File) => api.upload<{ added: number }>(`${base}/tests/recorded`, f), invalidate, successMessage: added })
  const remove = useActionMutation({ action: (id: string) => api.del(tenantApi(tenantId, `/migration-tests/${id}`)), invalidate })
  const agree = useActionMutation({
    action: (agreed: boolean) => api.put<void>(tenantApi(tenantId, '/migration-tests/agreement'), { caseIds: chosen, agreed }),
    invalidate,
    onSuccess: () => setChosen([]),
  })
  const run = useActionMutation({
    action: () => api.post<{ started: number }>(`${base}/test-runs`, { environmentId, caseIds: chosen.length ? chosen : null }),
    invalidate,
    successMessage: (r) => `${r.started} test(s) started`,
  })
  const places = (environments.data ?? []).filter((e) => e.status === 'ACTIVE' && e.type !== 'PRODUCTION')
  return (
    <Stack>
      <Text size="sm">
        A test says what the original bot does for certain inputs. The results have to come from people or from recorded runs of the bot. A test counts for the acceptance after somebody responsible has agreed to its result.
      </Text>
      {canManage && (
        <Group>
          <Button size="xs" onClick={() => setForm(EMPTY)}>
            New test
          </Button>
          <Tooltip label="Suggests inputs: default, empty and border values. You add what the bot does with them.">
            <Button size="xs" variant="default" loading={suggest.isPending} onClick={() => suggest.mutate(undefined)}>
              Suggest inputs
            </Button>
          </Tooltip>
          <FileButton accept=".csv" onChange={(f) => f && record.mutate(f)}>
            {(props) => (
              <Button {...props} size="xs" variant="default" loading={record.isPending}>
                Import recorded runs
              </Button>
            )}
          </FileButton>
          <Anchor component="button" size="sm" onClick={() => saveFile(new Blob([recordingTemplate(detail.inputs, detail.outputs)], { type: 'text/csv' }), 'recorded-runs.csv')}>
            Template for recorded runs
          </Anchor>
        </Group>
      )}
      <QueryState query={cases}>
        {(found) =>
          found.length === 0 ? (
            <EmptyState>No tests yet.</EmptyState>
          ) : (
            <>
              <Table.ScrollContainer minWidth={900}>
                <Table striped>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>
                        <Checkbox aria-label="Choose all" checked={chosen.length === found.length} indeterminate={chosen.length > 0 && chosen.length < found.length} onChange={(e) => setChosen(e.currentTarget.checked ? found.map((c) => c.id) : [])} />
                      </Table.Th>
                      <Table.Th>Test</Table.Th>
                      <Table.Th>Inputs</Table.Th>
                      <Table.Th>Original</Table.Th>
                      <Table.Th>Agreed</Table.Th>
                      <Table.Th>Migrated</Table.Th>
                      <Table.Th />
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {found.map((c) => (
                      <Table.Tr key={c.id} opacity={c.active ? 1 : 0.6}>
                        <Table.Td>
                          <Checkbox aria-label={`Choose ${c.name}`} checked={chosen.includes(c.id)} onChange={(e) => setChosen(e.currentTarget.checked ? [...chosen, c.id] : chosen.filter((x) => x !== c.id))} />
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{c.name}</Text>
                          <Text size="xs" c="dimmed">
                            {ORIGINS[c.origin]}
                            {c.active ? '' : ', not used'}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs">{brief(c.inputs) || 'default values'}</Text>
                        </Table.Td>
                        <Table.Td>
                          {c.expected ? (
                            <Text size="xs">{c.expected.status === 'FAILED' ? `fails${c.expected.error ? `: ${c.expected.error}` : ''}` : brief({ ...c.expected.outputs, ...Object.fromEntries(Object.entries(c.expected.contains).map(([k, v]) => [k, `… ${v} …`])) }) || 'succeeds'}</Text>
                          ) : (
                            <Text size="xs" c="orange">
                              not known yet
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs">{c.agreedBy ? `${c.agreedBy}, ${formatDateTime(c.agreedAt)}` : 'no'}</Text>
                        </Table.Td>
                        <Table.Td>
                          <LastRun run={c.lastRun} />
                        </Table.Td>
                        <Table.Td>
                          {canManage && (
                            <Group gap={4} wrap="nowrap">
                              <ActionIcon variant="subtle" aria-label={`Change ${c.name}`} onClick={() => setForm(toForm(c))}>
                                <IconPencil size={16} />
                              </ActionIcon>
                              {!c.lastRun && (
                                <ActionIcon variant="subtle" color="red" aria-label={`Delete ${c.name}`} onClick={() => remove.mutate(c.id)}>
                                  <IconTrash size={16} />
                                </ActionIcon>
                              )}
                            </Group>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
              <Group align="flex-end">
                {canManage && (
                  <>
                    <Select label="Run in" placeholder="Environment" data={places.map((e) => ({ value: e.id, label: e.name }))} value={environmentId} onChange={setEnvironmentId} />
                    <Button disabled={!environmentId || detail.bot.versionNumber === null} loading={run.isPending} onClick={() => run.mutate(undefined)}>
                      Run {chosen.length || 'all'} test(s)
                    </Button>
                  </>
                )}
                {canAccept && (
                  <>
                    <Button variant="default" disabled={chosen.length === 0} loading={agree.isPending} onClick={() => agree.mutate(true)}>
                      Agree to the results of {chosen.length}
                    </Button>
                    <Button variant="subtle" disabled={chosen.length === 0} onClick={() => agree.mutate(false)}>
                      Take back
                    </Button>
                  </>
                )}
              </Group>
              {canManage && detail.bot.versionNumber === null && <Alert variant="light">Convert the bot and publish its workflow to run the tests.</Alert>}
              {canManage && places.length === 0 && environments.data && <Alert color="yellow">Tests run outside production. Create an environment for tests first.</Alert>}
            </>
          )
        }
      </QueryState>
      {form && <TestForm form={form} setForm={setForm} bot={detail} saving={save.isPending} onSave={(body) => save.mutate(body)} />}
    </Stack>
  )
}

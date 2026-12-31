import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Box,
  Breadcrumbs,
  Button,
  Center,
  Group,
  Loader,
  Menu,
  Modal,
  ScrollArea,
  Select,
  Stack,
  Table,
  Tabs,
  Text,
  Textarea,
  Tooltip,
  VisuallyHidden,
} from '@mantine/core'
import { useHotkeys } from '@mantine/hooks'
import { notifications } from '@mantine/notifications'
import {
  IconArrowBackUp,
  IconArrowForwardUp,
  IconChevronDown,
  IconDeviceFloppy,
  IconDownload,
  IconGitCompare,
  IconRocket,
  IconSparkles,
  IconUpload,
} from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ReactFlowProvider, useReactFlow } from '@xyflow/react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useBlocker, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError, errorMessage, useApi } from '../api/client'
import { tenantApi, useAccess, useMe, useTenantId } from '../api/hooks'
import type { Automation, AutomationVersion, Role } from '../api/types'
import { signingIn } from '../auth/session'
import { PageHeader, StatusBadge } from '../components/common'
import { formatDateTime, many } from '../components/helpers'
import { AdvicePanel, DraftModal } from './AssistantPanels'
import { forget, keep, toGoOnWith } from './unsaved'
import { useTooNarrow } from './useTooNarrow'
import { Canvas, type StudioView } from './Canvas'
import { DebugPanel } from './DebugPanel'
import { inText, useHistory } from './history'
import {
  addNode,
  FIT,
  issuesByNode,
  leadTo,
  parseImportedDefinition,
  pruneDanglingPorts,
  removeNodes,
  sameDefinition,
  updateNode,
} from './model'
import { NodeProperties, Palette, ProblemsPanel, WorkflowProperties } from './panels'
import type {
  ActivitySpec,
  Catalog,
  Comparison,
  DebugRun,
  Draft,
  StepStatus,
  ValidationIssue,
  VersionDetail,
  WorkflowDefinition,
} from './types'

type LocationState = { loadDefinition?: WorkflowDefinition; loadedFrom?: string } | null

/** The Studio: visual workflow designer for one automation's draft, or a read-only view of a version. */
export function StudioPage() {
  const [search] = useSearchParams()
  const versionId = search.get('version')
  const { tenantId, automationId } = useParams()
  if (useTooNarrow()) {
    return (
      <>
        <PageHeader title="Studio" />
        <Alert title="The Studio needs a wider screen">
          Workflows are drawn on a computer, or on a tablet held sideways. Here you can{' '}
          <Anchor component={Link} to={`/t/${tenantId}/automations/${automationId}`} inherit>
            look at this automation and start it
          </Anchor>
          .
        </Alert>
      </>
    )
  }
  return (
    <ReactFlowProvider key={versionId ?? 'draft'}>
      <StudioLoader versionId={versionId} />
    </ReactFlowProvider>
  )
}

function StudioLoader({ versionId }: { versionId: string | null }) {
  const tenantId = useTenantId()
  const { automationId = '' } = useParams()
  const api = useApi()
  const location = useLocation()
  const automation = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId],
    queryFn: () => api.get<Automation>(tenantApi(tenantId, `/automations/${automationId}`)),
  })
  const catalog = useQuery({
    queryKey: ['studio-catalog', tenantId],
    queryFn: () => api.get<Catalog>(tenantApi(tenantId, '/studio/catalog')),
    staleTime: Infinity,
  })
  const draft = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'workflow'],
    queryFn: () => api.get<Draft>(tenantApi(tenantId, `/automations/${automationId}/workflow`)),
    refetchOnWindowFocus: false,
  })
  const version = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'versions', versionId],
    queryFn: () => api.get<VersionDetail>(tenantApi(tenantId, `/automations/${automationId}/versions/${versionId}`)),
    enabled: !!versionId,
  })
  // Editor state is seeded once when it mounts; later refetches only refresh status information.
  const error = automation.error ?? catalog.error ?? draft.error ?? version.error
  if (error) {
    return (
      <Alert color="red" title="Could not open the Studio">
        {errorMessage(error)}
      </Alert>
    )
  }
  if (!automation.data || !catalog.data || !draft.data || (versionId && !version.data)) {
    return (
      <Center h="60vh">
        <Loader size="sm" />
      </Center>
    )
  }
  if (version.data && !version.data.definition) {
    return (
      <Alert color="gray" title={`Version ${version.data.version.versionNumber} has no workflow`}>
        This version was registered before workflow definitions existed.{' '}
        <Anchor component={Link} to={`/t/${tenantId}/automations/${automationId}/studio`}>
          Open the draft
        </Anchor>
      </Alert>
    )
  }
  const state = location.state as LocationState
  return (
    <Editor
      key={automationId}
      tenantId={tenantId}
      automation={automation.data}
      catalog={catalog.data}
      draft={draft.data}
      seedDraft={draft.data}
      version={versionId ? (version.data ?? null) : null}
      imported={versionId ? null : (state?.loadDefinition ?? null)}
      importedFrom={state?.loadedFrom ?? null}
    />
  )
}

function Editor({
  tenantId,
  automation,
  catalog,
  draft,
  seedDraft,
  version,
  imported,
  importedFrom,
}: {
  tenantId: string
  automation: Automation
  catalog: Catalog
  /** Latest draft status from the server (refreshed after saving and publishing). */
  draft: Draft
  /** The draft as first loaded, which seeds the editor. */
  seedDraft: Draft
  version: VersionDetail | null
  imported: WorkflowDefinition | null
  importedFrom: string | null
}) {
  const api = useApi()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const flow = useReactFlow()
  const { permissions } = useAccess(tenantId)
  const automationId = automation.id
  const canManage = permissions.can('automation:manage', automation.workspaceId)
  const readOnly = !!version || !canManage || automation.status !== 'ACTIVE'
  const specs = useMemo(() => new Map<string, ActivitySpec>(catalog.activities.map((a) => [a.type, a])), [catalog])

  const initial = version?.definition ?? seedDraft.definition
  // What was not saved is still in this tab after a reload or a new sign-in.
  const userId = useMe().data?.id ?? ''
  const { key: entry } = useLocation()
  const [kept] = useState(() => (readOnly ? null : toGoOnWith(userId, automationId, { draft: seedDraft, entry, loaded: !!imported })))
  const first = kept?.definition ?? imported
  const { now: definition, change, undo, redo, canUndo, canRedo } = useHistory<WorkflowDefinition>(first ?? initial, first ? initial : undefined)
  const [baseline, setBaseline] = useState<WorkflowDefinition>(initial)
  const [saved, setSaved] = useState(seedDraft.saved)
  const [draftVersion, setDraftVersion] = useState<number | null>(seedDraft.version)
  const [savedHash, setSavedHash] = useState(seedDraft.definitionHash)
  const [issues, setIssues] = useState<ValidationIssue[]>(version?.issues ?? seedDraft.issues)
  // Other pages link to a single activity, for example from the report of a migration.
  const [search] = useSearchParams()
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(() => {
    const wanted = search.get('activity')
    return definition.nodes.some((n) => n.id === wanted) ? wanted : null
  })
  const [breakpoints, setBreakpoints] = useState<Set<string>>(new Set())
  const [run, setRun] = useState<DebugRun | null>(null)
  const [bottomTab, setBottomTab] = useState<string | null>('problems')
  const [publishOpen, setPublishOpen] = useState(false)
  const [compareOpen, setCompareOpen] = useState(false)
  const [drafting, setDrafting] = useState(false)
  const [choosing, setChoosing] = useState(!!kept?.outdated)
  const canvasRef = useRef<HTMLDivElement>(null)
  const propertiesRef = useRef<HTMLDivElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const dirty = !readOnly && !sameDefinition(definition, baseline)
  const errors = issues.filter((i) => i.severity === 'ERROR')
  const warnings = issues.length - errors.length
  const upToDate = saved && !dirty && draft.latestVersionHash !== null && savedHash === draft.latestVersionHash

  useEffect(() => {
    if (kept) {
      if (!kept.outdated) notifications.show({ id: 'unsaved', message: 'Your changes that were not saved are back. Undo shows the saved draft.' })
    } else if (imported) {
      notifications.show({ message: `Loaded ${importedFrom ?? 'the definition'} into the draft. Review and save it.` })
    }
  }, [kept, imported, importedFrom])

  const update = useCallback(
    (make: (d: WorkflowDefinition) => WorkflowDefinition) => {
      if (readOnly) return
      change((d) => pruneDanglingPorts(make(d), specs))
    },
    [readOnly, specs, change],
  )

  // Live validation by the server, which is the source of truth for what is valid.
  useEffect(() => {
    if (version) return
    let cancelled = false
    const timer = setTimeout(() => {
      api
        .post<ValidationIssue[]>(tenantApi(tenantId, `/automations/${automationId}/workflow/validate`), { definition })
        .then((result) => !cancelled && setIssues(result))
        .catch((error: unknown) => {
          if (cancelled) return
          const message = error instanceof ApiError ? error.message : errorMessage(error)
          setIssues([{ severity: 'ERROR', code: 'invalid-definition', message, nodeId: null, field: null }])
        })
    }, 400)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [api, tenantId, automationId, definition, version])

  // Every change is kept at once. While it is not clear which one goes on, what was kept stays as it is.
  const safe = useRef(false)
  useEffect(() => {
    if (readOnly || choosing) return
    if (dirty) safe.current = keep(userId, automationId, { definition, draftVersion, entry })
    else forget(userId, automationId)
  }, [readOnly, choosing, dirty, userId, automationId, definition, draftVersion, entry])

  // Warn before leaving with unsaved changes.
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      dirty && currentLocation.pathname + currentLocation.search !== nextLocation.pathname + nextLocation.search,
  )
  useEffect(() => {
    if (!dirty) return
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!(signingIn() && safe.current)) event.preventDefault()
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [dirty])

  const refreshServerState = () =>
    queryClient.invalidateQueries({ queryKey: ['tenant', tenantId, 'automations', automationId] })

  const save = useMutation({
    mutationFn: (sent: WorkflowDefinition) =>
      api
        .put<Draft>(tenantApi(tenantId, `/automations/${automationId}/workflow`), {
          definition: sent,
          version: draftVersion ?? undefined,
        })
        .then((result) => ({ result, sent })),
    onSuccess: ({ result, sent }) => {
      setBaseline(sent)
      setSaved(true)
      setDraftVersion(result.version)
      setSavedHash(result.definitionHash)
      void refreshServerState()
      const errorCount = result.issues.filter((i) => i.severity === 'ERROR').length
      notifications.show({
        color: errorCount ? 'yellow' : 'green',
        message: errorCount ? `Draft saved with ${many(errorCount, 'validation error')}. Fix that before publishing.` : 'Draft saved',
      })
    },
    onError: (error) =>
      notifications.show({
        color: 'red',
        title: 'Save failed',
        message: errorMessage(error),
        autoClose: error instanceof ApiError && error.status === 409 ? false : 8000,
      }),
  })
  const canSave = !readOnly && (dirty || !saved) && !save.isPending
  const doSave = () => canSave && save.mutate(definition)
  useHotkeys([['mod+S', () => doSave()]], [])
  const unlessTyping = (act: () => void) => (event: KeyboardEvent) => {
    // While a window covers the drawing, nothing changes there.
    if (inText(event.target) || publishOpen || compareOpen || drafting || choosing) return
    event.preventDefault()
    act()
  }
  const own = { preventDefault: false }
  useHotkeys([['mod+Z', unlessTyping(undo), own], ['mod+Y', unlessTyping(redo), own], ['mod+shift+Z', unlessTyping(redo), own]], [])

  const exportFile = useMutation({
    mutationFn: () =>
      api.download(
        tenantApi(tenantId, `/automations/${automationId}/workflow/export?source=${version ? version.version.id : 'draft'}`),
        'workflow.json',
      ),
    onError: (error) => notifications.show({ color: 'red', title: 'Export failed', message: errorMessage(error) }),
  })

  const importFile = async (file: File) => {
    try {
      const parsed = parseImportedDefinition(await file.text())
      if (parsed.schemaVersion !== catalog.schemaVersion) {
        throw new Error(`The file uses schema ${parsed.schemaVersion}; this Studio supports ${catalog.schemaVersion}.`)
      }
      change(() => parsed)
      setSelectedNodeId(null)
      setRun(null)
      setTimeout(() => void flow.fitView(FIT), 50)
      notifications.show({ message: `Imported ${file.name}. Review the problems and save to keep it.` })
    } catch (error) {
      notifications.show({ color: 'red', title: 'Import failed', message: errorMessage(error) })
    }
  }

  const addActivity = (type: string, position?: { x: number; y: number }) => {
    const spec = specs.get(type)
    if (!spec || readOnly) return
    let at = position
    if (!at) {
      const box = canvasRef.current?.getBoundingClientRect()
      at = box ? flow.screenToFlowPosition({ x: box.left + box.width / 2 - 110, y: box.top + box.height / 2 - 30 }) : { x: 0, y: 0 }
    }
    let createdId = ''
    update((d) => {
      const result = addNode(d, spec, at)
      createdId = result.id
      return result.definition
    })
    setTimeout(() => setSelectedNodeId(createdId), 0)
  }

  const selectedNode = definition.nodes.find((n) => n.id === selectedNodeId) ?? null
  const byNode = useMemo(() => issuesByNode(issues), [issues])
  const stepStatus = useMemo(() => {
    const map = new Map<string, StepStatus>()
    run?.trace.steps.filter((s) => s.depth === 0).forEach((s) => map.set(s.nodeId, s.status))
    return map
  }, [run])
  const view: StudioView = {
    definition,
    specs,
    issues: byNode,
    stepStatus,
    breakpoints,
    pausedAt: run?.trace.pausedAt?.nodeId ?? null,
  }
  const roles = useQuery({
    queryKey: ['tenant', tenantId, 'roles'],
    queryFn: () => api.get<Role[]>(tenantApi(tenantId, '/roles')),
    enabled: permissions.can('role:read'),
  })
  const roleOptions = roles.data ? roles.data.map((r) => ({ value: r.id, label: r.name })) : null
  const nodeLabel = (id: string) => {
    const n = definition.nodes.find((x) => x.id === id)
    return n ? n.label || specs.get(n.type)?.label || n.type : id
  }
  const selectIssueTarget = (nodeId: string | null) => {
    setSelectedNodeId(nodeId)
    const node = nodeId ? definition.layout?.[nodeId] : undefined
    if (node) void flow.setCenter(node.x + 110, node.y + 40, { zoom: 1, duration: 300 })
  }

  const studioPath = `/t/${tenantId}/automations/${automationId}/studio`

  return (
    <Stack h="calc(100dvh - 56px - 2 * var(--mantine-spacing-lg))" gap="xs">
      <Group justify="space-between" wrap="nowrap">
        <Stack gap={2} style={{ minWidth: 0 }}>
          <VisuallyHidden component="h1">{automation.name}: Studio</VisuallyHidden>
          <Breadcrumbs>
            <Anchor component={Link} to={`/t/${tenantId}/automations`} size="sm">
              Automations
            </Anchor>
            <Anchor component={Link} to={`/t/${tenantId}/automations/${automationId}`} size="sm">
              {automation.name}
            </Anchor>
            <Text size="sm">{version ? `Version ${version.version.versionNumber}` : 'Studio'}</Text>
          </Breadcrumbs>
          <Group gap="xs">
            {version ? (
              <>
                <StatusBadge value={version.version.status} />
                <Text size="xs" c="dimmed">
                  Published {formatDateTime(version.version.createdAt)} by {version.version.createdByEmail} · read-only
                </Text>
              </>
            ) : (
              <>
                {dirty ? (
                  <Badge color="orange" variant="light">
                    Unsaved changes
                  </Badge>
                ) : saved ? (
                  <Badge color="gray" variant="light">
                    Saved
                  </Badge>
                ) : (
                  <Badge color="gray" variant="light">
                    Not saved yet
                  </Badge>
                )}
                {upToDate ? (
                  <Badge color="green" variant="light">
                    Same as v{draft.latestVersion}
                  </Badge>
                ) : draft.latestVersion ? (
                  <Badge color="blue" variant="light">
                    Changed since v{draft.latestVersion}
                  </Badge>
                ) : (
                  <Badge color="blue" variant="light">
                    Never published
                  </Badge>
                )}
                {!canManage && (
                  <Text size="xs" c="dimmed">
                    Read-only: you cannot edit this automation.
                  </Text>
                )}
              </>
            )}
            <Badge color={errors.length ? 'red' : 'green'} variant="light" style={{ cursor: 'pointer' }} onClick={() => setBottomTab('problems')}>
              {errors.length ? many(errors.length, 'error') : 'Valid'}
              {warnings ? `, ${many(warnings, 'warning')}` : ''}
            </Badge>
          </Group>
        </Stack>
        <Group gap="xs" wrap="nowrap">
          {version ? (
            <>
              <Button size="xs" variant="default" leftSection={<IconArrowBackUp size={14} />} onClick={() => navigate(studioPath)}>
                Back to draft
              </Button>
              {canManage && automation.status === 'ACTIVE' && (
                <Button
                  size="xs"
                  variant="light"
                  onClick={() =>
                    navigate(studioPath, {
                      state: { loadDefinition: version.definition, loadedFrom: `version ${version.version.versionNumber}` },
                    })
                  }
                >
                  Copy into draft
                </Button>
              )}
            </>
          ) : (
            !readOnly && (
              <>
                {/* Never truly disabled: such a button would lose the focus, and then the keys would do nothing. */}
                <ActionIcon.Group>
                  <Tooltip label="Undo (Ctrl+Z)">
                    <ActionIcon variant="default" size={30} aria-label="Undo" data-disabled={!canUndo || undefined} aria-disabled={!canUndo} onClick={undo}>
                      <IconArrowBackUp size={16} />
                    </ActionIcon>
                  </Tooltip>
                  <Tooltip label="Redo (Ctrl+Y)">
                    <ActionIcon variant="default" size={30} aria-label="Redo" data-disabled={!canRedo || undefined} aria-disabled={!canRedo} onClick={redo}>
                      <IconArrowForwardUp size={16} />
                    </ActionIcon>
                  </Tooltip>
                </ActionIcon.Group>
                <Button size="xs" leftSection={<IconDeviceFloppy size={14} />} disabled={!canSave} loading={save.isPending} onClick={doSave}>
                  Save
                </Button>
                <Tooltip
                  label={
                    dirty || !saved
                      ? 'Save the draft first'
                      : errors.length
                        ? 'Fix the validation errors first'
                        : upToDate
                          ? `The draft is identical to v${draft.latestVersion}`
                          : 'Publish the saved draft as a new version'
                  }
                >
                  <Button
                    size="xs"
                    color="green"
                    leftSection={<IconRocket size={14} />}
                    disabled={dirty || !saved || errors.length > 0 || upToDate}
                    onClick={() => setPublishOpen(true)}
                  >
                    Publish
                  </Button>
                </Tooltip>
              </>
            )
          )}
          <Menu position="bottom-end" withinPortal>
            <Menu.Target>
              <Button size="xs" variant="default" rightSection={<IconChevronDown size={14} />}>
                More
              </Button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item leftSection={<IconGitCompare size={14} />} onClick={() => setCompareOpen(true)}>
                Compare versions
              </Menu.Item>
              <Menu.Item
                leftSection={<IconDownload size={14} />}
                disabled={!version && !saved}
                onClick={() => {
                  if (dirty) notifications.show({ message: 'Exporting the last saved draft. Save first to include your latest changes.' })
                  exportFile.mutate()
                }}
              >
                Export {version ? `v${version.version.versionNumber}` : 'saved draft'} (JSON)
              </Menu.Item>
              {!readOnly && (
                <Menu.Item leftSection={<IconUpload size={14} />} onClick={() => fileRef.current?.click()}>
                  Import from JSON…
                </Menu.Item>
              )}
              {!readOnly && permissions.can('assistant:use', automation.workspaceId) && (
                <Menu.Item leftSection={<IconSparkles size={14} />} onClick={() => setDrafting(true)}>
                  Draft with AI…
                </Menu.Item>
              )}
              <VersionMenuItems tenantId={tenantId} automationId={automationId} onOpen={(id) => navigate(`${studioPath}?version=${id}`)} />
            </Menu.Dropdown>
          </Menu>
          <input
            ref={fileRef}
            type="file"
            accept=".json,application/json"
            hidden
            data-testid="import-file"
            onChange={(e) => {
              const file = e.currentTarget.files?.[0]
              e.currentTarget.value = ''
              if (file) void importFile(file)
            }}
          />
        </Group>
      </Group>

      <div style={{ flex: 1, display: 'flex', minHeight: 0, border: '1px solid var(--mantine-color-default-border)', borderRadius: 'var(--mantine-radius-sm)' }}>
        {!readOnly && (
          <Box w={190} p="xs" style={{ borderRight: '1px solid var(--mantine-color-default-border)', flexShrink: 0 }}>
            <Palette activities={catalog.activities} readOnly={readOnly} onAdd={(type) => addActivity(type)} />
          </Box>
        )}
        <div ref={canvasRef} style={{ flex: 1, minWidth: 0, position: 'relative' }}>
          <Canvas
            view={view}
            readOnly={readOnly}
            selectedNodeId={selectedNodeId}
            onSelectNode={setSelectedNodeId}
            onOpenNode={(id) => {
              setSelectedNodeId(id)
              setTimeout(() => propertiesRef.current?.focus(), 0)
            }}
            onUpdate={update}
            onAddActivity={addActivity}
          />
        </div>
        <Box w={360} style={{ borderLeft: '1px solid var(--mantine-color-default-border)', flexShrink: 0 }}>
          <ScrollArea h="100%" type="auto" viewportRef={propertiesRef} viewportProps={{ tabIndex: 0, role: 'region', 'aria-label': 'Properties' }}>
            <Box p="sm">
              {selectedNode ? (
                <NodeProperties
                  key={selectedNode.id}
                  tenantId={tenantId}
                  automationId={automationId}
                  node={selectedNode}
                  spec={specs.get(selectedNode.type)}
                  issues={byNode.get(selectedNode.id) ?? []}
                  ctx={{ definition, readOnly, roles: roleOptions }}
                  breakpoint={breakpoints.has(selectedNode.id)}
                  onBreakpoint={(on) =>
                    setBreakpoints((current) => {
                      const next = new Set(current)
                      if (on) next.add(selectedNode.id)
                      else next.delete(selectedNode.id)
                      return next
                    })
                  }
                  onUpdate={(patch) => update((d) => updateNode(d, selectedNode.id, patch))}
                  onLead={(port, target) => update((d) => leadTo(d, selectedNode.id, port, target))}
                  onDelete={() => {
                    update((d) => removeNodes(d, [selectedNode.id]))
                    setSelectedNodeId(null)
                  }}
                />
              ) : (
                <WorkflowProperties
                  definition={definition}
                  issues={issues}
                  readOnly={readOnly}
                  roles={roleOptions}
                  onChange={(patch) => update((d) => ({ ...d, ...patch }))}
                />
              )}
            </Box>
          </ScrollArea>
        </Box>
      </div>

      <Box style={{ border: '1px solid var(--mantine-color-default-border)', borderRadius: 'var(--mantine-radius-sm)', flexShrink: 0 }}>
        <Tabs value={bottomTab} onChange={(v) => setBottomTab(v === bottomTab ? null : v)} keepMounted pos="relative">
          <Tabs.List>
            <Tabs.Tab value="problems">
              Problems{' '}
              {issues.length > 0 && (
                <Badge size="xs" flex="none" color={errors.length ? 'red' : 'yellow'}>
                  {issues.length}
                </Badge>
              )}
            </Tabs.Tab>
            <Tabs.Tab value="advice">Recommendations</Tabs.Tab>
            {canManage && (
              <Tabs.Tab value="debug">
                Debug{' '}
                {run && (
                  <Badge size="xs" flex="none" color={run.trace.status === 'COMPLETED' ? 'green' : run.trace.status === 'FAILED' ? 'red' : 'orange'}>
                    {run.trace.status.toLowerCase()}
                  </Badge>
                )}
              </Tabs.Tab>
            )}
          </Tabs.List>
          {bottomTab && (
            <Button size="compact-xs" variant="subtle" color="gray" pos="absolute" top={6} right={10} onClick={() => setBottomTab(null)}>
              Hide
            </Button>
          )}
          <Tabs.Panel value="problems">
            <ScrollArea h={190} type="auto">
              <ProblemsPanel issues={issues} nodeLabel={nodeLabel} onSelect={selectIssueTarget} />
            </ScrollArea>
          </Tabs.Panel>
          <Tabs.Panel value="advice">
            <ScrollArea h={190} type="auto">
              {bottomTab === 'advice' && <AdvicePanel tenantId={tenantId} automationId={automationId} workspaceId={automation.workspaceId} definition={definition} nodeLabel={nodeLabel} onSelect={selectIssueTarget} />}
            </ScrollArea>
          </Tabs.Panel>
          {canManage && (
            <Tabs.Panel value="debug">
              <ScrollArea h={190} type="auto">
                <DebugPanel
                  tenantId={tenantId}
                  automationId={automationId}
                  definition={definition}
                  versionId={version?.version.id ?? null}
                  breakpoints={breakpoints}
                  run={run}
                  onRun={setRun}
                  onInvalid={(found) => {
                    setIssues(found)
                    setBottomTab('problems')
                  }}
                  onSelectNode={selectIssueTarget}
                />
              </ScrollArea>
            </Tabs.Panel>
          )}
        </Tabs>
      </Box>

      <PublishModal
        opened={publishOpen}
        onClose={() => setPublishOpen(false)}
        tenantId={tenantId}
        automationId={automationId}
        draftVersion={draftVersion}
        nextNumber={(automation.latestVersion ?? 0) + 1}
        onPublished={(v) => {
          setPublishOpen(false)
          setSavedHash(v.definitionHash ?? savedHash)
          void refreshServerState()
          notifications.show({ color: 'green', message: `Published version ${v.versionNumber}` })
        }}
        onInvalid={(found) => {
          setIssues(found)
          setBottomTab('problems')
        }}
      />
      <DraftModal
        opened={drafting}
        onClose={() => setDrafting(false)}
        tenantId={tenantId}
        automationId={automationId}
        onUse={(drafted) => {
          change(() => drafted)
          setSelectedNodeId(null)
          setRun(null)
          setTimeout(() => void flow.fitView(FIT), 50)
          notifications.show({ message: 'The AI draft is in the editor. Check every step, then save it if you want to keep it.' })
        }}
      />
      <CompareModal opened={compareOpen} onClose={() => setCompareOpen(false)} tenantId={tenantId} automationId={automationId} />
      <Modal opened={blocker.state === 'blocked'} onClose={() => blocker.reset?.()} title="Unsaved changes">
        <Stack>
          <Text size="sm">The workflow has changes that are not saved. Leave and discard them?</Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => blocker.reset?.()}>
              Stay
            </Button>
            <Button
              color="red"
              onClick={() => {
                forget(userId, automationId)
                blocker.proceed?.()
              }}
            >
              Discard changes
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal opened={choosing} onClose={() => setChoosing(false)} withCloseButton={false} closeOnEscape={false} closeOnClickOutside={false} title="This draft was saved meanwhile">
        <Stack>
          <Text size="sm">
            Your changes that were not saved are still here. But meanwhile somebody saved this draft, or you did in another tab. Which one do you
            want to go on with? With Undo and Redo you can change your mind, until you save.
          </Text>
          <Group justify="flex-end">
            <Button
              variant="default"
              onClick={() => {
                undo()
                setChoosing(false)
              }}
            >
              The saved draft
            </Button>
            <Button onClick={() => setChoosing(false)} data-autofocus>
              My changes
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  )
}

function useVersions(tenantId: string, automationId: string) {
  const api = useApi()
  return useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'versions'],
    queryFn: () => api.get<AutomationVersion[]>(tenantApi(tenantId, `/automations/${automationId}/versions`)),
  })
}

function VersionMenuItems({ tenantId, automationId, onOpen }: { tenantId: string; automationId: string; onOpen: (id: string) => void }) {
  const versions = useVersions(tenantId, automationId)
  const withWorkflow = (versions.data ?? []).filter((v) => v.definitionHash)
  if (withWorkflow.length === 0) return null
  return (
    <>
      <Menu.Divider />
      <Menu.Label>Open a version (read-only)</Menu.Label>
      {withWorkflow.slice(0, 10).map((v) => (
        <Menu.Item key={v.id} onClick={() => onOpen(v.id)}>
          v{v.versionNumber}{' '}
          <Text span size="xs" c="dimmed">
            {v.status.toLowerCase()}
            {v.changeNotes ? ` — ${v.changeNotes.slice(0, 40)}` : ''}
          </Text>
        </Menu.Item>
      ))}
    </>
  )
}

function PublishModal({
  opened,
  onClose,
  tenantId,
  automationId,
  draftVersion,
  nextNumber,
  onPublished,
  onInvalid,
}: {
  opened: boolean
  onClose: () => void
  tenantId: string
  automationId: string
  draftVersion: number | null
  nextNumber: number
  onPublished: (version: AutomationVersion) => void
  onInvalid: (issues: ValidationIssue[]) => void
}) {
  const api = useApi()
  const [notes, setNotes] = useState('')
  const publish = useMutation({
    mutationFn: () =>
      api.post<AutomationVersion>(tenantApi(tenantId, `/automations/${automationId}/versions`), { changeNotes: notes, draftVersion }),
    onSuccess: (v) => {
      setNotes('')
      onPublished(v)
    },
    onError: (error) => {
      if (error instanceof ApiError && Array.isArray(error.problem.issues)) onInvalid(error.problem.issues as ValidationIssue[])
    },
  })
  return (
    <Modal opened={opened} onClose={onClose} title={`Publish version ${nextNumber}`}>
      <Stack>
        <Text size="sm">
          Publishing freezes the saved draft as version {nextNumber}. Published versions never change; the execution engine and other workflows refer to
          them by number.
        </Text>
        <Textarea
          label="Change notes"
          autosize
          minRows={3}
          maxLength={4000}
          data-autofocus
          value={notes}
          onChange={(e) => setNotes(e.currentTarget.value)}
        />
        {publish.error && (
          <Alert color="red" p="xs">
            {errorMessage(publish.error)}
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button color="green" loading={publish.isPending} onClick={() => publish.mutate()}>
            Publish
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

const kindColors = { ADDED: 'green', REMOVED: 'red', CHANGED: 'blue' } as const

function CompareModal({ opened, onClose, tenantId, automationId }: { opened: boolean; onClose: () => void; tenantId: string; automationId: string }) {
  const api = useApi()
  const versions = useVersions(tenantId, automationId)
  const options = [
    { value: 'draft', label: 'Saved draft' },
    ...(versions.data ?? []).filter((v) => v.definitionHash).map((v) => ({ value: v.id, label: `v${v.versionNumber} (${v.status.toLowerCase()})` })),
  ]
  const [from, setFrom] = useState<string | null>(null)
  const [to, setTo] = useState<string | null>('draft')
  const effectiveFrom = from ?? options[1]?.value ?? null
  const comparison = useQuery({
    queryKey: ['tenant', tenantId, 'automations', automationId, 'compare', effectiveFrom, to],
    queryFn: () =>
      api.get<Comparison>(
        tenantApi(tenantId, `/automations/${automationId}/workflow/compare?from=${encodeURIComponent(effectiveFrom!)}&to=${encodeURIComponent(to!)}`),
      ),
    enabled: opened && !!effectiveFrom && !!to,
  })
  const result = comparison.data?.result
  return (
    <Modal opened={opened} onClose={onClose} title="Compare versions" size="xl">
      <Stack>
        <Group grow>
          <Select label="From" data={options} value={effectiveFrom} onChange={setFrom} allowDeselect={false} />
          <Select label="To" data={options} value={to} onChange={setTo} allowDeselect={false} />
        </Group>
        {options.length < 2 && <Text size="sm" c="dimmed">Publish a version to compare it with the draft.</Text>}
        {comparison.error && <Alert color="red">{errorMessage(comparison.error)}</Alert>}
        {comparison.isFetching && <Loader size="xs" />}
        {result && (
          <>
            <Text size="sm">
              {result.changes.length === 0
                ? result.layoutChanged
                  ? 'Only the layout differs; the workflows behave the same.'
                  : 'The two workflows are identical.'
                : `${many(result.changes.length, 'change')}${result.layoutChanged ? ', and the layout differs' : ''}.`}
            </Text>
            {result.changes.length > 0 && (
              <ScrollArea.Autosize mah={420} type="auto">
                <Table verticalSpacing={4} fz="sm">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Change</Table.Th>
                      <Table.Th>What</Table.Th>
                      <Table.Th>Details</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {result.changes.map((c, index) => (
                      <Table.Tr key={index}>
                        <Table.Td>
                          <Badge size="sm" color={kindColors[c.kind]} variant="light">
                            {c.kind.toLowerCase()}
                          </Badge>
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs" c="dimmed">
                            {c.area.toLowerCase()}
                          </Text>
                          {c.label}
                        </Table.Td>
                        <Table.Td>
                          {c.fields.map((f) => (
                            <Text key={f.field} size="xs" ff="monospace">
                              {f.field}: <span style={{ color: 'var(--mantine-color-red-7)' }}>{f.from ?? '∅'}</span> →{' '}
                              <span style={{ color: 'var(--mantine-color-green-7)' }}>{f.to ?? '∅'}</span>
                            </Text>
                          ))}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea.Autosize>
            )}
            <Text size="xs" c="dimmed" ff="monospace">
              {result.fromHash.slice(0, 12)} → {result.toHash.slice(0, 12)}
            </Text>
          </>
        )}
      </Stack>
    </Modal>
  )
}

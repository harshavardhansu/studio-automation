import { Badge, Group, Text, Tooltip } from '@mantine/core'
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position as HandlePosition,
  ReactFlow,
  useNodesInitialized,
  useReactFlow,
  useUpdateNodeInternals,
  type Connection as FlowConnection,
  type Edge,
  type Node,
  type NodeProps,
  type NodeTypes,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { createContext, memo, useCallback, useContext, useEffect, useMemo, useRef, useState, type CSSProperties, type DragEvent } from 'react'
import { categoryColors, connect, connectionId, DRAG_TYPE, fallbackPosition, FIT, moveNode, nodeSummary, portsOf, removeConnections, removeNodes } from './model'
import type { ActivitySpec, StepStatus, ValidationIssue, WorkflowDefinition, WorkflowNode } from './types'
import './studio.css'

/** What node components need to render; provided by the Studio page. */
export type StudioView = {
  definition: WorkflowDefinition
  specs: Map<string, ActivitySpec>
  issues: Map<string, ValidationIssue[]>
  stepStatus: Map<string, StepStatus>
  breakpoints: Set<string>
  pausedAt: string | null
}

/** With the nodes by id: hundreds of them ask for theirs at the same time. */
const StudioViewContext = createContext<(StudioView & { nodes: Map<string, WorkflowNode> }) | null>(null)

function useStudioView() {
  const view = useContext(StudioViewContext)
  if (!view) throw new Error('Studio node rendered outside the Studio')
  return view
}

const statusColor: Record<StepStatus, string> = {
  COMPLETED: 'var(--mantine-color-green-6)',
  FAILED: 'var(--mantine-color-red-6)',
  SKIPPED: 'var(--mantine-color-gray-5)',
  PAUSED: 'var(--mantine-color-orange-6)',
  RUNNING: 'var(--mantine-color-blue-6)',
}

type ActivityFlowNode = Node<Record<string, never>, 'activity'>

const NO_ISSUES: ValidationIssue[] = []

/** Finds what belongs to this node. The card below is only drawn again when that has changed. */
function ActivityNode({ id, selected }: NodeProps<ActivityFlowNode>) {
  const view = useStudioView()
  const node = view.nodes.get(id)
  if (!node) return null
  return (
    <NodeCard
      node={node}
      spec={view.specs.get(node.type)}
      issues={view.issues.get(id) ?? NO_ISSUES}
      status={view.stepStatus.get(id)}
      paused={view.pausedAt === id}
      breakpoint={view.breakpoints.has(id)}
      selected={selected}
    />
  )
}

type NodeCardProps = {
  node: WorkflowNode
  spec: ActivitySpec | undefined
  issues: ValidationIssue[]
  status: StepStatus | undefined
  paused: boolean
  breakpoint: boolean
  selected: boolean
}

const NodeCard = memo(function NodeCard({ node, spec, issues, status, paused, breakpoint, selected }: NodeCardProps) {
  const id = node.id
  const ports = portsOf(node, spec)
  const portKey = ports.map((p) => p.name).join('|')
  // React Flow measures a new node by itself. Later it has to be told when the ports have changed. Telling it at the
  // start as well would make it calculate the whole drawing once per node.
  const measured = useRef(portKey)
  const updateNodeInternals = useUpdateNodeInternals()
  useEffect(() => {
    if (measured.current === portKey) return
    measured.current = portKey
    updateNodeInternals(id)
  }, [id, portKey, updateNodeInternals])

  const errors = issues.filter((i) => i.severity === 'ERROR').length
  const warnings = issues.length - errors
  const color = categoryColors[spec?.category ?? ''] ?? 'gray'
  const border = paused
    ? statusColor.PAUSED
    : status
      ? statusColor[status]
      : errors > 0
        ? 'var(--mantine-color-red-5)'
        : 'var(--mantine-color-default-border)'
  const summary = nodeSummary(node)

  return (
    <div
      className="studio-node"
      data-selected={selected || undefined}
      data-testid={`node-${id}`}
      style={{ '--studio-node-border': border, '--studio-node-accent': `var(--mantine-color-${color}-6)` } as CSSProperties}
    >
      {node.type !== 'start' && <Handle type="target" position={HandlePosition.Left} id="in" className="studio-handle" />}
      <div className="studio-node-header">
        <Group gap={6} wrap="nowrap" justify="space-between">
          <Text size="sm" fw={600} truncate="end">
            {node.label || spec?.label || node.type}
          </Text>
          <Group gap={4} wrap="nowrap">
            {breakpoint && (
              <Tooltip label="Breakpoint">
                <span className="studio-breakpoint" aria-label="Breakpoint" />
              </Tooltip>
            )}
            {errors > 0 && (
              <Badge size="xs" flex="none" color="red" variant="filled" title={issues.map((i) => i.message).join('\n')}>
                {errors}
              </Badge>
            )}
            {errors === 0 && warnings > 0 && (
              <Badge size="xs" flex="none" color="yellow" variant="filled" title={issues.map((i) => i.message).join('\n')}>
                {warnings}
              </Badge>
            )}
          </Group>
        </Group>
        <Group gap={6} wrap="nowrap">
          <Text size="xs" c="dimmed">
            {spec?.label ?? `Unknown activity "${node.type}"`}
          </Text>
          {spec?.runtime === 'DESIGN_ONLY' && (
            <Badge size="xs" flex="none" variant="outline" color="gray" tt="none">
              design only
            </Badge>
          )}
          {status && (
            <Badge size="xs" flex="none" variant="light" color={status === 'COMPLETED' ? 'green' : status === 'FAILED' ? 'red' : 'gray'} tt="none">
              {paused ? 'paused' : status.toLowerCase()}
            </Badge>
          )}
        </Group>
      </div>
      {summary && (
        <Text size="xs" ff="monospace" className="studio-node-summary" truncate="end">
          {summary}
        </Text>
      )}
      {ports.length > 0 && (
        <div className="studio-ports">
          {ports.map((port) => (
            <div key={port.name} className="studio-port" data-region={port.kind === 'REGION' || undefined}>
              <Text size="xs" c="dimmed">
                {port.label}
              </Text>
              <Handle type="source" position={HandlePosition.Right} id={port.name} className="studio-handle" />
            </div>
          ))}
        </div>
      )}
    </div>
  )
})

const nodeTypes: NodeTypes = { activity: ActivityNode as NodeTypes[string] }

type CanvasProps = {
  view: StudioView
  readOnly: boolean
  selectedNodeId: string | null
  onSelectNode: (id: string | null) => void
  /** With the keyboard: the focus moves on to the properties. */
  onOpenNode: (id: string) => void
  onUpdate: (change: (definition: WorkflowDefinition) => WorkflowDefinition) => void
  onAddActivity: (type: string, position: { x: number; y: number }) => void
}

/**
 * The workflow canvas. Node positions, selection and measured sizes live in React Flow's node
 * state; everything that is part of the workflow (nodes, configuration, connections, layout)
 * lives in the definition and is written back through onUpdate.
 */
export function Canvas({ view, readOnly, selectedNodeId, onSelectNode, onOpenNode, onUpdate, onAddActivity }: CanvasProps) {
  const { definition, specs } = view
  const flow = useReactFlow()
  const byId = useMemo(() => new Map(definition.nodes.map((n) => [n.id, n])), [definition.nodes])
  const context = useMemo(() => ({ ...view, nodes: byId }), [view, byId])
  // Initialised from the definition on first render so that fitView sees every node.
  const [nodes, setNodes] = useState<ActivityFlowNode[]>(() =>
    definition.nodes.map((n, index) => ({
      id: n.id,
      type: 'activity',
      position: definition.layout?.[n.id] ?? fallbackPosition(definition, index),
      data: {},
      deletable: !readOnly && n.type !== 'start',
    })),
  )
  const [selectedEdges, setSelectedEdges] = useState<Set<string>>(new Set())

  // Fit the whole workflow into view once every node has been measured.
  const nodesInitialized = useNodesInitialized()
  const fitted = useRef(false)
  useEffect(() => {
    if (!nodesInitialized || fitted.current) return
    fitted.current = true
    void flow.fitView({ ...FIT, nodes: selectedNodeId ? [{ id: selectedNodeId }] : undefined })
  }, [nodesInitialized, flow, selectedNodeId])

  // Bring React Flow's nodes in line with the definition (added, removed or moved from outside).
  useEffect(() => {
    // React Flow owns measured sizes and drag state, so its node list is synchronised rather than derived.
    // oxlint-disable-next-line react/set-state-in-effect
    setNodes((previous) => {
      const shown = new Map(previous.map((n) => [n.id, n]))
      return definition.nodes.map((n, index) => {
        const position = definition.layout?.[n.id] ?? fallbackPosition(definition, index)
        const existing = shown.get(n.id)
        const selected = n.id === selectedNodeId
        if (existing) {
          const moved = !existing.dragging && (existing.position.x !== position.x || existing.position.y !== position.y)
          if (!moved && existing.selected === selected) return existing
          return { ...existing, position: moved ? position : existing.position, selected }
        }
        return { id: n.id, type: 'activity', position, data: {}, selected, deletable: !readOnly && n.type !== 'start' }
      })
    })
  }, [definition, selectedNodeId, readOnly])

  const edges = useMemo<Edge[]>(
    () =>
      (definition.connections ?? []).map((c) => {
        const source = byId.get(c.source)
        const port = source ? portsOf(source, specs.get(source.type)).find((p) => p.name === c.sourcePort) : undefined
        const id = connectionId(c)
        return {
          id,
          source: c.source,
          sourceHandle: c.sourcePort,
          target: c.target,
          targetHandle: 'in',
          label: c.sourcePort === 'next' ? undefined : (port?.label ?? c.sourcePort),
          selected: selectedEdges.has(id),
          deletable: !readOnly,
          markerEnd: { type: MarkerType.ArrowClosed },
          className: port?.kind === 'REGION' ? 'studio-edge-region' : undefined,
        }
      }),
    [definition.connections, byId, specs, selectedEdges, readOnly],
  )

  const isValidConnection = useCallback(
    (c: Edge | FlowConnection) => {
      if (!c.sourceHandle || c.source === c.target) return false
      return byId.get(c.target)?.type !== 'start'
    },
    [byId],
  )

  const onDrop = useCallback(
    (event: DragEvent) => {
      const type = event.dataTransfer.getData(DRAG_TYPE)
      if (!type || readOnly) return
      event.preventDefault()
      onAddActivity(type, flow.screenToFlowPosition({ x: event.clientX - 100, y: event.clientY - 20 }))
    },
    [flow, onAddActivity, readOnly],
  )

  return (
    <StudioViewContext.Provider value={context}>
      <ReactFlow<ActivityFlowNode, Edge>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={(changes) => {
          setNodes((current) => changes.applyTo(current))
          for (const change of changes.getByType('position')) {
            if (change.position && !change.dragging) onUpdate((d) => moveNode(d, change.id, change.position!))
          }
        }}
        onNodeDragStop={(_event, _node, dragged) => {
          onUpdate((d) => dragged.reduce((acc, n) => moveNode(acc, n.id, n.position), d))
        }}
        onEdgesChange={(changes) => {
          const selection = changes.getByType('select')
          if (selection.length === 0) return
          setSelectedEdges((current) => {
            const next = new Set(current)
            selection.forEach((c) => (c.selected ? next.add(c.id) : next.delete(c.id)))
            return next
          })
        }}
        onNodesDelete={(deleted) => onUpdate((d) => removeNodes(d, deleted.map((n) => n.id)))}
        onEdgesDelete={(deleted) => onUpdate((d) => removeConnections(d, deleted.map((e) => e.id)))}
        onConnect={(c) => {
          if (!c.sourceHandle) return
          onUpdate((d) => connect(d, { source: c.source, sourcePort: c.sourceHandle!, target: c.target }))
        }}
        isValidConnection={isValidConnection}
        onNodeClick={(_event, node) => onSelectNode(node.id)}
        // React Flow marks a node when Enter is pressed on it, but does not report it as a click.
        onKeyDown={(event) => {
          if (event.key !== 'Enter' && event.key !== ' ') return
          const id = (event.target as HTMLElement).closest('.react-flow__node')?.getAttribute('data-id')
          if (id) onOpenNode(id)
        }}
        onPaneClick={() => onSelectNode(null)}
        onDragOver={(event) => {
          if (readOnly) return
          event.preventDefault()
          event.dataTransfer.dropEffect = 'move'
        }}
        onDrop={onDrop}
        nodesDraggable={!readOnly}
        nodesConnectable={!readOnly}
        deleteKeyCode={readOnly ? null : ['Backspace', 'Delete']}
        // Keep every node and edge on one layer: raising a selected node also raises its edges,
        // whose hit areas then cover the output handles of neighbouring nodes.
        elevateNodesOnSelect={false}
        defaultEdgeOptions={{ interactionWidth: 12 }}
        minZoom={0.2}
        maxZoom={2}
        proOptions={{ hideAttribution: false }}
      >
        <Background gap={16} />
        <Controls showInteractive={false} />
        <MiniMap pannable zoomable ariaLabel="Workflow overview" style={{ width: 150, height: 100 }} />
      </ReactFlow>
    </StudioViewContext.Provider>
  )
}

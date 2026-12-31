// Pure editing operations on a workflow definition. The Studio keeps the definition as its single
// source of state; the canvas is derived from it.

import type {
  ActivitySpec,
  Argument,
  Connection,
  FieldKind,
  PortSpec,
  Position,
  ValidationIssue,
  WorkflowDefinition,
  WorkflowNode,
} from './types'

export const MAX_PARALLEL_BRANCHES = 10

/** How a drawing is brought into view: with some room around it. (A plain number would be a margin in pixels.) */
export const FIT = { padding: '8%', maxZoom: 1 } as const

/** Output ports of a node, including those defined by its configuration (mirrors ActivityCatalog.ports). */
export function portsOf(node: WorkflowNode, spec: ActivitySpec | undefined): PortSpec[] {
  if (!spec) return []
  const ports: PortSpec[] = []
  if (spec.dynamicPorts === 'cases') {
    const cases = Array.isArray(node.config?.cases) ? (node.config.cases as Record<string, unknown>[]) : []
    for (const c of cases) {
      if (typeof c?.port === 'string' && c.port.trim() !== '') ports.push({ name: c.port, label: c.port, kind: 'FLOW' })
    }
  }
  if (spec.dynamicPorts === 'branches') {
    const raw = node.config?.branches
    const count = typeof raw === 'number' && Number.isFinite(raw) ? raw : 2
    for (let i = 1; i <= Math.min(count, MAX_PARALLEL_BRANCHES); i++) {
      ports.push({ name: `branch-${i}`, label: `Branch ${i}`, kind: 'REGION' })
    }
  }
  return [...ports, ...spec.ports]
}

/** A new node id that is unique in the definition and valid for the schema (letters, digits, - and _). */
export function newNodeId(definition: WorkflowDefinition, type: string): string {
  const base = type.replace(/[^A-Za-z0-9]/g, '') || 'node'
  const taken = new Set(definition.nodes.map((n) => n.id))
  for (let i = 1; ; i++) {
    const id = `${base}${i}`
    if (!taken.has(id)) return id
  }
}

/** The configuration a freshly added activity starts with: defaults, plus empty lists for required lists. */
export function defaultConfig(spec: ActivitySpec): Record<string, unknown> {
  const config: Record<string, unknown> = {}
  for (const field of spec.fields) {
    if (field.defaultValue !== null && field.defaultValue !== undefined) {
      config[field.name] = field.defaultValue
    } else if (field.kind === 'ASSIGNMENTS' || field.kind === 'CASES') {
      config[field.name] = []
    } else if (field.kind === 'OUTPUT_MAPPINGS') {
      config[field.name] = {}
    }
  }
  return config
}

export function addNode(
  definition: WorkflowDefinition,
  spec: ActivitySpec,
  position: Position,
): { definition: WorkflowDefinition; id: string } {
  const id = newNodeId(definition, spec.type)
  position = freePosition(definition, position)
  const node: WorkflowNode = { id, type: spec.type, label: spec.label, config: defaultConfig(spec) }
  return {
    id,
    definition: {
      ...definition,
      nodes: [...definition.nodes, node],
      layout: { ...definition.layout, [id]: { x: Math.round(position.x), y: Math.round(position.y) } },
    },
  }
}

/**
 * Moves a requested position down until it does not sit on top of an existing node. Nodes are
 * 220 px wide and up to about 150 px tall (activities with several output ports), so a new node
 * needs that much room below each node it would otherwise overlap.
 */
export function freePosition(definition: WorkflowDefinition, position: Position): Position {
  const taken = Object.values(definition.layout ?? {})
  const candidate = { x: Math.round(position.x), y: Math.round(position.y) }
  for (let i = 0; i < 50; i++) {
    const blocker = taken.find((p) => Math.abs(p.x - candidate.x) < 230 && candidate.y > p.y - 90 && candidate.y < p.y + 150)
    if (!blocker) break
    candidate.y = blocker.y + 150
  }
  return candidate
}

export function updateNode(definition: WorkflowDefinition, id: string, patch: Partial<WorkflowNode>): WorkflowDefinition {
  return { ...definition, nodes: definition.nodes.map((n) => (n.id === id ? { ...n, ...patch } : n)) }
}

export function setNodeConfig(definition: WorkflowDefinition, id: string, field: string, value: unknown): WorkflowDefinition {
  return {
    ...definition,
    nodes: definition.nodes.map((n) => {
      if (n.id !== id) return n
      const config = { ...n.config }
      if (value === undefined) delete config[field]
      else config[field] = value
      return { ...n, config }
    }),
  }
}

/** Removes nodes together with every connection that touches them. */
export function removeNodes(definition: WorkflowDefinition, ids: string[]): WorkflowDefinition {
  if (ids.length === 0) return definition
  const gone = new Set(ids)
  const layout = { ...definition.layout }
  ids.forEach((id) => delete layout[id])
  return {
    ...definition,
    nodes: definition.nodes.filter((n) => !gone.has(n.id)),
    connections: (definition.connections ?? []).filter((c) => !gone.has(c.source) && !gone.has(c.target)),
    layout,
  }
}

export function connectionId(c: Connection): string {
  return `${c.source}:${c.sourcePort}->${c.target}`
}

/** Adds a connection. An output port has at most one connection, so an existing one is replaced. */
export function connect(definition: WorkflowDefinition, connection: Connection): WorkflowDefinition {
  const others = (definition.connections ?? []).filter(
    (c) => !(c.source === connection.source && c.sourcePort === connection.sourcePort),
  )
  return { ...definition, connections: [...others, connection] }
}

/** Leads an output port to an activity, or to none. */
export function leadTo(definition: WorkflowDefinition, source: string, sourcePort: string, target: string | null): WorkflowDefinition {
  if (target) return connect(definition, { source, sourcePort, target })
  return removeConnections(definition, (definition.connections ?? []).filter((c) => c.source === source && c.sourcePort === sourcePort).map(connectionId))
}

export function removeConnections(definition: WorkflowDefinition, ids: string[]): WorkflowDefinition {
  if (ids.length === 0) return definition
  const gone = new Set(ids)
  return { ...definition, connections: (definition.connections ?? []).filter((c) => !gone.has(connectionId(c))) }
}

/** Drops connections from ports that no longer exist (after Switch cases or Parallel branches change). */
export function pruneDanglingPorts(definition: WorkflowDefinition, specs: Map<string, ActivitySpec>): WorkflowDefinition {
  const portNames = new Map(definition.nodes.map((n) => [n.id, new Set(portsOf(n, specs.get(n.type)).map((p) => p.name))]))
  const connections = (definition.connections ?? []).filter((c) => portNames.get(c.source)?.has(c.sourcePort) ?? true)
  return connections.length === (definition.connections ?? []).length ? definition : { ...definition, connections }
}

export function moveNode(definition: WorkflowDefinition, id: string, position: Position): WorkflowDefinition {
  return { ...definition, layout: { ...definition.layout, [id]: { x: Math.round(position.x), y: Math.round(position.y) } } }
}

/** A position for a node that has none: to the right of the right-most node. */
export function fallbackPosition(_definition: WorkflowDefinition, index: number): Position {
  return { x: 80 + index * 220, y: 200 }
}

export function issuesByNode(issues: ValidationIssue[]): Map<string, ValidationIssue[]> {
  const map = new Map<string, ValidationIssue[]>()
  for (const issue of issues) {
    if (!issue.nodeId) continue
    map.set(issue.nodeId, [...(map.get(issue.nodeId) ?? []), issue])
  }
  return map
}

/** JSON with object keys sorted, for comparing definitions regardless of key order. */
export function stableStringify(value: unknown): string {
  return JSON.stringify(value, (_key, v: unknown) => {
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      return Object.fromEntries(Object.entries(v as Record<string, unknown>).sort(([a], [b]) => a.localeCompare(b)))
    }
    return v
  })
}

/**
 * Whether two definitions mean the same thing for saving purposes. Nodes and connections are
 * compared as sets (the backend stores them sorted); empty and missing optional values are equal.
 */
export function sameDefinition(a: WorkflowDefinition, b: WorkflowDefinition): boolean {
  return stableStringify(normalize(a)) === stableStringify(normalize(b))
}

function normalize(d: WorkflowDefinition): unknown {
  const clean = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(clean)
    if (v && typeof v === 'object') {
      const out: Record<string, unknown> = {}
      for (const [k, x] of Object.entries(v as Record<string, unknown>)) {
        if (x === null || x === undefined || x === '') continue
        out[k] = clean(x)
      }
      return out
    }
    return v
  }
  return clean({
    ...d,
    nodes: [...d.nodes].sort((x, y) => x.id.localeCompare(y.id)),
    connections: [...(d.connections ?? [])].map(connectionId).sort(),
  })
}

/** Parses a definition from an imported file; throws an Error with a readable message if it is not one. */
export function parseImportedDefinition(text: string): WorkflowDefinition {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    throw new Error('The file is not valid JSON.')
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('The file does not contain a workflow definition.')
  const d = parsed as Partial<WorkflowDefinition>
  if (typeof d.schemaVersion !== 'string') throw new Error('The file has no schemaVersion; it is not a workflow definition.')
  if (!Array.isArray(d.nodes)) throw new Error('The file has no nodes list; it is not a workflow definition.')
  return parsed as WorkflowDefinition
}

/** Settings of the activities that use documents and language models; edited by IntelligenceField. */
export const INTELLIGENCE_KINDS: FieldKind[] = ['AI_CONNECTION_REF', 'DOCUMENT_TYPE_REF', 'AGENT_TOOLS', 'AGENT_ANSWER']

/** A valid tool name from an automation's name, for example "Find invoice" -> "find_invoice". */
export function toolName(name: string, taken: string[]): string {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 50) || 'tool'
  const start = /^[a-z_]/.test(base) ? base : `t_${base}`
  for (let i = 1; ; i++) {
    const candidate = i === 1 ? start : `${start}_${i}`
    if (!taken.includes(candidate)) return candidate
  }
}

export const DRAG_TYPE = 'application/x-studio-activity'

export const categoryColors: Record<string, string> = {
  Flow: 'gray',
  Data: 'blue',
  Control: 'violet',
  Loops: 'grape',
  'Error handling': 'red',
  Reuse: 'teal',
  Integration: 'orange',
  People: 'yellow',
  Automation: 'cyan',
  Intelligence: 'indigo',
}

function shorten(value: unknown, length = 38): string {
  const text = typeof value === 'string' ? value : value === undefined || value === null ? '' : JSON.stringify(value)
  return text.length > length ? `${text.slice(0, length - 1)}…` : text
}

/** One line describing what a node is configured to do. */
export function nodeSummary(node: WorkflowNode): string {
  const c = node.config ?? {}
  switch (node.type) {
    case 'if':
    case 'while':
      return shorten(c.condition)
    case 'switch':
      return shorten(c.value)
    case 'log':
      return shorten(c.message)
    case 'assign': {
      const list = Array.isArray(c.assignments) ? (c.assignments as { variable?: string; value?: string }[]) : []
      if (list.length === 0) return 'No assignments'
      const first = `${list[0].variable ?? '?'} = ${list[0].value ?? ''}`
      return shorten(list.length > 1 ? `${first} (+${list.length - 1})` : first)
    }
    case 'forEach':
      return shorten(`${String(c.itemVariable ?? '?')} in ${String(c.items ?? '?')}`)
    case 'delay':
      return shorten(`${String(c.seconds ?? '?')} s`)
    case 'throw':
      return shorten(c.code)
    case 'tryCatch':
      return shorten(c.errorVariable ? `error → ${String(c.errorVariable)}` : '')
    case 'parallel':
      return `${String(c.branches ?? 2)} branches`
    case 'invokeWorkflow':
      return c.version ? `version ${String(c.version)}` : ''
    case 'httpRequest':
      return shorten(`${String(c.method ?? 'GET')} ${String(c.url ?? '')}`)
    case 'humanApproval':
      return shorten(c.title)
    case 'browserActions': {
      const steps = Array.isArray(c.steps) ? c.steps.length : 0
      const place = c.startUrl || (c.session ? `in ${String(c.session)}` : '')
      return shorten(`${steps} step${steps === 1 ? '' : 's'} · ${String(place)}`)
    }
    case 'desktopActions': {
      const steps = Array.isArray(c.steps) ? c.steps.length : 0
      return shorten(`${steps} step${steps === 1 ? '' : 's'} · ${String(c.application ?? '')}`)
    }
    case 'openPoint':
      return shorten(c.note)
    case 'processDocument':
      return shorten([c.documentType ?? 'any type', c.document].filter(Boolean).join(' · '))
    case 'aiAgent': {
      const tools = Array.isArray(c.tools) ? c.tools.length : 0
      return shorten(`${tools} tool${tools === 1 ? '' : 's'} · ${String(c.task ?? '')}`)
    }
    case 'connectorOperation':
      return shorten([c.connection, c.operation].filter(Boolean).join(' · '))
    case 'end': {
      const outputs = c.outputs && typeof c.outputs === 'object' ? Object.keys(c.outputs) : []
      return outputs.length ? `Sets ${outputs.join(', ')}` : ''
    }
    default:
      return ''
  }
}

const TOO_LONG = 'Enter at most 15 digits. A longer number has to be a text.'

/** Converts the text typed for an input into the value sent to the server, by the argument's type. */
export function parseInput(text: string, arg: Pick<Argument, 'type'>): { value?: unknown; error?: string } {
  if (text.trim() === '') return {}
  switch (arg.type) {
    case 'STRING':
      return { value: text }
    case 'INTEGER':
      if (!/^-?\d+$/.test(text.trim())) return { error: 'Enter a whole number.' }
      // Browsers would round a longer one without a word.
      return Number.isSafeInteger(Number(text)) ? { value: Number(text) } : { error: TOO_LONG }
    case 'NUMBER':
      if (!Number.isFinite(Number(text))) return { error: 'Enter a number, with a point for the decimals: 1234.50' }
      return /^-?\d+$/.test(text.trim()) && !Number.isSafeInteger(Number(text)) ? { error: TOO_LONG } : { value: Number(text) }
    case 'BOOLEAN':
      return text.trim() === 'true' || text.trim() === 'false' ? { value: text.trim() === 'true' } : { error: 'Enter true or false.' }
    default: {
      const wrong = { error: arg.type === 'LIST' ? 'Enter a list, for example [1, 2].' : 'Enter an object, for example {"a": 1}.' }
      try {
        const value: unknown = JSON.parse(text)
        if (arg.type === 'LIST') return Array.isArray(value) ? { value } : wrong
        return arg.type === 'ANY' || (value !== null && typeof value === 'object' && !Array.isArray(value)) ? { value } : wrong
      } catch {
        // Any value may be a plain text, but not JSON with a mistake in it.
        return arg.type === 'ANY' && !/^\s*[[{"]/.test(text) ? { value: text } : arg.type === 'ANY' ? { error: 'This is not valid JSON.' } : wrong
      }
    }
  }
}

type StepNeeds = { selector?: boolean; value?: boolean; name?: 'result' | 'file' | 'secret' }

const SHARED_STEPS: Record<string, StepNeeds> = {
  click: { selector: true },
  fill: { selector: true, value: true },
  select: { selector: true, value: true },
  check: { selector: true },
  waitFor: { selector: true },
  expectText: { selector: true, value: true },
  extractText: { selector: true, name: 'result' },
  screenshot: { name: 'result' },
}

/** What each browser and desktop step needs. Matches BROWSER_STEPS and DESKTOP_STEPS in the backend's catalog.py. */
export const STEP_ACTIONS: Record<'BROWSER_STEPS' | 'DESKTOP_STEPS', Record<string, StepNeeds>> = {
  BROWSER_STEPS: {
    ...SHARED_STEPS,
    goto: { value: true },
    press: { selector: true, value: true },
    expectVisible: { selector: true },
    fillSecret: { selector: true, name: 'secret' },
    upload: { selector: true, value: true, name: 'file' },
    download: { selector: true, name: 'result' },
    type: { value: true },
    isVisible: { selector: true, value: true, name: 'result' },
    close: {},
  },
  DESKTOP_STEPS: { ...SHARED_STEPS, press: { value: true }, window: { value: true } },
}

import { getViewportForBounds } from '@xyflow/react'
import { describe, expect, it } from 'vitest'
import activities from '../../../backend-py/studio/workflow/activities.json'
import {
  addNode,
  FIT,
  INTELLIGENCE_KINDS,
  connect,
  connectionId,
  defaultConfig,
  newNodeId,
  nodeSummary,
  parseImportedDefinition,
  parseInput,
  portsOf,
  pruneDanglingPorts,
  removeConnections,
  removeNodes,
  sameDefinition,
  toolName,
} from './model'
import type { ActivitySpec, WorkflowDefinition } from './types'

const spec = (partial: Partial<ActivitySpec> & Pick<ActivitySpec, 'type'>): ActivitySpec => ({
  label: partial.type,
  category: 'Flow',
  description: '',
  ports: [{ name: 'next', label: 'Next', kind: 'FLOW' }],
  dynamicPorts: null,
  fields: [],
  runtime: 'EXECUTABLE',
  runtimeNote: null,
  supportsRetry: false,
  supportsTimeout: false,
  ...partial,
})

const log = spec({
  type: 'log',
  label: 'Log',
  fields: [
    { name: 'level', label: 'Level', kind: 'SELECT', required: true, expectedType: null, options: ['INFO'], defaultValue: 'INFO', help: null },
    { name: 'message', label: 'Message', kind: 'EXPRESSION', required: true, expectedType: 'STRING', options: null, defaultValue: null, help: null },
  ],
})
const switchSpec = spec({ type: 'switch', dynamicPorts: 'cases', ports: [{ name: 'default', label: 'Default', kind: 'FLOW' }] })
const parallel = spec({ type: 'parallel', dynamicPorts: 'branches' })

const starter = (): WorkflowDefinition => ({
  schemaVersion: '1.0',
  nodes: [
    { id: 'start', type: 'start', label: 'Start', config: {} },
    { id: 'end', type: 'end', label: 'End', config: { outputs: {} } },
  ],
  connections: [{ source: 'start', sourcePort: 'next', target: 'end' }],
  layout: { start: { x: 80, y: 200 }, end: { x: 400, y: 200 } },
})

describe('workflow editing model', () => {
  it('adds activities with unique schema-valid ids, defaults and a layout position', () => {
    let d = starter()
    const first = addNode(d, log, { x: 10.4, y: 20.6 })
    d = first.definition
    const second = addNode(d, log, { x: 0, y: 0 })
    d = second.definition
    expect(first.id).toBe('log1')
    expect(second.id).toBe('log2')
    expect(d.nodes.find((n) => n.id === 'log1')).toEqual({ id: 'log1', type: 'log', label: 'Log', config: { level: 'INFO' } })
    expect(d.layout?.log1).toEqual({ x: 10, y: 21 })
    expect(newNodeId(d, 'tryCatch')).toBe('tryCatch1')
    // activities never land on top of existing ones
    expect(d.layout?.log2).toEqual({ x: 0, y: 350 }) // below log1 and the Start node
    expect(addNode(d, log, { x: 400, y: 210 }).definition.layout?.log3).toEqual({ x: 400, y: 350 })
    expect(defaultConfig(spec({ type: 'assign', fields: [{ name: 'assignments', label: '', kind: 'ASSIGNMENTS', required: true, expectedType: null, options: null, defaultValue: null, help: null }] }))).toEqual({ assignments: [] })
  })

  it('computes dynamic ports for Switch cases and Parallel branches', () => {
    expect(portsOf({ id: 's', type: 'switch', config: { cases: [{ port: 'gold' }, { port: '' }, { port: 'silver' }] } }, switchSpec).map((p) => p.name)).toEqual([
      'gold',
      'silver',
      'default',
    ])
    expect(portsOf({ id: 'p', type: 'parallel', config: {} }, parallel).map((p) => p.name)).toEqual(['branch-1', 'branch-2', 'next'])
    expect(portsOf({ id: 'p', type: 'parallel', config: { branches: 3 } }, parallel)[2]).toEqual({ name: 'branch-3', label: 'Branch 3', kind: 'REGION' })
  })

  it('keeps one connection per output port and removes connections with their nodes', () => {
    let d = addNode(starter(), log, { x: 0, y: 0 }).definition
    d = connect(d, { source: 'start', sourcePort: 'next', target: 'log1' })
    d = connect(d, { source: 'log1', sourcePort: 'next', target: 'end' })
    expect(d.connections?.map(connectionId)).toEqual(['start:next->log1', 'log1:next->end'])
    expect(removeConnections(d, ['log1:next->end']).connections).toHaveLength(1)
    const removed = removeNodes(d, ['log1'])
    expect(removed.connections).toEqual([])
    expect(removed.layout?.log1).toBeUndefined()
  })

  it('drops connections from ports that disappeared', () => {
    const d: WorkflowDefinition = {
      ...starter(),
      nodes: [...starter().nodes, { id: 's', type: 'switch', config: { cases: [] } }],
      connections: [{ source: 's', sourcePort: 'gold', target: 'end' }, { source: 's', sourcePort: 'default', target: 'end' }],
    }
    expect(pruneDanglingPorts(d, new Map([['switch', switchSpec]])).connections?.map((c) => c.sourcePort)).toEqual(['default'])
  })

  it('treats definitions as equal regardless of key order, node order and empty optional values', () => {
    const a = starter()
    const b: WorkflowDefinition = { ...starter(), description: '', nodes: [...starter().nodes].reverse(), arguments: undefined }
    expect(sameDefinition(a, b)).toBe(true)
    expect(sameDefinition(a, { ...b, description: 'changed' })).toBe(false)
  })

  it('parses typed debug inputs and rejects malformed ones', () => {
    expect(parseInput('', { type: 'INTEGER' })).toEqual({})
    expect(parseInput('42', { type: 'INTEGER' })).toEqual({ value: 42 })
    expect(parseInput('4.2', { type: 'INTEGER' }).error).toBeDefined()
    // 17 digits: JavaScript would make 12345678901234568 of it.
    expect(parseInput('12345678901234567', { type: 'INTEGER' }).error).toContain('15 digits')
    expect(parseInput('4.2', { type: 'NUMBER' })).toEqual({ value: 4.2 })
    expect(parseInput('true', { type: 'BOOLEAN' })).toEqual({ value: true })
    expect(parseInput(' hi ', { type: 'STRING' })).toEqual({ value: ' hi ' })
    expect(parseInput('[1,2]', { type: 'LIST' })).toEqual({ value: [1, 2] })
    expect(parseInput('[1,', { type: 'LIST' }).error).toBeDefined()
    expect(parseInput('{"a": 1}', { type: 'OBJECT' })).toEqual({ value: { a: 1 } })
    for (const text of ['[1]', '5', 'null', 'a: 1']) expect(parseInput(text, { type: 'OBJECT' }).error).toContain('object')
    expect(parseInput('{"a": 1}', { type: 'LIST' }).error).toContain('list')
    expect(parseInput('plain', { type: 'ANY' })).toEqual({ value: 'plain' })
    expect(parseInput('5', { type: 'ANY' })).toEqual({ value: 5 })
    expect(parseInput('{"a": ', { type: 'ANY' }).error).toContain('not valid JSON')
  })

  it('validates imported files before loading them', () => {
    expect(() => parseImportedDefinition('nope')).toThrow('not valid JSON')
    expect(() => parseImportedDefinition('{"nodes": []}')).toThrow('schemaVersion')
    expect(parseImportedDefinition(JSON.stringify(starter())).nodes).toHaveLength(2)
  })

  it('summarises node configuration for the canvas', () => {
    expect(nodeSummary({ id: 'a', type: 'assign', config: { assignments: [{ variable: 'x', value: 'x + 1' }, { variable: 'y', value: '2' }] } })).toBe(
      'x = x + 1 (+1)',
    )
    expect(nodeSummary({ id: 'f', type: 'forEach', config: { itemVariable: 'invoice', items: 'invoices' } })).toBe('invoice in invoices')
  })
})

describe('documents and agents', () => {
  it('names tools after their workflow', () => {
    expect(toolName('Find invoice', [])).toBe('find_invoice')
    expect(toolName('Find invoice', ['find_invoice', 'find_invoice_2'])).toBe('find_invoice_3')
    expect(toolName('3-way match!', [])).toBe('t_3_way_match')
    expect(toolName('€€', [])).toBe('tool')
  })

  it('summarizes the activities', () => {
    expect(nodeSummary({ id: 'a', type: 'processDocument', config: { document: 'file' } })).toBe('any type · file')
    expect(nodeSummary({ id: 'a', type: 'aiAgent', config: { task: "'Sort'", tools: [{}] } })).toBe("1 tool · 'Sort'")
  })

  it('has an editor for every setting in the catalog', () => {
    const kinds = new Set((activities as unknown as ActivitySpec[]).flatMap((a) => a.fields.map((f) => f.kind)))
    // Edited together by the forms for sub-workflows and connectors.
    const together = ['AUTOMATION_REF', 'INPUT_MAPPINGS', 'RESULT_MAPPINGS', 'CONNECTOR_REF', 'OPERATION_REF', 'CONNECTION_REF']
    const simple = ['EXPRESSION', 'TEXT', 'MULTILINE_TEXT', 'IDENTIFIER', 'INTEGER', 'SELECT', 'DATA_TYPE', 'VARIABLE_REF', 'CREDENTIAL_REF', 'ROLE_REF', 'ASSIGNMENTS', 'CASES', 'HEADERS', 'BROWSER_STEPS', 'DESKTOP_STEPS', 'OUTPUT_MAPPINGS']
    expect([...kinds].filter((k) => ![...together, ...simple, ...INTELLIGENCE_KINDS].includes(k))).toEqual([])
  })
})

describe('bringing a drawing into view', () => {
  it('leaves room around it', () => {
    // Start and End of a new workflow, in the drawing area of a laptop.
    const drawing = { x: 80, y: 200, width: 540, height: 78 }
    const { x, zoom } = getViewportForBounds(drawing, 438, 416, 0.2, FIT.maxZoom, FIT.padding)
    expect(x + drawing.x * zoom).toBeGreaterThan(30)
    expect(438 - (x + (drawing.x + drawing.width) * zoom)).toBeGreaterThan(30)
  })
})

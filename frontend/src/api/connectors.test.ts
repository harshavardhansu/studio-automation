import { describe, expect, it } from 'vitest'
import activities from '../../../backend-py/studio/workflow/activities.json'
import ai from '../../../backend-py/studio/connectors/ai.json'
import email from '../../../backend-py/studio/connectors/email.json'
import microsoft365 from '../../../backend-py/studio/connectors/microsoft365.json'
import sftp from '../../../backend-py/studio/connectors/sftp.json'
import sql from '../../../backend-py/studio/connectors/sql.json'
import { nodeSummary } from '../studio/model'
import { cleanConfig, missingSettings } from './connectors'
import type { Connector } from './types'

describe('connection forms', () => {
  it('ask for what the manifest requires', () => {
    expect(missingSettings(sql as unknown as Connector, {})).toEqual(['Server', 'Database name'])
    expect(missingSettings(email as unknown as Connector, { fromAddress: 'a@b.c', smtpHost: '' })).toEqual(['SMTP server'])
    expect(missingSettings(undefined, {})).toEqual([])
  })

  it('leave out empty settings', () => {
    expect(cleanConfig({ host: 'a', port: undefined, caCertificate: '', tls: null })).toEqual({ host: 'a' })
  })

  it('know every setting and input type', () => {
    const manifests = [ai, sql, email, microsoft365, sftp] as unknown as Connector[]
    const types = manifests.flatMap((m) => [...m.config, ...m.operations.flatMap((o) => o.inputs)]).map((p) => p.type)
    expect([...new Set(types)].sort()).toEqual(['ANY', 'BOOLEAN', 'DECIMAL', 'HOST', 'INTEGER', 'LIST', 'OBJECT', 'STRING'])
  })
})

it('summarizes connector activities', () => {
  expect(activities.some((a) => a.type === 'connectorOperation')).toBe(true)
  const config = { connector: 'sql', connection: 'erp', operation: 'query' }
  expect(nodeSummary({ id: 'n', type: 'connectorOperation', label: '', config })).toBe('erp · query')
})

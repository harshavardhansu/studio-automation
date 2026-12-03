import { describe, expect, it } from 'vitest'
import { Permissions } from './access'

const access = {
  tenantId: 't1',
  tenantWide: ['workspace:read'],
  workspaces: { w1: ['automation:manage', 'automation:read'] },
}

describe('Permissions', () => {
  it('grants nothing before access has loaded', () => {
    const p = new Permissions(undefined)
    expect(p.can('workspace:read')).toBe(false)
    expect(p.canAnywhere('workspace:read')).toBe(false)
  })

  it('applies tenant-wide permissions to every workspace', () => {
    const p = new Permissions(access)
    expect(p.can('workspace:read')).toBe(true)
    expect(p.can('workspace:read', 'w2')).toBe(true)
  })

  it('limits workspace permissions to that workspace', () => {
    const p = new Permissions(access)
    expect(p.can('automation:manage', 'w1')).toBe(true)
    expect(p.can('automation:manage', 'w2')).toBe(false)
    expect(p.can('automation:manage')).toBe(false)
    expect(p.canAnywhere('automation:manage')).toBe(true)
    expect(p.canAnywhere('audit:read')).toBe(false)
  })
})

import { Card, Group, Table, Text } from '@mantine/core'
import { useState, type ReactNode } from 'react'
import { ticks, type DayFigures } from '../api/insights'
import './charts.css'

/** A headline number with its change against the period before. */
export function StatTile({ label, value, change, good, note }: { label: string; value: string; change?: number | null; good?: 'up' | 'down'; note?: ReactNode }) {
  const better = change ? (change > 0) === (good === 'up') : null
  return (
    <Card withBorder padding="md">
      <Text size="sm" c="dimmed">
        {label}
      </Text>
      <Text fz={26} fw={600} lh={1.3}>
        {value}
      </Text>
      {change !== undefined && change !== null && (
        <Text size="xs" c={!good || better === null ? 'dimmed' : better ? 'green' : 'red'}>
          {change > 0 ? '+' : ''}
          {change}
          {' vs. the period before'}
        </Text>
      )}
      {note && (
        <Text size="xs" c="dimmed">
          {note}
        </Text>
      )}
    </Card>
  )
}

const SERIES = [
  { key: 'succeeded', label: 'Succeeded', color: 'var(--chart-good)' },
  { key: 'failed', label: 'Failed', color: 'var(--chart-bad)' },
  { key: 'unclear', label: 'Unclear outcome', color: 'var(--chart-unclear)' },
  { key: 'other', label: 'Cancelled or not finished', color: 'var(--chart-other)' },
] as const

type Row = { day: string } & Record<(typeof SERIES)[number]['key'], number>

function shortDay(day: string): string {
  return new Date(`${day}T00:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

/** Executions per day, stacked by how they ended. Every value is in the tooltip and in the table. */
export function DayColumns({ days, asTable }: { days: DayFigures[]; asTable: boolean }) {
  const [active, setActive] = useState<number | null>(null)
  const rows: Row[] = days.map((d) => ({ day: d.day, succeeded: d.succeeded, failed: d.failed, unclear: d.unclear, other: d.cancelled + d.open }))
  const sums = rows.map((r) => SERIES.reduce((sum, s) => sum + r[s.key], 0))
  if (asTable) {
    return (
      <Table.ScrollContainer minWidth={500} mah={320}>
        <Table striped stickyHeader style={{ fontVariantNumeric: 'tabular-nums' }}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Day</Table.Th>
              {SERIES.map((s) => (
                <Table.Th key={s.key} ta="right">
                  {s.label}
                </Table.Th>
              ))}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((r) => (
              <Table.Tr key={r.day}>
                <Table.Td>{shortDay(r.day)}</Table.Td>
                {SERIES.map((s) => (
                  <Table.Td key={s.key} ta="right">
                    {r[s.key]}
                  </Table.Td>
                ))}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    )
  }
  const width = 900
  const height = 220
  const left = 40
  const bottom = 24
  const top = 8
  const scale = ticks(Math.max(...sums))
  const largest = scale[scale.length - 1]
  const y = (value: number) => top + (height - top - bottom) * (1 - value / largest)
  const slot = (width - left) / rows.length
  const bar = Math.min(24, Math.max(2, slot - 2))
  const every = Math.ceil(rows.length / 10)
  const tip = active === null ? null : rows[active]
  const place = active === null ? 0 : ((left + slot * (active + 0.5)) / width) * 100
  return (
    <div className="chart">
      <Group gap="md" mb="xs">
        {SERIES.map((s) => (
          <Group key={s.key} gap={6} wrap="nowrap">
            <span className="chart-key" style={{ background: s.color }} />
            <Text size="xs">{s.label}</Text>
          </Group>
        ))}
      </Group>
      <div style={{ position: 'relative' }} onPointerLeave={() => setActive(null)}>
        <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Executions per day by outcome">
          {scale.map((value) => (
            <g key={value}>
              <line x1={left} x2={width} y1={y(value)} y2={y(value)} stroke={value ? 'var(--chart-grid)' : 'var(--chart-axis)'} />
              <text x={left - 6} y={y(value) + 4} textAnchor="end">
                {value.toLocaleString()}
              </text>
            </g>
          ))}
          {rows.map((r, i) => {
            const x = left + slot * i + (slot - bar) / 2
            let from = 0
            const parts = SERIES.filter((s) => r[s.key] > 0)
            return (
              <g
                key={r.day}
                className="band"
                tabIndex={0}
                role="img"
                aria-label={`${shortDay(r.day)}: ${SERIES.map((s) => `${s.label} ${r[s.key]}`).join(', ')}`}
                onPointerEnter={() => setActive(i)}
                onFocus={() => setActive(i)}
                onBlur={() => setActive(null)}
              >
                {parts.map((s, n) => {
                  const start = y(from)
                  from += r[s.key]
                  const end = y(from)
                  const last = n === parts.length - 1
                  // A gap of 2 separates the parts; the outer end is rounded.
                  const size = Math.max(1, start - end - (last ? 0 : 2))
                  const round = last ? Math.min(4, bar / 2, size) : 0
                  return (
                    <path
                      key={s.key}
                      fill={s.color}
                      d={`M${x},${start} v${-(size - round)} q0,${-round} ${round},${-round} h${bar - 2 * round} q${round},0 ${round},${round} v${size - round} z`}
                    />
                  )
                })}
                <rect className="hit" x={left + slot * i} y={top} width={slot} height={height - top - bottom} />
                {i % every === 0 && (
                  <text x={x + bar / 2} y={height - 6} textAnchor="middle">
                    {shortDay(r.day)}
                  </text>
                )}
              </g>
            )
          })}
        </svg>
        {tip && (
          <div className="chart-tip" style={place > 60 ? { right: `${102 - place}%` } : { left: `${place + 2}%` }}>
            <Text size="xs" fw={600} mb={4}>
              {shortDay(tip.day)}
            </Text>
            {SERIES.map((s) => (
              <Group key={s.key} gap={6} wrap="nowrap">
                <span style={{ width: 10, borderTop: `3px solid ${s.color}` }} />
                <Text size="xs" fw={600} style={{ fontVariantNumeric: 'tabular-nums' }}>
                  {tip[s.key]}
                </Text>
                <Text size="xs" c="dimmed">
                  {s.label}
                </Text>
              </Group>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

/** One bar in a row of a table, against the largest value or against 100 percent. ``target``: a dashed mark. */
export function RowBar({ share, target, label, bad }: { share: number; target?: number; label: string; bad?: boolean }) {
  return (
    <div className="chart" title={label} role="img" aria-label={label} style={{ minWidth: 90 }}>
      <div className="bar-track">
        <div className="bar-fill" style={{ width: `${Math.min(100, Math.max(0, share))}%`, ...(bad ? { background: 'var(--chart-bad)' } : {}) }} />
        {target !== undefined && <span className="bar-target" style={{ left: `${target}%` }} />}
      </div>
    </div>
  )
}

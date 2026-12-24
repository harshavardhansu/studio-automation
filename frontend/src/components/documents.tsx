import { Alert, Badge, Box, Image, Loader, Stack, Table, Text, Tooltip } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useApi } from '../api/client'
import type { DocumentProblem, DocumentTypeDefinition, FoundTable, FoundValue } from '../api/types'
import { shown } from './helpers'

const ORIGINS: Record<FoundValue['found'], string> = {
  '': 'not found',
  CAPTION: 'beside its caption',
  PATTERN: 'by its pattern',
  AI: 'by the language model',
  PERSON: 'by a person',
}

/** How sure the platform is of a value, and why. */
export function Confidence({ value, acceptAt }: { value: FoundValue | FoundTable; acceptAt: number }) {
  const empty = 'value' in value ? value.value === null : value.rows.length === 0
  const text = empty ? 'not found' : `${Math.round(value.confidence * 100)} %`
  const color = empty ? 'gray' : value.confidence >= acceptAt ? 'green' : 'orange'
  const origin = 'found' in value && value.found ? `Found ${ORIGINS[value.found]}. ` : ''
  return (
    <Tooltip label={`${origin}${value.reasons.join(' ')}`} disabled={!origin && value.reasons.length === 0} multiline w={280}>
      <Badge color={color} variant="light" size="sm" tt="none">
        {text}
        {'found' in value && value.found === 'AI' ? ' · AI' : ''}
      </Badge>
    </Tooltip>
  )
}

export function Problems({ problems }: { problems: DocumentProblem[] }) {
  if (problems.length === 0) return null
  return (
    <Alert color="yellow" title={problems.length === 1 ? 'One thing to check' : `${problems.length} things to check`}>
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {problems.map((p, i) => (
          <li key={i}>
            <Text size="sm">{p.message}</Text>
          </li>
        ))}
      </ul>
    </Alert>
  )
}

export type Mark = { name: string; box: [number, number, number, number]; doubtful: boolean }

/** A page's picture with the places of values on it. Pictures need the access token, so they are fetched as blobs. */
export function PagePicture({ path, number, marks, active, onSelect }: { path: string; number: number; marks: Mark[]; active: string | null; onSelect: (name: string) => void }) {
  const api = useApi()
  const picture = useQuery({
    queryKey: ['page-picture', path],
    queryFn: async () => URL.createObjectURL(await api.blob(path)),
    staleTime: Infinity,
  })
  if (picture.isPending) return <Loader size="sm" />
  if (picture.isError) return <Text c="red">The picture of page {number} could not be loaded.</Text>
  return (
    <Box pos="relative" style={{ border: '1px solid var(--mantine-color-default-border)', lineHeight: 0 }}>
      <Image src={picture.data} alt={`Page ${number}`} />
      {marks.map((m) => (
        <Box
          key={m.name}
          component="button"
          type="button"
          aria-label={`Show ${m.name}`}
          onClick={() => onSelect(m.name)}
          pos="absolute"
          left={`calc(${m.box[0] * 100}% - 3px)`}
          top={`calc(${m.box[1] * 100}% - 3px)`}
          w={`calc(${(m.box[2] - m.box[0]) * 100}% + 6px)`}
          h={`calc(${(m.box[3] - m.box[1]) * 100}% + 6px)`}
          p={0}
          style={{
            cursor: 'pointer',
            borderRadius: 3,
            border: `2px solid var(--mantine-color-${m.name === active ? 'blue' : m.doubtful ? 'orange' : 'green'}-6)`,
            background: m.name === active ? 'color-mix(in srgb, var(--mantine-color-blue-5) 25%, transparent)' : 'transparent',
          }}
        />
      ))}
    </Box>
  )
}

/** Values and tables of one reading, for looking at. */
export function ReadingValues({ kind, fields, tables }: { kind: DocumentTypeDefinition; fields: Record<string, FoundValue>; tables: Record<string, FoundTable> }) {
  return (
    <Stack>
      <Table>
        <Table.Tbody>
          {kind.fields.map((f) => {
            const found = fields[f.name]
            return (
              <Table.Tr key={f.name}>
                <Table.Td w="35%">{f.label}</Table.Td>
                <Table.Td>{shown(found?.value)}</Table.Td>
                <Table.Td w={110}>{found && <Confidence value={found} acceptAt={kind.acceptAt} />}</Table.Td>
              </Table.Tr>
            )
          })}
        </Table.Tbody>
      </Table>
      {kind.tables.map((t) => {
        const found = tables[t.name]
        return (
          <div key={t.name}>
            <Text size="sm" fw={600} mb={4} component="div">
              {t.label} {found && <Confidence value={found} acceptAt={kind.acceptAt} />}
            </Text>
            <Table.ScrollContainer minWidth={400}>
              <Table withTableBorder>
                <Table.Thead>
                  <Table.Tr>
                    {t.columns.map((c) => (
                      <Table.Th key={c.name}>{c.heading}</Table.Th>
                    ))}
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {(found?.rows ?? []).map((row, i) => (
                    <Table.Tr key={i}>
                      {t.columns.map((c) => (
                        <Table.Td key={c.name}>{shown(row[c.name])}</Table.Td>
                      ))}
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </div>
        )
      })}
    </Stack>
  )
}

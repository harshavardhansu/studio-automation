import { Code, List, Stack, Text, Title } from '@mantine/core'
import type { ReactNode } from 'react'

/** Bold, slanted and code inside a line. Everything else stays text: a guide may come from a stranger. */
function inline(line: string): ReactNode[] {
  return line.split(/(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/).map((part, i) => {
    if (part.startsWith('**') && part.length > 4) return <b key={i}>{part.slice(2, -2)}</b>
    if (part.startsWith('`') && part.length > 2) return <Code key={i}>{part.slice(1, -1)}</Code>
    if (part.startsWith('*') && part.length > 2) return <i key={i}>{part.slice(1, -1)}</i>
    return part
  })
}

/** Shows the simple parts of Markdown: headings, lists, paragraphs and code. No links, pictures or HTML. */
export function SimpleText({ text }: { text: string }) {
  const blocks = text.replaceAll('\r', '').trim().split(/\n{2,}/)
  return (
    <Stack gap="xs">
      {blocks.map((block, i) => {
        const lines = block.split('\n')
        const heading = /^(#{1,4}) (.+)$/.exec(lines[0] ?? '')
        const rest = heading ? lines.slice(1) : lines
        const item = /^(?:[-*]|\d+\.) +/
        const code = rest.length > 0 && rest.every((l) => l.startsWith('    '))
        return (
          <div key={i}>
            {heading && <Title order={heading[1].length === 1 ? 2 : 3} size={heading[1].length === 1 ? 'h4' : 'h5'}>{inline(heading[2])}</Title>}
            {code ? (
              <Code block>{rest.map((l) => l.slice(4)).join('\n')}</Code>
            ) : rest.length > 0 && item.test(rest[0]) ? (
              <List size="sm" type={/^\d/.test(rest[0]) ? 'ordered' : 'unordered'}>
                {rest
                  .reduce<string[]>((found, l) => (item.test(l) ? [...found, l.replace(item, '')] : [...found.slice(0, -1), `${found.at(-1) ?? ''} ${l.trim()}`]), [])
                  .map((l, n) => (
                    <List.Item key={n}>{inline(l)}</List.Item>
                  ))}
              </List>
            ) : (
              rest.length > 0 && <Text size="sm">{inline(rest.join(' '))}</Text>
            )}
          </div>
        )
      })}
    </Stack>
  )
}

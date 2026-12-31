// Technical names, suggested from what people type.

const plain = (text: string) => text.replaceAll('ß', 'ss').normalize('NFKD').replace(/[^\x20-\x7e]/g, '')

const hyphened = (text: string) =>
  plain(text)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-/, '')

/** "Delivery note" becomes delivery-note. */
export const asKey = (text: string) => hyphened(text).replace(/^[^a-z]+/, '').slice(0, 40).replace(/-+$/, '')

/** The short name of a company: "3M Müller & Söhne" becomes 3m-muller-sohne. */
export const asSlug = (text: string) => hyphened(text).slice(0, 63).replace(/-+$/, '')

/** "Delivery date" becomes deliveryDate. */
export const asName = (text: string) =>
  plain(text)
    .split(/[^A-Za-z0-9]+/)
    .filter(Boolean)
    .map((word, i) => (i === 0 ? word.toLowerCase() : word[0].toUpperCase() + word.slice(1).toLowerCase()))
    .join('')
    .replace(/^\d+/, '')
    .slice(0, 64)

/**
 * The technical name after its label has changed. It follows the label until somebody writes another one. `kept`: names
 * that are saved, because workflows may use them.
 */
export function following(name: string, before: string, after: string, suggest: (text: string) => string, kept: string[] = []): string {
  const untouched = name === '' || name === suggest(before) || /^(field|table|column)\d+$/.test(name)
  return untouched && !kept.includes(name) ? suggest(after) : name
}

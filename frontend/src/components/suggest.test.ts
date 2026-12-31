import { expect, it } from 'vitest'
import { asKey, asName, asSlug, following } from './suggest'

it.each([
  ['Delivery note', 'delivery-note', 'deliveryNote'],
  ['  Straße & Café (Nr. 2) ', 'strasse-cafe-nr-2', 'strasseCafeNr2'],
  ['VAT', 'vat', 'vat'],
  ['2nd page', 'nd-page', 'ndPage'],
  ['请求', '', ''],
  ['a very long name that nobody would ever want to type again', 'a-very-long-name-that-nobody-would-ever', 'aVeryLongNameThatNobodyWouldEverWantToTypeAgain'],
])('%s becomes a key and a name', (text, key, name) => {
  expect(asKey(text)).toBe(key)
  expect(asName(text)).toBe(name)
})

it('follows the label until somebody writes another name', () => {
  expect(following('field2', '', 'D', asName)).toBe('d')
  expect(following('deliveryDat', 'Delivery dat', 'Delivery date', asName)).toBe('deliveryDate')
  expect(following('d', 'D', '', asName)).toBe('')
  expect(following('', '', 'N', asName)).toBe('n')
  expect(following('', 'Ne', 'Net', asName)).toBe('net')
  expect(following('when', 'Delivery date', 'Date of delivery', asName)).toBe('when')
  // Saved: workflows may read fields.net.
  expect(following('net', 'Net', 'Net amount', asName, ['net'])).toBe('net')
})

it.each([['3M Müller & Söhne GmbH', '3m-muller-sohne-gmbh'], ['  Purchasing ', 'purchasing'], ['!!', '']])('suggests a short name for %s', (name, short) => {
  expect(asSlug(name)).toBe(short)
})

import type { components } from '../api/generated/schema'

type Allocation = components['schemas']['PurchaseAllocation']
type Price = Allocation['unit_price']

const physicalUnits: Readonly<Record<string, readonly [string, bigint]>> = {
  g: ['mass', 1n], kg: ['mass', 1000n], t: ['mass', 1000000n],
  ml: ['volume', 1n], l: ['volume', 1000n],
  piece: ['count', 1n],
}

export function receiptDecimal(input: string, precision: number, integerLimit = 12) {
  const text = input.trim().replace(',', '.')
  if (!/^\d+(?:\.\d+)?$/.test(text)) return
  const [whole, fraction = ''] = text.split('.')
  const integer = whole!.replace(/^0+(?=\d)/, '')
  const decimals = fraction.replace(/0+$/, '')
  if (integer.length > integerLimit || decimals.length > precision) return
  return decimals ? `${integer}.${decimals}` : integer
}

function parse(value: string) {
  const [whole, fraction = ''] = value.split('.')
  return { value: BigInt(whole + fraction), scale: 10n ** BigInt(fraction.length), places: fraction.length }
}

function decimals(value: bigint, places: number) {
  if (!places) return value.toString()
  const digits = value.toString().padStart(places + 1, '0')
  const fraction = digits.slice(-places).replace(/0+$/, '')
  return digits.slice(0, -places) + (fraction ? `.${fraction}` : '')
}

export const receiptRubles = (kopecks: bigint) => decimals(kopecks, 2)

export function receiptGrossUnitPrice(price: Price) {
  if (price.amount === null) return ''
  if (price.vat !== 'excluded' || price.vat_rate === null) return price.amount
  const amount = parse(price.amount)
  const rate = parse(price.vat_rate)
  return decimals(amount.value * (100n * rate.scale + rate.value), amount.places + rate.places + 2)
}

function unitScale(unit: string, packages: Allocation['packages']) {
  const content = packages.find(item => item.unit === unit)?.content
  const physical = physicalUnits[content?.unit ?? unit]
  if (!physical) return
  const [dimension, scale] = physical
  const multiplier = parse(content?.value ?? '1')
  return { dimension, numerator: scale * multiplier.value, denominator: multiplier.scale }
}

export function receiptLineKopecks(allocation: Allocation, quantity: string, price: string) {
  const unit = allocation.unit_price.unit
  if (!unit) return
  const count = parse(quantity)
  const amount = parse(price)
  let numerator = count.value * amount.value * 100n
  let denominator = count.scale * amount.scale
  if (allocation.unit !== unit) {
    const from = unitScale(allocation.unit, allocation.packages)
    const to = unitScale(unit, allocation.packages)
    if (!from || !to || from.dimension !== to.dimension || to.numerator === 0n) return
    numerator *= from.numerator * to.denominator
    denominator *= from.denominator * to.numerator
  }
  // Match the server: convert exactly, then round each row once to the nearest kopeck.
  return (2n * numerator + denominator) / (2n * denominator)
}

export function receiptDeliveryKopecks(amount: string) {
  const parsed = parse(amount)
  return parsed.value * 100n / parsed.scale
}

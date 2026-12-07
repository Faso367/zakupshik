import type { components } from '../api/generated/schema'
import { catalogUnit } from '../utils/catalogDisplay'

type Schema = components['schemas']

const units: Record<string, string> = { g: 'г', ml: 'мл', l: 'л', pack: 'упак.', box: 'кор.', pallet: 'пал.' }

export function estimateUnit(unit: string) {
  return units[unit] ?? catalogUnit(unit)
}

// Keep decimal strings intact, including prices that are finer than a kopeck.
export function estimateDecimal(value: string) {
  const [whole, fraction] = value.split('.')
  const grouped = whole!.replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0')
  return fraction ? `${grouped},${fraction}` : grouped
}

export function estimateAmount(amount: string, currency: string) {
  return `${estimateDecimal(amount)}\u00a0${currency === 'RUB' ? '₽' : currency}`
}

export function estimateQuantity(value: string, unit: string) {
  return `${estimateDecimal(value)}\u00a0${estimateUnit(unit)}`
}

export function estimateInputAmount(value: string) {
  const amount = value.trim().replace(',', '.')
  return /^\d{1,12}(?:\.\d{1,6})?$/.test(amount) ? amount : undefined
}

export const estimateReasons = {
  no_offer: 'В каталоге нет подходящих предложений.',
  quantity_uncovered: 'Объём заказа пока не закрыт.',
  sale_unit_unknown: 'Единицу продажи нужно уточнить у поставщика.',
  unit_incompatible: 'Единица продажи не подходит к единице заказа.',
  package_unknown: 'Содержимое упаковки нужно уточнить.',
  minimum_unknown: 'Минимальную партию нужно уточнить.',
  min_order: 'Минимальная партия выше нужного количества.',
  insufficient_stock: 'Доступного остатка не хватает.',
  availability_unknown: 'Наличие нужно уточнить.',
  price_unknown: 'Цена не указана.',
  price_on_request: 'Цена по запросу.',
  price_not_fixed: 'Окончательная цена уточняется.',
  price_unit_unknown: 'Единица цены требует уточнения.',
  currency_unsupported: 'Цена в другой валюте требует уточнения.',
  vat_unknown: 'Условия НДС нужно уточнить.',
  delivery_unknown: 'Стоимость доставки уточняется.',
  delivery_on_request: 'Стоимость доставки по запросу.',
  delivery_not_fixed: 'Окончательный тариф уточняется.',
  delivery_unit_unknown: 'Единица тарифа требует уточнения.',
  zone_unknown: 'Доставку по адресу нужно подтвердить.',
  zone_excluded: 'Поставщик не доставляет по адресу.',
  warehouse_unknown: 'Склад отгрузки нужно уточнить.',
  threshold_unknown: 'Условия бесплатной доставки требуют уточнения.',
  deadline_unknown: 'Срок доставки нужно уточнить.',
  deadline_missed: 'Поставка позже нужной даты.',
  overage_confirmation_required: 'Для покупки с запасом потребуется подтверждение.',
} satisfies Record<Schema['Reason'], string>

export const estimateVat = {
  unknown: 'НДС уточняется', included: 'НДС включён', excluded: 'НДС начисляется отдельно', exempt: 'Без НДС',
} as const

export const estimateMethods = {
  supplier: 'Доставка поставщиком', pickup: 'Самовывоз', external: 'Внешняя доставка',
} as const

export function estimateMoney(money: Schema['PurchaseMoney']) {
  return estimateAmount(money.amount, money.currency)
}

export function estimateCost(cost: Schema['PurchaseCost'], unknown: string) {
  const currency = cost.currency
  if (cost.amount !== null) return estimateAmount(cost.amount, currency)
  if (cost.lower !== null && cost.upper !== null) return `${estimateDecimal(cost.lower)}–${estimateAmount(cost.upper, currency)}`
  if (cost.lower !== null) return `от ${estimateAmount(cost.lower, currency)}`
  if (cost.upper !== null) return `до ${estimateAmount(cost.upper, currency)}`
  if (cost.estimate !== null) return `≈ ${estimateAmount(cost.estimate, currency)}`
  return unknown
}

export function estimatePrice(price: Schema['PurchasePrice'], unknown: string) {
  if (price.kind === 'on_request') return 'По запросу'
  if (price.amount === null || price.currency === null) return unknown
  const prefix = price.kind === 'from' ? 'от ' : price.kind === 'estimate' ? '≈ ' : ''
  const amount = price.kind === 'range' && price.amount_to !== null
    ? `${estimateDecimal(price.amount)}–${estimateAmount(price.amount_to, price.currency)}`
    : estimateAmount(price.amount, price.currency)
  return `${prefix}${amount}${price.unit ? `/${estimateUnit(price.unit)}` : ''}`
}

export function priceQuote(price: Schema['PurchasePrice']) {
  if (price.basis !== 'quoted' || price.amount === null) return
  return {
    amount: price.amount, vat: price.vat, vatRate: price.vat_rate ?? undefined,
    answeredOn: price.observed_on ?? undefined,
  }
}

export function estimateQuoteUnit(unit: string): Schema['ItemQuotePrice']['unit'] | undefined {
  switch (unit) {
    case 'g': case 'kg': case 't': case 'ml': case 'l':
    case 'piece': case 'bag': case 'pack': case 'box': case 'pallet': return unit
  }
}

export function itemQuoteUnit(allocation: Schema['PurchaseAllocation']) {
  const price = allocation.unit_price
  const savedUnit = price.basis === 'quoted' && price.unit ? estimateQuoteUnit(price.unit) : undefined
  return savedUnit ?? estimateQuoteUnit(allocation.sales_quantity.unit)
}

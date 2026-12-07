import type { components } from '~/api/generated/schema'
import type { CatalogTerritory } from '~/composables/useCatalog'

type Schema = components['schemas']

export const catalogUnknown = 'Уточнить'
export const quantityUnits = { kg: 'кг', t: 'т', bag: 'меш.', piece: 'шт.' } as const
const units: Record<string, string> = { ...quantityUnits, rub: '₽', day: 'дн.', hour: 'ч', trip: 'рейс' }
const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 12 })
const date = new Intl.DateTimeFormat('ru-RU', { timeZone: 'UTC' })

export function catalogDate(value: string) {
  return date.format(new Date(value))
}

export function catalogUnit(unit: string) {
  return units[unit.toLowerCase()] ?? unit
}

export function catalogQuantity(value: number, unit: string) {
  return `${number.format(value)} ${catalogUnit(unit)}`
}

export function catalogMinimum(minimum?: Schema['MinimumOrderResponse'] | null) {
  return minimum ? catalogQuantity(minimum.value, minimum.unit) : catalogUnknown
}

export function catalogPrice(price?: Schema['PriceResponse'] | null): string {
  if (!price) return 'Цена не указана'
  if (price.kind === 'unknown') return price.text || 'Цена не указана'
  if (price.kind === 'on_request') return 'По запросу'
  if (price.amount == null || !price.currency) return price.text || catalogUnknown
  const currency = price.currency === 'RUB' ? '₽' : price.currency
  const prefix = price.kind === 'from' ? 'от ' : price.kind === 'estimate' ? '≈ ' : ''
  const range = price.kind === 'range' && price.amount_to != null ? `–${number.format(price.amount_to)}` : ''
  return `${prefix}${number.format(price.amount)}${range} ${currency}${price.unit ? `/${catalogUnit(price.unit)}` : ''}`
}

export function catalogFreeDelivery(free: Schema['FreeDeliveryResponse']) {
  return `Бесплатно от ${catalogQuantity(free.value, free.unit)}${free.qualification ? `, ${free.qualification}` : ''}`
}

export function catalogLeadTime(lead: Schema['LeadTimeResponse']) {
  if (lead.text) return lead.text
  const range = lead.min === lead.max ? lead.min : [lead.min, lead.max].filter(value => value != null).join('–')
  const value = range != null && range !== '' ? `${range} ${lead.unit ? catalogUnit(lead.unit) : ''}`.trim() : ''
  const start = lead.start === 'payment' ? 'после оплаты' : lead.start && `от ${lead.start}`
  const end = lead.end === 'delivery' ? 'до доставки' : lead.end && `до ${lead.end}`
  return [value, lead.day_basis, start, end].filter(Boolean).join(' · ')
}

export function catalogSchedule(schedule: Schema['ScheduleResponse']) {
  return [
    schedule.text || schedule.frequency || (schedule.days_per_week != null ? `${schedule.days_per_week} дн. в неделю` : ''),
    schedule.days?.join(', '), schedule.windows?.join(', '),
    schedule.order_cutoff && `заказ до ${schedule.order_cutoff}`,
  ].filter(Boolean).join(' · ')
}

export function catalogLink(raw?: string | null, kind: 'source' | 'contact' = 'source') {
  if (!raw) return undefined
  try {
    const { protocol } = new URL(raw)
    if (protocol === 'https:' || protocol === 'http:'
      || (kind === 'contact' && (protocol === 'tel:' || protocol === 'mailto:'))) return raw
  } catch {
    return undefined
  }
}

export function catalogHost(url: string) {
  return new URL(url).hostname.replace(/^(www\.|m\.)/, '')
}

export function catalogTerritoryLabel(code: string, territories: readonly CatalogTerritory[]) {
  return code === 'any' ? 'Любая территория' : territories.find(item => item.code === code)?.name ?? code
}

export const deliveryLabels: Record<Schema['DeliveryResult'], string> = {
  confirmed: 'Доставка указана',
  partial: 'Доставку сюда уточнить',
  manual: 'Доставка со слов закупщика',
  unknown: 'Зона доставки не указана',
  excluded: 'Не доставляют',
  not_requested: 'Зона доставки не указана',
}

const assessmentLabels: Record<Schema['Result'], string> = {
  eligible: 'Подходит',
  clarify: 'Уточнить условия',
  ineligible: 'Не подходит',
}

const minimumLabels: Record<Schema['MinimumResult'], string> = {
  matches: '',
  exceeds: 'Партия превышает объём закупки',
  unknown: 'Минимальную партию нужно уточнить',
  incomparable: 'Уточните единицы минимальной партии',
  not_requested: '',
}

export function catalogAssessment(assessment: Schema['AssessmentResponse']) {
  if (assessment.minimum === 'not_requested' && assessment.delivery === 'not_requested') return ''
  return [assessmentLabels[assessment.result], minimumLabels[assessment.minimum]].filter(Boolean).join(' · ')
}

export const deliveryMethods: Record<Schema['DeliveryResponse']['method'], string> = {
  supplier: 'Доставка поставщиком',
  carrier: 'Транспортная компания',
  pickup: 'Самовывоз',
}

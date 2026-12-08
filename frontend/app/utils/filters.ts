import type { LocationQuery, LocationQueryRaw } from 'vue-router'
import type { components, operations } from '../api/generated/schema'

type Schema = components['schemas']
export type SelectionQuery = NonNullable<operations['compare_selection_api_me_selection_compare_get']['parameters']['query']>
export type FilterScope = 'catalog' | 'selection'
export type QuickDelivery = 'confirmed' | 'pickup'

export const filterKeys = [
  'max_minimum', 'minimum_unit', 'max_price', 'price_known', 'price_kind',
  'documents', 'confirmed_delivery', 'delivery', 'max_free_delivery',
  'work_area_code', 'work_area_known', 'has_comments', 'contact_status', 'wholesale',
] as const

export type CatalogFilters = Pick<SelectionQuery, typeof filterKeys[number] | 'category_id'>

export const deliveryOptions = {
  confirmed: 'Зона доставки подтверждена источником',
  unknown: 'Доставку нужно уточнить',
  pickup: 'Есть самовывоз',
  free_threshold: 'Известен порог бесплатной доставки',
} satisfies Record<Schema['DeliveryFilter'], string>

export const documentOptions = {
  known: 'Заявлены или опубликованы',
  linked: 'Есть ссылка на документ',
  unknown: 'Сведений нет',
} satisfies Record<Schema['DocumentsFilter'], string>

export const statusOptions = {
  not_contacted: 'Не связывались',
  in_contact: 'На связи',
  no_response: 'Нет ответа',
  ready: 'Готовы к поставке',
  declined: 'Отказ',
} satisfies Record<Schema['ContactStatus'], string>

export const minimumUnits = {
  kg: 'кг', t: 'т', bag: 'меш.', piece: 'шт.', rub: '₽',
} satisfies Record<Schema['Unit'], string>

const priceKinds = { fixed: true, estimate: true, from: true, range: true, on_request: true, unknown: true }
const quantities = { kg: true, t: true, bag: true, piece: true }

function stringValue(value: LocationQuery[string] | undefined) {
  return typeof value === 'string' && value !== '' ? value : undefined
}

function choice<K extends string>(value: LocationQuery[string] | undefined, options: Record<K, unknown>): K | undefined {
  return typeof value === 'string' && Object.hasOwn(options, value) ? value as K : undefined
}

function booleanValue(value: LocationQuery[string] | undefined) {
  if (value === 'true' || value === '1') return true
  if (value === 'false' || value === '0') return false
  return undefined
}

function decimalValue(value?: string | number | null): string | undefined {
  if (value == null || String(value).trim() === '') return undefined
  const decimal = String(value).trim()
  return /^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(decimal) && Number.isFinite(Number(decimal)) ? decimal : undefined
}

export function normalizeFilters(filters: CatalogFilters): CatalogFilters {
  const minimum = decimalValue(filters.max_minimum)
  const delivery = filters.delivery ?? (filters.confirmed_delivery == null ? undefined
    : filters.confirmed_delivery ? 'confirmed' : 'unknown')

  return {
    category_id: filters.category_id || undefined,
    max_minimum: minimum,
    minimum_unit: minimum === undefined ? undefined : filters.minimum_unit ?? 'kg',
    max_price: decimalValue(filters.max_price),
    price_known: filters.price_known ?? undefined,
    price_kind: filters.price_kind || undefined,
    documents: filters.documents || undefined,
    delivery,
    max_free_delivery: delivery === 'pickup' ? undefined : decimalValue(filters.max_free_delivery),
    work_area_code: filters.work_area_code || undefined,
    work_area_known: filters.work_area_code ? undefined : filters.work_area_known ?? undefined,
    has_comments: filters.has_comments ?? undefined,
    contact_status: filters.contact_status || undefined,
    wholesale: filters.wholesale ?? undefined,
  }
}

export function readFilters(query: LocationQuery, scope: FilterScope): CatalogFilters {
  return normalizeFilters({
    category_id: scope === 'selection' ? stringValue(query.category_id) : undefined,
    max_minimum: stringValue(query.max_minimum),
    minimum_unit: choice(query.minimum_unit, minimumUnits),
    max_price: stringValue(query.max_price),
    price_known: booleanValue(query.price_known),
    price_kind: choice(query.price_kind, priceKinds),
    documents: choice(query.documents, documentOptions),
    delivery: choice(query.delivery, deliveryOptions),
    confirmed_delivery: booleanValue(query.confirmed_delivery),
    max_free_delivery: stringValue(query.max_free_delivery),
    work_area_code: stringValue(query.work_area_code),
    work_area_known: booleanValue(query.work_area_known),
    has_comments: booleanValue(query.has_comments),
    contact_status: choice(query.contact_status, statusOptions),
    wholesale: booleanValue(query.wholesale),
  })
}

export function replaceFilterQuery(query: LocationQuery, filters: CatalogFilters, scope: FilterScope): LocationQueryRaw {
  const result: LocationQueryRaw = { ...query }
  for (const key of filterKeys) delete result[key]
  const normalized = normalizeFilters(filters)
  if (scope === 'selection') delete result.category_id
  for (const [key, value] of Object.entries(normalized)) {
    if (value != null && (key !== 'category_id' || scope === 'selection')) result[key] = String(value)
  }
  return result
}

export function selectionApiQuery(query: LocationQuery): SelectionQuery {
  const quantity = stringValue(query.quantity)
  const quantityUnit = choice(query.quantity_unit, quantities)
  return {
    ...readFilters(query, 'selection'),
    territory_code: stringValue(query.territory_code),
    ...(quantity && quantityUnit ? { quantity, quantity_unit: quantityUnit } : {}),
  }
}

export function countFilters(filters: CatalogFilters): number {
  return [
    filters.category_id, filters.max_minimum, filters.max_price ?? filters.price_known ?? filters.price_kind,
    filters.documents, filters.delivery ?? filters.max_free_delivery,
    filters.work_area_code ?? filters.work_area_known, filters.has_comments, filters.contact_status, filters.wholesale,
  ].filter(value => value != null && value !== '').length
}

export function toggleQuickDelivery(filters: CatalogFilters, delivery: QuickDelivery): CatalogFilters {
  return normalizeFilters({ ...filters, delivery: filters.delivery === delivery ? undefined : delivery, confirmed_delivery: undefined })
}

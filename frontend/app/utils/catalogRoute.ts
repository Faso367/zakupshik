import type { LocationQuery, LocationQueryRaw } from 'vue-router'
import type { operations } from '~/api/generated/schema'
import { filterKeys } from './filters'

type SearchQuery = operations['search_api_suppliers_get']['parameters']['query']
type CardQuery = NonNullable<operations['supplier_api_suppliers__id__get']['parameters']['query']>
export type QuantityUnit = NonNullable<CardQuery['quantity_unit']>

const contextKeys = ['territory_code', 'quantity', 'quantity_unit'] as const
export function catalogQueryValue(query: LocationQuery, key: string) {
  const value = query[key]
  return typeof value === 'string' && value !== '' ? value : undefined
}

function pickQuery(query: LocationQuery, keys: readonly string[]) {
  const result: Record<string, string> = {}
  for (const key of keys) {
    const value = catalogQueryValue(query, key)
    if (value !== undefined) result[key] = value
  }
  return result
}

export function catalogSearchParams(query: LocationQuery) {
  const params = pickQuery(query, ['category_id', ...contextKeys, ...filterKeys])
  if (params.delivery === 'pickup') delete params.max_free_delivery
  return params
}

export function withoutCatalogContactStatus(query: LocationQuery): LocationQuery {
  const { contact_status: _, ...publicQuery } = query
  return publicQuery
}

// URL values use the wire format. The API validates enums, decimals and booleans.
export function catalogSearchQuery(query: LocationQuery): SearchQuery | undefined {
  const { category_id, ...params } = catalogSearchParams(query)
  return category_id ? { ...params, category_id } as SearchQuery : undefined
}

export function catalogCardQuery(query: LocationQuery): CardQuery {
  return pickQuery(catalogSearchParams(query), [
    ...contextKeys, 'delivery', 'confirmed_delivery', 'max_free_delivery', 'max_minimum', 'minimum_unit',
  ]) as CardQuery
}

export type CatalogSearchInput = {
  categoryId: string
  territory: string
  quantity?: string
  unit?: QuantityUnit
}

export function catalogWithSearch(query: LocationQuery, values: CatalogSearchInput): LocationQueryRaw {
  return {
    ...pickQuery(catalogSearchParams(query), filterKeys),
    category_id: values.categoryId,
    territory_code: values.territory,
    quantity: values.quantity,
    quantity_unit: values.unit,
  }
}

export type CatalogAction = 'card' | 'delivery' | 'comments'
export type CatalogOrigin = 'selection' | 'compare'
export type CatalogOrderOrigin = { orderId: string; variantId: string }

const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i

export function catalogOrderReturn(query: LocationQuery) {
  const orderId = catalogQueryValue(query, 'order_id')
  const variantId = catalogQueryValue(query, 'variant_id')
  if (catalogQueryValue(query, 'from') !== 'order' || !orderId || !variantId
    || !uuid.test(orderId) || !uuid.test(variantId)) return

  return { path: `/orders/${orderId}`, query: { variant_id: variantId } }
}

export function catalogOriginId(offerId: string, action: CatalogAction) {
  return `${action}-link-${offerId}`
}

export function catalogOfferAnchor(offerId: string) {
  return `offer-${offerId}`
}

export function catalogDeliveryAnchor(offerId: string) {
  return `delivery-${offerId}`
}

export function catalogSupplierLink(
  supplierId: string,
  offerId: string,
  query: LocationQuery,
  action: CatalogAction = 'card',
  origin?: CatalogOrigin | CatalogOrderOrigin,
) {
  const originQuery = typeof origin === 'object'
    ? { from: 'order', order_id: origin.orderId, variant_id: origin.variantId }
    : { from: origin }
  return {
    path: `/suppliers/${supplierId}`,
    query: { ...catalogSearchParams(query), offer_id: offerId, from_action: action, ...originQuery },
    hash: action === 'delivery' ? `#${catalogDeliveryAnchor(offerId)}`
      : action === 'comments' ? '#supplier-comments' : '',
  }
}

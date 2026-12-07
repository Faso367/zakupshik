import { api, readApiError, type ApiError } from '../api/client'
import type { components } from '../api/generated/schema'
import type { PurchaseProductChoice, PurchaseUnitChoice } from './usePurchaseDraft'
import type { PurchaseSearch, PurchaseSuggestion } from './usePurchaseSuggestions'

export type PurchaseOrder = components['schemas']['PurchaseOrder']
export type PurchaseOrderSummary = components['schemas']['PurchaseOrderSummary']
export type PurchaseOrderUpdate = components['schemas']['PurchaseOrderUpdate']
export type PurchaseOrderStatus = components['schemas']['OrderStatus']
export type PurchaseCalculation = components['schemas']['PurchaseCalculation']
export type PurchaseAllocation = components['schemas']['PurchaseAllocation']
export type PurchaseShipment = components['schemas']['PurchaseShipment']
export type PurchaseVariant = components['schemas']['PurchaseVariant']
export type PurchaseOfferQuoteValues = Omit<components['schemas']['PurchaseOfferQuoteInput'], 'kind' | 'revision' | 'calculation_id'>
export type PurchaseQuote = components['schemas']['PurchaseItemQuoteInput' | 'PurchaseShipmentQuoteInput' | 'PurchaseOfferQuoteInput']

export type PurchaseConfirmInput = components['schemas']['ConfirmPurchaseOrder']
export type PurchaseReceiptInput = components['schemas']['ReceivePurchaseOrder']
export type PurchaseConfirmation = components['schemas']['PurchaseConfirmation']
export type PurchaseDeal = components['schemas']['PurchaseDeal']

export const purchaseOrderStatus: Record<PurchaseOrderStatus, string> = {
  draft: 'Черновик',
  awaiting_delivery: 'Ожидаем поставку',
  received: 'Получен',
}

class PurchaseRequestError extends Error {
  constructor(readonly details: ApiError) {
    super(details.message)
  }
}

export function purchaseError(error: unknown) {
  return error instanceof PurchaseRequestError ? error.details : undefined
}

async function unwrap<T>(request: Promise<{ data?: T; error?: unknown; response: Response }>) {
  const { data, error, response } = await request
  if (data === undefined) throw new PurchaseRequestError(readApiError(response, error))
  return data
}

export function purchaseUnit(entry: components['schemas']['PurchaseUnitResponse']): PurchaseUnitChoice {
  return { code: entry.code, label: entry.label, decimalPlaces: entry.decimal_places }
}

export function usePurchaseApi() {
  async function units(query: string, signal: AbortSignal, limit = 20) {
    const data = await unwrap(api.GET('/api/purchase-units', {
      params: { query: { q: query, limit } }, signal,
    }))
    return data.items.map(purchaseUnit)
  }

  const searchUnits: PurchaseSearch<PurchaseUnitChoice> = async (query, signal) =>
    (await units(query, signal)).map(unit => ({ key: unit.code, label: unit.label, value: unit }))

  const searchProducts: PurchaseSearch<PurchaseProductChoice> = async (query, signal) => {
    const result = await unwrap(api.GET('/api/purchase-items', { params: { query: { q: query } }, signal }))
    return result.items.flatMap<PurchaseSuggestion<PurchaseProductChoice>>((item) => {
      const { kind, label, category_id: categoryId, product_id: productId, category_name: categoryLabel } = item
      if (kind === 'category') {
        return [{ key: `category:${categoryId}`, label, detail: 'Категория', value: { kind, categoryId, label } }]
      }
      if (!productId) return []
      return [{
        key: `product:${categoryId}:${productId}`, label,
        detail: ['Товар', categoryLabel, item.supplier_name].filter(Boolean).join(' · '),
        value: { kind, categoryId, productId, label, categoryLabel },
      }]
    })
  }

  return {
    units, searchUnits, searchProducts,
    list: (offset: number, signal: AbortSignal) =>
      unwrap(api.GET('/api/me/purchase-orders', { params: { query: { offset } }, signal })),
    create: (key: string, signal: AbortSignal) =>
      unwrap(api.POST('/api/me/purchase-orders', {
        body: { request_key: key, destination: {}, items: [] }, signal,
      })),
    get: (id: string, signal: AbortSignal) =>
      unwrap(api.GET('/api/me/purchase-orders/{id}', { params: { path: { id } }, signal })),
    update: (id: string, body: PurchaseOrderUpdate, signal: AbortSignal) =>
      unwrap(api.PUT('/api/me/purchase-orders/{id}', { params: { path: { id } }, body, signal })),
    calculation: (id: string, signal: AbortSignal) =>
      unwrap(api.GET('/api/me/purchase-orders/{id}/calculation', { params: { path: { id } }, signal })),
    calculate: (id: string, revision: number, signal: AbortSignal) =>
      unwrap(api.POST('/api/me/purchase-orders/{id}/calculate', { params: { path: { id } }, body: { revision }, signal })),
    putQuote: (id: string, targetId: string, body: PurchaseQuote, signal: AbortSignal) =>
      unwrap(api.PUT('/api/me/purchase-orders/{id}/quotes/{target_id}', {
        params: { path: { id, target_id: targetId } }, body, signal,
      })),
    deleteQuote: (id: string, targetId: string, revision: number, signal: AbortSignal) =>
      unwrap(api.DELETE('/api/me/purchase-orders/{id}/quotes/{target_id}', {
        params: { path: { id, target_id: targetId }, query: { revision } }, signal,
      })),
    confirm: (id: string, body: PurchaseConfirmInput, signal: AbortSignal) =>
      unwrap(api.POST('/api/me/purchase-orders/{id}/confirm', { params: { path: { id } }, body, signal })),
    confirmation: (id: string, signal: AbortSignal) =>
      unwrap(api.GET('/api/me/purchase-orders/{id}/confirmation', { params: { path: { id } }, signal })),
    receive: (id: string, body: PurchaseReceiptInput, signal: AbortSignal) =>
      unwrap(api.POST('/api/me/purchase-orders/{id}/receive', { params: { path: { id } }, body, signal })),
    deals: (offset: number, signal: AbortSignal) =>
      unwrap(api.GET('/api/me/purchase-deals', { params: { query: { offset } }, signal })),
    getDeal: (id: string, signal: AbortSignal) =>
      unwrap(api.GET('/api/me/purchase-deals/{id}', { params: { path: { id } }, signal })),
    repeat: (id: string, requestKey: string, signal: AbortSignal) =>
      unwrap(api.POST('/api/me/purchase-deals/{id}/repeat', {
        params: { path: { id } }, body: { request_key: requestKey }, signal,
      })),
  }
}

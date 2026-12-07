import { onScopeDispose, ref, shallowRef, toValue, watch, type WatchSource } from 'vue'
import { api, readApiError, type ApiError } from '~/api/client'
import type { components } from '~/api/generated/schema'
import type { catalogCardQuery, catalogSearchQuery } from '~/utils/catalogRoute'
import type { SelectionQuery } from '~/utils/filters'

export type CatalogCategory = components['schemas']['CategoryResponse']
export type CatalogTerritory = components['schemas']['TerritoryResponse']

class CatalogRequestError extends Error {
  constructor(readonly details: ApiError) {
    super(details.message)
  }
}

async function unwrap<T>(request: Promise<{ data?: T; error?: unknown; response: Response }>) {
  const { data, error, response } = await request
  if (data === undefined) throw new CatalogRequestError(readApiError(response, error))
  return data
}

export function useCatalog() {
  return {
    async categories(signal: AbortSignal, q?: string) {
      return (await unwrap(api.GET('/api/categories', { params: { query: { q } }, signal }))).items
    },
    async territories(signal: AbortSignal) {
      return (await unwrap(api.GET('/api/territories', { signal }))).items
    },
    async search(query: NonNullable<ReturnType<typeof catalogSearchQuery>>, signal: AbortSignal) {
      return (await unwrap(api.GET('/api/suppliers', { params: { query }, signal }))).items
    },
    async selection(query: SelectionQuery, signal: AbortSignal) {
      return unwrap(api.GET('/api/me/selection', { params: { query }, signal }))
    },
    async compare(query: SelectionQuery, signal: AbortSignal) {
      return unwrap(api.GET('/api/me/selection/compare', { params: { query }, signal }))
    },
    async supplier(id: string, query: ReturnType<typeof catalogCardQuery>, signal: AbortSignal) {
      return unwrap(api.GET('/api/suppliers/{id}', { params: { path: { id }, query }, signal }))
    },
  }
}

export function useCatalogRead<T>(
  key: WatchSource<string | readonly unknown[] | undefined>,
  read: (signal: AbortSignal) => Promise<T>,
) {
  const data = shallowRef<T>()
  const pending = ref(false)
  const error = shallowRef<ApiError>()
  let active: AbortController | undefined

  async function load(enabled: boolean, keepData = false) {
    active?.abort()
    if (!keepData) data.value = undefined
    error.value = undefined
    pending.value = enabled
    if (!enabled) return

    const request = new AbortController()
    active = request
    try {
      const result = await read(request.signal)
      if (!request.signal.aborted) data.value = result
    } catch (failure) {
      if (!request.signal.aborted) {
        error.value = failure instanceof CatalogRequestError ? failure.details : {
          status: 0, code: 'network_error', message: 'Не удалось прочитать каталог.', fields: [],
        }
      }
    } finally {
      if (!request.signal.aborted) pending.value = false
    }
  }

  watch(key, (value) => void load(value !== undefined), { immediate: true, flush: 'sync' })
  onScopeDispose(() => active?.abort())

  return { data, error, pending, reload: () => load(toValue(key) !== undefined, true) }
}

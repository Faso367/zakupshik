import { computed, effectScope, reactive, readonly, shallowRef, watch } from 'vue'
import { api, readApiError, type createApiClient } from '../api/client'
import type { components } from '../api/generated/schema'

export type ContactStatus = components['schemas']['ContactStatus']
type SelectionResponse = components['schemas']['SelectionResponse']
type SelectionSession = Pick<ReturnType<typeof useSession>,
  'generation' | 'isAuthenticated' | 'changing' | 'captureSession' | 'isCurrent' | 'expireSession'>
type SessionRequest = ReturnType<SelectionSession['captureSession']>

type ApiResult<T> = { data?: T; error?: unknown; response: Response }

function responseData<T>({ data, error, response }: ApiResult<T>): T {
  if (data !== undefined) return data
  throw readApiError(response, error)
}

export function selectionErrorMessage(error: unknown, fallback: string) {
  return typeof error === 'object' && error !== null && 'code' in error
    && 'message' in error && typeof error.message === 'string' ? error.message : fallback
}

export function createSelectionStore(client: ReturnType<typeof createApiClient>, session: SelectionSession) {
  const snapshot = shallowRef<SelectionResponse>()
  const pending = shallowRef(false)
  const error = shallowRef<unknown>()
  const pendingOffers = reactive(new Map<string, boolean>())
  const pendingStatuses = reactive(new Map<string, ContactStatus>())
  const confirmedStatuses = reactive(new Map<string, ContactStatus>())
  const contactStatusRevision = shallowRef(0)
  const groups = computed(() => snapshot.value?.groups ?? [])
  const totalCompanies = computed(() => snapshot.value?.total_companies ?? 0)
  const filteredCompanies = computed(() => snapshot.value?.filtered_companies ?? 0)
  const canCompare = computed(() => snapshot.value?.can_compare ?? false)
  const selectedIds = computed(() => new Set(groups.value.flatMap(group => group.items.map(item => item.offer.id))))

  let queue = Promise.resolve()
  let reading: Promise<void> | undefined

  function publish(data: SelectionResponse) {
    for (const { items } of data.groups) {
      for (const { product, contact_status } of items) {
        if (contact_status !== null) confirmedStatuses.set(product.id, contact_status)
      }
    }
    snapshot.value = data
    error.value = undefined
  }

  function enqueue<T>(operation: () => Promise<T>): Promise<T> {
    // Each selection write returns the whole snapshot. Apply reads and writes in request order.
    const next = queue.then(operation)
    queue = next.then(() => {}, () => {})
    return next
  }

  async function readSelection(request: SessionRequest) {
    const data = responseData(await client.GET('/api/me/selection', { signal: request.signal }))
    if (session.isCurrent(request.generation)) publish(data)
  }

  function expireIfRequired(failure: unknown, request: SessionRequest) {
    if (typeof failure === 'object' && failure !== null && 'status' in failure && failure.status === 401) {
      session.expireSession(request.generation)
    }
  }

  function load(): Promise<void> {
    if (!session.isAuthenticated.value || session.changing.value) return Promise.resolve()
    if (reading) return reading
    const request = session.captureSession()
    pending.value = true
    error.value = undefined
    const result = enqueue(async () => {
      try {
        if (session.isCurrent(request.generation)) await readSelection(request)
      } catch (failure) {
        if (session.isCurrent(request.generation)) {
          expireIfRequired(failure, request)
          if (session.isCurrent(request.generation)) error.value = failure
        }
      } finally {
        if (reading === result) {
          reading = undefined
          pending.value = false
        }
      }
    })
    reading = result
    return result
  }

  async function write<K>(intents: Map<string, K>, id: string, value: K,
    operation: (request: SessionRequest) => Promise<void>, recoverSelection: boolean) {
    if (!session.isAuthenticated.value || session.changing.value || intents.has(id)) return false
    const request = session.captureSession()
    intents.set(id, value)
    return enqueue(async () => {
      try {
        if (!session.isCurrent(request.generation) || session.changing.value) return false
        await operation(request)
        return session.isCurrent(request.generation)
      } catch (failure) {
        if (!session.isCurrent(request.generation)) return false
        expireIfRequired(failure, request)
        if (!session.isCurrent(request.generation)) return false
        if (recoverSelection) {
          try {
            await readSelection(request)
          } catch (readFailure) {
            expireIfRequired(readFailure, request)
          }
        }
        if (!session.isCurrent(request.generation)) return false
        throw failure
      } finally {
        if (session.isCurrent(request.generation)) intents.delete(id)
      }
    })
  }

  function setSelected(offerId: string, selected: boolean) {
    return write(pendingOffers, offerId, selected, async (request) => {
      const options = { params: { path: { offer_id: offerId } }, signal: request.signal }
      const result = selected
        ? await client.PUT('/api/me/selection/items/{offer_id}', options)
        : await client.DELETE('/api/me/selection/items/{offer_id}', options)
      const data = responseData(result)
      if (session.isCurrent(request.generation)) publish(data)
    }, true)
  }

  function setContactStatus(supplierProductId: string, status: ContactStatus) {
    return write(pendingStatuses, supplierProductId, status, async (request) => {
      const data = responseData(await client.PUT('/api/supplier-products/{id}/contact-status', {
        params: { path: { id: supplierProductId } }, body: { status }, signal: request.signal,
      }))
      if (!session.isCurrent(request.generation)) return
      confirmedStatuses.set(data.supplier_product_id, data.status)
      if (snapshot.value) {
        snapshot.value = {
          ...snapshot.value,
          groups: groups.value.map(group => ({
            ...group,
            items: group.items.map(item => item.product.id === data.supplier_product_id
              ? { ...item, contact_status: data.status } : item),
          })),
        }
      }
      contactStatusRevision.value += 1
    }, false)
  }

  function isSelected(offerId: string, initial?: boolean | null) {
    return session.isAuthenticated.value && (pendingOffers.get(offerId)
      ?? (snapshot.value ? selectedIds.value.has(offerId) : Boolean(initial)))
  }

  function contactStatusFor(supplierProductId: string, initial?: ContactStatus | null) {
    if (!session.isAuthenticated.value) return null
    return pendingStatuses.get(supplierProductId) ?? confirmedStatuses.get(supplierProductId) ?? initial ?? 'not_contacted'
  }

  watch(session.generation, () => {
    snapshot.value = undefined
    pending.value = false
    error.value = undefined
    pendingOffers.clear()
    pendingStatuses.clear()
    confirmedStatuses.clear()
    reading = undefined
    queue = Promise.resolve()
  }, { flush: 'sync' })

  watch([session.generation, session.changing], () => {
    if (!snapshot.value) void load()
  }, { immediate: true })

  return {
    groups, totalCompanies, filteredCompanies, canCompare, pending, error,
    contactStatusRevision: readonly(contactStatusRevision),
    load, setSelected, setContactStatus, isSelected, contactStatusFor,
    isOfferPending: (offerId: string) => pendingOffers.has(offerId),
    isStatusPending: (supplierProductId: string) => pendingStatuses.has(supplierProductId),
  }
}

const stores = new WeakMap<ReturnType<typeof useNuxtApp>, ReturnType<typeof createSelectionStore>>()

export function useSelection() {
  const app = useNuxtApp()
  const existing = stores.get(app)
  if (existing) return existing
  const session = useSession()
  const store = effectScope(true).run(() => createSelectionStore(api, session))!
  stores.set(app, store)
  return store
}

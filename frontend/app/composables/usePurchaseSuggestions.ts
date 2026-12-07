import { computed, shallowRef, watch } from 'vue'

export interface PurchaseSuggestion<T> {
  key: string
  label: string
  detail?: string
  value: T
}

export type PurchaseSearch<T> = (query: string, signal: AbortSignal) => Promise<readonly PurchaseSuggestion<T>[]>

type SearchState<T> =
  | { status: 'idle' | 'pending' | 'error' }
  | { status: 'ready'; options: readonly PurchaseSuggestion<T>[] }

export function usePurchaseSuggestions<T>(
  read: () => PurchaseSearch<T> | undefined,
  activeQuery: () => string | undefined,
) {
  const state = shallowRef<SearchState<T>>({ status: 'idle' })

  watch([read, activeQuery], ([search, query], _previous, onCleanup) => {
    if (!search || query === undefined) {
      state.value = { status: 'idle' }
      return
    }

    state.value = { status: 'pending' }
    const request = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const options = await search(query, request.signal)
        if (!request.signal.aborted) state.value = { status: 'ready', options }
      } catch {
        if (!request.signal.aborted) state.value = { status: 'error' }
      }
    }, 180)

    onCleanup(() => {
      clearTimeout(timer)
      request.abort()
    })
  }, { flush: 'sync' })

  const options = computed(() => state.value.status === 'ready' ? state.value.options : [])
  return { state, options }
}

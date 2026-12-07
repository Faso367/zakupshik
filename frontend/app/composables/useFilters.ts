import { computed, nextTick, ref } from 'vue'
import type { LocationQuery } from 'vue-router'
import { countFilters, readFilters, replaceFilterQuery, selectionApiQuery, toggleQuickDelivery,
  type CatalogFilters, type FilterScope, type QuickDelivery } from '~/utils/filters'

export function useFilters(scope: FilterScope, activeQuery?: () => LocationQuery) {
  const route = useRoute()
  const router = useRouter()
  const filters = computed(() => readFilters(activeQuery?.() ?? route.query, scope))
  const filterCount = computed(() => countFilters(filters.value))
  const apiQuery = computed(() => selectionApiQuery(route.query))
  const selectionQuery = computed(() => replaceFilterQuery({}, apiQuery.value, 'selection'))
  const compareTo = computed(() => ({
    path: '/selection/compare',
    query: {
      ...selectionQuery.value,
      territory_code: apiQuery.value.territory_code,
      quantity: apiQuery.value.quantity === undefined ? undefined : String(apiQuery.value.quantity),
      quantity_unit: apiQuery.value.quantity_unit,
    },
  }))
  const expanded = ref(false)
  const filterTrigger = ref<HTMLButtonElement>()

  async function closeFilters() {
    expanded.value = false
    await nextTick()
    filterTrigger.value?.focus()
  }

  function toggleFilters() {
    if (expanded.value) void closeFilters()
    else expanded.value = true
  }

  async function setFilters(next: CatalogFilters) {
    await router.push({ path: route.path, query: replaceFilterQuery(activeQuery?.() ?? route.query, next, scope) })
  }

  const resetFilters = () => setFilters({})
  const quickDelivery = (delivery: QuickDelivery) => setFilters(toggleQuickDelivery(filters.value, delivery))

  return {
    filters, filterCount, apiQuery, compareTo, expanded, filterTrigger,
    setFilters, resetFilters, quickDelivery, toggleFilters, closeFilters,
  }
}

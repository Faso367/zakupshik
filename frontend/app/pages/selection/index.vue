<script setup lang="ts">
import CatalogResultRow from '../../components/catalog/CatalogResultRow.vue'
import CommunityActions from '../../components/community/CommunityActions.vue'
import FilterPanel from '../../components/filters/FilterPanel.vue'
import QuickFilters from '../../components/filters/QuickFilters.vue'
import { useCatalog, useCatalogRead } from '../../composables/useCatalog'
import { useFilters } from '../../composables/useFilters'
import { selectionErrorMessage, useSelection } from '../../composables/useSelection'

definePageMeta({ middleware: 'auth' })

const route = useRoute()
const session = useSession()
const selection = useSelection()
const { totalCompanies } = selection
const catalog = useCatalog()
const { filters, filterCount, apiQuery, compareTo, expanded, filterTrigger,
  toggleFilters, closeFilters, setFilters, resetFilters, quickDelivery } = useFilters('selection')

const { data: dictionaries, reload: reloadDictionaries } = useCatalogRead(() => 'selection-dictionaries', async signal => {
  const [categories, territories] = await Promise.allSettled([catalog.categories(signal), catalog.territories(signal)])
  return {
    categories: categories.status === 'fulfilled' ? categories.value : [],
    territories: territories.status === 'fulfilled' ? territories.value : [],
  }
})
const categories = computed(() => dictionaries.value?.categories ?? [])
const territories = computed(() => dictionaries.value?.territories ?? [])
const hasQuery = computed(() => filterCount.value > 0 || Boolean(apiQuery.value.territory_code || apiQuery.value.quantity))
const { data: filtered, pending: filtering, error: filterError, reload: reloadFiltered } = useCatalogRead(
  () => hasQuery.value && session.isAuthenticated.value && !session.changing.value
    ? [session.generation.value, selection.groups.value, apiQuery.value] : undefined,
  signal => catalog.selection(apiQuery.value, signal),
)
const groups = computed(() => hasQuery.value ? filtered.value?.groups ?? [] : selection.groups.value)
const filteredCompanies = computed(() => hasQuery.value ? filtered.value?.filtered_companies ?? 0 : selection.filteredCompanies.value)
const canCompare = computed(() => hasQuery.value ? filtered.value?.can_compare ?? false : selection.canCompare.value)
const pending = computed(() => hasQuery.value ? filtering.value : selection.pending.value)
const error = computed(() => hasQuery.value ? filterError.value : selection.error.value)
const load = () => hasQuery.value ? reloadFiltered() : selection.load()
void selection.load()

watch(() => filterError.value?.status, (status) => {
  if (status === 401) session.expireSession(session.generation.value)
})

watch([groups, () => route.hash], () => {
  if (route.path !== '/selection' || !route.hash) return
  const origin = document.getElementById(route.hash.slice(1))
  origin?.focus({ preventScroll: true })
  origin?.scrollIntoView({ block: 'nearest' })
}, { flush: 'post' })

async function selectCategory(category: { id: string }) {
  await Promise.all([reloadDictionaries(), setFilters({ ...filters.value, category_id: category.id })])
}
</script>

<template>
  <div class="routeCols" :data-expanded="expanded">
    <section class="routeList" aria-labelledby="selection-title" :aria-busy="pending">
      <div class="listHead">
        <h1 id="selection-title">Подборка <span class="total">{{ filteredCompanies }}</span></h1>
        <div class="listTools">
          <CommunityActions :categories="categories" :category-id="filters.category_id" @category-selected="selectCategory" />
          <button ref="filterTrigger" type="button" class="gb soft" :class="{ activeTool: expanded }"
            :aria-expanded="expanded" aria-controls="route-filters" @click="toggleFilters">
            <span class="ic ic-sliders-horizontal" aria-hidden="true" /> Фильтры<template v-if="filterCount"> · {{ filterCount }}</template>
          </button>
          <NuxtLink v-if="canCompare" :to="compareTo" class="gb soft">
            <span class="ic ic-columns-3" aria-hidden="true" /> Сравнить
          </NuxtLink>
          <button v-else type="button" class="gb soft" disabled>
            <span class="ic ic-columns-3" aria-hidden="true" /> Сравнить
          </button>
        </div>
      </div>
      <div class="scopeLine">
        <NuxtLink :to="{ path: '/', query: route.query }" class="gb textBtn">
          <span class="ic ic-arrow-left" aria-hidden="true" /> В выдачу
        </NuxtLink>
        <button v-if="filterCount" type="button" class="gb textBtn" @click="resetFilters">
          Снять фильтры · {{ filterCount }}
        </button>
      </div>
      <QuickFilters v-if="!expanded" :filters="filters" @toggle="quickDelivery" />
      <div v-if="error" class="zero">
        <p role="alert">{{ selectionErrorMessage(error, 'Не удалось загрузить подборку.') }}</p>
        <button type="button" class="gb soft" @click="load">Повторить</button>
      </div>
      <p v-else-if="pending && !groups.length" class="zero" role="status">Загрузка подборки…</p>
      <div v-else-if="!groups.length" class="zero">
        <h2>{{ totalCompanies ? 'Совпадений нет' : 'Пока нет выбранных компаний' }}</h2>
        <p v-if="totalCompanies">Измените условия или снимите фильтры.</p>
        <p v-else>Откройте выдачу и добавьте компании в подборку.</p>
      </div>
      <div v-if="groups.length" class="resultList">
        <div v-for="{ supplier, items } in groups" :key="supplier.id" class="selectionGroup"
          role="group" :aria-label="supplier.name">
          <CatalogResultRow v-for="item in items" :key="item.offer.id" :item="{ ...item, supplier }" :query="route.query"
            :territories="territories" origin="selection" />
        </div>
      </div>
    </section>
    <FilterPanel :model-value="filters" scope="selection" :categories="categories" :territories="territories"
      :expanded="expanded" :show-contact-status="session.isAuthenticated.value" @update:model-value="setFilters" @close="closeFilters" />
  </div>
</template>

<style scoped>
.listHead h1 {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  font-size: 1.25rem;
}

.listHead a,
.scopeLine a {
  text-decoration: none;
}

.selectionGroup {
  display: grid;
  gap: 6px;
}
</style>

<script setup lang="ts">
import CatalogSearchForm from '~/components/catalog/CatalogSearchForm.vue'
import CatalogResultRow from '~/components/catalog/CatalogResultRow.vue'
import CommunityActions from '~/components/community/CommunityActions.vue'
import FilterPanel from '~/components/filters/FilterPanel.vue'
import QuickFilters from '~/components/filters/QuickFilters.vue'
import { useFilters } from '~/composables/useFilters'
import { useCatalog, useCatalogRead } from '~/composables/useCatalog'
import { catalogTerritoryLabel, catalogQuantity } from '~/utils/catalogDisplay'
import {
  catalogOriginId, catalogSearchQuery, catalogWithSearch, withoutCatalogContactStatus,
  type CatalogAction, type CatalogSearchInput,
} from '~/utils/catalogRoute'
import type { CatalogFilters } from '~/utils/filters'

const route = useRoute()
const router = useRouter()
const catalog = useCatalog()
const { buyer, generation, changing, isAuthenticated, ensureSession, expireSession } = useSession()
const { contactStatusRevision } = useSelection()
const contactFilterBuyerKey = 'goulash:catalog-contact-filter-buyer'
// Keep the owner within this tab, including on reload.
const contactFilterBuyer = ref(sessionStorage.getItem(contactFilterBuyerKey))
const sessionReady = ref(false)
const buyerId = computed(() => buyer.value?.id ?? null)
const ownsContactFilter = computed(() => buyerId.value !== null && buyerId.value === contactFilterBuyer.value)
const catalogRouteQuery = computed(() => ownsContactFilter.value ? route.query : withoutCatalogContactStatus(route.query))
const heading = ref<HTMLElement>()
const lastOrigin = useState<{ search: string; id: string } | null>('catalog-origin', () => null)

void ensureSession().catch(() => {}).finally(() => { sessionReady.value = true })

watch(buyerId, (current, previous) => {
  if (previous !== null && current !== previous) {
    contactFilterBuyer.value = null
    sessionStorage.removeItem(contactFilterBuyerKey)
  }
}, { flush: 'sync' })

watch([sessionReady, changing, ownsContactFilter, () => route.fullPath], ([ready, busy, owns]) => {
  if (ready && !busy && !owns && route.path === '/' && route.query.contact_status !== undefined) {
    void router.replace({ path: route.path, query: catalogRouteQuery.value, hash: route.hash })
  }
}, { immediate: true })

const { data: dictionaries, pending: dictionariesPending, error: dictionariesError, reload: reloadDictionaries } =
  useCatalogRead(() => 'dictionaries', async signal => {
    const [categories, territories] = await Promise.all([catalog.categories(signal), catalog.territories(signal)])
    return { categories, territories }
  })

const categories = computed(() => dictionaries.value?.categories ?? [])
const territories = computed(() => dictionaries.value?.territories ?? [])
const activeQuery = computed(() => {
  const params = catalogRouteQuery.value
  if (params.category_id) return params
  const flour = categories.value.find(item => item.name === 'Мука')
  if (!flour) return params
  return {
    ...params,
    category_id: flour.id,
    territory_code: params.territory_code ?? (territories.value.some(item => item.code === 'ekaterinburg')
      ? 'ekaterinburg' : 'any'),
  }
})
const searchFormQuery = computed(() => route.query.category_id
  ? activeQuery.value : { quantity: '1', ...activeQuery.value })
const query = computed(() => catalogSearchQuery(activeQuery.value))
const { filters, filterCount, expanded, filterTrigger, toggleFilters, closeFilters, setFilters, resetFilters, quickDelivery } =
  useFilters('catalog', () => activeQuery.value)

const { data: items, pending, error, reload } = useCatalogRead(
  () => {
    if (changing.value || !query.value || (!sessionReady.value && route.query.contact_status !== undefined)) return
    const revision = query.value.contact_status ? contactStatusRevision.value : undefined
    return JSON.stringify([generation.value, query.value, revision])
  },
  signal => catalog.search(query.value!, signal),
)

watch(error, (failure) => {
  if (failure?.status === 401 && failure.code === 'buyer_required') expireSession(generation.value)
})

const categoryName = computed(() => categories.value.find(item => item.id === query.value?.category_id)?.name)
const scopeTerritory = computed(() => catalogTerritoryLabel(query.value?.territory_code ?? 'any', territories.value))
const order = computed(() => query.value?.quantity && query.value.quantity_unit
  ? catalogQuantity(Number(query.value.quantity), query.value.quantity_unit) : '')
let searchOrigin: Element | null = null

async function selectCategory(category: { id: string }) {
  await Promise.all([
    reloadDictionaries(),
    router.replace({ path: '/', query: { ...catalogRouteQuery.value, category_id: category.id } }),
  ])
}

function applyFilters(next: CatalogFilters) {
  const { contact_status, ...publicFilters } = next
  if (!contact_status || !buyerId.value) return setFilters(publicFilters)
  contactFilterBuyer.value = buyerId.value
  sessionStorage.setItem(contactFilterBuyerKey, buyerId.value)
  return setFilters(next)
}

async function search(values: CatalogSearchInput) {
  searchOrigin = document.activeElement
  lastOrigin.value = null
  const target = { path: '/', query: catalogWithSearch(catalogRouteQuery.value, values) }
  const resolved = router.resolve(target)
  const sameRequest = JSON.stringify(catalogSearchQuery(resolved.query)) === JSON.stringify(query.value)
  if (resolved.fullPath !== route.fullPath) await router.push(target)
  if (sameRequest) await reload()
}

function remember(offerId: string, action: CatalogAction) {
  lastOrigin.value = { search: route.fullPath.split('#')[0]!, id: catalogOriginId(offerId, action) }
}

watch([items, error, () => route.hash], () => {
  if ((!items.value && !error.value) || route.path !== '/') return
  const remembered = lastOrigin.value
  const origin = remembered?.search === route.fullPath.split('#')[0] ? remembered?.id : undefined
  const targetId = route.hash.slice(1) || origin
  if (targetId || (searchOrigin && document.activeElement === searchOrigin)) {
    const target = targetId ? document.getElementById(targetId) : null
    const focus = target ?? heading.value
    focus?.focus({ preventScroll: true })
    focus?.scrollIntoView({ block: 'nearest' })
    lastOrigin.value = null
  }
  searchOrigin = null
}, { flush: 'post' })
</script>

<template>
  <div>
    <div class="routeIntro">
      <h1>Подбор поставщиков</h1>
      <CatalogSearchForm :categories="categories" :territories="territories" :query="searchFormQuery"
        :disabled="dictionariesPending || !dictionaries" @search="search"
        @pointerdown="searchOrigin = null" @keydown="searchOrigin = null" />
      <p v-if="dictionariesPending" role="status">Загружаем категории и территории…</p>
      <div v-if="dictionariesError" class="zero">
        <p role="alert">Не удалось загрузить категории и территории.</p>
        <button type="button" class="gb soft" @click="reloadDictionaries">Повторить загрузку справочников</button>
      </div>
    </div>
    <div class="routeCols" :data-expanded="expanded">
      <section class="routeList" aria-labelledby="catalog-results">
        <div class="listHead">
          <h2 id="catalog-results" ref="heading" tabindex="-1" data-focus>
            Кандидаты<span v-if="items" class="total">{{ items.length }}</span>
          </h2>
          <div class="listTools">
            <CommunityActions :categories="categories" :category-id="query?.category_id"
              @category-selected="selectCategory" />
            <button ref="filterTrigger" type="button" class="gb soft" :class="{ activeTool: expanded }"
              :aria-expanded="expanded" aria-controls="route-filters" @click="toggleFilters">
              <span class="ic ic-sliders-horizontal" aria-hidden="true" />
              Фильтры<template v-if="filterCount"> · {{ filterCount }}</template>
            </button>
          </div>
        </div>
        <div v-if="query" class="scopeLine">
          <span>{{ categoryName || 'Выбранная категория' }} <span aria-hidden="true">/</span> {{ scopeTerritory }}<template v-if="order">
            <span aria-hidden="true">/</span> {{ order }}</template>
          </span>
          <button v-if="filterCount" type="button" class="gb textBtn" @click="resetFilters">
            Снять фильтры · {{ filterCount }}
          </button>
        </div>
        <QuickFilters v-if="query && !expanded" :filters="filters" @toggle="quickDelivery" />
        <p v-if="pending" role="status">Ищем поставщиков…</p>
        <div :aria-busy="pending">
          <div v-if="error" class="zero">
            <h3 role="alert">{{ error.message }}</h3>
            <p v-if="error.fields?.some(field => field.code === 'unknown_territory')">Укажите территорию из списка.</p>
            <button type="button" class="gb soft" @click="reload">Повторить поиск</button>
          </div>
          <template v-else-if="!pending && items">
            <div v-if="items.length" class="resultList">
              <CatalogResultRow v-for="item in items" :key="item.offer.id" :item="item" :query="activeQuery"
                :territories="territories" :category-name="categoryName" @open="remember(item.offer.id, $event)" />
            </div>
            <div v-else class="zero" role="status">
              <h3>Совпадений нет</h3>
              <p v-if="filterCount">Измените условия или снимите фильтры.</p>
              <p v-else>Попробуйте другую категорию или территорию либо измените объём закупки.</p>
            </div>
          </template>
          <div v-else-if="!pending && dictionaries && !query" class="zero">
            <p>Выберите категорию и территорию доставки.</p>
          </div>
        </div>
      </section>
      <FilterPanel :model-value="filters" scope="catalog" :territories="territories" :expanded="expanded"
        :show-contact-status="isAuthenticated" @update:model-value="applyFilters" @close="closeFilters" />
    </div>
  </div>
</template>

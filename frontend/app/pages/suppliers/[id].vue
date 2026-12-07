<script setup lang="ts">
import CatalogEvidence from '~/components/catalog/CatalogEvidence.vue'
import CatalogFactDisputes from '~/components/catalog/CatalogFactDisputes.vue'
import CatalogOfferDetails from '~/components/catalog/CatalogOfferDetails.vue'
import CatalogProvenance from '~/components/catalog/CatalogProvenance.vue'
import SupplierComments from '~/components/community/SupplierComments.vue'
import RefreshPanel from '~/components/refresh/RefreshPanel.vue'
import { useCatalog, useCatalogRead } from '~/composables/useCatalog'
import { catalogLink, catalogQuantity, catalogTerritoryLabel } from '~/utils/catalogDisplay'
import {
  catalogCardQuery, catalogDeliveryAnchor, catalogOfferAnchor, catalogOrderReturn, catalogOriginId, catalogQueryValue,
  catalogSearchParams,
} from '~/utils/catalogRoute'

const route = useRoute()
const router = useRouter()
const catalog = useCatalog()
const { generation, changing } = useSession()
const heading = ref<HTMLElement>()
const lastOrigin = useState<{ search: string; id: string } | null>('catalog-origin', () => null)
const supplierId = computed(() => String(route.params.id ?? ''))
const query = computed(() => catalogCardQuery(route.query))

const { data: dictionaries } = useCatalogRead(() => 'card-dictionaries', async signal => {
  const [categories, territories] = await Promise.allSettled([catalog.categories(signal), catalog.territories(signal)])
  return {
    categories: categories.status === 'fulfilled' ? categories.value : [],
    territories: territories.status === 'fulfilled' ? territories.value : [],
  }
})
const category = (id: string) => dictionaries.value?.categories.find(item => item.id === id)?.name

const { data: card, error, pending, reload } = useCatalogRead(
  () => !changing.value && supplierId.value ? JSON.stringify([generation.value, supplierId.value, query.value]) : undefined,
  signal => catalog.supplier(supplierId.value, query.value, signal),
)

const commentsScope = shallowRef<{ routeId: string; supplierId: string }>()
watch(card, (value) => {
  if (value) commentsScope.value = { routeId: supplierId.value, supplierId: value.supplier.id }
})
const commentsSupplier = computed(() => commentsScope.value?.routeId === supplierId.value && error.value?.status !== 404
  ? commentsScope.value.supplierId : undefined)

const contact = computed(() => catalogLink(card.value?.contact?.href, 'contact'))
const contactSource = computed(() => catalogLink(card.value?.contact?.source_url))
const source = computed(() => catalogLink(card.value?.supplier.source_url))
const offerId = computed(() => catalogQueryValue(route.query, 'offer_id'))
const originAction = computed(() => catalogQueryValue(route.query, 'from_action'))
const orderBack = computed(() => catalogOrderReturn(route.query))
const originPath = computed(() => {
  if (orderBack.value) return orderBack.value.path
  const from = catalogQueryValue(route.query, 'from')
  if (from === 'selection') return '/selection'
  if (from === 'compare') return '/selection/compare'
  return '/'
})
const back = computed(() => orderBack.value ?? ({
  path: originPath.value,
  query: catalogSearchParams(route.query),
  hash: offerId.value
    ? `#${catalogOriginId(offerId.value, originAction.value === 'delivery' || originAction.value === 'comments' ? originAction.value : 'card')}`
    : '',
}))

const context = computed(() => {
  const { territory_code, quantity, quantity_unit } = query.value
  return [
    territory_code && catalogTerritoryLabel(territory_code, dictionaries.value?.territories ?? []),
    quantity && quantity_unit && catalogQuantity(Number(quantity), quantity_unit),
  ].filter(Boolean).join(' · ')
})
const products = computed(() => card.value?.products ?? [])
const offerLabels = computed(() => Object.fromEntries(products.value.flatMap(({ product, offers }) =>
  offers.map(({ offer }) => [offer.id, [product.name || category(product.category_id), offer.warehouse].filter(Boolean).join(' · ')]),
)))
const anchor = computed(() => route.hash.slice(1))
const targetOffer = computed(() => {
  const ids = products.value.flatMap(({ offers }) => offers.map(({ offer }) => offer.id))
  return ids.find(id => anchor.value === catalogOfferAnchor(id) || anchor.value === catalogDeliveryAnchor(id))
    ?? ids.find(id => id === offerId.value)
})
const targetProduct = computed(() =>
  products.value.find(({ offers }) => offers.some(({ offer }) => offer.id === targetOffer.value))
    ?? products.value.find(({ product }) => anchor.value === `product-${product.id}`,
    ),
)
const initialProduct = computed(() =>
  targetProduct.value ?? products.value.find(entry => entry.offers.length) ?? products.value[0])
const initialOffer = computed(() => targetOffer.value ?? initialProduct.value?.offers[0]?.offer.id)
const orderedProducts = computed(() => {
  const entry = targetProduct.value
  const item = entry?.offers.find(({ offer }) => offer.id === targetOffer.value)
  if (!orderBack.value || !entry || !item) return products.value

  return [
    { ...entry, offers: [item, ...entry.offers.filter(offer => offer !== item)] },
    ...products.value.filter(product => product !== entry),
  ]
})

const expandedProducts = reactive(new Map<string, boolean>())
const expandedOffers = reactive(new Map<string, boolean>())
watch(() => route.fullPath, () => {
  expandedProducts.clear()
  expandedOffers.clear()
}, { flush: 'sync' })

function productOpen(id: string) {
  return expandedProducts.get(id) ?? (!orderBack.value || id === initialProduct.value?.product.id)
}

function offerOpen(offerId: string, entry: (typeof products.value)[number]) {
  const preferred = entry.product.id === initialProduct.value?.product.id ? initialOffer.value : entry.offers[0]?.offer.id
  return expandedOffers.get(offerId) ?? offerId === preferred
}

function collapseProduct(id: string) {
  expandedProducts.set(id, false)
  document.getElementById(`toggle-product-${id}`)?.focus()
}

useHead(() => ({ title: card.value ? `${card.value.supplier.name} · Goulash.tech` : 'Поставщик · Goulash.tech' }))

watch([() => card.value?.supplier.id, supplierId], ([canonical, current]) => {
  if (canonical && canonical !== current && route.path.startsWith('/suppliers/')) {
    void router.replace({ path: `/suppliers/${canonical}`, query: route.query, hash: route.hash })
  }
}, { flush: 'post' })

watch([() => card.value?.supplier.id, () => route.fullPath, () => !card.value && error.value], () => {
  if (pending.value || !route.path.startsWith('/suppliers/')) return
  if (card.value && card.value.supplier.id !== supplierId.value) return
  const actionAnchor = originAction.value === 'comments' ? 'supplier-comments'
    : originAction.value === 'delivery' && targetOffer.value ? catalogDeliveryAnchor(targetOffer.value) : ''
  const targetId = anchor.value || actionAnchor
  const target = targetId ? document.getElementById(targetId) : null
  const fallback = targetOffer.value && originAction.value === 'delivery'
    ? document.getElementById(catalogOfferAnchor(targetOffer.value)) : null
  const commentInput = targetId === 'supplier-comments' ? target?.querySelector('textarea') : null
  const focus = commentInput ?? target ?? fallback ?? heading.value
  focus?.focus({ preventScroll: true })
  focus?.scrollIntoView({ block: target ? 'start' : 'nearest' })
}, { flush: 'post' })

function backToList(event: MouseEvent) {
  if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  const from = lastOrigin.value
  if (originPath.value !== '/' || !from) return
  // Return to the same history entry when it opened this card.
  // A directly opened card uses the link's URL instead.
  if (from.search === window.history.state?.back) {
    event.preventDefault()
    router.back()
  }
}
</script>

<template>
  <div class="inside">
    <NuxtLink class="gb textBtn" :to="back" @click="backToList">
      <span class="ic ic-arrow-left" aria-hidden="true" />
      {{ orderBack ? 'К смете' : originPath === '/selection/compare' ? 'К сравнению' : originPath === '/selection' ? 'В подборку' : 'Назад к списку' }}
    </NuxtLink>
    <p v-if="pending" role="status">Загружаем карточку…</p>
    <div :aria-busy="pending">
      <template v-if="error">
        <h1 v-if="!card" ref="heading" tabindex="-1" data-focus>
          {{ error.status === 404 ? 'Карточка поставщика не найдена' : 'Не удалось прочитать карточку' }}
        </h1>
        <p v-if="error.status !== 404" role="alert">{{ error.message }}</p>
        <button v-if="error.status !== 404" type="button" class="gb soft" @click="reload">Повторить загрузку карточки</button>
      </template>
      <template v-if="card">
        <header class="detailHero">
          <div>
            <small v-if="initialProduct">{{ category(initialProduct.product.category_id) }}</small>
            <h1 ref="heading" tabindex="-1" data-focus>{{ card.supplier.name }}</h1>
            <p v-if="context">{{ context }}</p>
          </div>
        </header>
        <div class="detailWork">
          <a v-if="contact" class="source" :href="contact" :target="contact.startsWith('http') ? '_blank' : undefined"
            rel="noopener noreferrer">Открыть контакт поставщика · {{ card.contact?.value }} <span class="ic ic-arrow-up-right" aria-hidden="true" /></a>
          <span v-else-if="card.contact">Контакт · {{ card.contact.value }}</span>
          <span v-else>Контакт не указан</span>
        </div>
        <div class="rowMeta"><CatalogProvenance :supplier="card.supplier" /></div>
        <dl v-if="card.office_address" class="facts">
          <div>
            <dt>Адрес офиса</dt>
            <dd>{{ card.office_address.text }}<CatalogEvidence :evidence="card.office_address.evidence" /></dd>
          </div>
        </dl>
        <CatalogFactDisputes v-if="card.disputed?.length" :disputes="card.disputed" :territories="dictionaries?.territories ?? []" />
        <p v-if="!products.length">Сведения о предложениях пока отсутствуют.</p>
        <section v-for="entry in orderedProducts" :key="entry.product.id" :aria-labelledby="`product-${entry.product.id}`">
          <h2 :id="`product-${entry.product.id}`" tabindex="-1" data-focus>
            <button type="button" class="productToggle" :id="`toggle-product-${entry.product.id}`"
              :aria-controls="`product-offers-${entry.product.id}`" :aria-expanded="productOpen(entry.product.id)"
              @click="expandedProducts.set(entry.product.id, !productOpen(entry.product.id))">
              {{ entry.product.name || category(entry.product.category_id) || 'Товар' }}
              <span class="ic ic-chevron-right" aria-hidden="true" />
            </button>
          </h2>
          <div :id="`product-offers-${entry.product.id}`" v-show="productOpen(entry.product.id)">
            <p v-if="!entry.offers.length">Предложения пока отсутствуют.</p>
            <CatalogOfferDetails v-for="item in entry.offers" :key="item.offer.id"
              :supplier="card.supplier" :product="entry.product" :offer="item.offer"
              :assessment="item.assessment" :selected="item.selected" :contact-status="entry.contact_status"
              :category-name="category(entry.product.category_id)" :territories="dictionaries?.territories ?? []"
              :compact="Boolean(orderBack)"
              :expanded="offerOpen(item.offer.id, entry)"
              @update:expanded="expandedOffers.set(item.offer.id, $event)" @collapse-product="collapseProduct(entry.product.id)" />
          </div>
        </section>
        <RefreshPanel :supplier-id="card.supplier.id" :refresh-available="card.supplier.refresh_available"
          :last-refresh="card.last_refresh" :offer-labels="offerLabels" @completed="reload" />
        <section v-if="source || contactSource" class="evidence">
          <h3>Источники</h3>
          <a v-if="source" class="source" :href="source" target="_blank" rel="noopener noreferrer">
            Источник поставщика <span class="ic ic-arrow-up-right" aria-hidden="true" />
          </a>
          <a v-if="contactSource && contactSource !== source" class="source" :href="contactSource" target="_blank" rel="noopener noreferrer">
            Источник контакта <span class="ic ic-arrow-up-right" aria-hidden="true" />
          </a>
        </section>
      </template>
    </div>
    <SupplierComments v-if="commentsSupplier" :supplier-id="commentsSupplier" />
  </div>
</template>

<style scoped>
.productToggle {
  display: inline-flex;
  align-items: center;
  gap: .45em;
  min-height: 44px;
  max-width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  text-align: start;
  color: inherit;
  font: inherit;
  letter-spacing: inherit;
}
.productToggle .ic { flex: none; width: .5em; height: .5em; color: var(--muted); }
.productToggle[aria-expanded="true"] .ic { transform: rotate(90deg); }
</style>

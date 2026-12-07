<script setup lang="ts">
import type { components } from '~/api/generated/schema'
import type { CatalogTerritory } from '~/composables/useCatalog'
import { catalogDeliveryAnchor, catalogOfferAnchor } from '~/utils/catalogRoute'
import {
  catalogAssessment, catalogLink, catalogMinimum, catalogPrice, catalogQuantity, catalogUnknown,
} from '~/utils/catalogDisplay'
import DeliveryTerms from '~/components/delivery/DeliveryTerms.vue'
import OfferActions from '~/components/selection/OfferActions.vue'
import CatalogEvidence from './CatalogEvidence.vue'
import CatalogFactDisputes from './CatalogFactDisputes.vue'

type Schema = components['schemas']
const props = defineProps<{
  supplier: Schema['SupplierResponse']
  product: Schema['ProductResponse']
  offer: Schema['OfferResponse']
  assessment: Schema['AssessmentResponse']
  selected: boolean | null
  contactStatus: Schema['ContactStatus'] | null
  categoryName?: string
  territories: readonly CatalogTerritory[]
  compact: boolean
  expanded: boolean
}>()
const emit = defineEmits<{ 'update:expanded': [expanded: boolean]; collapseProduct: [] }>()
defineSlots<{
  actions?(props: {
    supplier: Schema['SupplierResponse']; product: Schema['ProductResponse']; offer: Schema['OfferResponse']
    selected: boolean | null; contactStatus: Schema['ContactStatus'] | null
  }): unknown
}>()

const documentHref = computed(() => catalogLink(props.offer.documents.url))
const documentLabel = computed(() => {
  const documents = props.offer.documents
  if (documents.kind === 'linked') return documents.text || 'Документ опубликован'
  if (documents.kind === 'claimed') return documents.text || 'Документы заявлены поставщиком'
  return catalogUnknown
})
const title = computed(() => props.offer.warehouse || 'Условия предложения')
const productTitle = computed(() => props.product.name || props.categoryName || 'Товар')
const offerTitle = computed(() => [productTitle.value, props.offer.warehouse].filter(Boolean).join(' · '))
const offerAnchor = computed(() => catalogOfferAnchor(props.offer.id))
const deliveryTitle = computed(() => `Доставка · ${offerTitle.value}`)
const evaluation = computed(() => catalogAssessment(props.assessment))
</script>

<template>
  <section :aria-label="title" class="offerDetails" :class="{ compact }">
    <header :class="compact ? 'offerHeader' : 'detailHero'">
      <div>
        <h3 :id="offerAnchor" tabindex="-1" data-focus>
          <button v-if="compact" type="button" class="offerToggle" :aria-expanded="expanded" :aria-controls="`${offerAnchor}-details`"
            :aria-labelledby="`${offerAnchor}-label`"
            :aria-describedby="offer.minimum_order ? `${offerAnchor}-minimum` : undefined"
            @click="emit('update:expanded', !expanded)">
            <span class="ic ic-chevron-right" aria-hidden="true" />
            <span :id="`${offerAnchor}-label`">{{ offerTitle }}</span>
            <small v-if="offer.minimum_order" :id="`${offerAnchor}-minimum`">от {{ catalogMinimum(offer.minimum_order) }}</small>
          </button>
          <template v-else>{{ title }}</template>
        </h3>
        <p v-if="!compact && evaluation">{{ evaluation }}</p>
      </div>
      <div class="rowActions">
        <slot name="actions" :supplier="supplier" :product="product" :offer="offer"
          :selected="selected" :contactStatus="contactStatus">
          <OfferActions :offer-id="offer.id" :supplier-product-id="product.id" :company-name="supplier.name"
            :product-name="productTitle" :warehouse="offer.warehouse"
            :selected="selected" :contact-status="contactStatus" />
        </slot>
      </div>
    </header>
    <div v-show="!compact || expanded" :id="`${offerAnchor}-details`" class="offerBody">
      <p v-if="compact && evaluation">{{ evaluation }}</p>
      <dl class="facts">
        <div v-if="categoryName"><dt>Категория товара</dt><dd>{{ categoryName }}</dd></div>
        <div>
          <dt>Мин. партия</dt>
          <dd>{{ catalogMinimum(offer.minimum_order) }}<CatalogEvidence :evidence="offer.minimum_order?.evidence" /></dd>
        </div>
        <div v-if="offer.minimum_order?.kg_per_bag != null">
          <dt>Фасовка</dt><dd>{{ catalogQuantity(offer.minimum_order.kg_per_bag, 'kg') }} в мешке</dd>
        </div>
        <div>
          <dt>Примерная цена</dt>
          <dd>{{ catalogPrice(offer.price) }}<CatalogEvidence :evidence="offer.price.evidence" /></dd>
        </div>
        <div>
          <dt>Документы или сертификаты</dt>
          <dd>
            {{ documentLabel }}
            <small v-if="offer.documents.kind === 'claimed' && offer.documents.text"> · Заявлено поставщиком</small>
            <a v-if="offer.documents.kind === 'linked' && documentHref" :href="documentHref" class="source" target="_blank" rel="noopener noreferrer">
              Открыть документ <span class="ic ic-arrow-up-right" aria-hidden="true" />
            </a>
            <CatalogEvidence :evidence="offer.documents.evidence" />
          </dd>
        </div>
      </dl>
      <section class="deliverySection" :aria-labelledby="catalogDeliveryAnchor(offer.id)">
        <div class="deliveryHeader">
          <h4 class="deliveryHeading" :id="catalogDeliveryAnchor(offer.id)" tabindex="-1" data-focus data-delivery-title>{{ deliveryTitle }}</h4>
          <button type="button" class="gb textBtn" :aria-label="`Свернуть товар «${productTitle}»`"
            @click="emit('collapseProduct')">Свернуть товар</button>
        </div>
        <DeliveryTerms :offer="offer" :assessment="assessment" :territories="territories" />
      </section>
      <CatalogFactDisputes v-if="offer.disputed?.length" :disputes="offer.disputed" :territories="territories" />
    </div>
  </section>
</template>

<style scoped>
.offerDetails { margin-block: .75em 1.5em; }
.offerDetails.compact {
  margin-block: 0.6em;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r);
  background: var(--surface);
}

.offerHeader {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
}

.offerHeader > div:first-child {
  flex: 1 1 17rem;
  min-width: 0;
  scroll-margin-top: 12px;
}

.offerHeader .rowActions, .detailHero .rowActions {
  margin-inline-start: auto;
  max-width: 100%;
}

.offerHeader .rowActions:has(.contactField) {
  min-width: min(100%, 200px);
  padding-top: 15px;
}

.offerToggle {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-height: 44px;
  padding: 4px 6px;
  border: 0;
  border-radius: var(--r);
  background: var(--bg);
  text-align: start;
  overflow-wrap: anywhere;
}

.offerToggle[aria-expanded="true"] {
  background: var(--soft);
}

.offerToggle[aria-expanded="true"] .ic {
  transform: rotate(90deg);
}

.offerToggle small {
  padding-inline-end: 4px;
  font-weight: 650;
}

.compact .offerBody {
  margin-top: 12px;
}

.deliveryHeader {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 24px;
}
.deliveryHeading {
  margin: 0;
  color: var(--ink);
  font-size: 22px;
  font-weight: 725;
  line-height: 1.12;
  letter-spacing: -0.05em;
}
</style>

<script setup lang="ts">
import type { LocationQuery } from 'vue-router'
import type { components } from '~/api/generated/schema'
import type { CatalogTerritory } from '~/composables/useCatalog'
import { catalogAssessment, catalogMinimum } from '~/utils/catalogDisplay'
import { catalogOriginId, catalogSupplierLink, type CatalogAction, type CatalogOrigin } from '~/utils/catalogRoute'
import DeliveryTerms from '~/components/delivery/DeliveryTerms.vue'
import OfferActions from '~/components/selection/OfferActions.vue'
import CatalogProvenance from './CatalogProvenance.vue'
import SupplierContacts from './SupplierContacts.vue'

type Item = components['schemas']['SearchItem']
const props = defineProps<{
  item: Item
  query: LocationQuery
  territories: readonly CatalogTerritory[]
  categoryName?: string
  origin?: CatalogOrigin
}>()
const emit = defineEmits<{ open: [action: CatalogAction] }>()
defineSlots<{
  actions?(props: {
    supplier: Item['supplier']; product: Item['product']; offer: Item['offer']
    selected: Item['selected']; contactStatus: Item['contact_status']
  }): unknown
  comments?(props: { supplier: Item['supplier']; commentCount: number; to: ReturnType<typeof catalogSupplierLink> }): unknown
}>()

const initials = computed(() => props.item.supplier.name.match(/[\p{L}\p{N}]+/gu)
  ?.slice(0, 2).map(word => word[0]).join('').toLocaleUpperCase('ru') ?? '')
const offerName = computed(() => [props.item.product.name || props.categoryName || 'Товар', props.item.offer.warehouse]
  .filter(Boolean).join(' · '))
const assessment = computed(() => catalogAssessment(props.item.assessment))
const to = (action: CatalogAction) => catalogSupplierLink(props.item.supplier.id, props.item.offer.id, props.query, action, props.origin)

function remember(event: MouseEvent, action: CatalogAction) {
  if (event.button === 0 && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) emit('open', action)
}
</script>

<template>
  <article class="resultRow supplierRow" :aria-labelledby="catalogOriginId(item.offer.id, 'card')">
    <div class="rowInfo">
      <div class="identity">
        <span class="avatar" aria-hidden="true">{{ initials }}</span>
        <div>
          <NuxtLink
            :id="catalogOriginId(item.offer.id, 'card')" class="nameBtn"
            :to="to('card')" @click="remember($event, 'card')"
          >{{ item.supplier.name }}</NuxtLink>
          <small>{{ offerName }}</small>
          <SupplierContacts compact :contacts="item.supplier.direct_contacts" :contact="item.contact" :source-url="item.supplier.source_url" />
        </div>
      </div>
      <div class="rowShipping">
        <NuxtLink
          :id="catalogOriginId(item.offer.id, 'delivery')" class="gb shipLink"
          :aria-label="`Подробнее о доставке: ${item.supplier.name}`"
          :to="to('delivery')" @click="remember($event, 'delivery')"
        >
          <DeliveryTerms :offer="item.offer" :assessment="item.assessment" :territories="territories" mode="compact" />
        </NuxtLink>
        <small>Мин. партия · {{ catalogMinimum(item.offer.minimum_order) }}</small>
        <small v-if="assessment">{{ assessment }}</small>
      </div>
    </div>
    <div class="rowActions">
      <slot name="actions" :supplier="item.supplier" :product="item.product" :offer="item.offer"
        :selected="item.selected" :contactStatus="item.contact_status">
        <OfferActions :offer-id="item.offer.id" :supplier-product-id="item.product.id" :company-name="item.supplier.name"
          :product-name="item.product.name || categoryName || 'Товар'" :warehouse="item.offer.warehouse"
          :selected="item.selected" :contact-status="item.contact_status" />
      </slot>
    </div>
    <div class="rowMeta">
      <CatalogProvenance :supplier="item.supplier" />
      <slot name="comments" :supplier="item.supplier" :commentCount="item.comment_count" :to="to('comments')">
        <NuxtLink
          :id="catalogOriginId(item.offer.id, 'comments')" class="gb textBtn"
          :to="to('comments')" :aria-label="`Комментарии: ${item.supplier.name}, ${item.comment_count}`"
          @click="remember($event, 'comments')"
        >Комментарии · {{ item.comment_count }}</NuxtLink>
      </slot>
    </div>
  </article>
</template>

<style scoped>
.nameBtn {
  text-decoration: none;
}
</style>

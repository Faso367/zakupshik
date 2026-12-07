<script setup lang="ts">
import type { LocationQuery } from 'vue-router'
import type { components } from '~/api/generated/schema'
import type { CatalogCategory, CatalogTerritory } from '~/composables/useCatalog'
import CatalogEvidence from '~/components/catalog/CatalogEvidence.vue'
import DeliveryTerms from '~/components/delivery/DeliveryTerms.vue'
import { catalogAssessment, catalogLink, catalogMinimum, catalogPrice } from '~/utils/catalogDisplay'
import { catalogOfferAnchor, catalogOriginId, catalogSupplierLink } from '~/utils/catalogRoute'

type Schema = components['schemas']
type Row = { name: string; offers: Map<string, Schema['SelectedOffer'][]> }
const props = defineProps<{
  groups: readonly Schema['SelectionGroup'][]
  query: LocationQuery
  territories: readonly CatalogTerritory[]
  categories: readonly CatalogCategory[]
}>()

const rows = computed(() => {
  const byProduct = new Map<string, Row>()
  for (const { supplier, items } of props.groups) {
    for (const item of items) {
      const product = item.product
      const specificName = product.name?.trim()
      const name = specificName || props.categories.find(category => category.id === product.category_id)?.name || 'Товар'
      const key = `${product.category_id}:${specificName?.normalize('NFKC').toLocaleLowerCase('ru') ?? ''}`
      const row = byProduct.get(key) ?? { name, offers: new Map<string, Schema['SelectedOffer'][]>() }
      const offers = row.offers.get(supplier.id) ?? []
      offers.push(item)
      row.offers.set(supplier.id, offers)
      byProduct.set(key, row)
    }
  }
  return byProduct
})

const fields = {
  warehouse: 'Склад', assessment: 'Для этой закупки', minimum: 'Мин. партия', price: 'Цена',
  documents: 'Документы или сертификаты', delivery: 'Доставка',
} as const

function toOffer(supplierId: string, offerId: string) {
  return {
    ...catalogSupplierLink(supplierId, offerId, props.query, 'card', 'compare'),
    hash: `#${catalogOfferAnchor(offerId)}`,
  }
}

function documentText(documents: Schema['DocumentsResponse']) {
  if (documents.kind === 'claimed') return documents.text || 'Заявлено поставщиком'
  if (documents.kind === 'linked') return documents.text || 'Документ опубликован'
  return 'Уточнить'
}
</script>

<template>
  <div class="compareTable" tabindex="0" role="region" aria-label="Условия выбранных поставщиков">
    <table aria-label="Сравнение поставщиков">
      <thead>
        <tr>
          <th scope="col">Условие</th>
          <th v-for="group in groups" :key="group.supplier.id" scope="col">{{ group.supplier.name }}</th>
        </tr>
      </thead>
      <tbody v-for="[key, row] in rows" :key="key">
        <tr class="compareProduct">
          <th scope="rowgroup" :colspan="groups.length + 1">{{ row.name }}</th>
        </tr>
        <tr v-for="(label, field) in fields" :key="field">
          <th scope="row">{{ label }}</th>
          <td v-for="group in groups" :key="group.supplier.id">
            <template v-if="row.offers.has(group.supplier.id)">
              <div v-for="item in row.offers.get(group.supplier.id)" :key="item.offer.id" class="compareOffer">
                <strong v-if="field !== 'warehouse' && (row.offers.get(group.supplier.id)?.length ?? 0) > 1">
                  {{ item.offer.warehouse || 'Склад не указан' }}
                </strong>
                <NuxtLink v-if="field === 'warehouse'" class="gb textBtn" :id="catalogOriginId(item.offer.id, 'card')" :to="toOffer(group.supplier.id, item.offer.id)">
                  {{ item.offer.warehouse || 'Уточнить склад' }}
                </NuxtLink>
                <template v-else-if="field === 'assessment'">
                  {{ catalogAssessment(item.assessment) || 'Объём и территория не заданы' }}
                </template>
                <template v-else-if="field === 'minimum'">
                  {{ catalogMinimum(item.offer.minimum_order) }}
                  <CatalogEvidence :evidence="item.offer.minimum_order?.evidence" />
                </template>
                <template v-else-if="field === 'price'">
                  {{ item.offer.price.kind === 'unknown' ? item.offer.price.text || 'Уточнить' : catalogPrice(item.offer.price) }}
                  <CatalogEvidence :evidence="item.offer.price.evidence" />
                </template>
                <template v-else-if="field === 'documents'">
                  <a v-if="item.offer.documents.kind === 'linked' && catalogLink(item.offer.documents.url)" class="source"
                    :href="catalogLink(item.offer.documents.url)" target="_blank" rel="noopener noreferrer">
                    {{ documentText(item.offer.documents) }}
                  </a>
                  <template v-else>{{ documentText(item.offer.documents) }}</template>
                  <CatalogEvidence :evidence="item.offer.documents.evidence" />
                </template>
                <DeliveryTerms v-else-if="field === 'delivery'" :offer="item.offer"
                  :assessment="item.assessment" :territories="territories" />
              </div>
            </template>
            <template v-else>Уточнить</template>
          </td>
        </tr>
        <tr>
          <th scope="row">Первоисточник</th>
          <td v-for="group in groups" :key="group.supplier.id">
            <a v-if="row.offers.has(group.supplier.id) && catalogLink(group.supplier.source_url)"
              class="source" :href="catalogLink(group.supplier.source_url)" target="_blank" rel="noopener noreferrer">
              Источник поставщика <span class="ic ic-arrow-up-right" aria-hidden="true" />
            </a>
            <template v-else>Уточнить</template>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.compareTable table {
  width: 100%;
}

.compareProduct th {
  background: var(--soft);
}

.compareOffer strong {
  display: block;
}

.compareOffer :deep(.facts) {
  display: block;
  margin-block: 0.6em;
}

.compareOffer :deep(.facts > div) {
  padding: 0.5em 0;
}

.compareOffer + .compareOffer {
  margin-top: 0.7em;
  padding-top: 0.6em;
  border-top: 1px solid var(--line);
}
</style>

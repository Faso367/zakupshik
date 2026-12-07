<script setup lang="ts">
import { computed } from 'vue'
import type { components } from '../../api/generated/schema'
import { catalogLink } from '../../utils/catalogDisplay'
import { catalogSupplierLink } from '../../utils/catalogRoute'
import {
  estimateCost, estimateMoney, estimatePrice, estimateQuantity, estimateReasons, estimateVat, itemQuoteUnit, priceQuote,
} from '../../composables/usePurchaseEstimateDisplay'
import PurchaseQuoteEditor, { type QuoteValues } from './PurchaseQuoteEditor.vue'

type Schema = components['schemas']
type Allocation = Schema['PurchaseAllocation']
const props = defineProps<{
  orderId: string
  variant: Schema['PurchaseVariant']
  labels: Readonly<Record<string, string>>
  busy: boolean
}>()
const emit = defineEmits<{
  quote: [variantId: string, allocation: Allocation, values: QuoteValues]
  remove: [targetId: string]
}>()
const groups = computed(() => {
  const allocations = new Map<string, Allocation[]>()
  for (const row of props.variant.allocations) {
    const rows = allocations.get(row.item_id)
    if (rows) rows.push(row)
    else allocations.set(row.item_id, [row])
  }
  return props.variant.coverage.flatMap((coverage) => {
    const rows = allocations.get(coverage.item_id)
    if (!rows?.length) return []
    const label = props.labels[coverage.item_id] ?? rows[0]?.labels.product_name ?? 'Товар'
    return [{ coverage, rows, label }]
  })
})

function supplierLink(row: Allocation) {
  return catalogSupplierLink(row.supplier_id, row.offer_id, {}, 'delivery', {
    orderId: props.orderId, variantId: props.variant.id,
  })
}
</script>

<template>
  <table class="estimateLines">
    <caption class="sr-only">Цены товаров</caption>
    <thead><tr><th scope="col">Товар</th><th scope="col">За единицу</th><th scope="col">Сумма</th></tr></thead>
    <tbody v-for="{ coverage, rows, label } in groups" :key="coverage.item_id">
      <tr v-if="rows.length > 1" class="groupTotal">
        <th colspan="3" scope="rowgroup">
          {{ label }} · {{ estimateQuantity(coverage.purchased.value, coverage.purchased.unit) }} · разделённая позиция
        </th>
      </tr>
      <template v-for="row in rows" :key="row.id">
        <tr>
          <th scope="row">
            {{ row.labels.product_name || label }}
            <small>{{ estimateQuantity(row.quantity, row.unit) }} · {{ row.labels.supplier_name }}</small>
            <small v-if="row.sales_quantity.unit !== row.unit">
              К покупке {{ estimateQuantity(row.sales_quantity.value, row.sales_quantity.unit) }}
            </small>
            <NuxtLink :to="supplierLink(row)" class="deliveryLink">
              {{ row.labels.warehouse ? `Доставка · ${row.labels.warehouse}` : 'Доставка и склад' }}
            </NuxtLink>
          </th>
          <td>
            {{ estimatePrice(row.unit_price, 'Уточняется') }}
            <small>{{ estimateVat[row.unit_price.vat] }}</small>
            <small v-if="row.unit_price.basis === 'quoted'">Ответ поставщика</small>
            <small v-else-if="catalogLink(row.unit_price.evidence)">
              <a :href="catalogLink(row.unit_price.evidence)" target="_blank" rel="noopener noreferrer">Источник цены</a>
            </small>
          </td>
          <td>{{ row.line_total ? estimateMoney(row.line_total) : estimateCost(row.cost, '—') }}</td>
        </tr>
        <tr class="lineDetails">
          <td colspan="3">
            <p v-for="reason in row.reasons" :key="reason">{{ estimateReasons[reason] }}</p>
            <PurchaseQuoteEditor
              :label="`Уточнить цену · ${row.labels.product_name || label} · ${row.labels.supplier_name}${row.labels.warehouse ? ` · ${row.labels.warehouse}` : ''}`"
              :unit="itemQuoteUnit(row) || row.sales_quantity.unit" :initial="priceQuote(row.unit_price)"
              :quote-saved="row.quote_saved" :busy="busy"
              @submit="values => emit('quote', variant.id, row, values)" @remove="emit('remove', row.id)"
            />
          </td>
        </tr>
      </template>
    </tbody>
  </table>
</template>

<style scoped>
.estimateLines { width: 100%; border-collapse: collapse; table-layout: fixed; }
.estimateLines :is(th, td) { padding: 6px 0 5px 6px; vertical-align: top; text-align: end; overflow-wrap: anywhere; }
.estimateLines th:first-child { padding-left: 0; width: 47%; text-align: start; }
.estimateLines tbody th { font-weight: 500; }
.estimateLines thead, .lineDetails { border-bottom: 1px solid var(--line); }
.estimateLines td { font-variant-numeric: tabular-nums; }
.estimateLines small { display: block; color: var(--muted); }
.groupTotal { background: var(--bg); }
.groupTotal th { font-weight: 700; }
.deliveryLink { display: inline-block; padding-block: 4px; }
.lineDetails td { padding-left: 0; text-align: start; }
.lineDetails p { margin: 0; color: var(--muted); }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>

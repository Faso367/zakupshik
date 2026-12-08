<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import type { PurchaseVariant } from '../../composables/usePurchaseApi'
import {
  estimateCost, estimateMethods, estimateMoney, estimatePrice, estimateQuantity, estimateVat,
} from '../../composables/usePurchaseEstimateDisplay'
import { catalogDate } from '../../utils/catalogDisplay'
import SupplierContacts from '../catalog/SupplierContacts.vue'
import PurchaseVariantCard from './PurchaseVariantCard.vue'

const props = defineProps<{ variant: PurchaseVariant }>()
const titleId = useId()
const expanded = ref(true)
const supplierLabel = computed(() => {
  const count = new Set(props.variant.shipments.map(shipment => shipment.supplier_id)).size
  const plural = new Intl.PluralRules('ru').select(count)
  return `${count} ${plural === 'one' ? 'поставщик' : plural === 'few' ? 'поставщика' : 'поставщиков'}`
})
</script>

<template>
  <section class="agreed" :aria-labelledby="titleId">
    <h2 :id="titleId">Согласованный вариант</h2>
    <PurchaseVariantCard v-model:expanded="expanded" :label="supplierLabel" :total="variant.total ? estimateMoney(variant.total) : '—'">
      <table class="agreedLines" aria-label="Согласованные цены">
        <thead><tr><th scope="col">Товар</th><th scope="col">За единицу</th><th scope="col">Сумма</th></tr></thead>
        <tbody>
          <tr v-for="row in variant.allocations" :key="row.id">
            <th scope="row">
              {{ row.labels.product_name || 'Товар' }}
              <small>{{ estimateQuantity(row.quantity, row.unit) }} · {{ row.labels.supplier_name }}</small>
              <small v-if="row.sales_quantity.unit !== row.unit">
                {{ estimateQuantity(row.sales_quantity.value, row.sales_quantity.unit) }}
              </small>
            </th>
            <td>{{ estimatePrice(row.unit_price, '—') }}<small>{{ estimateVat[row.unit_price.vat] }}</small></td>
            <td>{{ row.line_total ? estimateMoney(row.line_total) : '—' }}</td>
          </tr>
        </tbody>
      </table>
      <section class="agreedShipments" aria-label="Отгрузки">
        <section v-for="shipment in variant.shipments" :key="shipment.id" class="agreedShipment">
          <div class="shipmentHeading">
            <h3>{{ estimateMethods[shipment.method] }} · {{ shipment.supplier_name }}</h3>
            <strong>{{ estimateCost(shipment.cost, '—') }}</strong>
          </div>
          <p v-if="shipment.warehouse">Склад · {{ shipment.warehouse }}</p>
          <p v-if="shipment.arrives_by">Доставка до {{ catalogDate(shipment.arrives_by) }}</p>
          <SupplierContacts :contacts="shipment.contacts" />
        </section>
      </section>
    </PurchaseVariantCard>
  </section>
</template>

<style scoped>
.agreed { display: grid; gap: 8px; min-width: 0; }
.agreedLines { width: 100%; border-collapse: collapse; table-layout: fixed; }
.agreedLines tr { border-bottom: 1px solid var(--line); }
.agreedLines :is(th, td) { padding: 6px 0 5px 6px; vertical-align: top; text-align: end; overflow-wrap: anywhere; }
.agreedLines th:first-child { padding-left: 0; width: 47%; text-align: start; }
.agreedLines tbody th { font-weight: 500; }
.agreedLines td { font-variant-numeric: tabular-nums; }
.agreedLines small { display: block; color: var(--muted); }
.agreedShipments { display: grid; margin-block-start: 10px; }
.agreedShipment { border-block-start: 1px solid var(--line); padding-block: 8px; overflow-wrap: anywhere; }
.shipmentHeading { display: flex; justify-content: space-between; gap: 8px; }
.shipmentHeading h3 { font-size: 1rem; }
.shipmentHeading strong { text-align: end; }
.agreedShipment p { margin: 4px 0; color: var(--muted); }
</style>

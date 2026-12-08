<script setup lang="ts">
import type { components } from '../../api/generated/schema'
import { catalogDate } from '../../utils/catalogDisplay'
import {
  estimateCost, estimateMethods, estimatePrice, estimateQuantity, estimateReasons, priceQuote,
} from '../../composables/usePurchaseEstimateDisplay'
import SupplierContacts from '../catalog/SupplierContacts.vue'
import PurchaseQuoteEditor, { type QuoteValues } from './PurchaseQuoteEditor.vue'

type Shipment = components['schemas']['PurchaseShipment']
defineProps<{ shipments: readonly Shipment[]; busy: boolean }>()
const emit = defineEmits<{ quote: [shipment: Shipment, values: QuoteValues]; remove: [targetId: string] }>()

function initialQuote(shipment: Shipment): QuoteValues | undefined {
  if (!shipment.quote_saved) return
  return {
    ...(priceQuote(shipment.tariff) ?? { amount: '', vat: 'unknown' }),
    arrivesBy: shipment.arrives_by ?? undefined,
    external: shipment.method === 'external',
    coverageConfirmed: shipment.coverage === 'match',
  }
}
</script>

<template>
  <section class="shipments" aria-label="Отгрузки">
    <section v-for="shipment in shipments" :key="shipment.id" class="shipment" :aria-label="`Отгрузка · ${shipment.supplier_name}`">
      <div class="shipmentHeading">
        <h3>{{ estimateMethods[shipment.method] }} · {{ shipment.supplier_name }}</h3>
        <strong>{{ estimateCost(shipment.cost, estimatePrice(shipment.tariff, 'Стоимость уточняется')) }}</strong>
      </div>
      <p v-if="shipment.warehouse">Склад · {{ shipment.warehouse }}</p>
      <p v-if="shipment.arrives_by">Доставка до {{ catalogDate(shipment.arrives_by) }}</p>
      <p v-if="shipment.method === 'pickup'">Затраты на дорогу и время не включены.</p>
      <p v-if="shipment.free_delivery_applied">Применена бесплатная доставка</p>
      <p v-if="shipment.free_from">Бесплатно от {{ estimateQuantity(shipment.free_from.value, shipment.free_from.unit) }}</p>
      <p v-if="shipment.minimum_order">Минимум для отгрузки · {{ estimateQuantity(shipment.minimum_order.value, shipment.minimum_order.unit) }}</p>
      <p v-if="shipment.tariff.basis === 'quoted'">Ответ поставщика</p>
      <p v-for="reason in shipment.reasons" :key="reason">{{ estimateReasons[reason] }}</p>
      <SupplierContacts :contacts="shipment.contacts" />
      <PurchaseQuoteEditor shipment unit="trip" :label="`Уточнить доставку · ${shipment.supplier_name}${shipment.warehouse ? ` · ${shipment.warehouse}` : ''}`"
        :initial="initialQuote(shipment)" :quote-saved="shipment.quote_saved" :busy="busy"
        @submit="values => emit('quote', shipment, values)" @remove="emit('remove', shipment.id)"
      />
    </section>
  </section>
</template>

<style scoped>
.shipments { display: grid; margin-block-start: 10px; }
.shipment { border-block-start: 1px solid var(--line); padding-block: 8px; overflow-wrap: anywhere; }
.shipmentHeading { display: flex; justify-content: space-between; gap: 8px; }
h3 { font-size: 1rem; }
.shipmentHeading strong { text-align: end; }
.shipment p { margin: 4px 0; color: var(--muted); }
</style>

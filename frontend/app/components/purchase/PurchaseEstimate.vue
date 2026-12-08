<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { components } from '../../api/generated/schema'
import { estimateMoney, estimateQuantity, estimateReasons } from '../../composables/usePurchaseEstimateDisplay'
import { catalogSupplierLink } from '../../utils/catalogRoute'
import SupplierContacts from '../catalog/SupplierContacts.vue'
import PurchaseEstimateLines from './PurchaseEstimateLines.vue'
import PurchaseEstimateShipments from './PurchaseEstimateShipments.vue'
import PurchaseOfferQuoteEditor, { type OfferQuoteValues } from './PurchaseOfferQuoteEditor.vue'
import type { QuoteValues } from './PurchaseQuoteEditor.vue'
import PurchaseVariantCard from './PurchaseVariantCard.vue'

type Schema = components['schemas']
type ItemIssue = Schema['PurchaseItemIssue']
const props = defineProps<{
  calculation: Schema['PurchaseCalculation']
  labels: Readonly<Record<string, string>>
  selectedVariant?: string
  busy: boolean
  stale: boolean
  allowConfirmation?: boolean
}>()
const emit = defineEmits<{
  itemQuote: [variantId: string, allocation: Schema['PurchaseAllocation'], values: QuoteValues]
  shipmentQuote: [variantId: string, shipment: Schema['PurchaseShipment'], values: QuoteValues]
  offerQuote: [targetId: string, values: OfferQuoteValues]
  confirmVariant: [variantId: string, acceptSurplus: boolean]
  removeQuote: [targetId: string]
}>()
const panel = ref<HTMLElement>()
const expanded = ref<string[]>([])
const acceptedSurplus = ref<string[]>([])
const active = computed(() => props.calculation.variants.find(variant => variant.id === props.selectedVariant))
const best = computed(() => props.calculation.variants.find(variant => variant.id === props.calculation.best_variant_id))
const issueGroups = computed(() => {
  const groups = new Map<string, { issue: ItemIssue; reasons: ItemIssue[] }>()
  props.calculation.item_issues.forEach((issue, index) => {
    const key = issue.quote_target_id ?? `${issue.item_id}:${issue.offer_id}:${index}`
    const group = groups.get(key)
    if (group) group.reasons.push(issue)
    else groups.set(key, { issue, reasons: [issue] })
  })
  return groups
})
const savedOffers = computed(() => {
  const offers = new Map<string, Schema['PurchaseAllocation']>()
  for (const variant of props.calculation.variants) {
    for (const allocation of variant.allocations) {
      const target = allocation.offer_quote_target_id
      if (target && !issueGroups.value.has(target) && !offers.has(target)) offers.set(target, allocation)
    }
  }
  return offers
})
const requestedUnits = computed(() => {
  const coverage = props.calculation.variants.flatMap(variant => variant.coverage)
  return new Map([...coverage, ...props.calculation.uncovered_items].map(row => [row.item_id, row.requested.unit]))
})

watch(() => props.calculation.id, () => { acceptedSurplus.value = [] })

watch([() => props.calculation, () => props.selectedVariant], async ([calculation, selected], previous) => {
  const initial = calculation.variants.slice(0, 2).map(variant => variant.id)
  const alive = new Set(calculation.variants.map(variant => variant.id))
  const retained = expanded.value.filter(variant => alive.has(variant))
  expanded.value = active.value ? [active.value.id] : retained.length ? retained : initial
  if (!active.value || !selected || previous?.[1] === selected) return
  await nextTick()
  if (props.calculation === calculation && props.selectedVariant === selected) {
    panel.value?.querySelector<HTMLElement>('[data-return-variant] > summary')?.focus()
  }
}, { immediate: true })

function expand(id: string, open: boolean) {
  expanded.value = open ? [...new Set([...expanded.value, id])] : expanded.value.filter(value => value !== id)
}

function variantLabel(variant: Schema['PurchaseVariant']) {
  const suppliers = new Set(variant.allocations.map(row => row.supplier_id)).size
  const scope = suppliers === 1 ? 'Один поставщик' : suppliers === 2 ? 'Два поставщика' : `Поставщиков · ${suppliers}`
  return variant.surplus.length ? `${scope} · с запасом` : scope
}

function variantTotal(variant: Schema['PurchaseVariant']) {
  if (variant.status === 'complete' && variant.total) return estimateMoney(variant.total)
  return variant.known_total ? `Известно ${estimateMoney(variant.known_total)}` : 'Стоимость уточняется'
}

function offerLabel(row: ItemIssue | Schema['PurchaseAllocation']) {
  return [row.labels?.product_name || props.labels[row.item_id] || 'Товар', row.labels?.supplier_name, row.labels?.warehouse]
    .filter(Boolean).join(' · ')
}

function surplusLabel(variant: Schema['PurchaseVariant']) {
  const quantities = variant.surplus.map(row => {
    const quantity = estimateQuantity(row.surplus.value, row.surplus.unit)
    return variant.surplus.length === 1 ? quantity : `${props.labels[row.item_id] || 'Товар'} ${quantity}`
  })
  return `Подтверждаю запас ${quantities.join(', ')}`
}

function confirmVariant(variant: Schema['PurchaseVariant']) {
  if (!props.allowConfirmation || props.busy || props.stale || variant.status !== 'complete') return
  const acceptSurplus = variant.surplus.length > 0 && acceptedSurplus.value.includes(variant.id)
  if (variant.surplus.length && !acceptSurplus) return
  emit('confirmVariant', variant.id, acceptSurplus)
}
</script>

<template>
  <section ref="panel" class="estimate" aria-labelledby="estimate-title" :aria-busy="busy">
    <h2 id="estimate-title">Варианты закупки</h2>
    <p v-if="stale" role="status">Показана предыдущая смета.</p>
    <p v-else-if="best" role="status" class="estimateVerdict">
      {{ calculation.search_complete ? 'Лучшая полная смета' : 'Лучший из рассчитанных вариантов' }} · {{ variantTotal(best) }}
    </p>
    <p v-else role="status">Пока нет полной сметы для этого заказа.</p>
    <p v-if="!calculation.search_complete">Поиск ограничен. Показаны рассчитанные варианты.</p>
    <p v-if="selectedVariant && !active">Выбранного варианта больше нет в актуальном расчёте.</p>
    <p v-if="calculation.unmatched_quote_target_ids.length">
      Некоторые ответы поставщиков не подходят к текущим условиям заказа. Их нужно уточнить заново.
    </p>
    <PurchaseVariantCard v-for="variant in calculation.variants" :key="variant.id"
      :data-return-variant="active?.id === variant.id ? '' : undefined"
      :label="variantLabel(variant)" :total="variantTotal(variant)" :expanded="expanded.includes(variant.id)"
      @update:expanded="expand(variant.id, $event)"
    >
      <template #status>
        <small v-if="variant.status === 'partial'" class="partial">Неполная смета</small>
      </template>
      <p v-for="row in variant.surplus" :key="row.item_id" class="surplus">
        Запас · {{ labels[row.item_id] }} +{{ estimateQuantity(row.surplus.value, row.surplus.unit) }}
      </p>
      <PurchaseEstimateLines :key="`lines:${calculation.id}`" :order-id="calculation.order_id" :labels="labels"
        :variant="variant" :busy="busy || stale"
        @quote="(variantId, allocation, values) => emit('itemQuote', variantId, allocation, values)" @remove="emit('removeQuote', $event)" />
      <PurchaseEstimateShipments :key="`shipments:${calculation.id}`" :shipments="variant.shipments" :busy="busy || stale"
        @quote="(shipment, values) => emit('shipmentQuote', variant.id, shipment, values)" @remove="emit('removeQuote', $event)" />
      <p v-if="variant.status === 'partial' && variant.lower_total && variant.upper_total">
        Границы расчёта · {{ estimateMoney(variant.lower_total) }} – {{ estimateMoney(variant.upper_total) }}
      </p>
      <p v-else-if="variant.status === 'partial' && variant.lower_total && variant.lower_total.amount !== variant.known_total?.amount">
        Нижняя граница · {{ estimateMoney(variant.lower_total) }}
      </p>
      <p v-else-if="variant.status === 'partial' && variant.upper_total">Верхняя граница · {{ estimateMoney(variant.upper_total) }}</p>
      <div v-if="allowConfirmation && variant.status === 'complete'" class="variantActions">
        <label v-if="variant.surplus.length" class="surplus surplusCheck">
          <input v-model="acceptedSurplus" :value="variant.id" type="checkbox" :disabled="busy || stale">
          <span>{{ surplusLabel(variant) }}</span>
        </label>
        <button type="button" class="gb primary"
          :disabled="busy || stale || (variant.surplus.length > 0 && !acceptedSurplus.includes(variant.id))"
          @click="confirmVariant(variant)">Согласовать вариант</button>
      </div>
    </PurchaseVariantCard>
    <section v-if="issueGroups.size || calculation.uncovered_items.length" class="estimateIssues" aria-labelledby="estimate-issues">
      <h3 id="estimate-issues">Что нужно уточнить</h3>
      <ul class="shortages">
        <li v-for="row in calculation.uncovered_items" :key="row.item_id">
          {{ labels[row.item_id] || 'Товар' }} · нужно {{ estimateQuantity(row.requested.value, row.requested.unit) }},
          удалось подобрать {{ estimateQuantity(row.purchased.value, row.purchased.unit) }}
        </li>
      </ul>
      <article v-for="[key, { issue, reasons }] in issueGroups" :key="key">
        <h4>{{ offerLabel(issue) }}</h4>
        <p v-for="(row, index) in reasons" :key="index">
          {{ estimateReasons[row.reason] }} <span v-if="row.limit">{{ estimateQuantity(row.limit.value, row.limit.unit) }}</span>
        </p>
        <SupplierContacts v-if="issue.supplier_id" :contacts="issue.contacts" />
        <NuxtLink v-if="issue.supplier_id && issue.offer_id" :to="catalogSupplierLink(issue.supplier_id, issue.offer_id, {}, 'delivery')">
          Доставка и склад
        </NuxtLink>
        <PurchaseOfferQuoteEditor v-if="issue.quote_target_id" :key="calculation.id" :requested-unit="requestedUnits.get(issue.item_id)"
          :busy="busy || stale" :quote-saved="issue.quote_saved"
          @submit="values => emit('offerQuote', key, values)" @remove="emit('removeQuote', key)" />
      </article>
    </section>
    <section v-if="savedOffers.size" class="estimateIssues" aria-labelledby="estimate-sale-terms">
      <h3 id="estimate-sale-terms">Условия продажи</h3>
      <article v-for="[target, allocation] in savedOffers" :key="target">
        <h4>{{ offerLabel(allocation) }}</h4>
        <PurchaseOfferQuoteEditor :key="calculation.id" :requested-unit="requestedUnits.get(allocation.item_id)"
          :initial-sale-unit="allocation.sales_quantity.unit"
          :initial-package="allocation.packages.find(pack => pack.unit === allocation.sales_quantity.unit)"
          :busy="busy || stale" quote-saved
          @submit="values => emit('offerQuote', target, values)" @remove="emit('removeQuote', target)" />
      </article>
    </section>
  </section>
</template>

<style scoped>
.estimate { display: grid; gap: 8px; min-width: 0; }
.estimate :is(h2, h3, h4, p) { margin: 0; overflow-wrap: anywhere; }
.estimateVerdict, .surplus { background: var(--soft); border-radius: 8px; padding: 6px 10px; }
.partial { display: block; color: var(--muted); font-weight: normal; }
.estimateIssues { display: grid; gap: 8px; }
.estimateIssues article { padding: 8px 12px; border: 1px solid var(--line); border-radius: 8px; }
.estimateIssues article p { color: var(--muted); }
.shortages { margin: 0; padding-inline-start: 20px; }
.shortages:empty { display: none; }
.variantActions { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; margin-block-start: 12px; }
.surplusCheck { display: inline-flex; align-items: center; gap: 6px; min-height: 40px; }
.surplusCheck input { width: auto; min-height: auto; }
</style>

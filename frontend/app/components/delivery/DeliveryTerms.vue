<script setup lang="ts">
import type { components } from '~/api/generated/schema'
import type { CatalogTerritory } from '~/composables/useCatalog'
import {
  catalogFreeDelivery, catalogLeadTime, catalogMinimum, catalogPrice, catalogSchedule,
  catalogTerritoryLabel, catalogUnknown, deliveryLabels, deliveryMethods,
} from '~/utils/catalogDisplay'
import CatalogEvidence from '~/components/catalog/CatalogEvidence.vue'

type Schema = components['schemas']
const props = withDefaults(defineProps<{
  offer: Schema['OfferResponse']
  assessment?: Schema['AssessmentResponse']
  territories?: readonly CatalogTerritory[]
  mode?: 'compact' | 'full'
}>(), { mode: 'full', territories: () => [] })

const territoryNames = (codes: readonly string[]) =>
  codes.map(code => catalogTerritoryLabel(code, props.territories)).join(', ')

const primary = computed(() => props.offer.delivery)
const alternatives = computed(() => props.offer.delivery_options ?? [])
const rules = computed(() => primary.value ? [primary.value, ...alternatives.value] : alternatives.value)
const zone = computed(() => primary.value ? territoryNames(primary.value.territory_codes) : '')
const confirmed = computed(() => props.assessment?.delivery === 'confirmed'
  || ((!props.assessment || props.assessment.delivery === 'not_requested')
    && !!zone.value && primary.value?.method !== 'pickup' && !!primary.value?.evidence
    && 'observed_at' in primary.value.evidence))
const badge = computed(() => {
  const evaluation = props.assessment?.delivery
  if (primary.value?.method === 'pickup') return 'Самовывоз'
  if (evaluation && evaluation !== 'not_requested') return deliveryLabels[evaluation]
  if (confirmed.value) return deliveryLabels.confirmed
  if (primary.value?.evidence && 'origin' in primary.value.evidence && zone.value) return deliveryLabels.manual
  return deliveryLabels.unknown
})

const brief = computed(() => {
  const rule = primary.value
  if (!rule) return ''
  return [
    zone.value, rule.free_delivery_from && catalogFreeDelivery(rule.free_delivery_from),
    rule.schedule && catalogSchedule(rule.schedule), rule.lead_time && catalogLeadTime(rule.lead_time),
    rule.tariff && catalogPrice(rule.tariff),
  ].filter(Boolean).join(' · ')
})

type Fact = {
  label: string
  value: string
  evidence?: Schema['DeliveryResponse']['evidence']
}

function facts(rule: Schema['DeliveryResponse']): Fact[] {
  const exclusions = [territoryNames(rule.excluded_territory_codes), ...(rule.address_exceptions ?? [])]
    .filter(Boolean).join(', ')
  const rows: Fact[] = [
    { label: 'Куда доставляют', value: territoryNames(rule.territory_codes) || catalogUnknown, evidence: rule.evidence },
    { label: 'Откуда отгружают', value: rule.dispatch_location || catalogUnknown,
      evidence: rule.dispatch_location ? rule.evidence : null },
    { label: 'Способ доставки', value: deliveryMethods[rule.method] },
    { label: 'Стоимость доставки', value: rule.tariff ? catalogPrice(rule.tariff) : catalogUnknown,
      evidence: rule.tariff?.evidence },
    { label: 'Бесплатная доставка', value: rule.free_delivery_from ? catalogFreeDelivery(rule.free_delivery_from) : catalogUnknown,
      evidence: rule.free_delivery_from?.evidence },
    { label: 'Срок доставки', value: (rule.lead_time && catalogLeadTime(rule.lead_time)) || catalogUnknown,
      evidence: rule.lead_time?.evidence },
    { label: 'График доставки', value: (rule.schedule && catalogSchedule(rule.schedule)) || catalogUnknown,
      evidence: rule.schedule?.evidence },
  ]
  if (exclusions) rows.splice(1, 0, { label: 'Исключения', value: exclusions, evidence: rule.evidence })
  if (rule.pickup) {
    rows.push(
      { label: 'Адрес самовывоза', value: rule.pickup.address || catalogUnknown, evidence: rule.pickup.evidence },
      { label: 'Мин. партия для самовывоза', value: catalogMinimum(rule.pickup.minimum_order),
        evidence: rule.pickup.minimum_order?.evidence },
      { label: 'Часы самовывоза', value: rule.pickup.opening_hours || catalogUnknown },
    )
  }
  return rows
}

const pickup = computed(() => {
  if (rules.value.some(rule => rule.method === 'pickup' || rule.pickup) || props.offer.pickup_available === true) return 'Есть'
  return props.offer.pickup_available === false ? 'Нет' : catalogUnknown
})
</script>

<template>
  <template v-if="mode === 'compact'">
    <span class="deliveryTag" :class="{ certain: confirmed }">
      <span class="ic" :class="confirmed ? 'ic-truck' : 'ic-map-pin'" aria-hidden="true" />
      {{ badge }}
    </span>
    <span class="ic ic-chevron-right" aria-hidden="true" />
    <small v-if="brief">{{ brief }}</small>
  </template>
  <div v-else>
    <p>{{ badge }}</p>
    <dl v-if="!primary" class="facts">
      <div><dt>Куда доставляют</dt><dd>{{ catalogUnknown }}</dd></div>
      <div><dt>Самовывоз</dt><dd>{{ pickup }}</dd></div>
    </dl>
    <template v-for="(rule, index) in rules" :key="index">
      <h4 v-if="rule !== primary">
        {{ deliveryMethods[rule.method] }}<template v-if="rule.territory_codes.length"> · {{ territoryNames(rule.territory_codes) }}</template>
      </h4>
      <dl class="facts">
        <div v-for="fact in facts(rule)" :key="fact.label">
          <dt>{{ fact.label }}</dt>
          <dd>{{ fact.value }}<CatalogEvidence :evidence="fact.evidence" /></dd>
        </div>
        <div v-if="rule === primary"><dt>Самовывоз</dt><dd>{{ pickup }}</dd></div>
      </dl>
    </template>
  </div>
</template>

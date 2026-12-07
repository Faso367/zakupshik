<script setup lang="ts">
import type { components } from '~/api/generated/schema'
import CatalogEvidence from './CatalogEvidence.vue'
import { catalogTerritoryLabel } from '~/utils/catalogDisplay'
import { refreshFactLabels, refreshValue } from '~/utils/refreshDisplay'
import type { CatalogTerritory } from '~/composables/useCatalog'

const props = defineProps<{
  disputes: readonly components['schemas']['DisputedFactResponse'][]
  territories: readonly CatalogTerritory[]
}>()

function scopeLabel(scope: string) {
  const territory = props.territories.find(item => item.code === scope)
  return territory ? catalogTerritoryLabel(scope, props.territories) : scope
}
</script>

<template>
  <section v-if="disputes.length">
    <h3>Источники расходятся</h3>
    <dl class="facts">
      <div v-for="fact in disputes" :key="`${fact.kind}:${fact.scope_key}:${fact.delivery_rule_id}`">
        <dt>{{ refreshFactLabels[fact.kind] || fact.kind }}<template v-if="fact.scope_key"> · {{ scopeLabel(fact.scope_key) }}</template></dt>
        <dd v-for="(claim, index) in fact.claims" :key="index">
          {{ refreshValue(claim.value, fact.kind) }}
          <CatalogEvidence :evidence="claim.evidence" />
        </dd>
      </div>
    </dl>
  </section>
</template>

<script setup lang="ts">
import type { CatalogFilters, QuickDelivery } from '~/utils/filters'

defineProps<{ filters: CatalogFilters }>()
const emit = defineEmits<{ toggle: [delivery: QuickDelivery] }>()
const quick = { confirmed: 'Зона подтверждена', pickup: 'Самовывоз' } as const
</script>

<template>
  <div class="quickShips" role="group" aria-label="Быстрые фильтры по доставке">
    <button v-for="(label, value) in quick" :key="value" type="button" class="gb chip"
      :aria-pressed="filters.delivery === value" @click="emit('toggle', value)">
      <span v-if="filters.delivery === value" class="ic ic-check" aria-hidden="true" />
      {{ label }}
    </button>
  </div>
</template>

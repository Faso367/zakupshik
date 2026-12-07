<script setup lang="ts">
import type { components } from '~/api/generated/schema'
import { catalogDate, catalogHost, catalogLink } from '~/utils/catalogDisplay'

const props = defineProps<{ supplier: components['schemas']['SupplierResponse'] }>()
const source = computed(() => catalogLink(props.supplier.source_url))
</script>

<template>
  <span class="originLink">
    <template v-if="source">
      Источник
      <a class="source" :href="source" target="_blank" rel="noopener noreferrer">
        {{ catalogHost(source) }} <span class="ic ic-arrow-up-right" aria-hidden="true" />
      </a>
    </template>
    <template v-else>Источник не указан</template>
  </span>
  <span v-if="supplier.updated_at" class="lastSync">
    Обновлено <time :datetime="supplier.updated_at">{{ catalogDate(supplier.updated_at) }}</time>
  </span>
  <span v-if="supplier.verification === 'unverified'">Не проверен</span>
  <span v-if="supplier.author">Добавил(а) {{ supplier.author.display_name }}</span>
</template>

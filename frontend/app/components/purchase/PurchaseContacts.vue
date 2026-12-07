<script setup lang="ts">
import { computed } from 'vue'
import type { components } from '../../api/generated/schema'
import { catalogLink } from '../../utils/catalogDisplay'

const props = defineProps<{ contacts: readonly components['schemas']['PurchaseContact'][] }>()
const entries = computed(() => props.contacts.map((entry) => {
  const protocol = entry.kind === 'phone' ? 'tel:' : 'mailto:'
  const href = entry.href?.startsWith(protocol) ? catalogLink(entry.href, 'contact') : undefined
  return { ...entry, href }
}))
</script>

<template>
  <ul v-if="entries.length" class="purchaseContacts" aria-label="Контакты поставщика">
    <li v-for="entry in entries" :key="`${entry.kind}:${entry.value}`">
      <a v-if="entry.href" :href="entry.href">{{ entry.value }}</a>
      <span v-else>{{ entry.value }}</span>
    </li>
  </ul>
  <p v-else class="purchaseContacts">Телефон и почта не указаны.</p>
</template>

<style scoped>
.purchaseContacts {
  margin: 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  list-style: none;
  overflow-wrap: anywhere;
}
</style>

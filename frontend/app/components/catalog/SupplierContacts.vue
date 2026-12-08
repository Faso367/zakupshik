<script setup lang="ts">
import { computed } from 'vue'
import type { components } from '../../api/generated/schema'
import { catalogLink } from '../../utils/catalogDisplay'

type Contact = Pick<components['schemas']['ContactResponse'], 'kind' | 'value'> & { href?: string | null }
const props = defineProps<{ contacts?: readonly Contact[]; contact?: Contact | null; sourceUrl?: string | null; compact?: boolean }>()

const entries = computed(() => {
  const available = props.contacts?.length ? props.contacts : props.contact ? [props.contact] : []
  const direct = available.filter(entry => entry.kind === 'phone' || entry.kind === 'email')
  const visible = props.compact
    ? ['phone', 'email'].flatMap(kind => direct.filter(entry => entry.kind === kind).slice(0, 1))
    : direct
  return visible.map(entry => {
    const protocol = entry.kind === 'phone' ? 'tel:' : 'mailto:'
    const href = entry.href?.startsWith(protocol) ? catalogLink(entry.href, 'contact') : undefined
    return { ...entry, href }
  })
})
const alternative = computed(() => props.contact && !['email', 'phone'].includes(props.contact.kind) ? props.contact : null)
const website = computed(() => catalogLink(alternative.value?.href))
const offerSource = computed(() => catalogLink(props.sourceUrl))
</script>

<template>
  <div class="supplierContacts" :class="{ compact }">
    <ul v-if="entries.length" aria-label="Контакты поставщика">
      <li v-for="entry in entries" :key="`${entry.kind}:${entry.value}`">
        <a v-if="entry.href" :href="entry.href">{{ entry.value }}</a>
        <span v-else>{{ entry.value }}</span>
      </li>
    </ul>
    <span v-else>Телефон и почта не указаны.</span>
    <a v-if="website" :href="website" target="_blank" rel="noopener noreferrer">
      {{ alternative?.kind === 'form' ? 'Форма связи' : 'Сайт поставщика' }}
    </a>
    <span v-else-if="alternative">{{ alternative.value }}</span>
    <a v-else-if="!entries.length && offerSource" :href="offerSource" target="_blank" rel="noopener noreferrer">
      Страница в источнике
    </a>
  </div>
</template>

<style scoped>
.supplierContacts, .supplierContacts ul {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.supplierContacts ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.supplierContacts a {
  color: var(--accent);
  text-decoration: underline;
  text-underline-offset: 0.16em;
}
.compact {
  font-size: 0.875rem;
}
</style>

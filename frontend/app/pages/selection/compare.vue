<script setup lang="ts">
import CompareTable from '~/components/selection/CompareTable.vue'
import { useCatalog, useCatalogRead } from '~/composables/useCatalog'
import { useFilters } from '~/composables/useFilters'

definePageMeta({ middleware: 'auth' })
useHead({ title: 'Сравнение поставщиков · Маршрут закупок' })

const route = useRoute()
const session = useSession()
const catalog = useCatalog()
const { compareTo, apiQuery } = useFilters('selection')
const back = computed(() => ({ path: '/selection', query: compareTo.value.query }))

const { data, error, pending, reload } = useCatalogRead(
  () => session.isAuthenticated.value && !session.changing.value ? JSON.stringify([session.generation.value, apiQuery.value]) : undefined,
  signal => catalog.compare(apiQuery.value, signal),
)

const { data: dictionaries } = useCatalogRead(() => 'compare-dictionaries', async signal => {
  const [categories, territories] = await Promise.allSettled([catalog.categories(signal), catalog.territories(signal)])
  return {
    categories: categories.status === 'fulfilled' ? categories.value : [],
    territories: territories.status === 'fulfilled' ? territories.value : [],
  }
})

watch([data, () => route.hash], () => {
  if (!data.value || !route.hash) return
  const origin = document.getElementById(route.hash.slice(1))
  origin?.focus({ preventScroll: true })
  origin?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}, { flush: 'post' })

watch(() => error.value?.status, (status) => {
  if (status === 401) session.expireSession(session.generation.value)
})
</script>

<template>
  <div class="inside">
    <NuxtLink :to="back" class="gb textBtn">
      <span class="ic ic-arrow-left" aria-hidden="true" /> В подборку
    </NuxtLink>
    <h1>Сравнение поставщиков</h1>
    <p v-if="pending" role="status">Загружаем сравнение…</p>
    <div :aria-busy="pending">
      <div v-if="error" class="zero">
        <p role="alert">{{ error.message }}</p>
        <button type="button" class="gb soft" @click="reload">Повторить загрузку сравнения</button>
      </div>
      <template v-else-if="data">
        <p>Компаний по условиям: {{ data.filtered_companies }}</p>
        <CompareTable v-if="data.can_compare" :groups="data.groups" :query="route.query"
          :territories="dictionaries?.territories ?? []" :categories="dictionaries?.categories ?? []" />
        <div v-else class="zero">
          <h2>Сравнение недоступно</h2>
          <p>Для сравнения нужны предложения минимум двух компаний. Измените фильтры в подборке или добавьте предложения.</p>
        </div>
      </template>
    </div>
  </div>
</template>

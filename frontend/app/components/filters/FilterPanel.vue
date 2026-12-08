<script setup lang="ts">
import type { CatalogCategory, CatalogTerritory } from '~/composables/useCatalog'
import {
  deliveryOptions, documentOptions, minimumUnits, normalizeFilters, statusOptions,
  type CatalogFilters, type FilterScope,
} from '~/utils/filters'

const props = withDefaults(defineProps<{
  modelValue: CatalogFilters
  scope: FilterScope
  categories?: readonly CatalogCategory[]
  territories: readonly CatalogTerritory[]
  expanded?: boolean
  showContactStatus?: boolean
  id?: string
}>(), { categories: () => [], expanded: false, showContactStatus: false, id: 'route-filters' })
const emit = defineEmits<{ 'update:modelValue': [filters: CatalogFilters]; close: [] }>()

const draft = ref<CatalogFilters>({})
const deliveryField = ref<HTMLSelectElement>()
const title = computed(() => props.scope === 'selection' ? 'Фильтры подборки' : 'Фильтры поставщиков')
const areaOptions = computed(() => props.territories.filter(item => item.kind !== 'city'))
const unavailableArea = computed(() => draft.value.work_area_code
  && !areaOptions.value.some(item => item.code === draft.value.work_area_code))
const workArea = computed({
  get: () => draft.value.work_area_code ?? (draft.value.work_area_known ? ':known'
    : draft.value.work_area_known === false ? ':unknown' : ''),
  set(value: string) {
    draft.value.work_area_code = value && !value.startsWith(':') ? value : undefined
    draft.value.work_area_known = value === ':known' ? true : value === ':unknown' ? false : undefined
  },
})

watch(() => JSON.stringify(props.modelValue), () => { draft.value = { ...props.modelValue } }, { immediate: true })
watch(() => draft.value.delivery, delivery => {
  if (delivery === 'pickup') draft.value.max_free_delivery = undefined
})
watch(() => props.expanded, (open) => {
  if (open) deliveryField.value?.focus()
}, { flush: 'post', immediate: true })

function apply() {
  const applied = normalizeFilters(draft.value)
  draft.value = applied
  emit('update:modelValue', applied)
  emit('close')
}

function reset() {
  draft.value = {}
  emit('update:modelValue', {})
  emit('close')
}
</script>

<template>
  <aside :id="id" class="filterRail" :aria-label="title" :hidden="!expanded" @keydown.esc.stop.prevent="emit('close')">
    <form class="facets" @submit.prevent="apply">
      <header>
        <h3>{{ title }}</h3>
        <button type="button" class="gb close" aria-label="Свернуть фильтры" @click="emit('close')">
          <span class="ic ic-x" aria-hidden="true" />
        </button>
      </header>
      <div class="facetGrid">
        <label v-if="scope === 'selection'" class="field">
          <span :id="`${id}-category_id`">Категория товара</span>
          <select v-model="draft.category_id" name="category_id" :aria-labelledby="`${id}-category_id`">
            <option :value="undefined">Все категории</option>
            <option v-if="draft.category_id && !categories.some(item => item.id === draft.category_id)" :value="draft.category_id">
              Выбранная категория
            </option>
            <option v-for="category in categories" :key="category.id" :value="category.id">{{ category.name }}</option>
          </select>
        </label>
        <div class="shipFilter">
          <label class="field">
            <span :id="`${id}-delivery`">Условия доставки</span>
            <select ref="deliveryField" v-model="draft.delivery" name="delivery" :aria-labelledby="`${id}-delivery`">
              <option :value="undefined">Любые условия</option>
              <option v-for="(label, value) in deliveryOptions" :key="value" :value="value">{{ label }}</option>
            </select>
          </label>
          <label class="field">
            <span>Порог бесплатной доставки до, ₽</span>
            <input :disabled="draft.delivery === 'pickup'" :value="draft.max_free_delivery ?? ''"
              @input="draft.max_free_delivery = ($event.target as HTMLInputElement).value" name="max_free_delivery" type="number" step="any" min="0" placeholder="Без ограничения">
          </label>
        </div>
        <label class="field">
          <span :id="`${id}-work_area_code`">Регион работы</span>
          <select v-model="workArea" name="work_area_code" :aria-labelledby="`${id}-work_area_code`">
            <option value="">Любой регион</option>
            <option v-for="area in areaOptions" :key="area.code" :value="area.code">{{ area.name }}</option>
            <option v-if="unavailableArea" :value="draft.work_area_code">{{ draft.work_area_code }}</option>
            <option value=":known">Регион указан</option>
            <option value=":unknown">Регион не подтверждён</option>
          </select>
        </label>
        <fieldset class="multi">
          <legend>Минимальный объём заказа</legend>
          <div>
            <input :value="draft.max_minimum ?? ''"
              @input="draft.max_minimum = ($event.target as HTMLInputElement).value" name="max_minimum" type="number" min="0" step="any"
              placeholder="Не больше" aria-label="Максимально допустимый минимум заказа">
            <select :value="draft.minimum_unit ?? 'kg'" name="minimum_unit" aria-label="Единица минимального заказа"
              @change="draft.minimum_unit = ($event.target as HTMLSelectElement).value as keyof typeof minimumUnits">
              <option v-for="(label, value) in minimumUnits" :key="value" :value="value">{{ label }}</option>
            </select>
          </div>
        </fieldset>
        <fieldset class="multi">
          <legend>Примерная цена</legend>
          <div>
            <select v-model="draft.price_known" name="price_known" aria-label="Наличие опубликованной цены">
              <option :value="undefined">Любая цена</option>
              <option :value="true">Опубликована</option>
              <option :value="false">Не указана числом</option>
            </select>
            <input :value="draft.max_price ?? ''"
              @input="draft.max_price = ($event.target as HTMLInputElement).value" name="max_price" type="number" min="0" step="any" placeholder="До, ₽/кг"
              aria-label="Максимальная цена в рублях за килограмм">
          </div>
        </fieldset>
        <label class="field">
          <span :id="`${id}-documents`">Документы или сертификаты</span>
          <select v-model="draft.documents" name="documents" :aria-labelledby="`${id}-documents`">
            <option :value="undefined">Любые сведения</option>
            <option v-for="(label, value) in documentOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="field">
          <span :id="`${id}-has_comments`">Комментарии и заметки</span>
          <select v-model="draft.has_comments" name="has_comments" :aria-labelledby="`${id}-has_comments`">
            <option :value="undefined">Все поставщики</option>
            <option :value="true">Есть заметки</option>
            <option :value="false">Без заметок</option>
          </select>
        </label>
        <label v-if="showContactStatus" class="field">
          <span :id="`${id}-contact_status`">Статус общения</span>
          <select v-model="draft.contact_status" name="contact_status" :aria-labelledby="`${id}-contact_status`">
            <option :value="undefined">Любой статус</option>
            <option v-for="(label, value) in statusOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
      </div>
      <footer>
        <button type="button" class="gb textBtn" @click="reset">Сбросить</button>
        <button type="submit" class="gb primary">Применить фильтры</button>
      </footer>
    </form>
  </aside>
</template>

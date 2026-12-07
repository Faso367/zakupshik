<script setup lang="ts">
import type { LocationQuery } from 'vue-router'
import { useCatalog, type CatalogCategory, type CatalogTerritory } from '~/composables/useCatalog'
import { quantityUnits } from '~/utils/catalogDisplay'
import { catalogQueryValue, type CatalogSearchInput, type QuantityUnit } from '~/utils/catalogRoute'

const props = defineProps<{
  categories: readonly CatalogCategory[]
  territories: readonly CatalogTerritory[]
  query: LocationQuery
  disabled: boolean
}>()
const emit = defineEmits<{ search: [values: CatalogSearchInput] }>()
const catalog = useCatalog()
const categoryId = ref('')
const territory = ref('any')
const quantity = ref('')
const unit = ref<QuantityUnit>('kg')
const quantityOpen = ref(false)
const quantityError = ref('')
const categoryTerm = ref('')
const categoryHint = ref('')
const categoryBusy = ref(false)
let lookup: AbortController | undefined

watch([
  () => props.query.category_id,
  () => props.query.territory_code,
  () => props.query.quantity,
  () => props.query.quantity_unit,
], () => {
  const { query } = props
  categoryId.value = catalogQueryValue(query, 'category_id') ?? ''
  territory.value = catalogQueryValue(query, 'territory_code') ?? 'any'
  quantity.value = catalogQueryValue(query, 'quantity') ?? ''
  const requestedUnit = catalogQueryValue(query, 'quantity_unit') as QuantityUnit | undefined
  unit.value = requestedUnit && Object.hasOwn(quantityUnits, requestedUnit) ? requestedUnit : 'kg'
  if (quantity.value) quantityOpen.value = true
  quantityError.value = ''
}, { immediate: true })

const regions = computed(() => props.territories.filter(item => item.kind === 'region'))
const ungrouped = computed(() => props.territories.filter(item =>
  item.kind !== 'region' && !regions.value.some(region => region.code === item.parent_code)))
const cities = (region: string) => props.territories.filter(item => item.kind === 'city' && item.parent_code === region)

async function resolveCategory() {
  const name = categoryTerm.value.trim()
  lookup?.abort()
  categoryHint.value = ''
  if (!name) {
    categoryBusy.value = false
    return
  }
  const request = new AbortController()
  lookup = request
  categoryBusy.value = true
  try {
    const [match] = await catalog.categories(request.signal, name)
    if (request.signal.aborted) return
    if (match) {
      categoryId.value = match.id
      categoryHint.value = `Выбрана категория «${match.name}».`
    } else {
      categoryHint.value = 'Категория не найдена. Проверьте название.'
    }
  } catch {
    if (!request.signal.aborted) categoryHint.value = 'Не удалось найти категорию. Повторите поиск.'
  } finally {
    if (!request.signal.aborted) categoryBusy.value = false
  }
}

function cancelLookup() {
  lookup?.abort()
  categoryBusy.value = false
  categoryHint.value = ''
}

async function submit() {
  const amount = quantity.value.trim()
  quantityError.value = amount && !(Number(amount) > 0) ? 'Введите количество больше нуля.' : ''
  if (quantityError.value) {
    quantityOpen.value = true
    await nextTick()
    document.getElementById('catalog-quantity')?.focus()
    return
  }
  emit('search', { categoryId: categoryId.value, territory: territory.value, quantity: amount || undefined, unit: amount ? unit.value : undefined })
}

onScopeDispose(() => lookup?.abort())
</script>

<template>
  <form class="compactSearch" @submit.prevent="submit">
    <label class="field">
      <span id="catalog-category-label"><span class="ic ic-layers" aria-hidden="true" /> Категория товара</span>
      <select v-model="categoryId" aria-labelledby="catalog-category-label" name="category_id" required :disabled="disabled" @change="cancelLookup">
        <option value="" disabled>Выберите категорию</option>
        <option v-if="categoryId && !categories.some(item => item.id === categoryId)" :value="categoryId">
          Категория недоступна
        </option>
        <option v-for="category in categories" :key="category.id" :value="category.id">
          {{ category.name }}<template v-if="category.author"> · {{ category.author.display_name }}</template>
        </option>
      </select>
    </label>
    <label class="field location">
      <span id="catalog-territory-label"><span class="ic ic-map-pin" aria-hidden="true" /> Город или регион доставки</span>
      <select v-model="territory" aria-labelledby="catalog-territory-label" name="territory_code" :disabled="disabled">
        <option value="any">Любая территория</option>
        <option v-if="territory !== 'any' && !territories.some(item => item.code === territory)" :value="territory">
          {{ territory }}
        </option>
        <option v-for="place in ungrouped" :key="place.code" :value="place.code">{{ place.name }}</option>
        <optgroup v-for="region in regions" :key="region.code" :label="region.name">
          <option :value="region.code">{{ region.name }}</option>
          <option v-for="city in cities(region.code)" :key="city.code" :value="city.code">{{ city.name }}</option>
        </optgroup>
      </select>
    </label>
    <button class="gb primary" type="submit" :disabled="disabled || categoryBusy">
      Найти <span class="ic ic-arrow-right" aria-hidden="true" />
    </button>
    <div class="searchOptions">
      <details :open="quantityOpen" @toggle="quantityOpen = ($event.target as HTMLDetailsElement).open">
        <summary>Уточнить объём закупки</summary>
        <div class="quantityFields">
          <label class="field">
            <span>Количество</span>
            <input id="catalog-quantity" :value="quantity" name="quantity" type="number" step="any"
              :aria-invalid="quantityError ? true : undefined" :aria-describedby="quantityError ? 'catalog-quantity-error' : undefined"
              @input="quantity = ($event.target as HTMLInputElement).value; quantityError = ''">
          </label>
          <label class="field">
            <span id="catalog-quantity-unit-label">Единица</span>
            <select v-model="unit" aria-labelledby="catalog-quantity-unit-label" name="quantity_unit">
              <option v-for="(label, value) in quantityUnits" :key="value" :value="value">{{ label }}</option>
            </select>
          </label>
        </div>
        <p v-if="quantityError" id="catalog-quantity-error" role="alert">{{ quantityError }}</p>
      </details>
      <details>
        <summary>Поиск категории по названию</summary>
        <label class="field">
          <span>Название или синоним</span>
          <input v-model="categoryTerm" maxlength="80" @input="cancelLookup" @keydown.enter.prevent="resolveCategory">
        </label>
        <button type="button" class="gb soft" :disabled="disabled || categoryBusy || !categoryTerm.trim()" @click="resolveCategory">
          Найти категорию
        </button>
        <p role="status">{{ categoryHint }}</p>
      </details>
    </div>
  </form>
</template>

<style scoped>
.searchOptions {
  grid-column: 1 / -1;
  display: flex;
  flex-wrap: wrap;
  gap: 0.6em 1.5em;
}

.searchOptions details > summary {
  cursor: pointer;
  width: fit-content;
}

.searchOptions details[open] > summary {
  margin-bottom: 0.5em;
}

.quantityFields {
  display: grid;
  grid-template-columns: minmax(0, 10em) minmax(0, 7em);
  gap: 0.5em;
}
</style>

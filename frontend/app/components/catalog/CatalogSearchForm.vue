<script setup lang="ts">
import PurchaseLookupField from '~/components/purchase/PurchaseLookupField.vue'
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
const pickedCategory = shallowRef<CatalogCategory>()
const routeCategoryId = computed(() => catalogQueryValue(props.query, 'category_id'))
const categoryId = computed(() => pickedCategory.value?.id ?? routeCategoryId.value ?? '')
const territory = ref('any')
const quantity = ref('')
const unit = ref<QuantityUnit>('kg')
const draftName = ref<string | null>(null)
const categoryError = ref('')
const selected = computed(() => pickedCategory.value ?? props.categories.find(row => row.id === routeCategoryId.value))
const categoryText = computed(() => draftName.value ?? selected.value?.name ?? (categoryId.value ? 'Категория недоступна' : ''))
let submitted: CatalogSearchInput | undefined
let categoryRequest: AbortController | undefined
let quantityTimer: ReturnType<typeof setTimeout> | undefined

function editName(name: string | null) {
  categoryRequest?.abort()
  draftName.value = name
  categoryError.value = ''
}

function chooseCategory(category: CatalogCategory) {
  pickedCategory.value = category
  editName(null)
  applySearch()
}

watch([
  routeCategoryId,
  () => catalogQueryValue(props.query, 'territory_code') ?? 'any',
  () => catalogQueryValue(props.query, 'quantity'),
  () => catalogQueryValue(props.query, 'quantity_unit') as QuantityUnit | undefined,
], ([category, region, amount, requestedUnit]) => {
  // A route change from this form may arrive after the buyer has started the next edit.
  if (submitted && submitted.categoryId === category && submitted.territory === region
    && submitted.quantity === amount && submitted.unit === requestedUnit) {
    submitted = undefined
    return
  }
  submitted = undefined
  clearTimeout(quantityTimer)
  if (pickedCategory.value?.id !== category) pickedCategory.value = undefined
  editName(null)
  territory.value = region
  quantity.value = amount ?? ''
  unit.value = requestedUnit && Object.hasOwn(quantityUnits, requestedUnit) ? requestedUnit : 'kg'
}, { immediate: true })

function editQuantity(event: Event) {
  const field = event.target as HTMLInputElement
  clearTimeout(quantityTimer)
  if (field.validity.badInput) {
    quantity.value = catalogQueryValue(props.query, 'quantity') ?? ''
    return
  }
  if (field.valueAsNumber < 0) field.value = '0'
  quantity.value = field.value
  if (field.validity.valid) quantityTimer = setTimeout(applySearch, 300)
}

const regions = computed(() => props.territories.filter(item => item.kind === 'region'))
const ungrouped = computed(() => props.territories.filter(item =>
  item.kind !== 'region' && !regions.value.some(region => region.code === item.parent_code)))
const cities = (region: string) => props.territories.filter(item => item.kind === 'city' && item.parent_code === region)

async function matchingCategories(text: string, signal: AbortSignal) {
  const name = text.trim().toLocaleLowerCase('ru')
  const matches = props.categories.filter(category => category.name.toLocaleLowerCase('ru').includes(name))
  if (!name || matches.some(category => category.name.toLocaleLowerCase('ru') === name)) return matches
  const exact = await catalog.categories(signal, name)
  return [...exact, ...matches.filter(category => !exact.some(row => row.id === category.id))]
}

async function suggestions(text: string, signal: AbortSignal) {
  const matches = await matchingCategories(text, signal)
  return matches.map(category => ({
    key: category.id, value: category,
    label: category.author ? `${category.name} · ${category.author.display_name}` : category.name,
  }))
}

async function confirmCategory(event: KeyboardEvent) {
  if (event.defaultPrevented || event.isComposing || draftName.value === null) return
  event.preventDefault()
  const term = draftName.value.trim()
  if (!term) {
    editName(null)
    return
  }
  categoryRequest?.abort()
  const request = new AbortController()
  categoryRequest = request
  try {
    const matches = await matchingCategories(term, request.signal)
    if (request.signal.aborted) return
    const match = matches.find(row => row.name.toLocaleLowerCase('ru') === term.toLocaleLowerCase('ru'))
      ?? (matches.length === 1 ? matches[0] : undefined)
    if (match) chooseCategory(match)
    else categoryError.value = matches.length ? 'Выберите категорию из списка.' : 'Категория не найдена. Проверьте название.'
  } catch {
    if (!request.signal.aborted) categoryError.value = 'Не удалось найти категорию. Повторите поиск.'
  }
}

function applySearch() {
  clearTimeout(quantityTimer)
  if (props.disabled || !categoryId.value) return
  const amount = quantity.value.trim()
  submitted = { categoryId: categoryId.value, territory: territory.value, quantity: amount || undefined, unit: amount ? unit.value : undefined }
  emit('search', submitted)
}

onScopeDispose(() => {
  clearTimeout(quantityTimer)
  categoryRequest?.abort()
})
</script>

<template>
  <form class="compactSearch" role="search" aria-label="Быстрый поиск" @submit.prevent>
    <h2>Быстрый поиск</h2>
    <PurchaseLookupField id="catalog-category" class="categoryLookup" label="Категория товара"
      :text="categoryText" :search-text="draftName ?? ''" :selected-key="categoryId" :disabled="disabled"
      :search="suggestions" allow-empty-query placeholder="Выберите или введите категорию" :error="categoryError"
      @edit="editName" @choose="chooseCategory" @cancel="editName(null)"
      @keydown.enter="confirmCategory" @focusout="editName(null)">
      <template #label><span class="ic ic-layers" aria-hidden="true" /> Категория товара</template>
    </PurchaseLookupField>
    <label class="field location">
      <span id="catalog-territory-label"><span class="ic ic-map-pin" aria-hidden="true" /> Город или регион доставки</span>
      <select v-model="territory" aria-labelledby="catalog-territory-label" name="territory_code" :disabled="disabled" @change="applySearch">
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
    <div class="quantityFields">
      <label class="field">
        <span>Количество</span>
        <input id="catalog-quantity" :value="quantity" name="quantity" type="number" min="0" step="any" :disabled="disabled"
          @input="editQuantity">
      </label>
      <label class="field">
        <span id="catalog-unit-label">Единица</span>
        <select v-model="unit" aria-labelledby="catalog-unit-label" name="quantity_unit" :disabled="disabled" @change="applySearch">
          <option v-for="(label, value) in quantityUnits" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
    </div>
  </form>
</template>

<style scoped>
.compactSearch {
  max-width: 1120px;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1.28fr) minmax(0, .92fr);
  gap: 10px 14px;
}
.compactSearch h2 { grid-column: 1 / -1; margin: 0; font-size: 18px; letter-spacing: -.02em; }
.categoryLookup { position: relative; }
.categoryLookup :deep(input) { padding-inline-end: 32px; border-radius: 11px; }
.categoryLookup::after {
  content: '';
  position: absolute;
  top: 40px;
  right: 14px;
  width: 7px;
  height: 7px;
  border: solid var(--muted);
  border-width: 0 1.5px 1.5px 0;
  transform: rotate(45deg);
  pointer-events: none;
}
.quantityFields { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr); gap: 6px; }
@container (max-width: 850px) {
  .compactSearch { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .quantityFields { grid-column: 1 / -1; }
}
@container (max-width: 520px) {
  .compactSearch { grid-template-columns: minmax(0, 1fr); }
}
</style>

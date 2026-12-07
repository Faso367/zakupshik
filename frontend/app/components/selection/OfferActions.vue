<script setup lang="ts">
import { computed, shallowRef } from 'vue'
import { useRoute } from '#app'
import { selectionErrorMessage, useSelection, type ContactStatus } from '../../composables/useSelection'
import { useSession } from '../../composables/useSession'

const props = defineProps<{
  offerId: string
  supplierProductId: string
  companyName: string
  productName: string
  warehouse?: string | null
  selected?: boolean | null
  contactStatus?: ContactStatus | null
}>()

const statuses = {
  not_contacted: { label: 'Не связывались', stage: 'new' },
  in_contact: { label: 'На связи', stage: 'contacted' },
  no_response: { label: 'Нет ответа', stage: 'noReply' },
  ready: { label: 'Готовы к поставке', stage: 'ready' },
  declined: { label: 'Отказ', stage: 'declined' },
} satisfies Record<ContactStatus, { label: string; stage: string }>

type Action = { kind: 'offer'; selected: boolean } | { kind: 'status'; status: ContactStatus }
const route = useRoute()
const session = useSession()
const selection = useSelection()
const failure = shallowRef<{ action: Action; error: unknown; generation: number }>()
const currentFailure = computed(() => failure.value?.generation === session.generation.value ? failure.value : undefined)
const busy = shallowRef(false)
const selected = computed(() => selection.isSelected(props.offerId, props.selected))
const status = computed(() => selection.contactStatusFor(props.supplierProductId, props.contactStatus))
const offerPending = computed(() => session.changing.value || selection.isOfferPending(props.offerId))
const statusPending = computed(() => session.changing.value || selection.isStatusPending(props.supplierProductId))
const offerHint = computed(() => selected.value ? 'Убрать из подборки' : 'Добавить в подборку')
const productLabel = computed(() => [props.companyName, props.productName].join(', '))
const offerLabel = computed(() => props.warehouse ? `${productLabel.value}, склад ${props.warehouse}` : productLabel.value)

async function run(action: Action, retry = false) {
  if (busy.value || (action.kind === 'offer' ? offerPending.value : statusPending.value)) return
  const previous = currentFailure.value
  const initialBuyer = session.buyer.value?.id
  const offerId = props.offerId
  const productId = props.supplierProductId
  let generation = session.generation.value
  busy.value = true
  failure.value = undefined
  try {
    const priorError = previous?.error
    if (retry && typeof priorError === 'object' && priorError !== null
      && 'code' in priorError && priorError.code === 'invalid_csrf') {
      await session.refreshSession()
      if (session.buyer.value?.id !== initialBuyer) return
    }
    if (!await session.requireBuyer(route.fullPath)) return
    if (props.offerId !== offerId || props.supplierProductId !== productId
      || initialBuyer && session.buyer.value?.id !== initialBuyer) return
    generation = session.generation.value
    if (action.kind === 'offer') {
      await selection.setSelected(offerId, action.selected)
    } else {
      await selection.setContactStatus(productId, action.status)
    }
  } catch (error) {
    if (session.isCurrent(generation) && props.offerId === offerId && props.supplierProductId === productId) {
      failure.value = { action, error, generation }
    }
  } finally {
    busy.value = false
  }
}

function changeStatus(event: Event) {
  const select = event.target as HTMLSelectElement
  const value = select.value as ContactStatus
  select.value = status.value ?? 'not_contacted'
  if (value !== status.value && Object.hasOwn(statuses, value)) void run({ kind: 'status', status: value })
}
</script>

<template>
  <label v-if="status" class="contactField">
    <span>Статус общения</span>
    <select
      :aria-label="`Статус общения: ${productLabel}`"
      :value="status"
      :data-stage="statuses[status].stage"
      :disabled="statusPending"
      @change="changeStatus"
    >
      <option v-for="(info, key) in statuses" :key="key" :value="key">{{ info.label }}</option>
    </select>
  </label>
  <button
    type="button"
    class="gb pick"
    :class="{ chosen: selected }"
    :aria-label="`${offerHint}: ${offerLabel}`"
    :aria-pressed="selected"
    :aria-disabled="offerPending"
    :data-help="offerHint"
    @click="run({ kind: 'offer', selected: !selected })"
  >
    <span class="ic" :class="selected ? 'ic-check' : 'ic-plus'" aria-hidden="true" />
  </button>
  <div v-if="currentFailure" class="offerActionFailure">
    <span role="alert">{{ selectionErrorMessage(currentFailure.error, 'Не удалось сохранить изменение.') }}</span>
    <button type="button" class="gb textBtn" :aria-label="`Повторить: ${offerLabel}`"
      @click="run(currentFailure.action, true)">Повторить</button>
  </div>
</template>

<style scoped>
:global(.rowActions:has(> .offerActionFailure)) {
  flex-wrap: wrap;
}

.offerActionFailure {
  flex: 0 0 100%;
  font-size: 0.875rem;
}
</style>

<script setup lang="ts">
import { computed } from 'vue'
import { useRefresh, type CompletedRefresh, type RefreshSummary } from '../../composables/useRefresh'
import { useSession } from '../../composables/useSession'
import { refreshDate, refreshStatusLabels } from '../../utils/refreshDisplay'
import RefreshResults from './RefreshResults.vue'

const props = defineProps<{
  supplierId: string
  refreshAvailable: boolean
  lastRefresh?: RefreshSummary | null
  offerLabels?: Readonly<Record<string, string>>
}>()
const emit = defineEmits<{ completed: [job: CompletedRefresh] }>()

const { job, phase, busy, error, sourceAvailable, retrySeconds, canStart, canRetryRead, start, retryRead } = useRefresh({
  supplierId: () => props.supplierId,
  refreshAvailable: () => props.refreshAvailable,
  lastRefresh: () => props.lastRefresh,
  session: useSession(),
  onCompleted: (result) => emit('completed', result),
})

const status = computed(() => {
  if (error.value) return error.value
  if (phase.value === 'starting') return 'Запускаем проверку…'
  if (job.value) return refreshStatusLabels[job.value.status]
  if (busy.value) return 'Загружаем состояние проверки…'
  if (!sourceAvailable.value) return 'Нет подключённого источника.'
  return ''
})
</script>

<template>
  <section class="refresh-panel" aria-label="Обновление карточки">
    <button v-if="sourceAvailable" type="button" class="gb soft" :aria-disabled="!canStart" @click="start">
      Обновить карточку
    </button>
    <p class="refresh-status" role="status">{{ status }}</p>
    <p v-if="job?.finished_at">
      Попытка завершена <time :datetime="job.finished_at">{{ refreshDate(job.finished_at) }}</time>
    </p>
    <p v-if="retrySeconds">Повторная проверка доступна через {{ retrySeconds }} сек.</p>
    <button v-if="canRetryRead" type="button" class="gb soft" @click="retryRead">
      Повторить чтение результата
    </button>
    <div :aria-busy="busy">
      <RefreshResults v-if="job" :key="job.id" :job="job" :offer-labels="offerLabels" />
    </div>
  </section>
</template>

<style scoped>
.refresh-panel {
  min-inline-size: 0;
}

.refresh-status {
  margin-block: .5rem;
}

.refresh-status:empty {
  margin: 0;
}

.refresh-panel button[aria-disabled='true'] {
  cursor: default;
  opacity: .7;
}
</style>

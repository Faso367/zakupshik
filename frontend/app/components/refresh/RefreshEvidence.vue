<script setup lang="ts">
import { computed } from 'vue'
import type { components } from '../../api/generated/schema'
import { catalogLink } from '../../utils/catalogDisplay'
import { refreshDate } from '../../utils/refreshDisplay'

const props = defineProps<{
  evidence: components['schemas']['Evidence']
  pageUrl?: string
  confirmedAt?: string | null
}>()
const showUrl = computed(() => props.evidence.url !== props.pageUrl)
const showDate = computed(() => !props.confirmedAt
  || Date.parse(props.evidence.observed_at) !== Date.parse(props.confirmedAt))
const href = computed(() => catalogLink(props.evidence.url))
</script>

<template>
  <div v-if="showUrl || showDate || evidence.quote" class="refresh-evidence">
    <template v-if="showUrl">
      <a v-if="href" class="source" :href="href">{{ evidence.url }}</a>
      <span v-else>{{ evidence.url }}</span>
    </template>
    <template v-if="showDate">
      <span v-if="showUrl"> · </span>
      <time :datetime="evidence.observed_at">{{ refreshDate(evidence.observed_at) }}</time>
    </template>
    <q v-if="evidence.quote">{{ evidence.quote }}</q>
  </div>
</template>

<style scoped>
.refresh-evidence q {
  display: block;
}
</style>

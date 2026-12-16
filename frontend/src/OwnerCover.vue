<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { getDetails } from './api'
import ListingPhoto from './ListingPhoto.vue'

const props = defineProps({ id: { type: String, required: true } })
const listing = ref(null)
const controller = new AbortController()

onMounted(async () => {
    listing.value = await getDetails(props.id, controller.signal).catch(() => null)
})
onUnmounted(() => controller.abort())
</script>
<template>
    <ListingPhoto v-if="listing" :item="listing" />
</template>

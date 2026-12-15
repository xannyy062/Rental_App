<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { request } from './api'
const props = defineProps({ path: String })
const url = ref('')
const error = ref(false)
const controller = new AbortController()
onMounted(async () => {
    try {
        const image = await request(props.path, { blob: true, signal: controller.signal })
        if (!controller.signal.aborted) url.value = URL.createObjectURL(image)
    } catch { error.value = true }
})
onUnmounted(() => {
    controller.abort()
    if (url.value) URL.revokeObjectURL(url.value)
})
</script>
<template>
    <a v-if="url" :href="url" target="_blank" rel="noopener"><img :src="url" alt="Фото объявления" width="144"></a>
    <span v-else>{{ error ? 'Фото недоступно' : 'Загружаем фото…' }}</span>
</template>

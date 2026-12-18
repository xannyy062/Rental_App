<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { post } from './api'
import { labels, useTask } from './shared'
const { type, id } = useRoute().params
const router = useRouter()
const reason = ref('')
const { busy, error, run } = useTask()
function submit() {
    run(async () => {
        await post('complaints', { target_type: type, target_id: id, reason: reason.value })
        await router.replace('/complaints')
    })
}
</script>
<template>
    <form class="narrow" @submit.prevent="submit">
        <h1>Подать жалобу</h1>
        <p>{{ labels[type] }} · № {{ id.slice(0, 8) }}</p>
        <label>Что произошло?<textarea v-model.trim="reason" required maxlength="2000"></textarea></label>
        <TaskState :busy="busy" :error="error" />
        <button class="primary" :disabled="busy || !reason">Отправить жалобу</button>
    </form>
</template>

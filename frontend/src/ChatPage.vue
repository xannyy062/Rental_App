<script setup>
import { useCatalog } from './catalog'
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { account, post, request } from './api'
import { poll, time, usePage, useTask } from './shared'

const catalog = useCatalog()
const path = 'conversations/' + useRoute().params.id
const messages = path + '/messages'
const { rows, cursor, error, load, busy } = usePage(messages)
const thread = ref(null)
const other = computed(() => thread.value.tenant_id === account.value.id
    ? thread.value.landlord_id : thread.value.tenant_id)
const text = ref('')
const sending = useTask()
let attempt
onMounted(() => sending.run(async () => { thread.value = await request(path) }))
let syncing = false
async function sync() {
    if (busy.value || syncing) return
    syncing = true
    try {
        const page = await request(messages)
        if (busy.value) return
        error.value = ''
        const known = new Set(rows.value.map(row => row.id))
        if (page.next_cursor && !page.items.some(row => known.has(row.id))) {
            rows.value = page.items
            cursor.value = page.next_cursor
        } else rows.value = [...page.items.filter(row => !known.has(row.id)), ...rows.value]
    } finally { syncing = false }
}
poll(() => sync().catch(reason => { error.value = reason.message }), 4000)
function send() {
    sending.run(async () => {
        const body = text.value.trim()
        if (body !== attempt?.body) attempt = { body, client_key: crypto.randomUUID() }
        const sent = await post(messages, attempt)
        if (!rows.value.some(row => row.id === sent.id)) rows.value.unshift(sent)
        attempt = null
        text.value = ''
    })
}
</script>
<template>
    <section class="workspace stack">
        <RouterLink to="/chat">Все сообщения</RouterLink>
        <h1>Переписка</h1>
        <div v-if="thread" class="actions">
            <RouterLink :to="catalog.housing(thread.listing_id)">Объявление</RouterLink>
            <RouterLink :to="'/complaints/account/' + other">Пожаловаться на собеседника</RouterLink>
        </div>
        <TaskState :busy="busy" :error="error || sending.error.value" :empty="!rows.length" />
        <button v-if="cursor" @click="load(true)">Ранние сообщения</button>
        <div class="messages" role="log">
            <div v-for="row in [...rows].reverse()" :key="row.id" class="message" :class="{ own: row.sender_id === account.id }">
                <small>{{ row.sender_id === account.id ? 'Вы' : 'Собеседник' }} · {{ time(row.created_at) }}</small>
                <p>{{ row.body }}</p>
            </div>
        </div>
        <form v-if="account.status === 'ACTIVE'" class="composer" @submit.prevent="send">
            <label>Сообщение<textarea v-model="text" required maxlength="4000" :disabled="sending.busy.value"
                @keydown.ctrl.enter.prevent="text.trim() && send()"></textarea></label>
            <small>Ctrl + Enter для отправки</small>
            <button class="primary" :disabled="!text.trim() || sending.busy.value">Отправить</button>
        </form>
    </section>
</template>

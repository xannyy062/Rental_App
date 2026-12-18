<script setup>
import { useCatalog } from './catalog'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { account, post, request } from './api'
import { poll, time, useTask } from './shared'

const catalog = useCatalog()
const path = 'conversations/' + useRoute().params.id
const messages = path + '/messages'
const { run: loadHistory, error, busy } = useTask()
const history = ref([])
const sentMessages = ref([])
const cursor = ref(null)
const syncing = ref(false)
const controller = new AbortController()
let initialized = false

// Date.parse() keeps only milliseconds. PostgreSQL sorts at microsecond precision.
const fraction = stamp => (stamp.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0')
const descending = (a, b) => a < b ? 1 : a > b ? -1 : 0
const rows = computed(() => [...history.value, ...sentMessages.value].sort((a, b) =>
    Date.parse(b.created_at) - Date.parse(a.created_at)
    || descending(fraction(a.created_at), fraction(b.created_at))
    || descending(a.id, b.id)))

function getPage(next) {
    const suffix = next ? '?cursor=' + encodeURIComponent(next) : ''
    return request(messages + suffix, { signal: controller.signal })
}

function mergeHistory(items) {
    const byId = new Map(history.value.map(row => [row.id, row]))
    for (const row of items) byId.set(row.id, row)
    history.value = [...byId.values()]
    sentMessages.value = sentMessages.value.filter(row => !byId.has(row.id))
}

function load(more = false) {
    if (syncing.value || (more && !cursor.value)) return
    return loadHistory(async () => {
        const page = await getPage(more ? cursor.value : null)
        mergeHistory(page.items)
        cursor.value = page.next_cursor
        initialized = true
    })
}
const thread = ref(null)
const other = computed(() => thread.value.tenant_id === account.value.id
    ? thread.value.landlord_id : thread.value.tenant_id)
const text = ref('')
const sending = useTask()
let attempt
onMounted(() => {
    load()
    sending.run(async () => { thread.value = await request(path) })
})
onUnmounted(() => controller.abort())

async function sync() {
    if (busy.value || syncing.value) return
    if (!initialized) return load()
    syncing.value = true
    try {
        // A POST response can be ahead of the history already read through GET.
        const known = new Set(history.value.map(row => row.id))
        const incoming = []
        let next = null
        do {
            const page = await getPage(next)
            for (const row of page.items) incoming.push(row)
            if (page.items.some(row => known.has(row.id))) break
            next = page.next_cursor
        } while (next)
        mergeHistory(incoming)
        error.value = ''
    } finally { syncing.value = false }
}
poll(() => sync().catch(reason => { error.value = reason.message }), 4000)
function send() {
    sending.run(async () => {
        const body = text.value.trim()
        if (body !== attempt?.body) attempt = { body, client_key: crypto.randomUUID() }
        const sent = await post(messages, attempt)
        if (!rows.value.some(row => row.id === sent.id)) sentMessages.value.push(sent)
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
        <button v-if="cursor" :disabled="busy || syncing" @click="load(true)">Ранние сообщения</button>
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

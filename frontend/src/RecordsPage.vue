<script setup>
import OwnerCover from './OwnerCover.vue'
import { useRoute } from 'vue-router'
import { post } from './api'
import { day, labels, time, usePage } from './shared'
import { useCatalog } from './catalog'

const route = useRoute()
const page = route.path
const catalog = useCatalog()
const role = route.query.role === 'landlord' ? 'landlord' : 'tenant'
const endpoints = {
    '/owner': 'accounts/me/listings', '/bookings': 'bookings?role=' + role,
    '/chat': 'conversations', '/notifications': 'notifications', '/complaints': 'complaints',
}
const { rows, cursor, load, busy, error, notice, run } = usePage(endpoints[page])
function visibility(row) {
    run(async () => {
        const action = row.visibility === 'PUBLISHED' ? 'hide' : 'restore'
        const result = await post('listings/' + row.id + '/visibility', { action })
        catalog.items = []
        row.visibility = result.visibility
    }, 'Видимость обновлена')
}
</script>
<template>
    <section class="stack workspace">
        <div class="row record-heading">
            <h1 v-if="page === '/owner'">Моё <em>жильё</em></h1>
            <h1 v-else>{{ route.meta.title }}</h1>
            <RouterLink v-if="page === '/owner'" to="/owner/new" class="primary">Добавить объявление</RouterLink>
            <button :disabled="busy" @click="load()">Обновить</button>
        </div>
        <div v-if="page === '/bookings'" class="actions">
            <RouterLink to="/bookings" :class="role === 'tenant' ? 'primary' : 'action'">Я снимаю</RouterLink>
            <RouterLink to="/bookings?role=landlord" :class="role === 'landlord' ? 'primary' : 'action'">Я сдаю</RouterLink>
        </div>
        <TaskState :error="error" :busy="busy" :notice="notice" :empty="!rows.length" />
        <div :class="page === '/owner' ? 'portfolio' : 'stack'">
            <div v-for="row in rows" :key="row.id" class="record">
                <template v-if="page === '/owner'">
                    <OwnerCover :row="row" />
                    <h2>{{ row.address }}</h2>
                    <div class="actions">
                        <span class="state" :class="row.moderation_status">{{ labels[row.moderation_status] }}</span>
                        <small>Версия {{ row.version_number }} · {{ labels[row.visibility] }}</small>
                    </div>
                    <div class="actions">
                        <RouterLink class="action" :to="'/owner/' + row.id">Редактировать</RouterLink>
                        <RouterLink v-if="row.visibility === 'PUBLISHED'" :to="'/housing/' + row.id">Открыть</RouterLink>
                        <button v-if="row.moderation_status === 'APPROVED'" :disabled="busy" @click="visibility(row)">
                            {{ row.visibility === 'PUBLISHED' ? 'Скрыть' : 'Восстановить' }}
                        </button>
                    </div>
                </template>
                <template v-else-if="page === '/bookings'">
                    <RouterLink :to="'/bookings/' + row.id"><h2>{{ day(row.start_date) }} — {{ day(row.end_date) }}</h2></RouterLink>
                    <p>{{ labels[row.status] }} · № {{ row.id.slice(0, 8) }} · {{ time(row.created_at) }}</p>
                </template>
                <template v-else-if="page === '/chat'">
                    <RouterLink :to="'/chat/' + row.id"><h2>Диалог по объявлению № {{ row.listing_id.slice(0, 8) }}</h2></RouterLink>
                    <p>{{ time(row.last_message_at || row.created_at) }}</p>
                </template>
                <template v-else-if="page === '/notifications'">
                    <RouterLink :to="row.booking_id ? '/bookings/' + row.booking_id : '/chat/' + row.conversation_id">
                        <h2>{{ labels[row.kind] }}</h2>
                    </RouterLink>
                    <p>{{ time(row.created_at) }}</p>
                </template>
                <template v-else>
                    <h2>{{ labels[row.target_type] }} · {{ row.decision ? 'Рассмотрена' : 'На рассмотрении' }}</h2>
                    <p>{{ time(row.created_at) }} · {{ row.reason }}</p>
                    <p v-if="row.decision">Решение «{{ labels[row.decision.action] }}». {{ row.decision.reason }}</p>
                </template>
            </div>
        </div>
        <button v-if="cursor" :disabled="busy" @click="load(true)">Показать ещё</button>
    </section>
</template>

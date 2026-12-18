<script setup>
import { reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { post, request } from './api'
import { labels, time, usePage } from './shared'
import { useCatalog } from './catalog'
import ProtectedImage from './ProtectedImage.vue'

const section = useRoute().query.tab
const complaints = section === 'complaints'
const permissions = section === 'permissions'
const { rows, cursor, load, fetchPage, busy, error, notice, run } =
    usePage(complaints ? 'moderation/complaints' : 'moderation/listing-versions', { immediate: !permissions })
const catalog = useCatalog()
const decisions = reactive({})
const reasons = reactive({})
const operations = ref({})
const target = reactive({ type: 'listing', id: '', reason: '' })
const options = {
    booking: ['REJECT', 'CANCEL_BOOKING', 'REFUND_BOOKING'],
    listing: ['REJECT', 'HIDE_LISTING'],
    account: ['REJECT', 'BLOCK_ACCOUNT'],
}
const version = row => 'listings/' + row.listing_id + '/versions/' + row.id
function decide(row) {
    run(async () => {
        const reason = reasons[row.id] || undefined
        const action = decisions[row.id]
        if (complaints) await post('complaints/' + row.id + '/decision', { action, reason })
        else await post(version(row) + '/moderation-decisions', { outcome: action, reason })
        catalog.items = []
        await fetchPage()
    }, 'Решение сохранено')
}
function permit() {
    run(async () => {
        const path = target.type === 'listing' ? 'listings/' + target.id + '/restoration-permissions'
            : 'accounts/' + target.id + '/unblocking-decisions'
        await post(path, { reason: target.reason })
        target.id = target.reason = ''
    }, 'Разрешение сохранено')
}
function payments(row) {
    run(async () => {
        operations.value[row.id] = (await request('bookings/' + row.target_id + '/payment/operations')).items
    })
}
</script>
<template>
    <section class="workspace stack">
        <h1>Модерация</h1>
        <div class="actions">
            <RouterLink class="action" to="/moderation">Объявления</RouterLink>
            <RouterLink class="action" to="/moderation?tab=complaints">Жалобы</RouterLink>
            <RouterLink class="action" to="/moderation?tab=permissions">Снятие ограничений</RouterLink>
            <button v-if="!permissions" :disabled="busy" @click="load()">Обновить</button>
        </div>
        <TaskState :error="error" :busy="busy" :notice="notice" :empty="!permissions && !rows.length" />
        <form v-if="permissions" @submit.prevent="permit">
            <label>Действие<select v-model="target.type">
                <option value="listing">Разрешить владельцу восстановить объявление</option>
                <option value="account">Разблокировать профиль</option>
            </select></label>
            <label>Идентификатор из жалобы<input v-model.trim="target.id" required pattern="[a-fA-F0-9\-]{36}"></label>
            <label>Обоснование<textarea v-model.trim="target.reason" maxlength="1000" required></textarea></label>
            <button class="primary" :disabled="busy">Сохранить решение</button>
        </form>
        <template v-else>
            <form v-for="row in rows" :key="row.id" :data-listing="row.listing_id" class="panel" @submit.prevent="decide(row)">
                <template v-if="complaints">
                    <h2>{{ labels[row.target_type] }} · {{ time(row.created_at) }}</h2>
                    <p>{{ row.reason }}</p>
                    <small>{{ row.target_id }}</small>
                    <RouterLink v-if="row.target_type === 'listing'" :to="'/housing/' + row.target_id">Открыть объявление</RouterLink>
                    <button v-if="row.target_type === 'booking'" type="button" @click="payments(row)">Проверить расчёты</button>
                    <p v-if="operations[row.id]?.length === 0">Операций пока нет</p>
                    <p v-for="op in operations[row.id]" :key="op.id">{{ labels[op.operation] }} · {{ op.amount }} ₽</p>
                </template>
                <template v-else>
                    <h2>{{ row.district }} · {{ time(row.created_at) }}</h2>
                    <p v-if="row.possible_duplicate">Возможен дубль объявления</p>
                    <p>{{ row.description }}</p>
                    <div class="actions">
                        <ProtectedImage v-for="photo in row.photo_ids" :key="photo" :path="version(row) + '/photos/' + photo" />
                    </div>
                </template>
                <label>Решение<select v-model="decisions[row.id]" required>
                    <option disabled :value="undefined">Выберите решение</option>
                    <template v-if="complaints">
                        <option v-for="option in options[row.target_type]" :key="option" :value="option">{{ labels[option] }}</option>
                    </template>
                    <template v-else>
                        <option value="APPROVED">Одобрить</option>
                        <option value="CHANGES_REQUESTED">Вернуть на исправление</option>
                        <option value="REJECTED">Отклонить</option>
                    </template>
                </select></label>
                <label>Обоснование<textarea v-model.trim="reasons[row.id]" :required="decisions[row.id] !== 'APPROVED'" maxlength="1000"></textarea></label>
                <button :disabled="busy || !decisions[row.id]">Сохранить решение</button>
            </form>
            <button v-if="cursor" @click="load(true)">Показать ещё</button>
        </template>
    </section>
</template>

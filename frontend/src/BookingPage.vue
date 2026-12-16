<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import ListingPhoto from './ListingPhoto.vue'
import { Check, Clock3 } from '@lucide/vue'
import { account, getDetails, post, request } from './api'
import { useCatalog } from './catalog'
import { day, labels, money, poll, time, useTask } from './shared'

const id = useRoute().params.id
const path = 'bookings/' + id
const catalog = useCatalog()
const booking = ref(null)
const contract = ref(null)
const signatures = ref([])
const operations = ref([])
const history = ref(null)
const reason = ref('')
const code = ref('')
const rating = ref('')
const review = ref('')
const reviewed = ref(false)
const { busy, error, notice, run } = useTask()
const tenant = computed(() => booking.value?.role === 'tenant')
const pending = computed(() => booking.value?.status === 'PENDING')
const signed = computed(() => signatures.value.some(entry => entry.side === booking.value.role))
const canCancel = computed(() => pending.value ? tenant.value :
    ['CONFIRMED', 'PAID', 'SIGNED'].includes(booking.value.status) && !history.value?.checked_in_at)
const files = computed(() => contract.value?.final ? ['INITIAL', 'FINAL'] : ['INITIAL'])
const refreshing = ref(false)
const publicListing = ref(null)
const steps = ['Заявка', 'Оплата', 'Подписи', 'Договор']
const step = computed(() => ['PENDING', 'CONFIRMED', 'PAID', 'SIGNED', 'COMPLETED'].indexOf(booking.value?.status))
const next = computed(() => {
    if (pending.value) return tenant.value ? 'Ждём ответа владельца' : 'Проверьте даты и ответьте на заявку'
    if (step.value === 1) {
        if (contract.value?.initial.status === 'FAILED') return 'Не удалось создать первоначальный PDF'
        if (contract.value?.initial.status !== 'READY') return 'Готовим договор для оплаты'
        return tenant.value ? 'Проверьте договор и оплатите поездку' : 'Ждём оплаты съёмщика'
    }
    if (step.value === 2) return signed.value ? 'Ждём подпись второй стороны' : 'Подпишите договор кодом из письма'
    if (step.value >= 3 && contract.value?.final?.status === 'READY') return 'Итоговый PDF доступен обеим сторонам'
    return ''
})
let revision = 0

async function load() {
    const current = ++revision
    const [data, changes, payments] = await Promise.all([
        request(path), request(path + '/status-changes'), request(path + '/payment/operations'),
    ])
    const metadata = data.private_address ? await request(path + '/contract') : null
    const receipts = metadata && ['PAID', 'SIGNED', 'COMPLETED'].includes(data.status)
        ? (await request(path + '/contract/signatures')).items : []
    if (revision !== current) return
    booking.value = data
    history.value = changes
    operations.value = payments.items
    contract.value = metadata
    signatures.value = receipts
}
onMounted(async () => {
    await run(load)
    if (!booking.value) return
    // Current public photo is optional. Conditions always come from the booking.
    publicListing.value = await getDetails(booking.value.listing_id).catch(() => null)
})
poll(async () => {
    if (busy.value || refreshing.value || !booking.value) return
    if (!['PENDING', 'CONFIRMED', 'PAID', 'SIGNED'].includes(booking.value.status)
        && contract.value?.final?.status !== 'GENERATING') return
    refreshing.value = true
    try { await load() }
    catch (failure) { error.value = failure.message }
    finally { refreshing.value = false }
}, 4500)

function change(action, body, success) {
    run(async () => {
        revision++
        try {
            await post(path + '/' + action, body)
            if (action === 'reviews') reviewed.value = true
            if (action.includes('signature')) code.value = ''
            catalog.items = []
        } catch (failure) {
            if (failure.code === 'review-exists') reviewed.value = true
            if (failure.status === 409) await load()
            throw failure
        }
        await load()
    }, success)
}
function download(kind) {
    run(async () => {
        const blob = await request(path + '/contract/pdf?kind=' + kind, { blob: true })
        const a = document.createElement('a')
        a.href = URL.createObjectURL(blob)
        a.download = 'Rental-App-' + kind + '.pdf'
        a.click()
        setTimeout(() => URL.revokeObjectURL(a.href), 30000)
    })
}
</script>
<template>
    <section class="stack transaction">
        <div class="row">
            <RouterLink :to="tenant ? '/bookings' : '/bookings?role=landlord'">Мои брони</RouterLink>
            <button :disabled="busy" @click="run(load)">Обновить</button>
        </div>
        <TaskState :busy="busy" :error="error" :notice="notice" />
        <template v-if="booking">
            <div class="deal">
                <div class="ticket stack">
                    <ListingPhoto v-if="publicListing?.photo_ids?.length" :item="publicListing" />
                    <small>Бронь № {{ id.slice(0, 8) }}</small>
                    <RouterLink :to="'/housing/' + booking.listing_id">{{ booking.private_address || publicListing?.address || 'Посмотреть жильё' }}</RouterLink>
                    <p>{{ day(booking.start_date) }} — {{ day(booking.end_date) }} · {{ booking.rental_type === 'daily' ? 'Посуточно' : 'За месяц' }}</p>
                    <h2>Итого {{ money(booking.total_price) }}</h2>
                    <p>{{ booking.rental_rules }}</p>
                </div>
                <div class="stack">
                    <ol v-if="step >= 0" class="steps" aria-label="Этапы брони">
                        <li v-for="(label, i) in steps" :key="label" :aria-current="i === step ? 'step' : undefined"
                            :class="{ done: i < step || (i === 3 && contract?.final?.status === 'READY') }">
                            <span><Check v-if="i < step || (i === 3 && contract?.final?.status === 'READY')" /><template v-else>{{ i + 1 }}</template></span>{{ label }}
                        </li>
                    </ol>
                    <h1>{{ labels[booking.status] }} · <em>{{ labels[booking.role] }}</em></h1>
                    <p v-if="next" role="status">{{ next }}</p>
                    <p v-if="step >= 0 && step < 3 && booking.deadline_at" class="deadline"><Clock3 />До {{ time(booking.deadline_at) }} по Омску</p>
                    <div v-if="pending && booking.role === 'landlord'" class="actions">
                        <button class="primary" :disabled="busy" @click="change('confirmation')">Подтвердить заявку</button>
                        <button :disabled="busy" @click="change('rejection')">Отклонить заявку</button>
                    </div>
                    <div v-if="contract" class="panel">
                        <h2>Договор</h2>
                        <div v-for="kind in files" :key="kind" class="actions">
                            <span>{{ kind === 'INITIAL' ? 'Первоначальный' : 'Итоговый' }}</span>
                            <button v-if="contract[kind.toLowerCase()].status === 'READY'" :class="{ primary: kind === 'FINAL' }" :disabled="busy" @click="download(kind)">
                                {{ kind === 'INITIAL' ? 'Скачать PDF' : 'Скачать итоговый PDF' }}
                            </button>
                            <button v-else-if="contract[kind.toLowerCase()].status === 'FAILED'" :disabled="busy"
                                @click="change('contract/pdf-generations', { kind })">Повторить создание PDF</button>
                            <span v-else>Готовим PDF…</span>
                        </div>
                        <p v-if="contract.status === 'VOID'">Договор аннулирован</p>
                        <template v-if="booking.status === 'CONFIRMED' && tenant">
                            <p>Учебная оплата. Реальные деньги не списываются.</p>
                            <button class="primary" :disabled="busy || contract.initial.status !== 'READY'"
                                @click="change('payment')">Оплатить {{ money(booking.total_price) }}</button>
                        </template>
                        <p v-for="entry in signatures" :key="entry.id">{{ labels[entry.side] }} · Подпись от {{ time(entry.signed_at) }}</p>
                        <template v-if="booking.status === 'PAID'">
                            <form v-if="!signed" @submit.prevent="change('contract/signatures', { version_id: contract.version_id, code })">
                                <label>Код из учебного письма<input v-model="code" type="password" inputmode="numeric"
                                    autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" required></label>
                                <button class="primary" :disabled="busy || code.length !== 6">Подписать договор</button>
                                <button type="button" :disabled="busy"
                                    @click="change('contract/signature-codes', undefined, 'Запрошен новый код')">Запросить новый код</button>
                            </form>
                        </template>
                    </div>
                </div>
            </div>
            <div v-if="operations.length" class="stack">
                <h2>Учебные расчёты</h2>
                <div v-for="op in operations" :key="op.id" class="row">
                    <span>{{ labels[op.operation] }} · {{ time(op.created_at) }}</span><strong>{{ money(op.amount) }}</strong>
                </div>
            </div>
            <details>
                <summary>История брони</summary>
                <p v-for="entry in history.items" :key="entry.id">{{ time(entry.created_at) }} · {{ labels[entry.new_status] }} {{ entry.reason }}</p>
                <p v-if="history.checked_in_at">Заселение · {{ time(history.checked_in_at) }}</p>
            </details>
            <details v-if="canCancel">
                <summary>Отмена брони</summary>
                <form @submit.prevent="change('cancellation', { reason: reason || null })">
                    <p v-if="!pending">Отменить можно не позднее чем за 24 часа до заезда. Удержанная сумма вернётся полностью.</p>
                    <label>Причина отмены<input v-model.trim="reason" :required="!pending" maxlength="1000"></label>
                    <button :disabled="busy">Отменить бронь</button>
                </form>
            </details>
            <form v-if="booking.status === 'COMPLETED' && !reviewed && account.status === 'ACTIVE'"
                @submit.prevent="change('reviews', { rating, body: review || null }, 'Отзыв опубликован')">
                <label>Оценка<select v-model="rating" required>
                    <option disabled value="">Выберите оценку</option>
                    <option v-for="value in 5" :key="value" :value="value">{{ value }}</option>
                </select></label>
                <label>Отзыв<textarea v-model.trim="review" maxlength="2000"></textarea></label>
                <button class="primary" :disabled="busy">Оставить отзыв</button>
            </form>
            <RouterLink :to="'/complaints/booking/' + id">Пожаловаться на сделку</RouterLink>
        </template>
    </section>
</template>

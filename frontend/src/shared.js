import { ref, onMounted, onUnmounted } from 'vue'
import { request } from './api'

export const labels = {
    PENDING: 'Ждёт подтверждения', CONFIRMED: 'Подтверждена', PAID: 'Оплачена',
    SIGNED: 'Договор подписан', EXPIRED: 'Срок истёк', COMPLETED: 'Завершена',
    CANCELLED: 'Отменена', REJECTED: 'Отклонено', PENDING_REVIEW: 'На проверке',
    APPROVED: 'Одобрено', CHANGES_REQUESTED: 'Нужны исправления', HIDDEN: 'Скрыто',
    PUBLISHED: 'Опубликовано', NOT_PAID: 'Нет оплаты', HELD: 'Средства удержаны',
    PAID_OUT: 'Выплачено', REFUNDED: 'Возвращено', HOLD: 'Удержание', REFUND: 'Возврат',
    PAYOUT: 'Выплата', COMMISSION: 'Комиссия', REVERSE_PAYOUT: 'Отмена выплаты',
    REVERSE_COMMISSION: 'Отмена комиссии', tenant: 'Съёмщик', landlord: 'Владелец',
    BOOKING_CONFIRMED: 'Бронь подтверждена', BOOKING_WITHDRAWN: 'Бронь отменена',
    CHAT_MESSAGE: 'Новое сообщение', listing: 'Объявление', booking: 'Бронь', account: 'Профиль',
    HIDE_LISTING: 'Скрыть объявление', BLOCK_ACCOUNT: 'Заблокировать профиль',
    CANCEL_BOOKING: 'Отменить бронь', REFUND_BOOKING: 'Вернуть оплату', REJECT: 'Отклонить жалобу',
}

export const day = value => value.split('-').reverse().join('.')
export const time = stamp => new Date(stamp).toLocaleString('ru', {
    timeZone: 'Asia/Omsk', dateStyle: 'medium', timeStyle: 'short',
})
export const money = value => new Intl.NumberFormat('ru', { useGrouping: 'always' }).format(value) + ' ₽'

export function useTask() {
    const busy = ref(false)
    const error = ref('')
    const notice = ref('')
    async function run(task, success = '') {
        if (busy.value) return
        busy.value = true
        error.value = notice.value = ''
        try {
            await task()
            notice.value = success
        } catch (reason) {
            error.value = reason.message
        } finally { busy.value = false }
    }
    return { busy, error, notice, run }
}

export function usePage(path, { immediate = true } = {}) {
    const state = useTask()
    const rows = ref([])
    const cursor = ref(null)
    async function fetchPage(more = false) {
        const suffix = path.includes('?') ? '&' : '?'
        const data = await request(path + (more ? suffix + 'cursor=' + encodeURIComponent(cursor.value) : ''))
        rows.value = more ? [...rows.value, ...data.items] : data.items
        cursor.value = data.next_cursor
    }
    const load = (more = false) => state.run(() => fetchPage(more))
    if (immediate) onMounted(() => load())
    return { ...state, rows, cursor, load, fetchPage }
}

export function poll(callback, interval = 6000) {
    const timer = setInterval(() => {
        if (!document.hidden) callback()
    }, interval)
    onUnmounted(() => clearInterval(timer))
}

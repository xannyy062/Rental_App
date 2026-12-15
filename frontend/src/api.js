import Ajv from 'ajv/dist/2020'
import addFormats from 'ajv-formats'
import { shallowRef } from 'vue'

const contract = __CONTRACT__
const ajv = addFormats(new Ajv({ strict: false }))
const validators = new Map()
function validate(method, path, data) {
    const key = method + ' /v1/' + path.split('?')[0].replaceAll(/[0-9a-f-]{36}/gi, '{}')
    if (!contract.responses[key]) throw new Error('Неизвестный ответ сервера')
    if (!validators.has(key)) {
        validators.set(key, ajv.compile({ ...contract.responses[key], components: contract.components }))
    }
    if (!validators.get(key)(data)) throw new Error('Ответ сервера не соответствует формату API')
    return data
}

const problems = {
    credentials: 'Проверьте почту и пароль',
    'duplicate-email': 'Эта почта уже зарегистрирована',
    'duplicate-address': 'У вас уже есть объявление по этому адресу',
    'dates-unavailable': 'Даты уже заняты. Выберите другой период.',
    'booking-state': 'Статус брони изменился или время истекло. Обновите страницу.',
    'listing-state': 'Для публикации требуется одобрение и разрешение модератора',
    'invalid-signing-code': 'Код неверный или устарел',
    'review-exists': 'Вы уже оставили отзыв',
    'photo-size': 'Файл слишком большой',
    'photo-format': 'Выберите изображение JPEG, PNG или WebP',
    'already-decided': 'Решение уже принято или появилась новая версия',
    'communication-conflict': 'Диалог по этому объявлению недоступен',
    'rate-limited': 'Слишком много попыток. Повторите позже.',
    validation: 'Проверьте введённые данные и даты',
    forbidden: 'Это действие вам недоступно',
    'not-found': 'Запись недоступна',
}

export const account = shallowRef(null)
let token = ''
let renewing
function forget() {
    token = ''
    account.value = null
    sessionStorage.removeItem('signed-in')
}

async function renew() {
    renewing ??= post('auth/refresh').then(data => { token = data.access_token })
        .catch(error => { forget(); throw error })
        .finally(() => { renewing = null })
    return renewing
}

export async function request(path, { method = 'GET', body, headers = {}, signal, blob = false } = {}) {
    const auth = !path.startsWith('auth/') && path !== 'accounts'
    const sent = auth && token
    const options = { method, headers: { ...headers } }
    if (sent) options.headers.Authorization = 'Bearer ' + sent
    if (body instanceof Blob) options.body = body
    else if (body !== undefined) {
        options.body = JSON.stringify(body)
        options.headers['Content-Type'] = 'application/json'
    }
    const timeout = AbortSignal.timeout(20000)
    options.signal = signal ? AbortSignal.any([signal, timeout]) : timeout
    const send = async () => {
        try { return await fetch('/v1/' + path, options) }
        catch { throw new Error('Нет связи с сервером. Повторите попытку.') }
    }
    let response = await send()
    if (response.status === 401 && sent) {
        if (sent === token) await renew()
        if (!token) throw new Error('Войдите снова')
        options.headers.Authorization = 'Bearer ' + token
        response = await send()
    }
    if (!response.ok) {
        const error = await response.json().catch(() => ({}))
        const code = error.type?.split('/').pop()
        if (code === 'credentials' && path !== 'auth/token') {
            throw Object.assign(new Error('Войдите снова'), { status: response.status })
        }
        throw Object.assign(new Error(problems[code] || (response.status === 409
            ? 'Действие больше недоступно. Обновите данные.' : 'Сервис временно недоступен')), {
            status: response.status, code,
        })
    }
    if (response.status === 204) return
    if (blob) return response.blob()
    return validate(method, path, await response.json())
}

export const post = (path, body, headers) => request(path, { method: 'POST', body, headers })
export const getAmenities = () => request('amenities')
export const getDetails = (id, signal) => request('listings/' + id, { signal })
export const findListings = (query, signal) => request('listings?' + query, { signal })

export async function login(credentials) {
    token = (await post('auth/token', credentials)).access_token
    account.value = await request('accounts/me')
    sessionStorage.setItem('signed-in', '1')
}
export async function restore() {
    if (!sessionStorage.getItem('signed-in')) return
    try {
        await renew()
        account.value = await request('accounts/me')
    } catch { forget() }
}
export async function logout() {
    try { await request('auth/session', { method: 'DELETE' }) }
    catch (error) { if (error.status !== 401) throw error }
    forget()
}

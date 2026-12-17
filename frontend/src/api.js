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
let generation = 0
const identity = () => ({ 'X-Expected-Account': sessionStorage.getItem('signed-in') || '' })
function forget() {
    generation++
    token = ''
    account.value = null
    sessionStorage.removeItem('signed-in')
}

async function renew() {
    const started = generation
    renewing ??= post('auth/refresh', undefined, identity()).then(data => {
        if (generation === started) token = data.access_token
    })
        .catch(error => {
            if (generation === started && [401, 403].includes(error.status)) forget()
            throw error
        })
        .finally(() => { renewing = null })
    return renewing
}

export async function request(path, { method = 'GET', body, headers = {}, signal, blob = false } = {}) {
    const auth = !path.startsWith('auth/') && path !== 'accounts'
    const sent = auth && token
    const started = generation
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
        if (sent === token && started === generation) await renew()
        if (!token || started !== generation) throw new Error('Войдите снова')
        options.headers.Authorization = 'Bearer ' + token
        response = await send()
    }
    if (!response.ok) {
        const error = await response.json().catch(() => ({}))
        const code = typeof error?.type === 'string' ? error.type.split('/').pop() : ''
        if (code === 'credentials' && path !== 'auth/token') {
            throw Object.assign(new Error('Войдите снова'), { status: response.status })
        }
        const wait = Number(response.headers.get('Retry-After'))
        const retry = response.status === 429 && wait > 0 && wait <= 60
            ? 'Слишком много попыток. Повторите через ' + wait + ' с.' : ''
        throw Object.assign(new Error(retry || problems[code] || (response.status === 409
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
    const session = await post('auth/token', credentials)
    generation++
    token = session.access_token
    try {
        const profile = await request('accounts/me')
        sessionStorage.setItem('signed-in', profile.id)
        account.value = profile
    } catch (error) {
        forget()
        throw error
    }
}
export async function restore() {
    const expected = sessionStorage.getItem('signed-in')
    if (!expected) return
    try {
        await renew()
        const profile = await request('accounts/me')
        if (profile.id !== expected) return forget()
        account.value = profile
    } catch { token = '' }
}
export async function logout() {
    if (renewing) await renewing.catch(() => {})
    if (!account.value) return
    try { await request('auth/session', { method: 'DELETE', headers: identity() }) }
    catch (error) { if (error.status !== 401) throw error }
    forget()
}

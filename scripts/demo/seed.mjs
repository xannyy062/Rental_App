import { readFileSync } from 'node:fs'

const password = process.env.RENTAL_DEMO_PASSWORD
if (!password || !/^rental-demo-[a-f0-9]{8}$/.test(process.env.RENTAL_DEMO_PROJECT)) {
    throw new Error('Use scripts/demo/start.ps1 with a fresh project')
}
const base = 'http://127.0.0.1:8080/v1/'
async function post(path, body, token) {
    const binary = Buffer.isBuffer(body)
    const headers = { 'Content-Type': binary ? 'image/jpeg' : 'application/json' }
    if (token) headers.Authorization = 'Bearer ' + token
    const response = await fetch(base + path, {
        method: 'POST', headers, body: binary ? body : JSON.stringify(body),
    })
    if (!response.ok) throw new Error(path + ' HTTP ' + response.status)
    return response.json()
}
const owner = await post('auth/token', { email: 'landlord@example.net', password })
const moderator = await post('auth/token', { email: 'moderator@example.net', password })
const { items } = await (await fetch(base + 'amenities')).json()
const examples = [
    ['ул. Ленина', '24', 'Центральный', 2, 3200, 54.981, 73.378, [1, 5, 3]],
    ['Иртышская набережная', '12', 'Октябрьский', 1, 2600, 54.970, 73.377, [2]],
    ['проспект Комарова', '15', 'Кировский', 2, 3500, 54.998, 73.303, [3]],
    ['ул. Красный Путь', '105', 'Советский', 1, 2800, 55.012, 73.346, [4]],
    ['ул. Маршала Жукова', '76', 'Центральный', 1, 2400, 54.980, 73.395, [5]],
    ['проспект Карла Маркса', '42', 'Ленинский', 3, 4100, 54.954, 73.389, [6]],
]
for (const [street, building, district, rooms, rate, latitude, longitude, photos] of examples.reverse()) {
    const photo_ids = []
    for (const index of photos) {
        const image = readFileSync(new URL('./room-' + index + '.jpg', import.meta.url))
        photo_ids.push((await post('uploads', image, owner.access_token)).id)
    }
    const listing = await post('listings', {
        address: { city: 'Омск', street, building, apartment: '1' },
        district, rooms, latitude, longitude, photo_ids,
        description: 'Светлая квартира. Постельное бельё и полотенца включены в стоимость.',
        rules: 'Заезд с 14:00, выезд до 12:00. В квартире нельзя курить.',
        tariffs: [{ type: 'daily', rate: rate + '.00' }, { type: 'monthly', rate: '42000.00' }],
        availability: [{ start: '2026-01-01', end: '2099-12-31' }],
        amenity_ids: items.slice(0, rooms + 1).map(entry => entry.id),
    }, owner.access_token)
    await post('listings/' + listing.listing_id + '/versions/' + listing.id + '/moderation-decisions',
        { outcome: 'APPROVED' }, moderator.access_token)
}

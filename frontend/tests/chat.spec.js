import { expect, test } from '@playwright/test'

const uuid = value => '00000000-0000-4000-8000-' + String(value).padStart(12, '0')
const tenant = uuid(1)
const landlord = uuid(2)
const thread = uuid(3)
const endpoint = '/v1/conversations/' + thread + '/messages'
const timestamp = '2026-09-01T10:00:00'
const message = (id, body, sender_id = landlord, stamp = String(id).padStart(6, '0')) =>
    ({ id: uuid(id), sender_id, body, created_at: timestamp + '.' + stamp + 'Z' })

async function openChat(page, initial, reply, { holdSend = false } = {}) {
    let rows = initial
    let releaseSend
    const sent = holdSend ? new Promise(resolve => { releaseSend = resolve }) : Promise.resolve()
    const cursors = []
    await page.clock.install({ time: new Date(timestamp + 'Z') })
    await page.clock.pauseAt(new Date(timestamp + '.500Z'))
    await page.addInitScript(id => sessionStorage.setItem('signed-in', id), tenant)
    await page.route('**/v1/auth/refresh', route =>
        route.fulfill({ json: { access_token: 'fixture', token_type: 'Bearer', expires_in: 900 } }))
    await page.route('**/v1/accounts/me', route => route.fulfill({ json: {
        id: tenant, display_name: 'Учебный гость', email: 'tenant@example.net',
        phone: '+70000000001', status: 'ACTIVE', is_moderator: false,
    } }))
    await page.route('**/v1/conversations/' + thread, route => route.fulfill({ json: {
        id: thread, tenant_id: tenant, landlord_id: landlord, listing_id: uuid(4),
        created_at: timestamp + 'Z', last_message_at: null,
    } }))
    await page.route(url => url.pathname === endpoint, async route => {
        const request = route.request()
        if (request.method() === 'POST') {
            expect(request.postDataJSON().body).toBe(reply.body)
            rows = [reply, ...rows]
            await sent
            await route.fulfill({ status: 201, json: reply })
            return
        }
        const cursor = new URL(request.url()).searchParams.get('cursor')
        cursors.push(cursor)
        const offset = cursor ? rows.findIndex(row => row.id === cursor) + 1 : 0
        const items = rows.slice(offset, offset + 20)
        const next_cursor = offset + 20 < rows.length ? items.at(-1).id : null
        await route.fulfill({ json: { items, next_cursor } })
    })
    await page.goto('/chat/' + thread)
    const bodies = page.getByRole('log').locator('.message p')
    await expect(bodies).toHaveCount(Math.min(initial.length, 20))
    const send = async () => {
        await page.getByLabel('Сообщение', { exact: true }).fill(reply.body)
        await page.getByRole('button', { name: 'Отправить' }).click()
    }
    return {
        bodies, send, releaseSend, cursors,
        receive: incoming => { rows = [...incoming].reverse().concat(rows) },
        poll: () => page.clock.runFor(4000),
    }
}

test('catches up with 30 incoming messages despite an already displayed reply', async ({ page }) => {
    const original = message(10, 'Начало истории')
    const incoming = Array.from({ length: 30 }, (_, i) => message(11 + i, 'Входящее ' + (i + 1)))
    const reply = message(41, 'Мой ответ', tenant)
    const chat = await openChat(page, [original], reply)
    chat.receive(incoming)
    await chat.send()
    await expect(chat.bodies).toHaveText([original.body, reply.body])
    await chat.poll()
    await expect(chat.bodies).toHaveText([original, ...incoming, reply].map(row => row.body))
    expect(chat.cursors).toEqual([null, null, incoming[11].id])
    await expect(page.getByRole('button', { name: 'Ранние сообщения' })).toHaveCount(0)
})

test('shows A before B even when only B was visible before the poll', async ({ page }) => {
    const original = message(10, 'Начало истории')
    const a = message(99, 'A', landlord, '000012')
    const reply = message(11, 'B', tenant, '000013')
    const chat = await openChat(page, [original], reply)
    chat.receive([a])
    await chat.send()
    await expect(chat.bodies).toHaveText([original.body, reply.body])
    await chat.poll()
    await expect(chat.bodies).toHaveText([original.body, 'A', 'B'])
})

test('keeps the older cursor and deduplicates a delayed POST response', async ({ page }) => {
    const original = Array.from({ length: 23 }, (_, i) => message(10 + i, 'История ' + (i + 1)))
    const a = message(33, 'A', landlord, '000033')
    const reply = message(34, 'B', tenant, '000033')
    const chat = await openChat(page, [...original].reverse(), reply, { holdSend: true })
    chat.receive([a])
    const sending = page.waitForRequest(request => request.method() === 'POST' && request.url().endsWith(endpoint))
    await chat.send()
    await sending
    await chat.poll()
    await expect(chat.bodies).toHaveText([...original.slice(3).map(row => row.body), 'A', 'B'])
    chat.releaseSend()
    await expect(page.getByLabel('Сообщение', { exact: true })).toHaveValue('')
    await page.getByRole('button', { name: 'Ранние сообщения' }).click()
    await expect(chat.bodies).toHaveText([...original.map(row => row.body), 'A', 'B'])
})

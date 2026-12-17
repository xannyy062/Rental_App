import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { env } from 'node:process'

const project = env.RENTAL_DEMO_PROJECT
const password = env.RENTAL_DEMO_PASSWORD
const button = (page, name) => page.getByRole('button', { name, exact: true })
const link = (page, name) => page.getByRole('link', { name, exact: true })
const input = (page, name) => page.getByLabel(name, { exact: true })
async function menu(page, name) {
    await button(page, 'Меню').click()
    await link(page.locator('.dropdown'), name).click()
}
async function signIn(page, role) {
    await page.goto('/login')
    await input(page, 'Электронная почта').fill(role + '@example.net')
    await input(page, 'Пароль').fill(password)
    await button(page, 'Войти').click()
    await expect(button(page, 'Выйти')).toBeVisible()
}
async function capture(page, name, info) {
    await page.evaluate(() => document.fonts.ready)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const mask = name === 'signed' ? [page.locator('a[href^="/housing/"]')] : []
    await page.screenshot({ path: '../tmp/zahodi-' + name + '-' + info.project.name + '.png', mask, maskColor: '#dedfe1' })
}
async function download(page, label) {
    const file = page.waitForEvent('download')
    await button(page, label).click()
    const result = await file
    const bytes = readFileSync(await result.path())
    expect(bytes.subarray(0, 5).toString()).toBe('%PDF-')
    if (label === 'Скачать итоговый PDF') {
        const url = await page.evaluate(data => URL.createObjectURL(
            new Blob([Uint8Array.from(data)], { type: 'application/pdf' }),
        ), Array.from(bytes))
        const viewer = await page.context().newPage()
        try {
            await viewer.goto(url)
            expect(await viewer.evaluate(() => document.contentType)).toBe('application/pdf')
            await expect.poll(() => viewer.frames().some(frame => frame.url().startsWith('chrome-extension:'))
                || viewer.locator('embed[type="application/pdf"]').count().then(count => count > 0),
            ).toBe(true)
        } finally {
            await viewer.close()
            await page.evaluate(value => URL.revokeObjectURL(value), url)
        }
    }
    await result.delete()
}
function beforePayment() {
    return execFileSync('docker', ['exec', project + '-api-1', 'python', '-c',
        'import time; print(time.time_ns())'], { encoding: 'utf8' }).trim()
}
async function sign(page, role, since) {
    await expect(input(page, 'Код из учебного письма')).toBeVisible()
    const readCode = `from pathlib import Path
import re,sys
for path in sorted(Path('/run/rental-demo-mails').glob('*.eml'),key=lambda p:p.stat().st_mtime,reverse=True):
    if path.stat().st_mtime_ns < int(sys.argv[2]):
        continue
    text=path.read_text()
    if 'To: '+sys.argv[1]+'@example.net' in text:
        print(re.search(r'Code: ([0-9]{6})',text)[1])
        break`
    let code
    await expect.poll(() => {
        code = execFileSync('docker', ['exec', project + '-api-1', 'python', '-c', readCode, role, since],
            { encoding: 'utf8' }).trim()
        return code.length
    }).toBe(6)
    await input(page, 'Код из учебного письма').fill(code)
    await button(page, 'Подписать договор').click()
    await expect(page.getByText(/Подпись от/).first()).toBeVisible()
}

test('published listing to two signatures, final PDF, complaint and refund', async ({ browser, page }, info) => {
    test.setTimeout(150000)
    if (!/^rental-demo-[a-f0-9]{8}$/.test(project) || !password) throw new Error('Prepare the local demo first')
    const owner = await browser.newPage()
    const moderator = await browser.newPage()
    const tenant = page
    const suffix = Date.now().toString().slice(-6)
    const street = info.project.name === 'desktop' ? 'ул. Пушкина' : 'ул. Чкалова'
    const description = 'Квартира рядом с парком. Кухня и отдельная спальня.'
    const errors = []
    for (const actor of [tenant, owner, moderator]) {
        actor.setDefaultTimeout(12000)
        actor.on('pageerror', e => errors.push(e.message))
        actor.on('response', r => {
            if (r.url().includes('/v1/') && r.status() >= 400) {
                console.log('HTTP', r.status(), new URL(r.url()).pathname.replaceAll(/[a-f0-9-]{36}/g, ':id'))
            }
        })
    }
    await signIn(owner, 'landlord')
    await link(owner.locator('main'), 'Моё жильё').click()
    await link(owner, 'Добавить объявление').click()
    for (const [field, value] of Object.entries({
        'Улица': street, 'Дом': '18', 'Квартира': suffix, 'Район': 'Центральный',
        'Описание': description, 'Правила проживания': 'Без курения', 'За ночь, ₽': '3200',
        'С': '2026-01-01', 'До (дата выезда)': '2099-12-31',
    })) await input(owner, field).fill(value)
    await owner.getByText('Место на карте').click()
    await input(owner, 'Широта').fill('54.982')
    await input(owner, 'Долгота').fill('73.391')
    await owner.locator('[type=file]').setInputFiles([5, 3, 1, 4].map(n => '../scripts/demo/room-' + n + '.jpg'))
    await expect(owner.getByAltText('Новое фото')).toHaveCount(4)
    await button(owner, 'Предпросмотр объявления').click()
    await expect(owner.getByRole('dialog')).toContainText(description)
    await expect(owner.getByRole('dialog')).not.toContainText(suffix)
    await button(owner, 'Закрыть').click()
    await button(owner, 'Отправить на проверку').click()
    await expect(owner.getByText(/На проверке/).first()).toBeVisible()
    await capture(owner, 'owner', info)

    await signIn(moderator, 'moderator')
    await link(moderator.locator('main'), 'Модерация').click()
    const review = moderator.locator('form').filter({ hasText: description }).first()
    await review.getByRole('combobox', { name: 'Решение' }).selectOption('APPROVED')
    await expect(review.locator('img')).toHaveCount(4)
    await capture(moderator, 'moderation', info)
    await button(review, 'Сохранить решение').click()
    await expect(moderator.getByText('Решение сохранено')).toBeVisible()

    await tenant.goto('/')
    await tenant.locator('article').filter({ hasText: street }).first().getByRole('link').click()
    await expect(tenant.getByText(description)).toBeVisible()
    const date = n => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10)
    await expect(input(tenant, 'Заезд')).toHaveValue('')
    await expect(button(tenant, 'Отправить заявку')).toBeDisabled()
    await input(tenant, 'Заезд').fill(date(8))
    await input(tenant, 'Выезд').fill(date(10))
    await expect(button(tenant, 'Отправить заявку')).toBeEnabled()
    await expect(tenant.getByText('2 ночи')).toBeVisible()
    await expect(tenant.locator('.booking-bar strong')).toHaveText('6 400 ₽')
    await tenant.getByRole('heading', { level: 1 }).click()
    await capture(tenant, 'housing', info)
    await button(tenant, 'Отправить заявку').click()
    await input(tenant, 'Электронная почта').fill('tenant@example.net')
    await input(tenant, 'Пароль').fill(password)
    await button(tenant, 'Войти').click()
    await expect(button(tenant, 'Отправить заявку')).toBeEnabled()
    await button(tenant, 'Написать владельцу').click()
    await input(tenant, 'Сообщение').fill('Уточните время заезда')
    await button(tenant, 'Отправить').click()
    await expect(tenant.getByText('Уточните время заезда')).toBeVisible()
    await menu(owner, 'Уведомления')
    await link(owner, 'Новое сообщение').first().click()
    await input(owner, 'Сообщение').fill('После 14 часов')
    await button(owner, 'Отправить').click()
    await expect(tenant.getByText('После 14 часов')).toBeVisible({ timeout: 10000 })
    await capture(tenant, 'chat', info)
    await tenant.goBack()
    await expect(tenant.locator('.booking-bar strong')).toHaveText('6 400 ₽')
    await button(tenant, 'Отправить заявку').click()
    await expect(tenant.getByRole('heading', { name: /Ждёт подтверждения/ })).toBeVisible()
    const booking = tenant.url().split('/').pop()
    await tenant.goBack()
    await expect(tenant.getByRole('alert')).toContainText('Эти даты недоступны')
    await expect(button(tenant, 'Отправить заявку')).toBeDisabled()
    await tenant.goForward()
    await menu(owner, 'Мои брони')
    await link(owner, 'Я сдаю').click()
    await owner.locator('a[href="/bookings/' + booking + '"]').click()
    await button(owner, 'Подтвердить заявку').click()
    await expect(button(owner, 'Скачать PDF')).toBeVisible({ timeout: 25000 })
    await menu(tenant, 'Уведомления')
    await tenant.locator('a[href="/bookings/' + booking + '"]').click()
    await download(tenant, 'Скачать PDF')
    const since = beforePayment()
    await tenant.getByRole('button', { name: /Оплатить/ }).click()
    await sign(tenant, 'tenant', since)
    await button(owner, 'Обновить').click()
    await sign(owner, 'landlord', since)
    await expect(button(tenant, 'Скачать итоговый PDF')).toBeVisible({ timeout: 25000 })
    await download(tenant, 'Скачать итоговый PDF')
    await capture(tenant, 'signed', info)
    await link(tenant, 'Пожаловаться на сделку').click()
    await input(tenant, 'Что произошло?').fill('Вопрос по условиям ' + suffix)
    await button(tenant, 'Отправить жалобу').click()
    await expect(tenant.getByText(/На рассмотрении/).first()).toBeVisible()
    await link(moderator, 'Жалобы').click()
    const complaint = moderator.locator('form').filter({ hasText: suffix })
    await complaint.getByRole('combobox', { name: 'Решение' }).selectOption('REFUND_BOOKING')
    await input(complaint, 'Обоснование').fill('Согласован полный возврат')
    await button(complaint, 'Сохранить решение').click()
    await expect(moderator.getByText('Решение сохранено')).toBeVisible()
    await menu(tenant, 'Мои брони')
    await tenant.locator('a[href="/bookings/' + booking + '"]').click()
    await expect(tenant.getByText(/Возврат ·/)).toBeVisible()
    await expect(tenant.getByText(/Отменена · Съёмщик/)).toBeVisible()
    await menu(owner, 'Моё жильё')
    const owned = owner.locator('.record').filter({ hasText: street }).first()
    await button(owned, 'Скрыть').click()
    await button(owned, 'Восстановить').click()
    await expect(button(owned, 'Скрыть')).toBeVisible()
    await link(owned, 'Редактировать').click()
    await expect(input(owner, 'Описание')).toHaveValue(description)
    await expect(input(owner, 'За ночь, ₽')).toHaveValue('3200.00')
    await expect(owner.getByAltText('Фото объявления')).toHaveCount(4)
    await input(owner, 'За месяц, ₽').fill('39000')
    await button(owner, 'Отправить на проверку').click()
    await expect(owned).toContainText('Версия 2')
    await expect(owned).toContainText('На проверке')
    await tenant.reload()
    await expect(tenant.getByText('Объявление больше не в каталоге')).toBeVisible()
    await expect(tenant.locator('.ticket a')).toHaveCount(0)
    await expect(tenant.getByText(/Возврат ·/)).toBeVisible()
    expect(errors).toEqual([])
    await owner.close()
    await moderator.close()
})

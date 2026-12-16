import { expect, test } from '@playwright/test'

async function fits(page) {
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
}

test('daily listings, filters, map and empty results on the local API', async ({ page }, info) => {
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    const button = name => page.getByRole('button', { name, exact: true })
    const response = page.waitForResponse(/\/v1\/listings\?/)
    await page.goto('/')
    const data = await (await response).json()
    expect(data.items.length).toBeGreaterThan(0)
    const cards = page.getByRole('article')
    await expect(cards).toHaveCount(data.items.length)
    await expect(cards.first()).toContainText(data.items[0].address.replace(/^Омск, /, ''))
    await expect(cards.first()).toContainText('за ночь')
    await expect.poll(() => page.locator('article img').evaluateAll(images =>
        images.filter(img => img.naturalWidth > 0 && img.getBoundingClientRect().top < innerHeight).length
    )).toBeGreaterThan(0)
    await page.waitForLoadState('networkidle')
    await page.evaluate(() => document.fonts.ready)
    await fits(page)
    await page.screenshot({ path: '../tmp/zahodi-catalog-' + info.project.name + '.png' })

    await button('Фильтры').click()
    await fits(page)
    const rooms = data.items[0].rooms
    await page.getByLabel('Количество комнат').fill(String(rooms))
    const filtered = page.waitForResponse(/\/v1\/listings\?.*rooms=/)
    await button('Найти жильё').click()
    const { items } = await (await filtered).json()
    expect(items.every(item => item.rooms === rooms)).toBe(true)
    await expect(cards).toHaveCount(items.length)
    await fits(page)
    await button('На карте').click()
    const pins = page.locator('.pin')
    const positions = items.filter(i => i.latitude != null && i.longitude != null)
    await expect(pins).toHaveCount(new Set(positions.map(i => [i.latitude, i.longitude].join())).size)
    await expect(page.locator('.leaflet-tile-loaded').first()).toBeVisible({ timeout: 12000 })
    await fits(page)
    for (const pin of await pins.all()) await pin.click({ trial: true })
    await pins.first().click()
    await page.locator('.leaflet-popup-content button').first().click()
    await expect(page.locator('article:focus')).toContainText(positions[0].address.replace(/^Омск, /, ''))

    await button('Фильтры').click()
    await page.getByLabel('До, ₽ за ночь').fill('0')
    await button('Найти жильё').click()
    await expect(page.getByText('Ничего не найдено')).toBeVisible()
    await expect(button('На карте')).toHaveCount(0)
    await button('Сбросить').click()
    await expect(cards).toHaveCount(data.items.length)
    expect(errors).toEqual([])
})

test('network failures leave working recovery actions', async ({ page }) => {
    const catalog = '**/v1/listings?*'
    await page.route(catalog, route => route.abort())
    await page.goto('/')
    await expect(page.getByRole('alert')).toContainText('Не удалось загрузить объявления')
    await page.unroute(catalog)
    await page.route('**/photos/*', route => route.abort())
    await page.route('https://tile.openstreetmap.org/**', route => route.abort())
    await page.getByText('Повторить').click()
    await expect(page.getByText('Нет фото').first()).toBeVisible()
    await page.getByText('На карте', { exact: true }).click()
    await expect(page.getByText(/Карта загрузилась не полностью/)).toBeVisible()
    await page.getByText('Списком', { exact: true }).click()
    await expect(page.getByRole('article').first()).toContainText('за ночь')
    await page.getByText('Фильтры', { exact: true }).click()
    await expect(page.getByRole('dialog')).toBeVisible()
})

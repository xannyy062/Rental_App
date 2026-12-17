import { expect, test } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useCatalog, defaults, filterError, located, price, searchParams, earliestCheckin, nextDay } from '../src/catalog'
import { listingError } from '../src/listing'

test('check-in switches to the next Omsk day at 14:00, including leap day', () => {
    expect(earliestCheckin(new Date('2032-02-29T07:59:59Z'))).toBe('2032-02-29')
    expect(earliestCheckin(new Date('2032-02-29T08:00:00Z'))).toBe('2032-03-01')
    expect(nextDay('2032-12-31')).toBe('2033-01-01')
    expect(nextDay('2032-02-31')).toBe('')
    expect(filterError({ start_date: '2032-02-31', end_date: '2032-03-06' })).toBeTruthy()
    expect(filterError({ min_rate: 'invalid' })).toBeTruthy()
})

test('editor handles adjacent periods, zero rates and incomplete coordinates', () => {
    const data = { latitude: 0, longitude: 0, photo_ids: ['id'], availability: [
        { start: '2032-01-05', end: '2032-01-09' }, { start: '2032-01-02', end: '2032-01-05' },
    ] }
    const rates = { daily: '1299,50', monthly: '' }
    expect(listingError(data, rates)).toBe('')
    expect(listingError(data, { daily: '0,00' })).toBeTruthy()
    expect(listingError({ ...data, longitude: null }, rates)).toBeTruthy()
    expect(listingError({ ...data, photo_ids: [] }, rates)).toBeTruthy()
    data.availability[1].end = '2032-01-06'
    expect(listingError(data, rates)).toContain('пересекаются')
})

test('search sends only daily rentals and the page size by default', () => {
    expect(searchParams(defaults()).toString()).toBe('rental_type=daily&limit=12')
})

test('filters preserve repeated codes, exact rates and opaque cursors', () => {
    const params = searchParams({ ...defaults(), rooms: 2, min_rate: '0',
        max_rate: '999999999999', amenity: ['wifi', 'kitchen'] }, 'a+b=')
    expect(params.getAll('amenity')).toEqual(['wifi', 'kitchen'])
    expect(params.get('min_rate')).toBe('0.00')
    expect(params.get('max_rate')).toBe('999999999999.00')
    expect(params.get('rooms')).toBe('2')
    expect(params.toString()).toContain('cursor=a%2Bb%3D')
})

test('incomplete and reversed ranges are rejected, equal prices are allowed', () => {
    expect(filterError({ start_date: '2030-01-01' })).toBeTruthy()
    expect(filterError({ start_date: '2030-01-01', end_date: '2030-01-01' })).toBeTruthy()
    expect(filterError({ min_rate: '10', max_rate: '9' })).toBeTruthy()
    expect(filterError({ min_rate: '10', max_rate: '10' })).toBe('')
})

test('the date range allows 366 nights, not 367', () => {
    expect(filterError({ start_date: '2032-01-01', end_date: '2033-01-01' })).toBe('')
    expect(filterError({ start_date: '2032-01-01', end_date: '2033-01-02' })).toBeTruthy()
})

test('a monthly rate never appears as the nightly price', () => {
    const tariffs = [{ type: 'monthly', rate: '40000.00' }]
    expect(price({ tariffs })).toBe('')
    tariffs.push({ type: 'daily', rate: '3120.50' })
    expect(price({ tariffs }).replaceAll(/\s/g, '')).toEqual('3120,5₽')
})

test('both coordinates must be present and in range', () => {
    expect(located({ latitude: 55, longitude: 73 })).toBe(true)
    expect(located({ latitude: null, longitude: 73 })).toBe(false)
    expect(located({ latitude: 55 })).toBe(false)
    expect(located({ latitude: 91, longitude: 73 })).toBe(false)
})

test('shortlist holds three unique listings and releases a slot on removal', () => {
    setActivePinia(createPinia())
    const store = useCatalog()
    for (const id of [1, 2, 3, 4]) store.toggle({ id })
    expect(store.selection.map(row => row.id)).toEqual([1, 2, 3])
    store.toggle({ id: 2 })
    store.toggle({ id: 4 })
    expect(store.selection.map(row => row.id)).toEqual([1, 3, 4])
})

test('inspection uses explicit dates only and keeps the original query intact', () => {
    setActivePinia(createPinia())
    const store = useCatalog()
    expect(store.housing('a').query.start).toBeUndefined()
    store.trip = { id: 'a', rental_type: 'monthly', start_date: '2031-02-01', end_date: '2031-03-01' }
    expect(store.housing('b', 'compare').query.tariff).toBe('monthly')
    expect(store.housing('a').query.start).toBe('2031-02-01')
    expect(store.housing('b').query.start).toBeUndefined()
    expect(store.filters).toEqual(defaults())
})

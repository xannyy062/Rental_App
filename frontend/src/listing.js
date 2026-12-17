export function listingError(data, rates) {
    const present = value => value !== null && value !== ''
    if (present(data.latitude) !== present(data.longitude)) {
        return 'В разделе «Место на карте» укажите обе координаты или очистите обе.'
    }
    const amounts = Object.values(rates).filter(present)
    if (!amounts.length) return 'Укажите хотя бы один тариф'
    if (amounts.some(rate => !/[1-9]/.test(rate))) return 'Цена должна быть больше нуля.'
    const periods = [...data.availability].sort((a, b) => a.start.localeCompare(b.start))
    for (const [i, period] of periods.entries()) {
        if (period.start >= period.end) return 'Дата выезда должна быть позже начала периода.'
        if (i && periods[i - 1].end > period.start) return 'Свободные периоды пересекаются. Проверьте даты.'
    }
    if (!data.photo_ids.length) return 'Добавьте хотя бы одно фото'
    return ''
}

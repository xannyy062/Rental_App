import Ajv from 'ajv/dist/2020'
import addFormats from 'ajv-formats'

const ajv = addFormats(new Ajv())
ajv.addKeyword('components')
const checkCatalog = ajv.compile(__CATALOG__)
const checkDetails = ajv.compile(__DETAILS__)
const checkAmenities = ajv.compile(__AMENITIES__)

async function read(path, validate, signal) {
    const timeout = AbortSignal.timeout(12000)
    const response = await fetch('/v1/' + path, {
        signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    })
    if (!response.ok) throw new Error('HTTP ' + response.status)
    const data = await response.json()
    if (!validate(data)) throw new Error('Unexpected API response')
    return data
}

export const getAmenities = () => read('amenities', checkAmenities)
export const getDetails = (id, signal) => read('listings/' + id, checkDetails, signal)
export const findListings = (query, signal) => read('listings?' + query, checkCatalog, signal)

import http from 'k6/http';
import { check } from 'k6';

const base = __ENV.BASE_URL || 'http://127.0.0.1:8080';
if (!/^http:\/\/(127\.0\.0\.1|localhost):[0-9]{1,5}$/.test(base)) {
    throw new Error('Use an isolated local Rental App instance on loopback.');
}

const mode = __ENV.LR05_MODE || 'smoke';
if (!['smoke', 'warmup', 'profile'].includes(mode)) {
    throw new Error('Set LR05_MODE to smoke, warmup or profile.');
}
const seconds = mode === 'profile' ? 300 : 30;
const rate = 20;
const expectedRequests = rate * seconds;
const url = `${base}/v1/listings?district=Benchmark&rental_type=daily&limit=20`;
const dates = '&start_date=2090-02-01&end_date=2090-02-03';
const occupied = '6aa7f295-1d11-913f-f963-92a1b5bc9ed5';
const free = '8143a21a-e093-71db-9805-4db87277ebdb';
const request = (target, phase) => http.get(target, { timeout: '3s', tags: { phase } });
const ids = (response) => response.json('items').map((item) => item.id);

export const options = {
    scenarios: {
        catalog: {
            executor: 'constant-arrival-rate',
            rate,
            timeUnit: '1s',
            duration: `${seconds}s`,
            gracefulStop: '5s',
            preAllocatedVUs: 20,
            maxVUs: 70,
        },
    },
    thresholds: mode === 'warmup' ? {} : {
        'http_req_duration{phase:catalog}': ['p(95)<=500'],
        'http_req_failed{phase:catalog}': ['rate==0'],
        // k6 may report the iteration at the measurement boundary.
        'http_reqs{phase:catalog}': [`count>=${expectedRequests - 1}`, `count<=${expectedRequests + 1}`],
        checks: ['rate==1'],
        dropped_iterations: ['count==0'],
    },
};

export function setup() {
    const probe = `${url}&rooms=2`;
    const unfiltered = ids(request(probe, 'preflight'));
    const filtered = ids(request(`${probe}${dates}`, 'preflight'));
    if (unfiltered.length !== 2 || !unfiltered.includes(occupied) ||
        !unfiltered.includes(free) || filtered.length !== 1 || filtered[0] !== free) {
        throw new Error('Availability preflight failed: expected only the free probe for the selected dates.');
    }
}

export default function () {
    const response = request(`${url}${dates}`, 'catalog');
    check(response, {
        'returns a nonempty catalog page': (r) =>
            r.status === 200 && Array.isArray(r.json('items')) && r.json('items').length > 0,
    });
}

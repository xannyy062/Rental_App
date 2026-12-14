import http from 'k6/http';
import { check } from 'k6';

const base = __ENV.BASE_URL || 'http://127.0.0.1:8080';
if (!/^http:\/\/(127\.0\.0\.1|localhost):[0-9]{1,5}$/.test(base)) {
    throw new Error('Use an isolated local Rental App instance on loopback.');
}

export const options = {
    scenarios: {
        catalog: {
            executor: 'constant-arrival-rate',
            rate: 20,
            timeUnit: '1s',
            duration: '30s',
            preAllocatedVUs: 15,
            maxVUs: 30,
        },
    },
    thresholds: {
        http_req_duration: ['p(95)<=500'],
        http_req_failed: ['rate==0'],
        checks: ['rate==1'],
        dropped_iterations: ['count==0'],
    },
};

export default function () {
    const response = http.get(
        `${base}/v1/listings?district=Benchmark&rental_type=daily&start_date=2090-02-01&end_date=2090-02-03&limit=20`,
        { timeout: '3s' },
    );
    check(response, {
        'returns a nonempty catalog page': (r) =>
            r.status === 200 && Array.isArray(r.json('items')) && r.json('items').length > 0,
    });
}

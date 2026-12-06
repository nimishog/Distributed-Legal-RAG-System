// ==========================================
// Distributed Legal RAG - k6 Load Test
// ==========================================
//
// Target: 10,000 users each asking a question every 5 s = 2,000 requests/s.
// Run the full-scale test against the isolated *loadtest* stack (LLM_MODE=mock)
// from a machine with enough CPU and bandwidth -- NOT from a laptop/WSL host that
// is also running the stack:
//
//   k6 run -e SCENARIO=users_10k -e UNIQUE=true -e BASE_URL=<gateway-url> k6-load-test.js
//
// UNIQUE=true appends a nonce to every question so requests bypass the answer
// cache and exercise embedding + sharded search. Without it, the test mostly
// measures cache hits (which is also worth knowing).
//
// ENDPOINT=search targets POST /api/search (embedding + sharded search, no
// LLM) -- the right endpoint for a "retrieval throughput" number.
// ENDPOINT=ask (default) targets POST /api/ask (full RAG, mock LLM in the
// loadtest stack).
//
// users_10k runs in phases: warmup (low rate, primes Lambda instances) ->
// ramp -> steady (held at TARGET_RPS) -> rampdown. Every request is tagged
// with its phase; pass/fail thresholds apply to the STEADY phase only, while
// warmup and ramp latencies (cold starts) are reported as separate numbers.
//
// The default scenario is the small, safe "smoke" run.
// ==========================================

import http from 'k6/http';
import exec from 'k6/execution';
import { check, sleep, group } from 'k6';
import { Rate, Trend, Counter } from 'k6/metrics';
import { SharedArray } from 'k6/data';
import { textSummary } from 'https://jslib.k6.io/k6-summary/0.0.2/index.js';

// ==========================================
// Configuration
// ==========================================

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const SCENARIO = __ENV.SCENARIO || 'smoke';
const UNIQUE = (__ENV.UNIQUE || 'false') === 'true';
const TARGET_RPS = Number(__ENV.TARGET_RPS || 2000);
const ENDPOINT = __ENV.ENDPOINT || 'ask';
const SEARCH_TOP_K = Number(__ENV.SEARCH_TOP_K || 10);
if (!['ask', 'search'].includes(ENDPOINT)) {
  throw new Error(`Unknown ENDPOINT: ${ENDPOINT} (expected ask or search)`);
}

// users_10k phases (durations accept s/m/h suffixes).
const WARMUP_RPS = Number(__ENV.WARMUP_RPS || 50);
const WARMUP_DURATION = __ENV.WARMUP_DURATION || '2m';
const RAMP_DURATION = __ENV.RAMP_DURATION || '5m';
const HOLD_DURATION = __ENV.HOLD_DURATION || '10m';
const RAMPDOWN_DURATION = __ENV.RAMPDOWN_DURATION || '2m';

function durationMs(text) {
  const m = /^(\d+(?:\.\d+)?)(ms|s|m|h)$/.exec(String(text).trim());
  if (!m) throw new Error(`Bad duration: ${text}`);
  const unit = { ms: 1, s: 1000, m: 60000, h: 3600000 }[m[2]];
  return Number(m[1]) * unit;
}

// Phase boundaries in ms since the scenario started.
const PHASE_ENDS = (() => {
  const warmup = durationMs(WARMUP_DURATION);
  const ramp = warmup + durationMs(RAMP_DURATION);
  const steady = ramp + durationMs(HOLD_DURATION);
  return { warmup, ramp, steady };
})();

function currentPhase() {
  if (SCENARIO !== 'users_10k') return 'all';
  const elapsed = Date.now() - exec.scenario.startTime;
  if (elapsed < PHASE_ENDS.warmup) return 'warmup';
  if (elapsed < PHASE_ENDS.ramp) return 'ramp';
  if (elapsed < PHASE_ENDS.steady) return 'steady';
  return 'rampdown';
}

const MAX_VUS = Number(__ENV.MAX_VUS || 10000);
const SOAK_VUS = Number(__ENV.SOAK_VUS || 1000);
const SMOKE_VUS = Number(__ENV.SMOKE_VUS || 5);
const SPIKE_VUS = Number(__ENV.SPIKE_VUS || 5000);

const API_KEY = __ENV.API_KEY || '';

const THINK_MIN = Number(__ENV.THINK_MIN || 0.5);
const THINK_MAX = Number(__ENV.THINK_MAX || 2.5);

const P95_THRESHOLD = Number(__ENV.P95_THRESHOLD || 800);
const ERROR_RATE_THRESHOLD = Number(__ENV.ERROR_RATE_THRESHOLD || 0.01);

const REQUEST_TIMEOUT_MS = Number(__ENV.REQUEST_TIMEOUT_MS || 30000);

// Legal questions
const LEGAL_QUESTIONS = new SharedArray('questions', function() {
  return [
    // Matches the corpus: Victorian (Australia) Criminal Charge Book.
    "What must the prosecution prove for the offence of theft?",
    "How should the jury be directed on self-defence?",
    "What are the elements of recklessly causing serious injury?",
    "When is a tendency evidence direction required?",
    "What is the test for intoxication in relation to intention?",
    "How is the defence of duress defined in Victoria?",
    "What must be proved for murder by unlawful and dangerous act?",
    "When can a jury use evidence of incriminating conduct?",
    "What are the elements of aggravated burglary?",
    "How should a judge direct the jury on identification evidence?"
  ];
});

// Custom metrics
const errorRate = new Rate('errors');
const requestDuration = new Trend('request_duration');
const searchLatency = new Trend('search_latency');
const llmLatency = new Trend('llm_latency');
const embedLatency = new Trend('embed_latency');
const totalRequests = new Counter('total_requests');
const successfulRequests = new Counter('successful_requests');
const emptyResults = new Rate('empty_results');
const throttled = new Rate('throttled');       // 429 (Lambda concurrency cap) / 503 (fast-fail)
const cacheHits = new Rate('cache_hits');

const SCENARIOS = {
  smoke: {
    executor: 'constant-vus',
    vus: SMOKE_VUS,
    duration: __ENV.SMOKE_DURATION || '3m',
  },
  load: {
    executor: 'ramping-vus',
    startVUs: 0,
    stages: [
      { duration: '2m', target: 50 },
      { duration: '5m', target: 50 },
      { duration: '2m', target: 0 },
    ],
  },
  stress: {
    executor: 'ramping-vus',
    startVUs: 0,
    stages: [
      { duration: '1m', target: 100 },
      { duration: '2m', target: 200 },
      { duration: '1m', target: 300 },
      { duration: '1m', target: 0 },
    ],
  },
  // 10k users x 1 query / 5 s. An arrival-rate executor models this
  // directly: k6 keeps starting 2,000 iterations/s regardless of latency,
  // using up to maxVUs concurrent VUs.
  users_10k: {
    executor: 'ramping-arrival-rate',
    startRate: 0,
    timeUnit: '1s',
    preAllocatedVUs: Number(__ENV.PREALLOCATED_VUS || 2000),
    maxVUs: MAX_VUS,
    stages: [
      { duration: WARMUP_DURATION, target: WARMUP_RPS },   // warmup: prime instances
      { duration: RAMP_DURATION, target: TARGET_RPS },     // ramp
      { duration: HOLD_DURATION, target: TARGET_RPS },     // steady (thresholds apply here)
      { duration: RAMPDOWN_DURATION, target: 0 },          // rampdown
    ],
  },
  ramp_10k: {
    executor: 'ramping-vus',
    startVUs: 0,
    stages: [
      { duration: '5m', target: MAX_VUS },
      { duration: '10m', target: MAX_VUS },
      { duration: '2m', target: 0 },
    ],
    gracefulRampDown: '30s',
  },
  spike_test: {
    executor: 'ramping-vus',
    startVUs: 0,
    stages: [
      { duration: '30s', target: 100 },
      { duration: '1m', target: SPIKE_VUS },
      { duration: '2m', target: SPIKE_VUS },
      { duration: '30s', target: 0 },
    ],
  },
  soak_test: {
    executor: 'constant-vus',
    vus: SOAK_VUS,
    duration: __ENV.SOAK_DURATION || '30m',
  },
};

if (!SCENARIOS[SCENARIO]) {
  throw new Error(`Unknown SCENARIO: ${SCENARIO}`);
}

// Pass/fail thresholds. For users_10k they apply to the steady phase only;
// warmup/ramp get lenient "report-only" thresholds so k6 still prints their
// latencies (cold starts) as separate rows in the summary.
function buildThresholds() {
  if (SCENARIO !== 'users_10k') {
    return {
      'http_req_duration': [`p(95)<${P95_THRESHOLD}`],
      'errors': [`rate<${ERROR_RATE_THRESHOLD}`],
      'http_req_failed': [`rate<${ERROR_RATE_THRESHOLD}`],
      'checks': ['rate>0.99'],
      'empty_results': ['rate<0.10'],
      'throttled': ['rate<0.01'],
    };
  }
  const reportOnly = `p(95)<${REQUEST_TIMEOUT_MS}`;
  return {
    'http_req_duration{phase:steady}': [`p(95)<${P95_THRESHOLD}`],
    'http_req_failed{phase:steady}': [`rate<${ERROR_RATE_THRESHOLD}`],
    'errors{phase:steady}': [`rate<${ERROR_RATE_THRESHOLD}`],
    'throttled{phase:steady}': ['rate<0.01'],
    'checks{phase:steady}': ['rate>0.99'],
    'empty_results{phase:steady}': ['rate<0.10'],
    'http_req_duration{phase:warmup}': [reportOnly],
    'http_req_duration{phase:ramp}': [reportOnly],
    'errors{phase:ramp}': ['rate<1'],
    'throttled{phase:ramp}': ['rate<1'],
    // Report-only: steady-phase request count -> achieved req/s.
    'http_reqs{phase:steady}': ['count>=0'],
  };
}

export const options = {
  scenarios: {
    [SCENARIO]: SCENARIOS[SCENARIO],
  },
  thresholds: buildThresholds(),
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)'],
};

function getRandomQuestion() {
  const q = LEGAL_QUESTIONS[Math.floor(Math.random() * LEGAL_QUESTIONS.length)];
  // A nonce makes every question unique so it misses the answer cache.
  return UNIQUE ? `${q} (ref ${__VU}-${__ITER}-${Math.random().toString(36).slice(2, 8)})` : q;
}

function buildHeaders() {
  const h = {
    'Content-Type': 'application/json',
    'Accept': 'application/json',
  };
  if (API_KEY) h['X-API-Key'] = API_KEY;
  return h;
}

function parseBody(res) {
  try {
    return res.body ? JSON.parse(res.body) : null;
  } catch (e) {
    return null;
  }
}

function askRequest(question, params, tags) {
  const payload = JSON.stringify({ question, top_k: 5, include_citations: true });
  const res = http.post(`${BASE_URL}/api/ask`, payload, params);
  const body = parseBody(res);
  const success = check(res, {
    'status is 200': (r) => r.status === 200,
    'has answer': () => body && typeof body.answer === 'string' && body.answer.length > 0,
    'has citations array': () => body && Array.isArray(body.citations),
    'response within timeout': (r) => r.timings.duration < REQUEST_TIMEOUT_MS,
    'has search_results_count': () => body && typeof body.search_results_count === 'number',
  }, tags);
  if (body && typeof body.cached === 'boolean') cacheHits.add(body.cached, tags);
  if (success) {
    if (body.search_latency_ms) searchLatency.add(body.search_latency_ms, tags);
    if (body.llm_latency_ms) llmLatency.add(body.llm_latency_ms, tags);
    emptyResults.add(body.search_results_count === 0, tags);
  }
  return { res, body, success };
}

function searchRequest(question, params, tags) {
  const payload = JSON.stringify({ question, top_k: SEARCH_TOP_K });
  const res = http.post(`${BASE_URL}/api/search`, payload, params);
  const body = parseBody(res);
  const success = check(res, {
    'status is 200': (r) => r.status === 200,
    'has results array': () => body && Array.isArray(body.results),
    'response within timeout': (r) => r.timings.duration < REQUEST_TIMEOUT_MS,
  }, tags);
  if (success) {
    if (typeof body.search_latency_ms === 'number') searchLatency.add(body.search_latency_ms, tags);
    if (typeof body.embed_latency_ms === 'number') embedLatency.add(body.embed_latency_ms, tags);
    emptyResults.add(body.results.length === 0, tags);
  }
  return { res, body, success };
}

export default function () {
  const question = getRandomQuestion();
  const tags = { phase: currentPhase(), endpoint: ENDPOINT };

  group(ENDPOINT === 'search' ? 'Legal RAG Search' : 'Legal RAG Query', function () {
    const params = {
      headers: buildHeaders(),
      timeout: `${REQUEST_TIMEOUT_MS}ms`,
      tags,
    };
    const { res, success } = ENDPOINT === 'search'
      ? searchRequest(question, params, tags)
      : askRequest(question, params, tags);

    requestDuration.add(res.timings.duration, tags);
    totalRequests.add(1, tags);
    errorRate.add(!success, tags);
    throttled.add(res.status === 429 || res.status === 503, tags);

    if (success) {
      successfulRequests.add(1, tags);
    } else if (res.status !== 200 && Math.random() < 0.01) {
      console.error(`Request failed (${tags.phase}): ${res.status} - ${String(res.body).substring(0, 200)}`);
    }
  });

  // Arrival-rate scenarios pace themselves; think time only applies to VU-based ones.
  if (SCENARIO !== 'users_10k') {
    sleep(THINK_MIN + Math.random() * (THINK_MAX - THINK_MIN));
  }
}

export function setup() {
  console.log(`Starting load test against: ${BASE_URL}`);
  console.log(`Scenario: ${SCENARIO} | endpoint: /api/${ENDPOINT} | unique questions: ${UNIQUE}`);
  if (SCENARIO === 'users_10k') {
    console.log(`Phases: warmup ${WARMUP_DURATION} @ ${WARMUP_RPS}/s -> ramp ${RAMP_DURATION} -> ` +
                `steady ${HOLD_DURATION} @ ${TARGET_RPS}/s -> rampdown ${RAMPDOWN_DURATION}`);
  }
  console.log(`MAX_VUS: ${MAX_VUS}`);

  if (SCENARIO === 'users_10k' || SCENARIO === 'ramp_10k') {
    console.warn('WARNING: full-scale run. Target the loadtest stack (LLM_MODE=mock) from a dedicated load generator.');
  }

  // Generous timeout: the first call may cold-start gateway, router and shards.
  const health = http.get(`${BASE_URL}/health`, { timeout: '30s' });
  if (health.status !== 200) {
    throw new Error(`Preflight failed: /health returned ${health.status}`);
  }
  console.log('Health check passed - services are up');

  if (__ENV.PREFLIGHT_ASK === 'true') {
    const res = http.post(`${BASE_URL}/api/ask`, JSON.stringify({ question: LEGAL_QUESTIONS[0], top_k: 1 }), { headers: buildHeaders(), timeout: '30s' });
    if (res.status !== 200) {
      throw new Error(`Preflight /api/ask failed: ${res.status}`);
    }
  }

  return { startTime: new Date().toISOString() };
}

export function teardown(data) {
  const duration = (new Date() - new Date(data.startTime)) / 1000;
  console.log(`Load test completed in ${duration.toFixed(1)}s`);
}

export function handleSummary(data) {
  const summary = {
    'stdout': textSummary(data, { indent: ' ', enableColors: true }),
    [__ENV.SUMMARY_PATH || 'summary.json']: JSON.stringify(data, null, 2),
  };
  return summary;
}

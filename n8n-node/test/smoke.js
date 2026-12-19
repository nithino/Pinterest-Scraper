// Smoke test: runs the node's execute() with a minimal fake n8n context against a live service.
// Usage: PS_URL=http://localhost:8000 PS_KEY=... node test/smoke.js
const { PinterestScraper } = require('../dist/nodes/PinterestScraper/PinterestScraper.node.js');
const URL_ = process.env.PS_URL || 'http://127.0.0.1:8125', KEY = process.env.PS_KEY || 'k';

function ctx(params) {
  return {
    getInputData: () => [{ json: {} }],
    getCredentials: async () => ({ apiUrl: URL_, apiKey: KEY }),
    getNodeParameter: (n, _i, d) => (n in params ? params[n] : d),
    getNode: () => ({ name: 'Pinterest Scraper' }),
    continueOnFail: () => false,
    helpers: {
      httpRequestWithAuthentication: async (_c, o) => {
        const u = new URL(o.url); Object.entries(o.qs || {}).forEach(([k, v]) => u.searchParams.set(k, v));
        const r = await fetch(u, { method: o.method, headers: { 'X-API-Key': KEY, 'content-type': 'application/json' }, body: o.body ? JSON.stringify(o.body) : undefined });
        if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
        return r.json();
      },
      returnJsonArray: (d) => (Array.isArray(d) ? d : [d]).map((json) => ({ json })),
      constructExecutionMetaData: (x) => x,
    },
  };
}
const run = async (params) => (await new PinterestScraper().execute.call(ctx(params)))[0].map((x) => x.json);
const assert = (c, m) => { if (!c) { console.error('FAIL', m); process.exit(1); } console.log('ok  ', m); };

(async () => {
  const cfg = await run({ operation: 'getConfig' });
  assert(cfg[0].caps.max_limit > 0, 'getConfig');
  const pins = await run({ operation: 'search', target: 'ceramic mug', limit: 3, output: 'perPin', waitForCompletion: true, timeout: 120, options: { delay: 0.5 } });
  assert(pins.length === 3 && pins[0].image_url && pins[0]._job_id && !pins[0].image_variants, 'search -> 3 items per pin (compact)');
  const single = await run({ operation: 'search', target: 'ceramic mug', limit: 2, output: 'single', waitForCompletion: true, timeout: 120, options: { full: true, delay: 0.5 } });
  assert(single.length === 1 && single[0].pins.length === 2 && single[0].pins[0].image_variants, 'single output + full pin data');
  const started = await run({ operation: 'search', target: 'teapot', limit: 2, waitForCompletion: false, options: { delay: 0.5 } });
  assert(started[0].job_id, 'async start returns job_id');
  const res = await run({ operation: 'getJobResults', jobId: started[0].job_id, listLimit: 10, output: 'perPin' });
  const job = await run({ operation: 'getJob', jobId: started[0].job_id });
  assert(job[0].job_id === started[0].job_id, `getJob (${job[0].status}) / getJobResults (${res.length} pins)`);
  const sug = await run({ operation: 'suggest', prefix: 'mug' });
  assert(sug.length > 0 && sug[0].text, 'suggest');
})().catch((e) => { console.error('FAIL', e.message); process.exit(1); });

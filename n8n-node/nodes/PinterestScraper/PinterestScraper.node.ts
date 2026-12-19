import {
	NodeConnectionTypes,
	NodeOperationError,
	type IDataObject,
	type IExecuteFunctions,
	type IHttpRequestOptions,
	type INodeExecutionData,
	type INodeType,
	type INodeTypeDescription,
} from 'n8n-workflow';

const SCRAPE_OPS = ['search', 'board', 'pins', 'related'];
const MODE: Record<string, string> = { search: 'search', board: 'board', pins: 'pin', related: 'related' };
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export class PinterestScraper implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'Pinterest Scraper',
		name: 'pinterestScraper',
		icon: 'file:pinterest.svg',
		group: ['input'],
		version: 1,
		subtitle: '={{$parameter["operation"]}}',
		description: 'Search Pinterest, scrape boards and pins via a self-hosted Pinterest Scraper service',
		defaults: { name: 'Pinterest Scraper' },
		inputs: [NodeConnectionTypes.Main],
		outputs: [NodeConnectionTypes.Main],
		usableAsTool: true,
		credentials: [{ name: 'pinterestScraperApi', required: true }],
		properties: [
			{
				displayName: 'Operation',
				name: 'operation',
				type: 'options',
				noDataExpression: true,
				default: 'search',
				options: [
					{ name: 'Cancel Job', value: 'cancelJob', action: 'Cancel a job' },
					{ name: 'Get Config', value: 'getConfig', action: 'Get server defaults and caps' },
					{ name: 'Get Job', value: 'getJob', action: 'Get job status' },
					{ name: 'Get Job Results', value: 'getJobResults', action: 'Get the pins of a job' },
					{ name: 'Get Pins', value: 'pins', action: 'Get specific pins by id or URL' },
					{ name: 'List Saved Pins', value: 'gallery', action: 'List pins saved on the server' },
					{ name: 'Related Pins', value: 'related', action: 'Get visually similar pins' },
					{ name: 'Scrape Board', value: 'board', action: 'Scrape a board' },
					{ name: 'Search Pins', value: 'search', action: 'Search pins by keyword' },
					{ name: 'Suggest Queries', value: 'suggest', action: 'Get search suggestions' },
				],
			},
			{
				displayName: 'Query',
				name: 'target',
				type: 'string',
				default: '',
				required: true,
				placeholder: 'minimalist desk setup',
				description: 'Search keywords. Comma-separated values are NOT split: one query per node run.',
				displayOptions: { show: { operation: ['search'] } },
			},
			{
				displayName: 'Board URL',
				name: 'target',
				type: 'string',
				default: '',
				required: true,
				placeholder: 'https://www.pinterest.com/<user>/<board>/',
				displayOptions: { show: { operation: ['board'] } },
			},
			{
				displayName: 'Pin IDs or URLs',
				name: 'target',
				type: 'string',
				default: '',
				required: true,
				description: 'Comma-separated pin ids, /pin/ URLs or pin.it links',
				displayOptions: { show: { operation: ['pins'] } },
			},
			{
				displayName: 'Pin ID or URL',
				name: 'target',
				type: 'string',
				default: '',
				required: true,
				displayOptions: { show: { operation: ['related'] } },
			},
			{
				displayName: 'Prefix',
				name: 'prefix',
				type: 'string',
				default: '',
				required: true,
				description: 'At least 2 characters',
				displayOptions: { show: { operation: ['suggest'] } },
			},
			{
				displayName: 'Job ID',
				name: 'jobId',
				type: 'string',
				default: '',
				required: true,
				displayOptions: { show: { operation: ['getJob', 'getJobResults', 'cancelJob'] } },
			},
			{
				displayName: 'Limit',
				name: 'limit',
				type: 'number',
				typeOptions: { minValue: 1 },
				default: 25,
				description: 'Max number of pins to collect per target (server caps apply)',
				displayOptions: { show: { operation: ['search', 'board', 'related'] } },
			},
			{
				displayName: 'Limit',
				name: 'listLimit',
				type: 'number',
				typeOptions: { minValue: 1 },
				default: 50,
				description: 'Max number of results to return',
				displayOptions: { show: { operation: ['getJobResults', 'gallery'] } },
			},
			{
				displayName: 'Output',
				name: 'output',
				type: 'options',
				default: 'perPin',
				options: [
					{ name: 'One Item per Pin', value: 'perPin' },
					{ name: 'Single Item (Job + Pins Array)', value: 'single' },
				],
				displayOptions: { show: { operation: [...SCRAPE_OPS, 'getJobResults', 'gallery'] } },
			},
			{
				displayName: 'Wait for Completion',
				name: 'waitForCompletion',
				type: 'boolean',
				default: true,
				description: 'Whether to block until the job finishes. If off, returns the job (with job_id) immediately.',
				displayOptions: { show: { operation: SCRAPE_OPS } },
			},
			{
				displayName: 'Timeout (Seconds)',
				name: 'timeout',
				type: 'number',
				default: 300,
				displayOptions: { show: { operation: SCRAPE_OPS, waitForCompletion: [true] } },
			},
			{
				displayName: 'Options',
				name: 'options',
				type: 'collection',
				placeholder: 'Add Option',
				default: {},
				displayOptions: { show: { operation: SCRAPE_OPS } },
				description: 'Anything left unset uses the server default (see the Get Config operation)',
				options: [
					{ displayName: 'Batch Size', name: 'batch_size', type: 'number', default: 10, description: 'Save metadata to disk every N pins' },
					{ displayName: 'Dedup', name: 'dedup', type: 'boolean', default: false, description: 'Whether to skip pins already collected by earlier jobs' },
					{ displayName: 'Delay (Seconds)', name: 'delay', type: 'number', default: 1, description: 'Seconds between Pinterest API pages' },
					{ displayName: 'Download Images', name: 'download', type: 'boolean', default: false, description: 'Whether to save original-quality images on the server' },
					{ displayName: 'Fetch Details', name: 'details', type: 'boolean', default: false, description: 'Whether to refresh per-pin stats (slower; often a no-op, see the service README)' },
					{ displayName: 'Full Pin Data', name: 'full', type: 'boolean', default: false, description: 'Whether to include every image-size variant' },
					{ displayName: 'Jitter (Seconds)', name: 'jitter', type: 'number', default: 0.5 },
					{ displayName: 'Min Height', name: 'min_height', type: 'number', default: 0, description: 'Skip image downloads below this height' },
					{ displayName: 'Min Width', name: 'min_width', type: 'number', default: 0, description: 'Skip image downloads below this width' },
					{ displayName: 'Proxy', name: 'proxy', type: 'string', default: '', description: 'Only honoured if the server sets PS_ALLOW_REQUEST_PROXY=true' },
					{ displayName: 'Workers', name: 'workers', type: 'number', default: 4, description: 'Concurrent threads for details and downloads' },
				],
			},
		],
	};

	async execute(this: IExecuteFunctions): Promise<INodeExecutionData[][]> {
		const items = this.getInputData();
		const out: INodeExecutionData[] = [];
		const cred = await this.getCredentials('pinterestScraperApi');
		const base = String(cred.apiUrl).replace(/\/+$/, '');

		const api = async (method: 'GET' | 'POST', path: string, qs: IDataObject = {}, body?: IDataObject) => {
			const opts: IHttpRequestOptions = { method, url: `${base}${path}`, qs, json: true, timeout: 120000 };
			if (body) opts.body = body;
			return (await this.helpers.httpRequestWithAuthentication.call(this, 'pinterestScraperApi', opts)) as IDataObject;
		};
		const push = (data: IDataObject | IDataObject[], i: number) =>
			out.push(...this.helpers.constructExecutionMetaData(this.helpers.returnJsonArray(data), { itemData: { item: i } }));

		const emitPins = (res: IDataObject, i: number, output: string) => {
			const pins = (res.pins as IDataObject[]) ?? [];
			const meta = { ...res };
			delete meta.pins;
			if (output === 'single') return push({ ...meta, pins }, i);
			return push(pins.map((p) => ({ ...p, _job_id: meta.job_id ?? null })), i);
		};

		for (let i = 0; i < items.length; i++) {
			try {
				const op = this.getNodeParameter('operation', i) as string;

				if (op === 'getConfig') { push(await api('GET', '/v1/config'), i); continue; }
				if (op === 'suggest') {
					const r = await api('GET', '/v1/suggest', { q: this.getNodeParameter('prefix', i) as string });
					push((r.suggestions as IDataObject[]) ?? [], i); continue;
				}
				if (op === 'cancelJob') {
					push(await api('POST', `/v1/jobs/${this.getNodeParameter('jobId', i)}/cancel`), i); continue;
				}
				if (op === 'getJob') {
					push(await api('GET', `/v1/jobs/${this.getNodeParameter('jobId', i)}`), i); continue;
				}
				if (op === 'getJobResults') {
					const res = await api('GET', `/v1/jobs/${this.getNodeParameter('jobId', i)}/result`,
						{ compact: true, limit: this.getNodeParameter('listLimit', i) as number });
					emitPins(res, i, this.getNodeParameter('output', i) as string); continue;
				}
				if (op === 'gallery') {
					const res = await api('GET', '/v1/gallery', { limit: this.getNodeParameter('listLimit', i) as number });
					emitPins(res, i, this.getNodeParameter('output', i) as string); continue;
				}

				// ---- scrape operations ----
				const options = this.getNodeParameter('options', i, {}) as IDataObject;
				const { full, ...opts } = options;
				const raw = this.getNodeParameter('target', i) as string;
				const target = op === 'pins' ? raw.split(',').map((s) => s.trim()).filter(Boolean) : raw.trim();
				if (!target.length) throw new NodeOperationError(this.getNode(), 'Target is empty', { itemIndex: i });
				const body: IDataObject = { mode: MODE[op], target, ...opts };
				if (op !== 'pins') body.limit = this.getNodeParameter('limit', i) as number;
				else body.limit = (target as string[]).length;
				for (const k of Object.keys(body)) if (body[k] === '' || body[k] === undefined) delete body[k];

				const wait = this.getNodeParameter('waitForCompletion', i) as boolean;
				let job = await api('POST', '/v1/jobs', { wait: wait ? 50 : 0 }, body);
				if (!wait) { push(job, i); continue; }

				const deadline = Date.now() + (this.getNodeParameter('timeout', i) as number) * 1000;
				while (job.status === 'queued' || job.status === 'running') {
					if (Date.now() > deadline) {
						await api('POST', `/v1/jobs/${job.job_id}/cancel`).catch(() => undefined);
						throw new NodeOperationError(this.getNode(), `Timed out; job ${job.job_id} cancelled`, { itemIndex: i });
					}
					job = await api('GET', `/v1/jobs/${job.job_id}`, { wait: 25 });
					if (job.status === 'queued') await sleep(500);
				}
				if (job.status === 'error') {
					throw new NodeOperationError(this.getNode(), String(job.error), { itemIndex: i });
				}
				const res = await api('GET', `/v1/jobs/${job.job_id}/result`, { compact: !full, limit: 2000 });
				emitPins({ ...res, warnings: job.warnings }, i, this.getNodeParameter('output', i) as string);
			} catch (e) {
				if (this.continueOnFail()) {
					out.push({ json: { error: (e as Error).message }, pairedItem: { item: i } });
					continue;
				}
				throw e;
			}
		}
		return [out];
	}
}

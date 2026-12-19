import type { IAuthenticateGeneric, ICredentialTestRequest, ICredentialType, INodeProperties } from 'n8n-workflow';

export class PinterestScraperApi implements ICredentialType {
	name = 'pinterestScraperApi';
	displayName = 'Pinterest Scraper API';
	documentationUrl = 'https://github.com/nithino/Pinterest-Scraper/blob/main/DOCKER.md';
	properties: INodeProperties[] = [
		{
			displayName: 'API URL',
			name: 'apiUrl',
			type: 'string',
			default: 'http://pinterest-api:8000',
			placeholder: 'http://localhost:8000',
			description: 'Base URL of the Pinterest Scraper REST service (no trailing slash)',
		},
		{
			displayName: 'API Key',
			name: 'apiKey',
			type: 'string',
			typeOptions: { password: true },
			default: '',
			description: 'The PS_API_KEY configured on the service (leave empty if the service has no auth)',
		},
	];

	authenticate: IAuthenticateGeneric = {
		type: 'generic',
		properties: { headers: { 'X-API-Key': '={{$credentials.apiKey}}' } },
	};

	test: ICredentialTestRequest = {
		request: { baseURL: '={{$credentials.apiUrl.replace(/\\/$/, "")}}', url: '/v1/config' },
	};
}

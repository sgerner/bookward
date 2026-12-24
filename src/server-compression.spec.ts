import { once } from 'node:events';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { brotliDecompressSync, createGunzip, gunzipSync, constants } from 'node:zlib';
import { describe, expect, it, onTestFinished } from 'vitest';
import { attachCompression, negotiateEncoding } from '../server.js';

const BODY = '<p>Bookward shortlist card</p>'.repeat(4000);

async function serve(handler: http.RequestListener): Promise<number> {
	const server = attachCompression(http.createServer(handler));
	server.listen(0, '127.0.0.1');
	await once(server, 'listening');
	onTestFinished(() => {
		server.closeAllConnections();
		server.close();
	});
	return (server.address() as AddressInfo).port;
}

function request(port: number, headers: http.OutgoingHttpHeaders = {}, method = 'GET') {
	return new Promise<{ status: number; headers: http.IncomingHttpHeaders; body: Buffer }>(
		(resolve, reject) => {
			http
				.request({ port, host: '127.0.0.1', headers, method }, (res) => {
					const chunks: Buffer[] = [];
					res.on('data', (chunk) => chunks.push(chunk));
					res.on('end', () =>
						resolve({
							status: res.statusCode!,
							headers: res.headers,
							body: Buffer.concat(chunks)
						})
					);
					res.on('error', reject);
				})
				.on('error', reject)
				.end();
		}
	);
}

describe('negotiateEncoding', () => {
	it.each([
		[undefined, null],
		['', null],
		['identity', null],
		['gzip, deflate', 'gzip'],
		['gzip, deflate, br, zstd', 'br'],
		['br;q=0, gzip', 'gzip'],
		['br;q=0.1, gzip;q=0.9', 'gzip'],
		['gzip;q=0', null],
		['*', 'br'],
		['br;q=0, *;q=0.5', 'gzip']
	])('%s -> %s', (header, expected) => {
		expect(negotiateEncoding(header)).toBe(expected);
	});
});

describe('dynamic response compression', () => {
	const html: http.RequestListener = (_req, res) => {
		res.setHeader('content-type', 'text/html; charset=utf-8');
		res.setHeader('content-length', Buffer.byteLength(BODY));
		res.setHeader('etag', '"abc"');
		res.writeHead(200);
		res.end(BODY);
	};

	it('encodes large HTML with brotli or gzip and varies on Accept-Encoding', async () => {
		const port = await serve(html);
		for (const [encoding, decode] of [
			['br', brotliDecompressSync],
			['gzip', gunzipSync]
		] as const) {
			const response = await request(port, { 'accept-encoding': encoding });
			expect(response.headers['content-encoding']).toBe(encoding);
			expect(response.headers['content-length']).toBeUndefined();
			expect(response.headers.vary).toBe('Accept-Encoding');
			expect(response.headers.etag).toBe('W/"abc"');
			expect(response.body.length).toBeLessThan(BODY.length / 10);
			expect(decode(response.body).toString()).toBe(BODY);
		}
		const plain = await request(port);
		expect(plain.headers['content-encoding']).toBeUndefined();
		expect(plain.headers.vary).toBe('Accept-Encoding');
		expect(plain.body.toString()).toBe(BODY);
	});

	it('answers HEAD with the encoded headers and no body', async () => {
		const port = await serve(html);
		const response = await request(port, { 'accept-encoding': 'gzip' }, 'HEAD');
		expect(response.headers['content-encoding']).toBe('gzip');
		expect(response.body.length).toBe(0);
	});

	it.each([
		['a small body', 200, { 'content-type': 'application/json', 'content-length': '2' }, '{}'],
		['no content', 204, { 'content-type': 'application/json' }, undefined],
		['not modified', 304, { 'content-type': 'text/html' }, undefined],
		['a range', 206, { 'content-type': 'text/plain', 'content-range': 'bytes 0-3/9' }, 'abcd'],
		['an encoded body', 200, { 'content-type': 'text/css', 'content-encoding': 'zstd' }, 'abcd'],
		['no-transform', 200, { 'content-type': 'text/plain', 'cache-control': 'no-transform' }, 'abcd'],
		['an event stream', 200, { 'content-type': 'text/event-stream' }, 'data: 1\n\n'],
		['an image', 200, { 'content-type': 'image/jpeg' }, 'abcd']
	])('leaves %s alone', async (_label, status, headers, body) => {
		const port = await serve((_req, res) => {
			res.writeHead(status, headers);
			res.end(body);
		});
		const response = await request(port, { 'accept-encoding': 'br, gzip' });
		expect(response.status).toBe(status);
		expect(response.headers['content-encoding']).toBe(
			(headers as Record<string, string>)['content-encoding']
		);
		expect(response.body.toString()).toBe(body ?? '');
	});

	it('flushes each streamed chunk before the response ends', async () => {
		let finish = () => {};
		const port = await serve((_req, res) => {
			res.writeHead(200, { 'content-type': 'text/sveltekit-data' });
			res.write('{"type":"data"}\n');
			finish = () => res.end('{"type":"chunk"}\n');
		});
		const response = await new Promise<http.IncomingMessage>((resolve) =>
			http.get({ port, host: '127.0.0.1', headers: { 'accept-encoding': 'gzip' } }, resolve)
		);
		const decoded = response.pipe(createGunzip({ flush: constants.Z_SYNC_FLUSH }));
		const [first] = await once(decoded, 'data');
		expect(String(first)).toBe('{"type":"data"}\n');
		finish();
		const [second] = await once(decoded, 'data');
		expect(String(second)).toBe('{"type":"chunk"}\n');
	});

	it('signals backpressure and drain to the writer', async () => {
		const chunk = Buffer.from(Array.from({ length: 1 << 16 }, () => Math.random() * 256));
		let pauses = 0;
		const port = await serve(async (_req, res) => {
			res.writeHead(200, { 'content-type': 'text/plain' });
			for (let i = 0; i < 64; i++) {
				if (!res.write(chunk)) {
					pauses++;
					await once(res, 'drain');
				}
			}
			res.end();
		});
		const response = await request(port, { 'accept-encoding': 'gzip' });
		expect(gunzipSync(response.body).length).toBe(64 * chunk.length);
		expect(pauses).toBeGreaterThan(0);
	});

	it('survives a client that aborts mid-stream', async () => {
		let closed: Promise<unknown> = Promise.resolve();
		const port = await serve((req, res) => {
			if (req.headers['x-after']) return html(req, res);
			closed = once(res, 'close').then(() => {
				res.write('late');
				res.end();
			});
			res.writeHead(200, { 'content-type': 'text/plain' });
			res.write(BODY);
		});
		const client = http.get(
			{ port, host: '127.0.0.1', headers: { 'accept-encoding': 'br' } },
			(res) => res.once('data', () => client.destroy())
		);
		client.on('error', () => {});
		await once(client, 'close');
		await closed;
		expect((await request(port, { 'x-after': '1' })).status).toBe(200);
	});
});

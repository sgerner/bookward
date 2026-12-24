import { resolve } from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';
import { constants as zlib, createBrotliCompress, createGzip } from 'node:zlib';

/**
 * @typedef {{
 *   origin: string | undefined;
 *   protocolHeader: string | undefined;
 *   hostHeader: string | undefined;
 *   portHeader: string | undefined;
 *   addressHeader: string | undefined;
 * }} RuntimeOriginConfig
 */

const FORWARDED_HEADERS = [
	'x-forwarded-proto',
	'x-forwarded-host',
	'x-forwarded-port',
	'x-forwarded-for',
	'forwarded'
];

/**
 * Trims an environment variable and deletes it when blank so empty `.env` or Compose
 * entries behave identically to unset variables.
 *
 * @param {NodeJS.ProcessEnv} env
 * @param {string} name
 * @returns {string | undefined}
 */
function trimOrDelete(env, name) {
	const raw = env[name];
	if (raw === undefined) return undefined;
	const trimmed = raw.trim();
	if (!trimmed) {
		delete env[name];
		return undefined;
	}
	env[name] = trimmed;
	return trimmed;
}

/**
 * Normalizes runtime origin and proxy-header environment variables before
 * `@sveltejs/adapter-node` evaluates `process.env`.
 *
 * When neither `ORIGIN` nor `PROTOCOL_HEADER` is configured, both remain unset so
 * `@sveltejs/adapter-node` preserves its default `https` scheme behind
 * TLS-terminating reverse proxies.
 *
 * @param {NodeJS.ProcessEnv} [env]
 * @returns {RuntimeOriginConfig}
 */
export function prepareRuntimeEnv(env = process.env) {
	const origin = trimOrDelete(env, 'ORIGIN');
	const protocolHeader = trimOrDelete(env, 'PROTOCOL_HEADER')?.toLowerCase();
	const hostHeader = trimOrDelete(env, 'HOST_HEADER')?.toLowerCase();
	const portHeader = trimOrDelete(env, 'PORT_HEADER')?.toLowerCase();
	const addressHeader = trimOrDelete(env, 'ADDRESS_HEADER')?.toLowerCase();

	if (protocolHeader) env.PROTOCOL_HEADER = protocolHeader;
	if (hostHeader) env.HOST_HEADER = hostHeader;
	if (portHeader) env.PORT_HEADER = portHeader;
	if (addressHeader) env.ADDRESS_HEADER = addressHeader;

	return {
		origin,
		protocolHeader,
		hostHeader,
		portHeader,
		addressHeader
	};
}

/**
 * @param {RuntimeOriginConfig} config
 * @returns {Set<string>}
 */
function trustedForwardedHeaders(config) {
	return new Set(
		[config.protocolHeader, config.hostHeader, config.portHeader, config.addressHeader].filter(
			/** @param {string | undefined} value @returns {value is string} */
			(value) => Boolean(value)
		)
	);
}

/**
 * Strips untrusted `X-Forwarded-*` and `Forwarded` headers from `headers`.
 *
 * @param {import('node:http').IncomingHttpHeaders} headers
 * @param {ReadonlySet<string>} trusted
 */
function stripUntrustedForwardedHeaders(headers, trusted) {
	for (const header of FORWARDED_HEADERS) {
		if (!trusted.has(header)) {
			delete headers[header];
		}
	}
}

/**
 * Prepends forwarded-header sanitization onto `@sveltejs/adapter-node`'s
 * `http.Server` so all adapter server lifecycle logic (socket activation,
 * timeouts, graceful shutdown) runs unmodified.
 *
 * @template {import('node:http').Server} TServer
 * @param {TServer} server
 * @param {RuntimeOriginConfig} config
 * @returns {TServer}
 */
export function attachOriginGuard(server, config) {
	const trusted = trustedForwardedHeaders(config);
	server.prependListener(
		'request',
		/** @param {import('node:http').IncomingMessage} req */
		(req) => {
			stripUntrustedForwardedHeaders(req.headers, trusted);
		}
	);
	return server;
}

const MIN_COMPRESS_BYTES = 1024;
const COMPRESSIBLE_TYPE =
	/^(?:text\/(?!event-stream)|application\/(?:javascript|(?:[\w.-]+\+)?(?:json|xml))\b|image\/svg\+xml)/i;

/**
 * Picks brotli or gzip from `Accept-Encoding`, preferring brotli on equal weight.
 *
 * @param {string | undefined} header
 * @returns {'br' | 'gzip' | null}
 */
export function negotiateEncoding(header) {
	/** @type {Map<string, number>} */
	const weights = new Map();
	for (const part of (header ?? '').toLowerCase().split(',')) {
		const [name, ...params] = part.split(';').map((value) => value.trim());
		const q = params.find((param) => param.startsWith('q='));
		weights.set(name, q ? Number(q.slice(2)) || 0 : 1);
	}
	const br = weights.get('br') ?? weights.get('*') ?? 0;
	const gzip = weights.get('gzip') ?? weights.get('*') ?? 0;
	if (br > 0 && br >= gzip) return 'br';
	return gzip > 0 ? 'gzip' : null;
}

/**
 * Compresses a dynamic response while it is written. Static assets arrive already
 * encoded and are left alone, as are ranges, `no-transform` and event streams.
 *
 * @param {import('node:http').IncomingMessage} req
 * @param {import('node:http').ServerResponse} res
 */
function compressResponse(req, res) {
	// `.call` only sees the last overload of these, so describe them loosely.
	const writeHead = /** @type {(...args: any[]) => typeof res} */ (res.writeHead);
	const write = /** @type {(...args: any[]) => boolean} */ (res.write);
	const end = /** @type {(...args: any[]) => typeof res} */ (res.end);
	/** @type {import('node:zlib').BrotliCompress | import('node:zlib').Gzip | null} */
	let compressor = null;

	const prepare = (/** @type {number} */ status) => {
		if (status < 200 || status === 204 || status === 206 || status === 304) return;
		if (res.getHeader('content-encoding') || res.getHeader('content-range')) return;
		if (/\bno-transform\b/i.test(String(res.getHeader('cache-control') ?? ''))) return;
		if (!COMPRESSIBLE_TYPE.test(String(res.getHeader('content-type') ?? ''))) return;
		const length = res.getHeader('content-length');
		if (length !== undefined && Number(length) < MIN_COMPRESS_BYTES) return;

		const vary = String(res.getHeader('vary') ?? '');
		if (!/(^|,)\s*(accept-encoding|\*)\s*(,|$)/i.test(vary)) {
			res.setHeader('vary', vary ? `${vary}, Accept-Encoding` : 'Accept-Encoding');
		}
		const encoding = negotiateEncoding(req.headers['accept-encoding']?.toString());
		if (!encoding) return;

		res.setHeader('content-encoding', encoding);
		res.removeHeader('content-length');
		res.removeHeader('accept-ranges');
		// The bytes differ per encoding; SvelteKit ignores `W/` when revalidating.
		const etag = res.getHeader('etag');
		if (typeof etag === 'string' && !etag.startsWith('W/')) res.setHeader('etag', `W/${etag}`);
		if (req.method === 'HEAD') return;

		// Mid levels: about 20 ms of threadpool time for a 1.7 MB page; brotli 11 takes over a second.
		const stream =
			encoding === 'br'
				? createBrotliCompress({ params: { [zlib.BROTLI_PARAM_QUALITY]: 5 } })
				: createGzip({ level: 6 });
		compressor = stream;
		stream.on('data', (chunk) => {
			if (!write.call(res, chunk)) stream.pause();
		});
		stream.on('end', () => end.call(res));
		stream.on('drain', () => res.emit('drain'));
		stream.on('error', () => res.destroy());
		res.on('drain', () => stream.resume());
		res.on('close', () => stream.destroy());
	};

	res.writeHead = /** @type {typeof res.writeHead} */ (
		(/** @type {number} */ status, /** @type {any} */ reason, /** @type {any} */ headers) => {
			const message = typeof reason === 'string' ? reason : undefined;
			const extra = message === undefined ? (reason ?? headers) : headers;
			// Merge into the header map first so `prepare` sees everything being sent.
			if (Array.isArray(extra)) {
				const flat = extra.flat();
				for (let i = 0; i < flat.length; i += 2) res.removeHeader(flat[i]);
				for (let i = 0; i < flat.length; i += 2) res.appendHeader(flat[i], flat[i + 1]);
			} else {
				for (const [name, value] of Object.entries(extra ?? {})) {
					if (value !== undefined) res.setHeader(name, /** @type {string} */ (value));
				}
			}
			if (!res.headersSent) prepare(status);
			return message === undefined
				? writeHead.call(res, status)
				: writeHead.call(res, status, message);
		}
	);

	res.write = /** @type {typeof res.write} */ (
		(/** @type {any} */ chunk, /** @type {any} */ encoding, /** @type {any} */ callback) => {
			if (!res.headersSent) res.writeHead(res.statusCode);
			if (!compressor) return write.call(res, chunk, encoding, callback);
			const ready = compressor.write(chunk, encoding, callback);
			// Deliver streamed chunks now instead of when the compressor's window fills.
			compressor.flush();
			return ready;
		}
	);

	res.end = /** @type {typeof res.end} */ (
		(/** @type {any} */ chunk, /** @type {any} */ encoding, /** @type {any} */ callback) => {
			if (typeof chunk === 'function') [chunk, callback] = [undefined, chunk];
			else if (typeof encoding === 'function') [encoding, callback] = [undefined, encoding];
			if (!res.headersSent) res.writeHead(res.statusCode);
			if (!compressor) return end.call(res, chunk, encoding, callback);
			if (callback) res.once('finish', callback);
			compressor.end(chunk, encoding);
			return res;
		}
	);
}

/**
 * Adds dynamic response compression to the adapter's server.
 *
 * @template {import('node:http').Server} TServer
 * @param {TServer} server
 * @returns {TServer}
 */
export function attachCompression(server) {
	server.prependListener('request', compressResponse);
	return server;
}

/**
 * Normalizes runtime environment variables and delegates HTTP server creation
 * and lifecycle management to `@sveltejs/adapter-node`'s `./build/index.js`.
 *
 * @param {{
 *   env?: NodeJS.ProcessEnv;
 *   loadServer?: () => Promise<{ server: import('node:http').Server }>;
 * }} [options]
 */
export async function startServer(options = {}) {
	const env = options.env ?? process.env;
	const originConfig = prepareRuntimeEnv(env);
	const loadServer =
		options.loadServer ?? (() => import(new URL('./build/index.js', import.meta.url).href));
	const { server } = await loadServer();
	attachOriginGuard(server, originConfig);
	attachCompression(server);
	return {
		server,
		originConfig
	};
}

const isMain =
	Boolean(process.argv[1]) && resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
	await startServer();
}

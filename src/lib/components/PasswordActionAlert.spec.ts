import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { compile, parse } from 'svelte/compiler';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import PasswordActionAlert from './PasswordActionAlert.svelte';

describe('PasswordActionAlert component', () => {
	it('renders nothing when form is null or belongs to a different action', () => {
		expect(
			render(PasswordActionAlert, { props: { form: null, formId: 'changePassword' } }).body
		).not.toContain('role="alert"');

		expect(
			render(PasswordActionAlert, {
				props: {
					form: {
						error: true,
						formId: 'resetHistory',
						message: 'Current password is incorrect.',
						fieldErrors: {}
					},
					formId: 'changePassword'
				}
			}).body
		).not.toContain('role="alert"');
	});

	it('renders warning InlineAlert with formatted wait duration and unlock recovery help on HTTP 429', () => {
		const { body } = render(PasswordActionAlert, {
			props: {
				form: {
					error: true,
					formId: 'changePassword',
					message: '',
					fieldErrors: {},
					rateLimited: true,
					retryAfterSeconds: 420
				},
				formId: 'changePassword'
			}
		});

		expect(body).toContain('preset-tonal-warning');
		expect(body).toContain('Too many password attempts. Wait 7 minutes before trying again.');
		expect(body).toContain('Manage accounts');
		expect(body).toContain('auth_admin unlock');
	});

	it('renders error InlineAlert without unlock guidance on non-rate-limited action failures', () => {
		const { body } = render(PasswordActionAlert, {
			props: {
				form: {
					error: true,
					formId: 'deleteAccount',
					message: 'Password verification is busy. Try again shortly.',
					fieldErrors: {},
					retryAfterSeconds: 1
				},
				formId: 'deleteAccount'
			}
		});

		expect(body).toContain('preset-tonal-error');
		expect(body).toContain('Password verification is busy. Try again shortly.');
		expect(body).not.toContain('auth_admin unlock');
	});

	it('compiles cleanly in runes mode and passes explicit size="md" without p-* or text-* overrides on InlineAlert', () => {
		const source = readFileSync(
			fileURLToPath(new URL('./PasswordActionAlert.svelte', import.meta.url)),
			'utf8'
		);
		const compiled = compile(source, {
			filename: 'PasswordActionAlert.svelte',
			generate: 'client',
			runes: true
		});
		expect(compiled.warnings).toEqual([]);

		const ast = parse(source, { modern: true });
		type ComponentNode = {
			name: string;
			attributes: Array<{
				type: string;
				name?: string;
				value?: true | Array<{ data?: string }>;
			}>;
		};
		const alerts: ComponentNode[] = [];
		const visit = (node: unknown) => {
			if (!node || typeof node !== 'object') return;
			const record = node as Record<string, unknown>;
			if (record.type === 'Component' && record.name === 'InlineAlert') {
				alerts.push(record as unknown as ComponentNode);
			}
			for (const [key, value] of Object.entries(record)) {
				if (key === 'attributes') continue;
				if (Array.isArray(value)) {
					for (const item of value) visit(item);
				} else if (value && typeof value === 'object') {
					visit(value);
				}
			}
		};
		visit(ast.fragment);

		expect(alerts).toHaveLength(2);
		for (const alert of alerts) {
			const attrMap = new Map(
				alert.attributes
					.filter((attr) => attr.type === 'Attribute' && attr.name)
					.map((attr) => [
						attr.name!,
						Array.isArray(attr.value)
							? attr.value.map((part) => part.data ?? '').join('')
							: ''
					])
			);
			expect(attrMap.get('size')).toBe('md');
			expect(['warning', 'error']).toContain(attrMap.get('tone'));
			const cls = attrMap.get('class') ?? '';
			expect(cls).not.toMatch(/(?:^|\s)(?:p-\S+|text-\S+)(?:\s|$)/);
		}
	});
});

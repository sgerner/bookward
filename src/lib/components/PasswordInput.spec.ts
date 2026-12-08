import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import PasswordInput from './PasswordInput.svelte';

describe('PasswordInput SSR', () => {
	it('renders a masked password input with an accessible visibility toggle button', () => {
		const { body } = render(PasswordInput, {
			props: {
				id: 'setup-password',
				name: 'password',
				autocomplete: 'new-password',
				minlength: 12,
				maxlength: 1024,
				required: true,
				toggleLabel: 'new password',
				'aria-describedby': 'setup-password-hint',
				'aria-invalid': 'true'
			}
		});

		expect(body).toContain('id="setup-password"');
		expect(body).toContain('type="password"');
		expect(body).toContain('name="password"');
		expect(body).toContain('aria-describedby="setup-password-hint"');
		expect(body).toContain('aria-invalid="true"');
		expect(body).toContain('aria-label="Show new password"');
		expect(body).toContain('aria-pressed="false"');
	});
});

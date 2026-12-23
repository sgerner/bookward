import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, compileSvelteClientBundle } from '../svelte-dom-test-harness';

describe('BookLoanControls hold checkout in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_loan_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_LoanHost.svelte': `
					<script lang="ts">
						import BookLoanControls from './BookLoanControls.svelte';
					</script>

					<BookLoanControls
						itemId={1}
						scope="shortlist"
						bookTitle="Piranesi"
						activeLoan={{
							id: 1, candidate_id: 1, read_id: null, direction: 'hold',
							counterparty: 'Libby', loaned_at: '2026-12-01', due_at: null,
							returned_at: null, note: '', hold_status: 'ready'
						}}
						onSave={async () => true}
						onReturn={async () => true}
						onCheckoutHold={async (input) => {
							(window as unknown as Record<string, unknown>).__checkout = input;
							return true;
						}}
					/>
				`,
				'src/lib/components/reader/__virtual_loan_entry.ts': `
					import { mount } from 'svelte';
					import LoanHost from './__virtual_LoanHost.svelte';

					mount(LoanHost, { target: document.getElementById('app')! });
				`
			}
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	it("checks out with the browser's local date", async () => {
		// A fixed local time shows the date comes from the browser, not the engine default.
		const result = await session.evaluate<{ sent: unknown; expected: string }>(`(async () => {
			const now = new Date(2030, 0, 2, 0, 30);
			const RealDate = Date;
			window.Date = class extends RealDate {
				constructor(...args) { super(...(args.length ? args : [now.getTime()])); }
			};
			document.querySelector('[data-book-loan-checkout]').click();
			await new Promise((resolve) => setTimeout(resolve, 50));
			window.Date = RealDate;
			return { sent: window.__checkout, expected: '2030-01-02' };
		})()`);
		expect(result.sent).toEqual({ loaned_at: result.expected });
	});
});

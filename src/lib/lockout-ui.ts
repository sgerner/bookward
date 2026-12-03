import { formErrorBanner, type StructuredFormState } from '#lib/form-errors.js';

export const DEFAULT_LOCKOUT_RETRY_AFTER_SECONDS = 900;

export type PasswordActionFeedback = NonNullable<StructuredFormState> & {
	rateLimited?: boolean;
	retryAfterSeconds?: number;
};

export type ResolvedPasswordActionAlert = {
	tone: 'warning' | 'error';
	message: string;
	rateLimited: boolean;
};

export function formatWaitDuration(seconds?: number): string {
	const clamped =
		typeof seconds === 'number' && Number.isFinite(seconds) && seconds > 0
			? Math.ceil(seconds)
			: DEFAULT_LOCKOUT_RETRY_AFTER_SECONDS;
	if (clamped >= 60) {
		const minutes = Math.ceil(clamped / 60);
		return `${minutes} ${minutes === 1 ? 'minute' : 'minutes'}`;
	}
	return `${clamped} ${clamped === 1 ? 'second' : 'seconds'}`;
}

export function formatPasswordLockoutMessage(seconds?: number): string {
	return `Too many password attempts. Wait ${formatWaitDuration(seconds)} before trying again.`;
}

export function resolvePasswordActionAlert(
	form: PasswordActionFeedback | null | undefined,
	formId: string
): ResolvedPasswordActionAlert | null {
	const rateLimited = Boolean(
		form && form.formId === formId && 'rateLimited' in form && form.rateLimited
	);
	const banner = formErrorBanner(form, formId);
	if (rateLimited) {
		const retrySeconds =
			form && typeof form.retryAfterSeconds === 'number'
				? form.retryAfterSeconds
				: DEFAULT_LOCKOUT_RETRY_AFTER_SECONDS;
		return {
			tone: 'warning',
			message: banner || formatPasswordLockoutMessage(retrySeconds),
			rateLimited: true
		};
	}
	if (banner) {
		return {
			tone: 'error',
			message: banner,
			rateLimited: false
		};
	}
	return null;
}

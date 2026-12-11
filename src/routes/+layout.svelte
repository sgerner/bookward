<script lang="ts">
	import './layout.css';
	import { onMount } from 'svelte';
	import type { LayoutProps } from './$types';
	import favicon from '#lib/assets/favicon.svg';
	import { initAppearance } from '#lib/theme.js';

	let { children, data }: LayoutProps = $props();
	let profileChannel: BroadcastChannel | null = null;
	let lastProfileId: string | null = null;
	function storedProfile() { try { return localStorage.getItem('bookward-active-profile'); } catch { return null; } }
	function saveProfile(value: string) { try { localStorage.setItem('bookward-active-profile', value); } catch { /* Profile checks still run through the server session. */ } }
	function clearProfile() { try { localStorage.removeItem('bookward-active-profile'); } catch { /* Profile checks still run through the server session. */ } }

	onMount(() => {
		const cleanupAppearance = initAppearance();
		const channel = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('bookward-profile') : null;
		profileChannel = channel;
		const profileId = () => data.user?.profile_id ?? null;
		const onProfile = (event: MessageEvent<{ type?: string; profile_id?: string }>) => {
			const current = profileId();
			if (event.data?.type === 'logout') {
				if (current) window.setTimeout(() => window.location.replace('/login'), 800);
			} else if (
				event.data?.type === 'profile' &&
				typeof event.data.profile_id === 'string' &&
				event.data.profile_id.length > 0 &&
				event.data.profile_id !== current
			) {
				if (current) window.location.replace('/');
				else window.location.reload();
			}
		};
		channel?.addEventListener('message', onProfile);
		const addProfileToForm = (event: Event) => {
			if (!profileId() || !(event.target instanceof HTMLFormElement)) return;
			if (event.target.querySelector('input[name="__profile_id"]')) return;
			const field = document.createElement('input');
			field.type = 'hidden'; field.name = '__profile_id'; field.value = profileId()!;
			event.target.append(field);
		};
		const broadcastLogout = () => {
			lastProfileId = null;
			clearProfile();
			channel?.postMessage({ type: 'logout' });
		};
		document.addEventListener('submit', addProfileToForm, true);
		window.addEventListener('bookward:logout', broadcastLogout);
		const current = profileId();
		if (current) {
			saveProfile(current);
			channel?.postMessage({ type: 'profile', profile_id: current });
		}
		return () => {
			cleanupAppearance();
			channel?.removeEventListener('message', onProfile);
			channel?.close();
			if (profileChannel === channel) profileChannel = null;
			document.removeEventListener('submit', addProfileToForm, true);
			window.removeEventListener('bookward:logout', broadcastLogout);
		};
	});
	$effect(() => {
		const current = data.user?.profile_id ?? null;
		if (!current) {
			lastProfileId = null;
			if (typeof localStorage !== 'undefined') clearProfile();
			return;
		}
		const stored = typeof localStorage !== 'undefined' ? storedProfile() : null;
		if (lastProfileId !== null && (lastProfileId !== current || (stored !== null && stored !== lastProfileId))) {
			window.location.replace('/');
			return;
		}
		lastProfileId = current;
		if (typeof localStorage !== 'undefined') saveProfile(current);
		profileChannel?.postMessage({ type: 'profile', profile_id: current });
	});
</script>

<svelte:head>
	<link rel="icon" type="image/svg+xml" href={favicon} />
	<link rel="icon" href="/favicon.ico" sizes="any" />
	<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png" />
	<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png" />
	<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png" />
	<link rel="manifest" href="/site.webmanifest" />
	<meta name="application-name" content="Bookward" />
	<meta name="apple-mobile-web-app-title" content="Bookward" />
	<meta name="theme-color" content={data.themeColor} />
	<meta name="color-scheme" content="light dark" />
	{#if data.themeCss}{@html `<style data-bookward-theme="${data.theme}">${data.themeCss.replace(/<\/style/gi, '<\\/style')}</style>`}{/if}
</svelte:head>
{@render children()}

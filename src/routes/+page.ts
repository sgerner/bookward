import { readBookCheckQuery, readView } from "#lib/page-state.js";
import type { PageLoad } from "./$types";

export const load: PageLoad = async ({ url, data }) => {
  const explicitView = url.searchParams.get("view")?.trim() || null;
  const view = explicitView
    ? readView(explicitView)
    : readBookCheckQuery(url.searchParams)
      ? "sources"
      : readView(null);
  if (Boolean(data.restoreFenced) || view === "settings") {
    const mod = await import("#lib/components/reader/SettingsView.svelte");
    return {
      ...data,
      initialSourcesView: null,
      initialSettingsView: mod.default,
    };
  }
  if (view === "sources") {
    const mod = await import("#lib/components/reader/SourcesView.svelte");
    return {
      ...data,
      initialSourcesView: mod.default,
      initialSettingsView: null,
    };
  }
  return {
    ...data,
    initialSourcesView: null,
    initialSettingsView: null,
  };
};

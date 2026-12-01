import { readView } from "#lib/page-state.js";
import type { PageLoad } from "./$types";

export const load: PageLoad = async ({ url, data }) => {
  const view = readView(url.searchParams.get("view"));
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

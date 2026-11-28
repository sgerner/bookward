import { readView } from "#lib/page-state.js";
import type { PageLoad } from "./$types";

export const load: PageLoad = async ({ url, data }) => {
  const view = readView(url.searchParams.get("view"));
  if (view === "sources") {
    const mod = await import("#lib/components/reader/SourcesView.svelte");
    return {
      ...data,
      initialSourcesView: mod.default,
      initialSettingsView: null,
    };
  }
  if (view === "settings") {
    const mod = await import("#lib/components/reader/SettingsView.svelte");
    return {
      ...data,
      initialSourcesView: null,
      initialSettingsView: mod.default,
    };
  }
  return {
    ...data,
    initialSourcesView: null,
    initialSettingsView: null,
  };
};

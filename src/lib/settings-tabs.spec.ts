import { describe, expect, it } from "vitest";
import { SETTINGS_SECTION_TABS, SETTINGS_TABS } from "./settings-tabs.js";

describe("SETTINGS_SECTION_TABS", () => {
  it("maps every cross-view Settings section to a valid tab in SETTINGS_TABS", () => {
    const validTabs = new Set<string>(SETTINGS_TABS.map((tab) => tab.value));

    for (const [sectionId, tab] of Object.entries(SETTINGS_SECTION_TABS)) {
      expect(validTabs.has(tab), `Section ${sectionId} maps to unknown tab ${tab}`).toBe(true);
    }

    expect(SETTINGS_SECTION_TABS["muted-genres-settings"]).toBe("preferences");
    expect(SETTINGS_SECTION_TABS["embedding-settings"]).toBe("recommendations");
  });
});

export const SETTINGS_TABS = [
  { value: "library", label: "Library" },
  { value: "preferences", label: "Preferences" },
  { value: "recommendations", label: "Recommendations" },
  { value: "digest", label: "Weekly digest" },
  { value: "connections", label: "Connections" },
  { value: "backup", label: "Backup" },
] as const;

export type SettingsTab = (typeof SETTINGS_TABS)[number]["value"];

/** Settings sections that other views link to, and the tab each one lives on. */
export const SETTINGS_SECTION_TABS = {
  "embedding-settings": "recommendations",
  "librarr-settings": "connections",
  "external-links-settings": "connections",
  "csv-import-settings": "library",
  "personal-tags-settings": "library",
  "custom-fields-settings": "library",
  "followed-authors-settings": "preferences",
  "muted-genres-settings": "preferences",
} as const satisfies Record<string, SettingsTab>;

export type SettingsSectionId = keyof typeof SETTINGS_SECTION_TABS;

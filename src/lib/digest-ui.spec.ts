import { describe, expect, it } from "vitest";
import {
  buildDigestPeriodHref,
  canRunDigestNow,
  canTestDigestChannel,
  digestSupportedDiscoverPresets,
  formatDigestPresetSummary,
  hasSavedDigestChannelCredentials,
  hasUnsavedDigestChanges,
  isDigestSupportedPreset,
  sentDigestEditions,
  shouldShowDigestTestButton,
  visibleDigestDeliveries,
  type DigestFormDraft,
  type SavedDigestSettings,
} from "./digest-ui";

function baseSaved(): SavedDigestSettings {
  return {
    enabled: false,
    channels: [],
    day: 1,
    time: "09:00",
    timezone: "UTC",
    minimum_score: 80,
    maximum_books: 5,
    only_new: true,
    app_url: "https://bookward.example.org",
    discord_webhook_set: false,
    email_to: "",
    email_from: "",
    smtp_host: "",
    smtp_port: 587,
    smtp_security: "starttls",
    smtp_username_set: false,
    smtp_password_set: false,
  };
}

function draftFromSaved(saved: SavedDigestSettings): DigestFormDraft {
  return {
    enabled: saved.enabled,
    discord: saved.channels.includes("discord"),
    email: saved.channels.includes("email"),
    day: saved.day,
    time: saved.time,
    timezone: saved.timezone,
    minimumScore: String(saved.minimum_score),
    maximumBooks: String(saved.maximum_books),
    onlyNew: saved.only_new,
    appUrl: saved.app_url,
    discordWebhook: "",
    clearDiscord: false,
    emailTo: saved.email_to,
    emailFrom: saved.email_from,
    smtpHost: saved.smtp_host,
    smtpPort: String(saved.smtp_port),
    smtpSecurity: saved.smtp_security,
    smtpUsername: "",
    smtpPassword: "",
    clearSmtpCredentials: false,
  };
}

describe("digest settings dirty guard and action controls", () => {
  it("disables test and run buttons while channel toggles or inputs have unsaved edits", () => {
    const saved = baseSaved();
    const draft = draftFromSaved(saved);
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(false);
    expect(shouldShowDigestTestButton(saved, draft, "discord")).toBe(false);
    expect(canRunDigestNow(saved, draft)).toBe(false);

    // Toggle Discord on and type webhook before saving while schedule remains off.
    draft.discord = true;
    draft.discordWebhook = "https://discord.com/api/webhooks/123/abc";
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);
    expect(shouldShowDigestTestButton(saved, draft, "discord")).toBe(true);
    expect(canTestDigestChannel(saved, draft, "discord")).toBe(false);
    expect(canRunDigestNow(saved, draft)).toBe(false);
  });

  it("tracks includeQuoteResurface toggle in hasUnsavedDigestChanges", () => {
    const saved = baseSaved();
    const draft = { ...draftFromSaved(saved), includeQuoteResurface: false };
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(false);

    draft.includeQuoteResurface = true;
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);

    const savedEnabled = { ...saved, include_quote_resurface: true };
    expect(hasUnsavedDigestChanges(savedEnabled, draft)).toBe(false);
  });

  it("tracks includeDeadlines and deadlineLookaheadDays in hasUnsavedDigestChanges", () => {
    const saved = baseSaved();
    const draft = {
      ...draftFromSaved(saved),
      includeDeadlines: false,
      deadlineLookaheadDays: "14",
    };
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(false);

    draft.includeDeadlines = true;
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);

    const savedEnabled = { ...saved, include_deadlines: true };
    expect(hasUnsavedDigestChanges(savedEnabled, draft)).toBe(false);

    draft.deadlineLookaheadDays = "21";
    expect(hasUnsavedDigestChanges(savedEnabled, draft)).toBe(true);

    const savedWith21 = { ...savedEnabled, deadline_lookahead_days: 21 };
    expect(hasUnsavedDigestChanges(savedWith21, draft)).toBe(false);
  });

  it("tracks includeReadingAnniversaries in hasUnsavedDigestChanges", () => {
    const saved = baseSaved();
    const draft = {
      ...draftFromSaved(saved),
      includeReadingAnniversaries: false,
    };
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(false);

    draft.includeReadingAnniversaries = true;
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);

    const savedEnabled = { ...saved, include_reading_anniversaries: true };
    expect(hasUnsavedDigestChanges(savedEnabled, draft)).toBe(false);
  });

  it("enables channel test and manual run once channel is saved even when schedule stays off", () => {
    const saved: SavedDigestSettings = {
      ...baseSaved(),
      enabled: false,
      channels: ["discord"],
      discord_webhook_set: true,
    };
    const draft = draftFromSaved(saved);
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(false);
    expect(canTestDigestChannel(saved, draft, "discord")).toBe(true);
    expect(canRunDigestNow(saved, draft)).toBe(true);

    // Editing any input marks dirty and disables test/run again until saved.
    draft.minimumScore = "85";
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);
    expect(canTestDigestChannel(saved, draft, "discord")).toBe(false);
    expect(canRunDigestNow(saved, draft)).toBe(false);
  });

  it("tracks off-schedule Discord and SMTP credential edits and allows testing saved off-schedule channels", () => {
    const saved = baseSaved();
    const draft = draftFromSaved(saved);

    // Typing a Discord webhook while the Discord schedule switch stays off marks form dirty.
    draft.discordWebhook = "https://discord.com/api/webhooks/123/off-schedule";
    expect(draft.discord).toBe(false);
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);
    expect(canTestDigestChannel(saved, draft, "discord")).toBe(false);

    // Reset webhook and type SMTP password while Email switch stays off.
    draft.discordWebhook = "";
    draft.smtpPassword = "smtp-app-password";
    expect(draft.email).toBe(false);
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);

    // Once credentials are saved off-schedule (channels = []), channel tests are shown & enabled, while Run now stays disabled.
    const savedOffSchedule: SavedDigestSettings = {
      ...baseSaved(),
      channels: [],
      discord_webhook_set: true,
      email_to: "reader@example.com",
      email_from: "bookward@example.com",
      smtp_host: "smtp.example.com",
    };
    const cleanDraft = draftFromSaved(savedOffSchedule);
    expect(hasSavedDigestChannelCredentials(savedOffSchedule, "discord")).toBe(true);
    expect(hasSavedDigestChannelCredentials(savedOffSchedule, "email")).toBe(true);
    expect(shouldShowDigestTestButton(savedOffSchedule, cleanDraft, "discord")).toBe(true);
    expect(shouldShowDigestTestButton(savedOffSchedule, cleanDraft, "email")).toBe(true);
    expect(canTestDigestChannel(savedOffSchedule, cleanDraft, "discord")).toBe(true);
    expect(canTestDigestChannel(savedOffSchedule, cleanDraft, "email")).toBe(true);
    expect(canRunDigestNow(savedOffSchedule, cleanDraft)).toBe(false);
  });

  it("returns per-channel weekly deliveries in stable order and excludes legacy test-* rows", () => {
    const withChannels: SavedDigestSettings = {
      ...baseSaved(),
      last_delivery: {
        id: "email-1",
        period_key: "2026-W47",
        channel: "email",
        status: "failed",
        error: "SMTP timeout",
      },
      channel_deliveries: {
        discord: {
          id: "discord-1",
          period_key: "2026-W47",
          channel: "discord",
          status: "sent",
          error: null,
        },
        email: {
          id: "email-1",
          period_key: "2026-W47",
          channel: "email",
          status: "failed",
          error: "SMTP timeout",
        },
      },
    };
    expect(visibleDigestDeliveries(withChannels).map((d) => `${d.channel}:${d.status}`)).toEqual([
      "discord:sent",
      "email:failed",
    ]);

    const legacyFallback: SavedDigestSettings = {
      ...baseSaved(),
      last_delivery: {
        id: "discord-legacy",
        period_key: "2026-W46",
        channel: "discord",
        status: "sent",
        error: null,
      },
    };
    expect(visibleDigestDeliveries(legacyFallback).map((d) => d.id)).toEqual(["discord-legacy"]);

    const legacyTestRow: SavedDigestSettings = {
      ...baseSaved(),
      last_delivery: {
        id: "test-row",
        period_key: "test-20261128000000",
        channel: "discord",
        status: "sent",
        error: null,
      },
    };
    expect(visibleDigestDeliveries(legacyTestRow)).toEqual([]);
  });

  it("deduplicates sent weekly digest editions across channels and builds Discover digest_period links", () => {
    expect(buildDigestPeriodHref("2026-W47")).toBe(
      "/?view=discover&digest=1&digest_period=2026-W47",
    );

    const editions = sentDigestEditions([
      {
        id: "d-48-failed",
        period_key: "2026-W48",
        channel: "email",
        status: "failed",
        error: "SMTP timeout",
        updated_at: "2026-11-30 09:05:00",
      },
      {
        id: "d-test",
        period_key: "test-20261130090000",
        channel: "discord",
        status: "sent",
        error: null,
        sent_at: "2026-11-30 09:00:00",
      },
      {
        id: "d-47-email",
        period_key: "2026-W47",
        channel: "email",
        status: "sent",
        error: null,
        sent_at: "2026-11-28 09:01:00",
      },
      {
        id: "d-47-discord",
        period_key: "2026-W47",
        channel: "discord",
        status: "sent",
        error: null,
        sent_at: "2026-11-28 09:00:00",
      },
      {
        id: "d-46-discord",
        period_key: "2026-W46",
        channel: "discord",
        status: "sent",
        error: null,
        sent_at: "2026-11-21 09:00:00",
      },
    ]);

    expect(editions).toEqual([
      {
        period_key: "2026-W47",
        href: "/?view=discover&digest=1&digest_period=2026-W47",
        channels: ["email", "discord"],
        sent_at: "2026-11-28 09:01:00",
      },
      {
        period_key: "2026-W46",
        href: "/?view=discover&digest=1&digest_period=2026-W46",
        channels: ["discord"],
        sent_at: "2026-11-21 09:00:00",
      },
    ]);
  });

  it("tracks generic webhook edits, test/run availability, and delivery history", () => {
    const saved: SavedDigestSettings = {
      ...baseSaved(),
      channels: ["webhook"],
      webhook_url_set: true,
      webhook_format: "json",
      webhook_auth_header_set: true,
      webhook_secret_set: true,
      channel_deliveries: {
        discord: null,
        email: null,
        webhook: {
          id: "wh-1",
          period_key: "2026-W49",
          channel: "webhook",
          status: "sent",
          error: null,
          sent_at: "2026-12-07 09:00:00",
        },
      },
    };
    const draft: DigestFormDraft = {
      ...draftFromSaved(saved),
      webhook: true,
      webhookUrl: "",
      webhookFormat: "json",
      webhookAuthHeader: "",
      webhookSecret: "",
      clearWebhook: false,
      clearWebhookAuthHeader: false,
      clearWebhookSecret: false,
    };

    expect(hasSavedDigestChannelCredentials(saved, "webhook")).toBe(true);
    expect(
      hasSavedDigestChannelCredentials(
        {
          ...saved,
          webhook_auth_header_set: false,
          webhook_secret_set: false,
        },
        "webhook",
      ),
    ).toBe(false);
    expect(
      hasSavedDigestChannelCredentials(
        {
          ...saved,
          webhook_auth_header_set: true,
          webhook_secret_set: false,
        },
        "webhook",
      ),
    ).toBe(true);
    expect(
      hasSavedDigestChannelCredentials(
        {
          ...saved,
          webhook_auth_header_set: false,
          webhook_secret_set: true,
        },
        "webhook",
      ),
    ).toBe(true);
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(false);
    expect(shouldShowDigestTestButton(saved, draft, "webhook")).toBe(true);
    expect(canTestDigestChannel(saved, draft, "webhook")).toBe(true);
    expect(canRunDigestNow(saved, draft)).toBe(true);

    // Changing format or typing a signing secret marks form dirty and disables test/run.
    draft.webhookFormat = "text";
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);
    expect(canTestDigestChannel(saved, draft, "webhook")).toBe(false);
    expect(canRunDigestNow(saved, draft)).toBe(false);

    draft.webhookFormat = "json";
    draft.clearWebhookSecret = true;
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);

    expect(visibleDigestDeliveries(saved).map((d) => `${d.channel}:${d.status}`)).toEqual([
      "webhook:sent",
    ]);
    expect(sentDigestEditions(null, saved)).toEqual([
      {
        period_key: "2026-W49",
        href: "/?view=discover&digest=1&digest_period=2026-W49",
        channels: ["webhook"],
        sent_at: "2026-12-07 09:00:00",
      },
    ]);
  });

  it("tracks saved Discover view selection in dirty state and handles deleted presets cleanly", () => {
    const saved: SavedDigestSettings = {
      ...baseSaved(),
      channels: ["email"],
      email_to: "reader@example.com",
      email_from: "bookward@example.com",
      smtp_host: "smtp.example.com",
      filter_preset_id: "",
      filter_preset_name: null,
      filter_preset_missing: false,
    };
    const draft: DigestFormDraft = {
      ...draftFromSaved(saved),
      filterPresetId: "",
    };
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(false);

    // Selecting a saved Discover view marks the form dirty until saved.
    draft.filterPresetId = "upcoming-by-read-authors";
    expect(hasUnsavedDigestChanges(saved, draft)).toBe(true);
    expect(canRunDigestNow(saved, draft)).toBe(false);

    // Once saved with that preset, form is clean again.
    const savedWithPreset: SavedDigestSettings = {
      ...saved,
      filter_preset_id: "upcoming-by-read-authors",
      filter_preset_name: "Upcoming by read authors",
      filter_preset_missing: false,
    };
    expect(hasUnsavedDigestChanges(savedWithPreset, draft)).toBe(false);
    expect(canRunDigestNow(savedWithPreset, draft)).toBe(true);

    // Switching back to All recommendations marks dirty.
    draft.filterPresetId = "";
    expect(hasUnsavedDigestChanges(savedWithPreset, draft)).toBe(true);

    // When a referenced preset was deleted, falling back to "" does not spuriously mark dirty on load.
    const savedWithMissingPreset: SavedDigestSettings = {
      ...saved,
      filter_preset_id: "deleted-view",
      filter_preset_name: null,
      filter_preset_missing: true,
    };
    expect(hasUnsavedDigestChanges(savedWithMissingPreset, draft)).toBe(false);
    draft.filterPresetId = "another-view";
    expect(hasUnsavedDigestChanges(savedWithMissingPreset, draft)).toBe(true);
  });

  it("formats concise facet summaries for Discover saved views", () => {
    expect(
      formatDigestPresetSummary({
        id: "upcoming-by-read-authors",
        name: "Upcoming by read authors",
        view: "discover",
        filters: {
          q: "",
          genre: "",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "",
          series_mode: "all",
          author_familiarity: "read_authors",
          release_status: "upcoming",
          source_id: null,
          sort: null,
          tag: "",
          owned_only: false,
          book_format: "",
          search_mode: "literal",
        },
      }),
    ).toBe("Upcoming · Read authors · Matches your Discover saved view");

    expect(
      formatDigestPresetSummary({
        id: "upcoming-by-followed-authors",
        name: "Upcoming by followed authors",
        view: "discover",
        filters: {
          q: "",
          genre: "",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "",
          series_mode: "all",
          author_familiarity: "followed_authors",
          release_status: "upcoming",
          source_id: null,
          sort: null,
          tag: "",
          owned_only: false,
          book_format: "",
          search_mode: "literal",
        },
      }),
    ).toBe("Upcoming · Followed authors · Matches your Discover saved view");

    expect(
      formatDigestPresetSummary({
        id: "literal-captivity",
        name: "Literal captivity",
        view: "discover",
        filters: {
          q: "captivity",
          genre: "Sci-Fi",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "",
          series_mode: "all",
          author_familiarity: "all",
          release_status: "all",
          source_id: null,
          sort: null,
          tag: "",
          owned_only: false,
          book_format: "",
          search_mode: "literal",
        },
      }),
    ).toBe("Sci-Fi · Search “captivity” · Matches your Discover saved view");

    expect(
      formatDigestPresetSummary({
        id: "semantic-cozy-sci-fi",
        name: "Semantic cozy sci-fi",
        view: "discover",
        filters: {
          q: "found family on a spaceship",
          genre: "Sci-Fi",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "",
          series_mode: "all",
          author_familiarity: "all",
          release_status: "all",
          source_id: null,
          sort: null,
          tag: "",
          owned_only: false,
          book_format: "",
          search_mode: "semantic",
        },
      }),
    ).toBe("Semantic search isn’t supported in weekly digests");

    expect(
      formatDigestPresetSummary({
        id: "semantic-empty-query",
        name: "Semantic empty query",
        view: "discover",
        filters: {
          q: "",
          genre: "Sci-Fi",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "",
          series_mode: "all",
          author_familiarity: "all",
          release_status: "all",
          source_id: null,
          sort: null,
          tag: "",
          owned_only: false,
          book_format: "",
          search_mode: "semantic",
        },
      }),
    ).toBe("Sci-Fi · Matches your Discover saved view");
  });

  it("excludes nonempty semantic presets from digest-supported Discover presets while keeping literal presets", () => {
    const baseFilters = {
      q: "",
      genre: "Sci-Fi",
      exclude_genres: [] as string[],
      published_after: null,
      published_before: null,
      length: "" as const,
      series_mode: "all" as const,
      author_familiarity: "all" as const,
      release_status: "all" as const,
      source_id: null,
      sort: null,
      tag: "",
      owned_only: false,
      book_format: "" as const,
      search_mode: "literal" as const,
    };

    const literalWithQuery = {
      id: "literal-query",
      name: "Literal query",
      view: "discover" as const,
      filters: { ...baseFilters, q: "captivity", search_mode: "literal" as const },
    };
    const semanticWithQuery = {
      id: "semantic-query",
      name: "Semantic query",
      view: "discover" as const,
      filters: {
        ...baseFilters,
        q: "found family on a spaceship",
        search_mode: "semantic" as const,
      },
    };
    const semanticEmptyQuery = {
      id: "semantic-empty",
      name: "Semantic empty",
      view: "discover" as const,
      filters: { ...baseFilters, q: "   ", search_mode: "semantic" as const },
    };
    const savedViewPreset = {
      id: "shortlist-view",
      name: "Shortlist view",
      view: "saved" as const,
      filters: { ...baseFilters, q: "captivity", search_mode: "literal" as const },
    };

    expect(isDigestSupportedPreset(literalWithQuery)).toBe(true);
    expect(isDigestSupportedPreset(semanticWithQuery)).toBe(false);
    expect(isDigestSupportedPreset(semanticEmptyQuery)).toBe(true);
    expect(isDigestSupportedPreset(savedViewPreset)).toBe(false);

    expect(
      digestSupportedDiscoverPresets([
        literalWithQuery,
        semanticWithQuery,
        semanticEmptyQuery,
        savedViewPreset,
      ]).map((preset) => preset.id),
    ).toEqual(["literal-query", "semantic-empty"]);
  });
});

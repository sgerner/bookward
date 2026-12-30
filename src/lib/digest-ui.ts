import type { SavedFilterPreset } from "./filter-presets.js";
import { genreLabel } from "./genres.js";

export type DigestChannel = "discord" | "email" | "webhook";
export type WebhookFormat = "json" | "text";

export type DigestDeliverySummary = {
  id: string | number;
  period_key?: string | null;
  channel: DigestChannel;
  status: "pending" | "sent" | "failed" | string;
  recipient?: string | null;
  candidate_ids?: string | number[] | null;
  attempts?: number | null;
  error: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  sent_at?: string | null;
};

export type SentDigestEdition = {
  period_key: string;
  href: string;
  channels: DigestChannel[];
  sent_at: string | null;
};

export type SavedDigestSettings = {
  enabled: boolean;
  channels: DigestChannel[];
  day: number;
  time: string;
  timezone: string;
  minimum_score: number;
  maximum_books: number;
  only_new: boolean;
  include_quote_resurface?: boolean;
  include_deadlines?: boolean;
  deadline_lookahead_days?: number;
  include_reading_anniversaries?: boolean;
  filter_preset_id?: string | null;
  filter_preset_name?: string | null;
  filter_preset_missing?: boolean;
  app_url: string;
  discord_webhook_set: boolean;
  email_to: string;
  email_from: string;
  smtp_host: string;
  smtp_port: number;
  smtp_security: "none" | "starttls" | "ssl";
  smtp_username_set: boolean;
  smtp_password_set: boolean;
  webhook_url_set?: boolean;
  webhook_format?: WebhookFormat;
  webhook_auth_header_set?: boolean;
  webhook_secret_set?: boolean;
  last_delivery?: DigestDeliverySummary | null;
  channel_deliveries?: {
    discord?: DigestDeliverySummary | null;
    email?: DigestDeliverySummary | null;
    webhook?: DigestDeliverySummary | null;
  } | null;
};

export type DigestFormDraft = {
  enabled: boolean;
  discord: boolean;
  email: boolean;
  webhook?: boolean;
  day: number;
  time: string;
  timezone: string;
  minimumScore: string;
  maximumBooks: string;
  onlyNew: boolean;
  includeQuoteResurface?: boolean;
  includeDeadlines?: boolean;
  deadlineLookaheadDays?: string;
  includeReadingAnniversaries?: boolean;
  filterPresetId?: string;
  appUrl: string;
  discordWebhook: string;
  clearDiscord: boolean;
  emailTo: string;
  emailFrom: string;
  smtpHost: string;
  smtpPort: string;
  smtpSecurity: "none" | "starttls" | "ssl";
  smtpUsername: string;
  smtpPassword: string;
  clearSmtpCredentials: boolean;
  webhookUrl?: string;
  webhookFormat?: WebhookFormat;
  webhookAuthHeader?: string;
  webhookSecret?: string;
  clearWebhook?: boolean;
  clearWebhookAuthHeader?: boolean;
  clearWebhookSecret?: boolean;
};

function normalizeUrl(value: string): string {
  return value.trim().replace(/\/+$/, "");
}

function isValidEmailAddress(value: string): boolean {
  const trimmed = String(value ?? "").trim();
  if (!trimmed || /[\r\n]/.test(trimmed)) return false;
  const angleMatch = trimmed.match(/<([^<>]+)>$/);
  const address = (angleMatch ? angleMatch[1] : trimmed).trim();
  const atIndex = address.indexOf("@");
  if (atIndex <= 0 || atIndex === address.length - 1) return false;
  if (address.indexOf("@", atIndex + 1) !== -1) return false;
  return !/\s/.test(address);
}

export function hasSavedDigestChannelCredentials(
  saved: SavedDigestSettings,
  channel: DigestChannel,
): boolean {
  if (channel === "discord") {
    return Boolean(saved.discord_webhook_set);
  }
  if (channel === "webhook") {
    return (
      Boolean(saved.webhook_url_set) &&
      (Boolean(saved.webhook_auth_header_set) || Boolean(saved.webhook_secret_set))
    );
  }
  const port = Number(saved.smtp_port);
  const validPort = Number.isInteger(port) && port >= 1 && port <= 65535;
  const validSecurity =
    saved.smtp_security === "none" ||
    saved.smtp_security === "starttls" ||
    saved.smtp_security === "ssl";
  return (
    validPort &&
    validSecurity &&
    isValidEmailAddress(saved.email_to) &&
    isValidEmailAddress(saved.email_from) &&
    String(saved.smtp_host ?? "").trim() !== ""
  );
}

export function hasUnsavedDigestChanges(
  saved: SavedDigestSettings,
  draft: DigestFormDraft,
): boolean {
  if (draft.enabled !== Boolean(saved.enabled)) return true;
  if (draft.onlyNew !== Boolean(saved.only_new)) return true;
  if (
    draft.includeQuoteResurface !== undefined &&
    Boolean(draft.includeQuoteResurface) !== Boolean(saved.include_quote_resurface)
  ) {
    return true;
  }
  if (
    draft.includeDeadlines !== undefined &&
    Boolean(draft.includeDeadlines) !== Boolean(saved.include_deadlines)
  ) {
    return true;
  }
  if (draft.deadlineLookaheadDays !== undefined) {
    const lookahead = draft.deadlineLookaheadDays.trim();
    const savedLookahead = Number(saved.deadline_lookahead_days ?? 14);
    if (!lookahead || Number(lookahead) !== savedLookahead) return true;
  }
  if (
    draft.includeReadingAnniversaries !== undefined &&
    Boolean(draft.includeReadingAnniversaries) !==
      Boolean(saved.include_reading_anniversaries)
  ) {
    return true;
  }
  const savedChannels = Array.isArray(saved.channels) ? saved.channels : [];
  const savedDiscord = savedChannels.includes("discord");
  const savedEmail = savedChannels.includes("email");
  const savedWebhook = savedChannels.includes("webhook");
  if (
    draft.discord !== savedDiscord ||
    draft.email !== savedEmail ||
    Boolean(draft.webhook) !== savedWebhook
  ) {
    return true;
  }
  if (Number(draft.day) !== Number(saved.day)) return true;
  if (draft.time.trim() !== String(saved.time ?? "").trim()) return true;
  if (draft.timezone.trim() !== String(saved.timezone ?? "").trim()) return true;
  const minScore = draft.minimumScore.trim();
  if (!minScore || Number(minScore) !== Number(saved.minimum_score)) return true;
  const maxBooks = draft.maximumBooks.trim();
  if (!maxBooks || Number(maxBooks) !== Number(saved.maximum_books)) return true;
  const savedPresetId = saved.filter_preset_missing
    ? ""
    : String(saved.filter_preset_id ?? "").trim();
  const draftPresetId =
    draft.filterPresetId !== undefined
      ? String(draft.filterPresetId).trim()
      : savedPresetId;
  if (draftPresetId !== savedPresetId) return true;
  if (normalizeUrl(draft.appUrl) !== normalizeUrl(String(saved.app_url ?? ""))) return true;
  if (draft.discordWebhook.trim() !== "" || draft.clearDiscord) {
    return true;
  }
  if (draft.emailTo.trim() !== String(saved.email_to ?? "").trim()) return true;
  if (draft.emailFrom.trim() !== String(saved.email_from ?? "").trim()) return true;
  if (draft.smtpHost.trim() !== String(saved.smtp_host ?? "").trim()) return true;
  const port = draft.smtpPort.trim();
  if (!port || Number(port) !== Number(saved.smtp_port)) return true;
  if (draft.smtpSecurity !== saved.smtp_security) return true;
  if (
    draft.smtpUsername.trim() !== "" ||
    draft.smtpPassword !== "" ||
    draft.clearSmtpCredentials
  ) {
    return true;
  }
  const savedWebhookFormat = saved.webhook_format ?? "json";
  const draftWebhookFormat = draft.webhookFormat ?? savedWebhookFormat;
  if (draftWebhookFormat !== savedWebhookFormat) return true;
  if (
    String(draft.webhookUrl ?? "").trim() !== "" ||
    String(draft.webhookAuthHeader ?? "").trim() !== "" ||
    String(draft.webhookSecret ?? "") !== "" ||
    Boolean(draft.clearWebhook) ||
    Boolean(draft.clearWebhookAuthHeader) ||
    Boolean(draft.clearWebhookSecret)
  ) {
    return true;
  }
  return false;
}

export function shouldShowDigestTestButton(
  saved: SavedDigestSettings,
  draft: DigestFormDraft,
  channel: DigestChannel,
): boolean {
  const savedChannels = Array.isArray(saved.channels) ? saved.channels : [];
  if (channel === "discord") {
    return (
      hasSavedDigestChannelCredentials(saved, "discord") ||
      savedChannels.includes("discord") ||
      draft.discord ||
      draft.discordWebhook.trim() !== ""
    );
  }
  if (channel === "webhook") {
    return (
      hasSavedDigestChannelCredentials(saved, "webhook") ||
      savedChannels.includes("webhook") ||
      Boolean(draft.webhook) ||
      String(draft.webhookUrl ?? "").trim() !== ""
    );
  }
  return (
    hasSavedDigestChannelCredentials(saved, "email") ||
    savedChannels.includes("email") ||
    draft.email ||
    draft.emailTo.trim() !== "" ||
    draft.emailFrom.trim() !== "" ||
    draft.smtpHost.trim() !== "" ||
    draft.smtpUsername.trim() !== "" ||
    draft.smtpPassword !== ""
  );
}

export function canTestDigestChannel(
  saved: SavedDigestSettings,
  draft: DigestFormDraft,
  channel: DigestChannel,
): boolean {
  return (
    hasSavedDigestChannelCredentials(saved, channel) &&
    !hasUnsavedDigestChanges(saved, draft)
  );
}

export function canRunDigestNow(
  saved: SavedDigestSettings,
  draft: DigestFormDraft,
): boolean {
  const savedChannels = Array.isArray(saved.channels) ? saved.channels : [];
  return (
    savedChannels.length > 0 &&
    (draft.discord || draft.email || Boolean(draft.webhook)) &&
    !hasUnsavedDigestChanges(saved, draft)
  );
}

export function visibleDigestDeliveries(
  saved: Pick<SavedDigestSettings, "last_delivery" | "channel_deliveries">,
): DigestDeliverySummary[] {
  if (saved.channel_deliveries && typeof saved.channel_deliveries === "object") {
    const entries: DigestDeliverySummary[] = [];
    for (const channel of ["discord", "email", "webhook"] as const) {
      const delivery = saved.channel_deliveries[channel];
      if (delivery && !String(delivery.period_key ?? "").startsWith("test-")) {
        entries.push(delivery);
      }
    }
    return entries;
  }
  if (
    saved.last_delivery &&
    !String(saved.last_delivery.period_key ?? "").startsWith("test-")
  ) {
    return [saved.last_delivery];
  }
  return [];
}

export function buildDigestPeriodHref(periodKey: string): string {
  const trimmed = String(periodKey ?? "").trim();
  return `/?view=discover&digest=1&digest_period=${encodeURIComponent(trimmed)}`;
}

export function sentDigestEditions(
  deliveries?: readonly DigestDeliverySummary[] | null,
  fallbackSettings?: Pick<
    SavedDigestSettings,
    "last_delivery" | "channel_deliveries"
  > | null,
): SentDigestEdition[] {
  const byPeriod = new Map<string, SentDigestEdition>();
  const candidates: DigestDeliverySummary[] = [
    ...(Array.isArray(deliveries) ? deliveries : []),
    ...(fallbackSettings ? visibleDigestDeliveries(fallbackSettings) : []),
  ];
  for (const entry of candidates) {
    if (!entry || entry.status !== "sent") continue;
    const periodKey = String(entry.period_key ?? "").trim();
    if (!periodKey || periodKey.startsWith("test-")) continue;
    const channel =
      entry.channel === "discord" ||
      entry.channel === "email" ||
      entry.channel === "webhook"
        ? entry.channel
        : null;
    const timestamp =
      entry.sent_at ?? entry.updated_at ?? entry.created_at ?? null;
    const existing = byPeriod.get(periodKey);
    if (!existing) {
      byPeriod.set(periodKey, {
        period_key: periodKey,
        href: buildDigestPeriodHref(periodKey),
        channels: channel ? [channel] : [],
        sent_at: timestamp,
      });
    } else {
      if (channel && !existing.channels.includes(channel)) {
        existing.channels.push(channel);
      }
      if (!existing.sent_at && timestamp) {
        existing.sent_at = timestamp;
      }
    }
  }
  return [...byPeriod.values()];
}

export function isDigestSupportedPreset(preset: SavedFilterPreset): boolean {
  if (preset.view !== "discover") return false;
  return !(
    preset.filters.search_mode === "semantic" &&
    preset.filters.q.trim() !== ""
  );
}

export function digestSupportedDiscoverPresets(
  presets: readonly SavedFilterPreset[],
): SavedFilterPreset[] {
  return presets.filter(isDigestSupportedPreset);
}

export function formatDigestPresetSummary(preset: SavedFilterPreset): string {
  const f = preset.filters;
  if (f.search_mode === "semantic" && f.q.trim() !== "") {
    return "Semantic search isn’t supported in weekly digests";
  }
  const parts: string[] = [];
  if (f.release_status === "upcoming") parts.push("Upcoming");
  else if (f.release_status === "published") parts.push("Published");
  if (f.author_familiarity === "read_authors") parts.push("Read authors");
  else if (f.author_familiarity === "new_authors") parts.push("New authors");
  else if (f.author_familiarity === "followed_authors")
    parts.push("Followed authors");
  if (f.series_mode === "standalone") parts.push("Standalone");
  else if (f.series_mode === "started_series") parts.push("Started series");
  const includedGenres =
    Array.isArray(f.genres) && f.genres.length > 0
      ? f.genres
      : f.genre
        ? [f.genre]
        : [];
  if (includedGenres.length === 1) parts.push(genreLabel(includedGenres[0]));
  else if (includedGenres.length > 1)
    parts.push(includedGenres.map((g) => genreLabel(g)).join(" + "));
  if (f.exclude_genres.length === 1) parts.push(`Excludes ${genreLabel(f.exclude_genres[0])}`);
  else if (f.exclude_genres.length > 1)
    parts.push(`Excludes ${f.exclude_genres.length} genres`);
  if (f.length === "short") parts.push("Short (<300 pages)");
  else if (f.length === "medium") parts.push("Medium (300–499 pages)");
  else if (f.length === "long") parts.push("Long (500+ pages)");
  if (f.published_after !== null && f.published_before !== null) {
    parts.push(`${f.published_after}–${f.published_before}`);
  } else if (f.published_after !== null) {
    parts.push(`From ${f.published_after}`);
  } else if (f.published_before !== null) {
    parts.push(`Through ${f.published_before}`);
  }
  if (f.q) parts.push(`Search “${f.q}”`);
  if (f.source_id !== null) parts.push("Specific source");
  parts.push("Matches your Discover saved view");
  return parts.join(" · ");
}

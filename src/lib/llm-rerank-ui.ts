import { isLocalOrPrivateLlmHostname } from "./llm-rerank.js";

export type LlmCatalogProviderChoice = {
  id: string;
  name: string;
  api: string;
  npm?: string;
  models: Array<{ id: string; name: string }>;
};

export type LlmRerankSettingsView = {
  enabled: boolean;
  pairwise_enabled?: boolean;
  mode?: string;
  provider: string;
  api_url: string;
  model: string;
  api_key_set: boolean;
  last_status?: string;
  last_error?: string;
  last_attempt_at?: string;
  last_success_at?: string;
  cooldown_until?: string;
};

// The server alone knows its endpoint allowlist. This only detects incompatibilities
// visible in the form; the absence of a warning does not guarantee eligibility.
export function pairwiseSettingsIssue(settings: {
  mode: string;
  model: string;
  hasApiKey: boolean;
  apiUrl: string;
}): string | null {
  if (settings.mode !== "ollama") return "Choose Ollama mode.";
  if (settings.hasApiKey) return "Remove the API key.";
  const model = settings.model.trim().toLowerCase();
  if (!model) return "Choose a local model.";
  if (model.endsWith("-cloud") || model.endsWith(":cloud")) {
    return "Choose a local model instead of a cloud model.";
  }
  try {
    const host = new URL(settings.apiUrl.trim() || "http://ollama:11434").hostname
      .toLowerCase().replace(/\.$/, "");
    const localName = (!host.includes(".") && !host.includes(":")) || [".internal", ".lan", ".home.arpa"].some((suffix) => host.endsWith(suffix));
    if (!host || (!localName && !isLocalOrPrivateLlmHostname(host))) {
      return "Choose a local Ollama endpoint.";
    }
  } catch {
    return "Choose a valid local Ollama endpoint.";
  }
  return null;
}

export type LlmRerankOverrides = {
  enabled: boolean | null;
  provider: string | null;
  apiUrl: string | null;
  model: string | null;
};

export function selectLlmCatalogProvider(
  providerId: string,
  catalogProviders: ReadonlyArray<LlmCatalogProviderChoice>,
): {
  provider: string;
  apiUrl: string | null;
  model: string | null;
} {
  if (!providerId) {
    return { provider: "", apiUrl: "", model: null };
  }
  const match = catalogProviders.find((item) => item.id === providerId);
  if (!match) {
    return { provider: providerId, apiUrl: null, model: null };
  }
  return {
    provider: providerId,
    apiUrl: match.api ? match.api : "",
    model: match.models.length > 0 ? match.models[0].id : "",
  };
}

export function llmCardStatus(settings: {
  enabled: boolean;
  last_status?: string;
  last_error?: string;
}) {
  if (!settings.enabled) {
    return {
      state: "disabled" as const,
      label: "Disabled",
      badgeClass: "preset-tonal-surface",
      degraded: false,
    };
  }
  if (settings.last_status === "failed" || Boolean(settings.last_error?.trim())) {
    return {
      state: "degraded" as const,
      label: "Degraded",
      badgeClass: "preset-tonal-warning",
      degraded: true,
    };
  }
  return {
    state: "enabled" as const,
    label: "Enabled",
    badgeClass: "preset-tonal-success",
    degraded: false,
  };
}

export type LlmScoringSettingsView = {
  enabled: boolean;
  model: string;
  api_key_set: boolean;
  monthly_budget_usd: number;
  month_spend_usd: number;
  last_status: string;
  last_error: string;
  last_attempt_at: string;
  last_success_at: string;
  retry_count: number;
  max_retries: number;
  next_retry_at: string;
  hold_until: string;
};

export function llmScoringCardStatus(settings: {
  enabled: boolean;
  last_status?: string;
  last_error?: string;
}) {
  if (!settings.enabled) {
    return {
      state: "disabled" as const,
      label: "Disabled",
      badgeClass: "preset-tonal-surface",
      alert: false,
    };
  }
  if (settings.last_status === "monthly_budget_reached") {
    return {
      state: "budget_paused" as const,
      label: "Budget paused",
      badgeClass: "preset-tonal-warning",
      alert: true,
    };
  }
  if (settings.last_status === "retry_scheduled") {
    return {
      state: "retry_scheduled" as const,
      label: "Retry scheduled",
      badgeClass: "preset-tonal-warning",
      alert: true,
    };
  }
  if (settings.last_status === "failed" || Boolean(settings.last_error?.trim())) {
    return {
      state: "failed" as const,
      label: "Failed",
      badgeClass: "preset-tonal-error",
      alert: true,
    };
  }
  return {
    state: "active" as const,
    label: "Active",
    badgeClass: "preset-tonal-success",
    alert: false,
  };
}

export function applyLlmRerankFormOverrides(formData: FormData): LlmRerankOverrides {
  return {
    enabled: formData.get("enabled") === "on",
    provider: String(formData.get("provider") ?? "").trim(),
    apiUrl: String(formData.get("apiUrl") ?? "").trim(),
    model: String(formData.get("model") ?? "").trim(),
  };
}

export function resetLlmRerankOverrides(): LlmRerankOverrides {
  return {
    enabled: null,
    provider: null,
    apiUrl: null,
    model: null,
  };
}

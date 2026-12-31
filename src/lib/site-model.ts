export const providerNames = {
  openai: "OpenAI",
  deepseek: "DeepSeek",
  paratera: "并行智算云 Paratera",
} as const;
export type ModelProvider = keyof typeof providerNames;

const voiceNames = { tencent: "腾讯云一句话识别", glm: "并行智算云 GLM" };
type VoiceProvider = keyof typeof voiceNames;

export type SiteServices = {
  modelProvider?: ModelProvider | null;
  voiceProviders?: VoiceProvider[];
};

export type SiteModelInfo = {
  source: "none" | "environment" | "saved";
  model: string;
  invalidEnvironment?: boolean;
  availableProviders?: ModelProvider[];
  voiceProviders?: VoiceProvider[];
} & ({ enabled: true; provider: ModelProvider } | { enabled: false; provider: null });

export function providerLabel(id?: ModelProvider | null) {
  return id && Object.hasOwn(providerNames, id) ? providerNames[id] : "本站所选模型服务";
}

export function providerOptions(info: SiteModelInfo): ModelProvider[] {
  // An older server reports the saved selection but has no option list.
  const ids = info.availableProviders ?? ["openai", "deepseek", ...(info.provider ? [info.provider] : [])];
  return [...new Set(ids)].filter(id => Object.hasOwn(providerNames, id));
}

export function voiceLabels(services: SiteServices) {
  // Older servers don't say which of the two supported services is active.
  const ids = services.voiceProviders ?? (services.modelProvider === "paratera" ? ["tencent", "glm"] : []);
  return ids.map(id => voiceNames[id]).filter(Boolean);
}

export function servicesFor(account?: SiteServices): SiteServices {
  return { modelProvider: account?.modelProvider, voiceProviders: account?.voiceProviders };
}

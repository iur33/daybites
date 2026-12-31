import test from "node:test";
import assert from "node:assert/strict";
import { providerLabel, providerOptions, servicesFor, voiceLabels, type SiteModelInfo } from "../src/lib/site-model";

test("配置页按服务端列表展示，旧服务只补回当前选择", () => {
  const empty: SiteModelInfo = { source: "none", enabled: false, provider: null, model: "" };
  assert.deepEqual(providerOptions(empty), ["openai", "deepseek"]);
  assert.deepEqual(providerOptions({ ...empty, availableProviders: ["deepseek"] }), ["deepseek"]);
  assert.deepEqual(providerOptions({ ...empty, availableProviders: [] }), []);
  const saved = { source: "saved", enabled: true, model: "old" } as const;
  assert.deepEqual(providerOptions({ ...saved, provider: "openai" }), ["openai", "deepseek"]);
  assert.deepEqual(providerOptions({ ...saved, provider: "paratera" }), ["openai", "deepseek", "paratera"]);
  assert.equal(providerLabel(undefined), "本站所选模型服务");
  assert.equal(providerLabel("deepseek"), "DeepSeek");
});

test("语音开关与服务商告知使用同一份配置", () => {
  assert.deepEqual(voiceLabels(servicesFor()), []);
  assert.deepEqual(voiceLabels({ modelProvider: "openai" }), []);
  assert.deepEqual(voiceLabels({ modelProvider: "paratera", voiceProviders: [] }), []);
  assert.deepEqual(voiceLabels({ modelProvider: "paratera", voiceProviders: ["glm"] }), ["并行智算云 GLM"]);
  assert.deepEqual(voiceLabels({ modelProvider: "paratera" }), ["腾讯云一句话识别", "并行智算云 GLM"]);
});

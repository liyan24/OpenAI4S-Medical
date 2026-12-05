import { useState } from "preact/hooks";
import { LANG, t } from "../../i18n";
import { apiErrorText } from "../../features/customize/api";
import { hint } from "../../features/customize/host";
import {
  getRoutingCatalog,
  savePlannerConfig,
  type PlannerConfig,
  type RoutingCatalog,
} from "../../features/routing";
import { Icon } from "./icons";
import { Empty, Hdr, Pill } from "./ui";
import { useTabRead } from "./hooks";
import "../routing/routing.css";

const EMPTY: RoutingCatalog = { models: [], specialists: [], skills: [], planner_config: { models: {}, experts: {} } };
const CAPABILITIES = ["text_generation", "code", "planner", "vision", "image_generation", "embedding", "rerank"] as const;
const CAPABILITY_ICONS: Record<string, string> = {
  text_generation: "file-text",
  code: "terminal",
  planner: "compass",
  vision: "eye-context",
  image_generation: "sparkles",
  embedding: "search",
  rerank: "sliders",
};
const COPY = {
  zh: {
    desc: "配置 planner 可选择的模型能力、专家默认模型和 Skill 白名单。这里不保存密钥，也不修改专家或 Skill 正文。",
    models: "模型能力",
    experts: "专家组合",
    skills: "Skills（可搜索多选）",
    search: "搜索 Skill",
    defaultModel: "默认模型",
    save: "保存路由组合",
    reset: "恢复目录默认",
    saved: "路由组合已保存，新任务将使用新配置",
    saveFailed: "保存失败：{0}",
    imageNote: "只有显式启用文生图能力的配置档才能执行框架图；image/vision 名称本身不代表可生成图片。",
  },
  en: {
    desc: "Configure model capabilities, expert defaults and Skill allowlists available to the planner. No credentials or recipe bodies are stored here.",
    models: "Model capabilities",
    experts: "Expert bindings",
    skills: "Skills (searchable multi-select)",
    search: "Search Skills",
    defaultModel: "Default model",
    save: "Save routing bindings",
    reset: "Restore catalog defaults",
    saved: "Routing bindings saved; new plans will use them",
    saveFailed: "Save failed: {0}",
    imageNote: "Only profiles explicitly marked for image generation can run diagrams. An image/vision name alone is not generation capability.",
  },
} as const;

function copy(key: keyof (typeof COPY)["zh"], ...args: string[]): string {
  let value: string = COPY[LANG === "zh" ? "zh" : "en"][key];
  args.forEach((arg, index) => { value = value.replace(`{${index}}`, arg); });
  return value;
}

function defaults(catalog: RoutingCatalog): PlannerConfig {
  return {
    models: {},
    experts: Object.fromEntries(catalog.specialists.map((expert) => [expert.id, {
      model_id: expert.model_id,
      skill_names: [...expert.skill_names],
      capabilities: [...expert.capabilities],
    }])),
  };
}

function initialConfig(catalog: RoutingCatalog): PlannerConfig {
  const base = defaults(catalog);
  return {
    models: { ...catalog.planner_config.models },
    experts: { ...base.experts, ...catalog.planner_config.experts },
  };
}

export function RoutingPlannerTab() {
  const [catalog, setCatalog] = useState<RoutingCatalog>(EMPTY);
  const [config, setConfig] = useState<PlannerConfig>({ models: {}, experts: {} });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [skillQuery, setSkillQuery] = useState("");
  useTabRead("routing", async (current) => {
    try {
      const next = await getRoutingCatalog();
      if (!current()) return;
      setCatalog(next);
      setConfig(initialConfig(next));
      setError("");
    } catch (cause) {
      if (current()) setError(apiErrorText(cause));
    }
  }, setError);

  const toggleCapability = (id: string, capability: string) => {
    setConfig((current) => {
      const model = catalog.models.find((item) => item.id === id);
      const existing = current.models[id]?.capabilities || model?.capabilities || [];
      const capabilities = existing.includes(capability)
        ? existing.filter((item) => item !== capability)
        : [...existing, capability];
      return { ...current, models: { ...current.models, [id]: { capabilities } } };
    });
  };
  const save = async () => {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      const next = await savePlannerConfig(config);
      setCatalog(next);
      setConfig(initialConfig(next));
      hint(copy("saved"));
    } catch (cause) {
      setError(copy("saveFailed", apiErrorText(cause)));
    } finally {
      setSaving(false);
    }
  };
  const skills = catalog.skills.filter((skill) => !skillQuery || `${skill.name} ${skill.description}`.toLowerCase().includes(skillQuery.toLowerCase()));

  return (
    <div class="routing-config">
      <Hdr title={t("cust.tab.routing")} sub={copy("desc")} />
      {error ? <div class="timeline-error" role="alert">{error}</div> : null}
      <div class="form-actions">
        <button type="button" class="solid-btn" disabled={saving} onClick={() => void save()}>{saving ? t("common.saving") : copy("save")}</button>
        <button type="button" class="outline-btn" disabled={saving} onClick={() => setConfig(defaults(catalog))}>{copy("reset")}</button>
      </div>
      <h3><Icon name="server" size={16} /> {copy("models")}</h3>
      <p class="cust-sub">{copy("imageNote")}</p>
      {catalog.models.length ? catalog.models.map((model) => (
        <div class="cust-row routing-capability-card" data-model-id={model.id} key={model.id}>
          <div class="info">
            <div class="nm"><Icon name="server" size={15} /><span>{model.id}</span><Pill>{model.provider}</Pill></div>
            <div class="ds">{model.description}</div>
            <div class="routing-capability-options">
              {CAPABILITIES.map((capability) => {
                const selected = (config.models[model.id]?.capabilities || model.capabilities).includes(capability);
                return (
                  <label class={selected ? "routing-capability selected" : "routing-capability"} key={capability}>
                    <input type="checkbox" checked={selected} disabled={!model.available} onChange={() => toggleCapability(model.id, capability)} />
                    <Icon name={CAPABILITY_ICONS[capability] || "box"} size={14} />
                    <span>{t(`routing.capability.${capability}`)}</span>
                  </label>
                );
              })}
            </div>
          </div>
        </div>
      )) : <Empty>{t("routing.catalog.emptyModels")}</Empty>}
      <h3><Icon name="users" size={16} /> {copy("experts")}</h3>
      <label class="skill-lbl" for="routing-skill-search">{copy("skills")}</label>
      <input id="routing-skill-search" class="cust-input" placeholder={copy("search")} value={skillQuery} onInput={(event) => setSkillQuery((event.target as HTMLInputElement).value)} />
      {catalog.specialists.map((expert) => {
        const selected = config.experts[expert.id] || { model_id: expert.model_id, skill_names: expert.skill_names, capabilities: expert.capabilities };
        return (
          <div class="cust-row routing-expert-binding" data-expert-id={expert.id} key={expert.id}>
            <div class="info">
              <div class="nm"><Icon name="users" size={15} /><span>{expert.id}</span></div>
              <div class="ds">{expert.description}</div>
              <label class="skill-lbl" for={`routing-expert-model-${expert.id}`}>{copy("defaultModel")}</label>
              <select
                id={`routing-expert-model-${expert.id}`}
                class="cust-input"
                value={selected.model_id}
                onChange={(event) => setConfig((current) => ({ ...current, experts: { ...current.experts, [expert.id]: { ...selected, model_id: (event.target as HTMLSelectElement).value } } }))}
              >
                {catalog.models.filter((model) => model.available).map((model) => <option value={model.id} key={model.id}>{model.id}</option>)}
              </select>
              <div class="routing-skill-chips">
                {skills.map((skill) => {
                  const checked = selected.skill_names.includes(skill.name);
                  return (
                    <label class={checked ? "routing-skill-chip selected" : "routing-skill-chip"} key={`${expert.id}-${skill.name}`} title={skill.description}>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => setConfig((current) => ({
                          ...current,
                          experts: {
                            ...current.experts,
                            [expert.id]: {
                              ...selected,
                              skill_names: checked ? selected.skill_names.filter((name) => name !== skill.name) : [...selected.skill_names, skill.name],
                            },
                          },
                        }))}
                      />
                      <Icon name="package" size={13} /><span>{skill.name}</span>
                    </label>
                  );
                })}
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

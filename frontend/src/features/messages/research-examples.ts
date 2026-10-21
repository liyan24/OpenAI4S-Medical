/**
 * 科研场景示例 (research-scenario examples): ten TCM real-world-study
 * starters grouped under five scenarios, rendered by `renderEmptySession`
 * below the generic starter chips. The strings are a feature-local copy
 * table; the generated F-07 dictionaries stay unchanged.
 *
 * A card click dispatches the question through the lane's window `send` —
 * the same function the composer's Enter key dispatches — so on a fresh
 * session the F-11 send chain creates the frame itself. This is the
 * paste-and-Enter path, not a separate session-creation channel.
 */

import { copyLookup, type CopyTable } from "../../i18n/copy";
import { callLane } from "../sessions/lane";
import { el } from "./dom";

export type ResearchGroupId =
  | "association"
  | "network"
  | "cluster"
  | "temporal"
  | "departments";

export type ResearchExample = { id: string; group: ResearchGroupId };

export const RESEARCH_GROUP_ORDER: readonly ResearchGroupId[] = [
  "association",
  "network",
  "cluster",
  "temporal",
  "departments",
];

export const RESEARCH_EXAMPLES: readonly ResearchExample[] = [
  { id: "drugPair", group: "association" },
  { id: "syndromeHerb", group: "association" },
  { id: "community", group: "network" },
  { id: "coreHerbs", group: "network" },
  { id: "prescription", group: "cluster" },
  { id: "symptom", group: "cluster" },
  { id: "transitions", group: "temporal" },
  { id: "firstVisit", group: "temporal" },
  { id: "herbUse", group: "departments" },
  { id: "syndromes", group: "departments" },
];

const COPY: CopyTable = {
  zh: {
    "research.section.title": "科研场景示例",
    "research.section.hint": "点击卡片，即把该问题作为首条消息发送并开始分析。",
    "research.group.association": "关联规则挖掘",
    "research.group.network": "配伍网络",
    "research.group.cluster": "聚类分析",
    "research.group.temporal": "证候时序",
    "research.group.departments": "科室对比",
    "research.ex.drugPair.title": "药-药关联规则",
    "research.ex.drugPair.desc": "挖掘乳腺科处方中的高频药对，量化陈皮与茯苓的共现关系。",
    "research.ex.drugPair.prompt":
      "对乳腺科（dept_id='013'）处方做药-药关联规则挖掘：事务为处方（prescription 经 prescription_herb 取 herb_name_std 标准药名集合）。1) 专项回答：陈皮与茯苓是否经常一起使用？给出'陈皮→茯苓'和'茯苓→陈皮'两个方向的置信度、支持度、提升度、共现次数。2) 列出支持度≥5% 的 TOP10 药对规则（含 support/confidence/lift/count）。",
    "research.ex.syndromeHerb.title": "证-药关联规则",
    "research.ex.syndromeHerb.desc": "在含「脾虚」证型的就诊中发现常见用药及其规则强度。",
    "research.ex.syndromeHerb.prompt":
      "在证型名称含'脾虚'的就诊中（syndrome 表 name_std LIKE '%脾虚%'），常见哪些中药？以就诊为事务，给出置信度≥30% 的 TOP10 证-药规则，包含 support/confidence/lift/count 四个指标，并说明'支持度'和'置信度'在此处的含义。",
    "research.ex.community.title": "配伍社区网络",
    "research.ex.community.desc": "构建乳腺科用药共现网络，用 Louvain 社区发现划分配伍团体。",
    "research.ex.community.prompt":
      "构建乳腺科用药配伍网络：节点为高频标准药名（取出现就诊数最多的 50 味药），边为两药在同一处方共现，边权为共现就诊数（保留权重≥50 的边）。用 networkx 的 Louvain 社区发现（固定随机种子保证可复现），报告：1) 社区数量及各社区的核心药物成员；2) 加权度中心性 TOP10 的核心药物；3) 画一张网络图（中文标注药名）。最后说明'社区只代表共现密度，不等于经典方'。",
    "research.ex.coreHerbs.title": "核心药与角药",
    "research.ex.coreHerbs.desc": "从网络结构找出乳腺科处方的核心药物与潜在药对/角药。",
    "research.ex.coreHerbs.prompt":
      "从配伍网络结构角度分析乳腺科处方：以药-药共现构建网络，找出处于核心位置的药物（加权度 TOP10），并找出 2-3 组可能存在的'药对/角药'结构（紧密共现的小团体，可用社区或三角形motif），给出每组的支持证据（共现次数）。",
    "research.ex.prescription.title": "处方聚类",
    "research.ex.prescription.desc": "以高频药物为特征对乳腺科处方聚类，观察处方的自然分组。",
    "research.ex.prescription.prompt":
      "以乳腺科每张处方的标准药名集合为对象，选取高频药（出现≥1000 次就诊的药）作为特征，用 Jaccard 相似度做 k-medoids 风格聚类（k=4，固定随机种子保证可复现）。输出每类的规模、代表药物（类内出现比例最高的前 8 味）及类内出现比例。最后说明：这些聚类能否直接命名为某个临床证型？",
    "research.ex.symptom.title": "症状聚类",
    "research.ex.symptom.desc": "以高频症状为特征对乳腺科就诊聚类，探索症状的自然分组。",
    "research.ex.symptom.prompt":
      "以乳腺科每次就诊的症状集合为对象（symptom 表 name_std，category='症状' 的记录），选取高频症状作为特征，用 Jaccard 相似度做 k-medoids 风格聚类（k=3，固定随机种子）。输出每类规模、代表症状及类内出现比例，并说明这些探索性分组能否自动命名为临床证型或作为自动诊断。",
    "research.ex.transitions.title": "证候转移全景",
    "research.ex.transitions.desc": "统计全库多次就诊患者的证候变化与常见转移路径。",
    "research.ex.transitions.prompt":
      "证候时序分析（全库范围）：1) 统计有多次就诊的患者数；2) 其中证候发生变化的患者数；3) 最常见的证候转移 TOP10（前证→后证，含转移次数）；4) 最常见的两步证候路径 TOP5（证A→证B→证C，含支持次数）。可利用 visit 表 visit_seq 排序或 Neo4j 的'下一次就诊'关系。",
    "research.ex.firstVisit.title": "首诊证型纵向观察",
    "research.ex.firstVisit.desc": "追踪首诊「肝郁脾虚证」患者第二次就诊的证型分布。",
    "research.ex.firstVisit.prompt":
      "乳腺科纵向观察：首诊（visit_seq=1）证型为'肝郁脾虚证'的患者，第二次就诊（visit_seq=2）的证型分布如何？给出分布表（证型、就诊数、占比），并说明这种'变化'能否直接解释为疾病传变或治疗有效。",
    "research.ex.herbUse.title": "科室用药对比",
    "research.ex.herbUse.desc": "对比乳腺科与内科的高频用药构成与占比差异。",
    "research.ex.herbUse.prompt":
      "比较乳腺科（dept_id='013'）与内科的用药构成差异。分别计算两科总就诊数，再计算各科用药频次 TOP10 的标准药名及其'去重就诊数/本科总就诊数'占比，输出次数、比例和两科率差。最后说明：这种率差能否解释为两科医疗水平或疗效差异？",
    "research.ex.syndromes.title": "科室证型对比",
    "research.ex.syndromes.desc": "对比乳腺科与内科的证型构成，并以条形图呈现。",
    "research.ex.syndromes.prompt":
      "比较乳腺科与内科的证型构成差异。输出两科各自 TOP10 证型的去重就诊数、占本科就诊比例、以及率差，画一张中文对比图（两科并排的横向条形图），并讨论患者构成和疾病谱对结果的影响。",
  },
  en: {
    "research.section.title": "Research scenario examples",
    "research.section.hint": "Click a card to send its question as the first message and start the analysis.",
    "research.group.association": "Association rule mining",
    "research.group.network": "Compatibility networks",
    "research.group.cluster": "Clustering analysis",
    "research.group.temporal": "Syndrome trajectories",
    "research.group.departments": "Department comparison",
    "research.ex.drugPair.title": "Herb–herb association rules",
    "research.ex.drugPair.desc": "Mine frequent herb pairs in breast clinic prescriptions and quantify the Chenpi–Fuling co-occurrence.",
    "research.ex.drugPair.prompt":
      "Mine herb–herb association rules from the breast clinic (dept_id='013') prescriptions: each transaction is a prescription (the set of standardized herb names herb_name_std from prescription joined via prescription_herb). 1) Answer specifically: are Chenpi and Fuling frequently used together? Give the confidence, support, lift and co-occurrence count for both directions 'Chenpi→Fuling' and 'Fuling→Chenpi'. 2) List the TOP10 herb-pair rules with support ≥5% (including support/confidence/lift/count).",
    "research.ex.syndromeHerb.title": "Syndrome–herb association rules",
    "research.ex.syndromeHerb.desc": "Find the herbs commonly used in visits whose syndrome involves spleen deficiency.",
    "research.ex.syndromeHerb.prompt":
      "In visits whose syndrome name contains '脾虚' (syndrome table name_std LIKE '%脾虚%'), which herbs are common? Using the visit as the transaction, give the TOP10 syndrome–herb rules with confidence ≥30%, including the four metrics support/confidence/lift/count, and explain what 'support' and 'confidence' mean here.",
    "research.ex.community.title": "Compatibility community network",
    "research.ex.community.desc": "Build the breast clinic co-occurrence network and partition it with Louvain community detection.",
    "research.ex.community.prompt":
      "Build the breast clinic herb-compatibility network: nodes are high-frequency standardized herb names (the 50 herbs appearing in the most visits), edges connect two herbs co-occurring in the same prescription, edge weight is the number of co-occurring visits (keep edges with weight ≥50). Use networkx Louvain community detection (fix the random seed for reproducibility) and report: 1) the number of communities and the core herb members of each; 2) the TOP10 core herbs by weighted degree centrality; 3) draw a network graph (herb names labeled in Chinese). Finally note that 'communities only represent co-occurrence density, not classical formulas'.",
    "research.ex.coreHerbs.title": "Core herbs and corner-herb triads",
    "research.ex.coreHerbs.desc": "Find the structurally central herbs and candidate herb-pair/triad cliques in breast clinic prescriptions.",
    "research.ex.coreHerbs.prompt":
      "Analyze breast clinic prescriptions from the perspective of compatibility-network structure: build the network from herb–herb co-occurrence, find the herbs in core positions (TOP10 by weighted degree), and identify 2–3 candidate 'herb pair / corner-herb triad' structures (tightly co-occurring cliques, via communities or triangle motifs), with supporting evidence (co-occurrence counts) for each group.",
    "research.ex.prescription.title": "Prescription clustering",
    "research.ex.prescription.desc": "Cluster breast clinic prescriptions on high-frequency herbs to see their natural groupings.",
    "research.ex.prescription.prompt":
      "Cluster breast clinic prescriptions, each represented as its set of standardized herb names: select high-frequency herbs (those appearing in ≥1000 visits) as features and run k-medoids-style clustering with Jaccard similarity (k=4, fixed random seed for reproducibility). Output each cluster's size, its representative herbs (the top 8 by within-cluster frequency) and their within-cluster proportions. Finally explain: can these clusters be directly named as clinical syndrome types?",
    "research.ex.symptom.title": "Symptom clustering",
    "research.ex.symptom.desc": "Cluster breast clinic visits on high-frequency symptoms to explore natural symptom groupings.",
    "research.ex.symptom.prompt":
      "Cluster breast clinic visits, each represented as its symptom set (records in the symptom table name_std with category='症状'): select high-frequency symptoms as features and run k-medoids-style clustering with Jaccard similarity (k=3, fixed random seed). Output each cluster's size, representative symptoms and their within-cluster proportions, and explain whether these exploratory groupings can be automatically named as clinical syndrome types or used as automatic diagnoses.",
    "research.ex.transitions.title": "Syndrome transition overview",
    "research.ex.transitions.desc": "Count syndrome changes across multi-visit patients and the most common transition paths.",
    "research.ex.transitions.prompt":
      "Syndrome trajectory analysis (whole database): 1) count patients with multiple visits; 2) among them, count patients whose syndrome changed; 3) the TOP10 most common syndrome transitions (previous→next syndrome, with transition counts); 4) the TOP5 most common two-step syndrome paths (syndrome A→B→C, with support counts). You may use the visit table's visit_seq ordering or Neo4j's 'next visit' relationship.",
    "research.ex.firstVisit.title": "First-visit syndrome follow-up",
    "research.ex.firstVisit.desc": "Track the second-visit syndrome distribution of patients first diagnosed with liver-constraint spleen-deficiency.",
    "research.ex.firstVisit.prompt":
      "Breast clinic longitudinal observation: for patients whose first-visit (visit_seq=1) syndrome is '肝郁脾虚证', what is the syndrome distribution at the second visit (visit_seq=2)? Give a distribution table (syndrome, visit count, proportion), and explain whether this 'change' can be directly interpreted as disease progression or treatment effectiveness.",
    "research.ex.herbUse.title": "Department herb-use comparison",
    "research.ex.herbUse.desc": "Compare the top-herb composition and visit shares of the breast clinic and internal medicine.",
    "research.ex.herbUse.prompt":
      "Compare the medication composition of the breast clinic (dept_id='013') and internal medicine. First compute each department's total visit count, then for each department the TOP10 standardized herb names by frequency and their share 'distinct visits / department total visits'; output counts, proportions and the rate difference between the two departments. Finally explain: can this rate difference be interpreted as a difference in medical quality or efficacy between the departments?",
    "research.ex.syndromes.title": "Department syndrome comparison",
    "research.ex.syndromes.desc": "Compare the syndrome composition of the breast clinic and internal medicine, with a bar chart.",
    "research.ex.syndromes.prompt":
      "Compare the syndrome composition of the breast clinic and internal medicine. Output each department's TOP10 syndromes with distinct visit counts, their share of the department's visits, and the rate differences; draw a Chinese-labeled comparison chart (side-by-side horizontal bars for the two departments), and discuss how patient composition and disease spectrum affect the result.",
  },
};

const rt = copyLookup(COPY);

export function researchExampleCopy(key: string): string {
  return rt(key);
}

/**
 * The grouped card grid. `host` is the `.empty-session` wrapper. The sent
 * text is captured at render time so it always matches the card on screen.
 */
export function renderResearchExamples(host: ParentNode | null): void {
  if (!host || typeof document === "undefined") return;
  const section = el("div", "es-research");
  section.appendChild(el("div", "es-research-title", rt("research.section.title")));
  section.appendChild(el("div", "es-research-hint", rt("research.section.hint")));
  for (const groupId of RESEARCH_GROUP_ORDER) {
    const group = el("div", "es-research-group");
    group.appendChild(el("div", "es-research-group-t", rt("research.group." + groupId)));
    const grid = el("div", "es-chips");
    for (const example of RESEARCH_EXAMPLES) {
      if (example.group !== groupId) continue;
      const prompt = rt("research.ex." + example.id + ".prompt");
      const card = el("button", "es-chip es-research-card");
      (card as HTMLButtonElement).type = "button";
      card.appendChild(el("div", "es-research-scene", rt("research.group." + groupId)));
      card.appendChild(el("div", "es-chip-t", rt("research.ex." + example.id + ".title")));
      card.appendChild(el("div", "es-research-desc", rt("research.ex." + example.id + ".desc")));
      card.appendChild(el("div", "es-research-prompt", prompt));
      (card as HTMLButtonElement).onclick = () => {
        void callLane("send", prompt);
      };
      grid.appendChild(card);
    }
    group.appendChild(grid);
    section.appendChild(group);
  }
  host.appendChild(section);
}

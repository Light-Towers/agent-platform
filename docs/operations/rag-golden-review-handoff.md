# 人工标注复核交接包（给另一个 Agent）

> 用途：把下面的提示词整段复制给复核 Agent。它应输出一份 `approved` golden JSONL 和一份复核说明。
> 本包自包含：不要求复核 Agent 能连 Milvus；但若它能连，判据更强（见 §3）。

---

## 1. 复制给复核 Agent 的提示词

```text
你是 RAG 评测集的标注复核员。请复核下面 20 条「候选查询 + 来源证据」，产出可直接用于最终评测的 approved golden 文件。不要复述过程，只输出规定产物。

【背景】
- 项目：企业知识库 RAG，当前在比较「稠密 + Milvus 引擎 BM25（jieba 领域词典）」与旧方案。
- 这些候选来自现网向量库 product_manual_v4_bge_m3 的 83 行真实切片，由脚本自动抽取，全部是 pending_human_review，**不是人工标注**。
- 评测门禁：任何 review_status != approved 的行都会导致评测脚本 rc=2；approved 行必须带 reviewer 和 reviewed_at。

【复核规则】
1. 保留 / 丢弃：
   - 合规免责声明、作者信息、测试数据文档、截断的半句话、损坏的 LaTeX 公式 → 丢弃，不写入输出文件。
   - 正文中的实质性陈述或规范条款 → 保留，但必须改写为自然问句。
   - query 不得抄整段原文；超过 40 字必须改写。
2. 分类覆盖：最终文件至少 20 条，且每类不少于 5 条：
   - 精确型：含型号、标准号、缩写（如 HAK-180、BGE-M3、GBT45704、SKU-9527）
   - 术语型：领域名词、工序、技术概念（如关系抽取、数字孪生、观众注册审核）
   - 口语改写型：用户口吻的自然问法，不是原文陈述句加问号
   现有候选严重偏向「知识图谱」章节的术语型；丢弃明显无效项后，请补充新的候选（仍基于给定 evidence_excerpt，不得凭空编造文档内容）。
3. 相关性：
   - 默认 relevant_chunk_ids 只是「来源文档假设」，必须复核。若 evidence_excerpt 不足以支撑该 query，丢弃或改写 query 使之可被支撑。
   - grade：2=直接回答该问题，1=部分相关，0=不相关（不写入 grade）。
   - 多切片相关时全部列入 relevant_chunk_ids 并逐条给 grade。
4. 每条 approved 记录必须含字段：
   qid, query, item_name, relevant_chunk_ids, grade, tags, source_doc, evidence_excerpt, review_status="approved", reviewer, reviewed_at
   reviewer 统一填 "agent-reviewer"，reviewed_at 填当前日期时间。

【已知质量问题（供参考，仍须你独立判断）】
- cand_001 专利免责声明；cand_002 截断半句；cand_007 e2e 测试数据；cand_008 作者信息；cand_019 公式损坏 —— 这几条大概率应丢弃。
- cand_003/004 原文截断，改写时要补全语义或丢弃。
- cand_009~018 多为「• 开头」的陈述句，须去项目符号并改写为问句。
- 当前候选缺少精确型与口语改写型，需补。

【候选原文（JSONL，每行一个对象）】
<PASTE_BELOW>

【输出产物】
1. 一段 JSONL，20 条以上 approved 记录，每行一个 JSON 对象（UTF-8，无 BOM）。用 ```json 代码块包裹。
2. 一段 Markdown 表格，列出每条 qid 的判定：保留 / 丢弃 + 一句话理由（丢弃项也要列）。
3. 一段覆盖统计：精确型 / 术语型 / 口语改写型各多少条。
4. 若你无法访问 Milvus，明确说明「仅基于 evidence_excerpt 复核，未逐条读取原始切片」，不得声称已核验真实 chunk 内容。

【禁止】
- 禁止把 pending 候选直接改成 approved 而不复核内容。
- 禁止编造 evidence_excerpt 中没有的文档事实。
- 禁止输出 reviewer 为空或 review_status 非 approved 的记录。
```

## 2. 候选原文（粘贴到 `<PASTE_BELOW>`）

来源文件：`applications/knowledge-service/eval/golden_queries.real_candidates.jsonl`（20 条候选）。逐行复制下面内容即可：

```jsonl
{"qid": "cand_001", "query": "请注意本文件的某些内容可能涉及专利。本文件的发布机构不承担识别专利的责任？", "item_name": "", "relevant_chunk_ids": ["470724699634484884"], "grade": {"470724699634484884": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "GBT45704", "evidence_excerpt": "请注意本文件的某些内容可能涉及专利。本文件的发布机构不承担识别专利的责任。", "review_status": "pending_human_review"}
{"qid": "cand_002", "query": "务、翻译服务、媒体宣传服务等？", "item_name": "", "relevant_chunk_ids": ["470724699634484885"], "grade": {"470724699634484885": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "GBT45704", "evidence_excerpt": "务、翻译服务、媒体宣传服务等。", "review_status": "pending_human_review"}
{"qid": "cand_003", "query": "宜为参展商提供实时的数据分析服务,并形成定制化数据分析报告,报告内容包括但不限于", "item_name": "", "relevant_chunk_ids": ["470724699634484886"], "grade": {"470724699634484886": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "GBT45704", "evidence_excerpt": "宜为参展商提供实时的数据分析服务,并形成定制化数据分析报告,报告内容包括但不限于展台浏", "review_status": "pending_human_review"}
{"qid": "cand_004", "query": "宜为参展商和观众提供线下撮合服务,包括但不限于发起见面邀约、邀约结果反馈、日程管", "item_name": "", "relevant_chunk_ids": ["470724699634484887"], "grade": {"470724699634484887": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "GBT45704", "evidence_excerpt": "宜为参展商和观众提供线下撮合服务,包括但不限于发起见面邀约、邀约结果反馈、日程管理等,引", "review_status": "pending_human_review"}
{"qid": "cand_005", "query": "线上展览平台宜采用自动及人工方式审核观众注册信息,建立黑名单制度,防止虚假注册？", "item_name": "", "relevant_chunk_ids": ["470724699634484888"], "grade": {"470724699634484888": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "GBT45704", "evidence_excerpt": "线上展览平台宜采用自动及人工方式审核观众注册信息,建立黑名单制度,防止虚假注册。", "review_status": "pending_human_review"}
{"qid": "cand_006", "query": "线上展览会与线下展览会数字孪生关系？", "item_name": "", "relevant_chunk_ids": ["470724699634484889"], "grade": {"470724699634484889": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "GBT45704", "evidence_excerpt": "线上展览会与线下展览会数字孪生关系", "review_status": "pending_human_review"}
{"qid": "cand_007", "query": "第一段正文，用于验证切分后图片是否出现在预览里？", "item_name": "e2e-preview-doc", "relevant_chunk_ids": ["470724699634484922"], "grade": {"470724699634484922": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "e2e-preview-doc", "evidence_excerpt": "第一段正文，用于验证切分后图片是否出现在预览里。", "review_status": "pending_human_review"}
{"qid": "cand_008", "query": "参与编写：罗集 阿里巴巴淘系技术专家？", "item_name": "", "relevant_chunk_ids": ["470724699634484923"], "grade": {"470724699634484923": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "后端技术中阶", "evidence_excerpt": "参与编写：罗集 阿里巴巴淘系技术专家", "review_status": "pending_human_review"}
{"qid": "cand_009", "query": "• 从文本抽取实体对之间的语义关系？", "item_name": "", "relevant_chunk_ids": ["470724699634484925"], "grade": {"470724699634484925": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 从文本抽取实体对之间的语义关系", "review_status": "pending_human_review"}
{"qid": "cand_010", "query": "• 根据关系集合是否预选给定，将关系抽取分为两类：？", "item_name": "", "relevant_chunk_ids": ["470724699634484926"], "grade": {"470724699634484926": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 根据关系集合是否预选给定，将关系抽取分为两类：", "review_status": "pending_human_review"}
{"qid": "cand_011", "query": "• 实体对的关系通常在文本中隐式表达？", "item_name": "", "relevant_chunk_ids": ["470724699634484927"], "grade": {"470724699634484927": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 实体对的关系通常在文本中隐式表达", "review_status": "pending_human_review"}
{"qid": "cand_012", "query": "• 模型对测试实体对的预测关系集合？", "item_name": "", "relevant_chunk_ids": ["470724699634484928"], "grade": {"470724699634484928": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 模型对测试实体对的预测关系集合", "review_status": "pending_human_review"}
{"qid": "cand_013", "query": "• 通过手工编写规则匹配文本，实现关系抽取？", "item_name": "", "relevant_chunk_ids": ["470724699634484929"], "grade": {"470724699634484929": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 通过手工编写规则匹配文本，实现关系抽取", "review_status": "pending_human_review"}
{"qid": "cand_014", "query": "• 可以针对特定领域进行定制？", "item_name": "", "relevant_chunk_ids": ["470724699634484930"], "grade": {"470724699634484930": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 可以针对特定领域进行定制", "review_status": "pending_human_review"}
{"qid": "cand_015", "query": "• 特征选取：从自由文本及其语法结构中抽取出各种表面特征以及结构化特征的平面形式？", "item_name": "", "relevant_chunk_ids": ["470724699634484932"], "grade": {"470724699634484932": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 特征选取：从自由文本及其语法结构中抽取出各种表面特征以及结构化特征的平面形式。", "review_status": "pending_human_review"}
{"qid": "cand_016", "query": "• 主要指实体对之间或周围的特定的词汇？", "item_name": "", "relevant_chunk_ids": ["470724699634484936"], "grade": {"470724699634484936": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 主要指实体对之间或周围的特定的词汇", "review_status": "pending_human_review"}
{"qid": "cand_017", "query": "• 通过依存分析器获得句子的句法解析结果？", "item_name": "", "relevant_chunk_ids": ["470724699634484940"], "grade": {"470724699634484940": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 通过依存分析器获得句子的句法解析结果", "review_status": "pending_human_review"}
{"qid": "cand_018", "query": "• 词汇信息、实体类型信息等特征在ACE 2004上的语义关系抽取中比较有效？", "item_name": "", "relevant_chunk_ids": ["470724699634484942"], "grade": {"470724699634484942": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 词汇信息、实体类型信息等特征在ACE 2004上的语义关系抽取中比较有效；", "review_status": "pending_human_review"}
{"qid": "cand_019", "query": "计算两棵树 $\\mathrm { T _ { 1 } }$ 和 $\\mathrm", "item_name": "", "relevant_chunk_ids": ["470724699634484943"], "grade": {"470724699634484943": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "计算两棵树 $\\mathrm { T _ { 1 } }$ 和 $\\mathrm { T } _ { 2 } .$ 之间的相似度为两者之间的公共子树的目。", "review_status": "pending_human_review"}
{"qid": "cand_020", "query": "• 在计算两棵子树的相似度时，只考虑子树本身，不考虑子树的上下文信息？", "item_name": "", "relevant_chunk_ids": ["470724699634484944"], "grade": {"470724699634484944": 2}, "tags": ["real_corpus", "auto_candidate"], "source_doc": "知识图谱 概念与技术3", "evidence_excerpt": "• 在计算两棵子树的相似度时，只考虑子树本身，不考虑子树的上下文信息。", "review_status": "pending_human_review"}
```

## 3. 复核 Agent 的产物如何使用

1. 把它的 JSONL 输出保存为 `applications/knowledge-service/eval/golden_queries.real.approved.jsonl`。
2. 跑门禁：
   ```bash
   python eval/validate_golden.py --golden eval/golden_queries.real.approved.jsonl --require-approved
   ```
3. 门禁 rc=0 后再跑最终判决：
   ```bash
   python eval/run_route_ablation.py --golden eval/golden_queries.real.approved.jsonl --require-approved ...
   ```
4. 读数须绑定 rev / profile / 集合版本 / 时间，按 `docs/operations/evidence-format.md` 记录。

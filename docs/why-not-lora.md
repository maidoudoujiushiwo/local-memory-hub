# 为什么用本地索引和人工审核
# Why Local Memory Hub uses retrieval and human review

早期原型在纯 CPU 上使用 21 份核心中文 Markdown，并在 1,700 多份扩展文档上做了补测。知识盲测固定 30 题，有 79 个计分关键点，其中 20 道知识题有指定来源。另有 5 道题检查项目隔离、记忆更正和临时指令等行为。这里公开匿名汇总数据，仓库自带的笔记和测试样本均为虚构。

The CPU-only prototype used 21 core Chinese Markdown documents, with an additional run over more than 1,700 documents. The fixed 30-question blind evaluation included 79 scored key points and 20 knowledge questions with specified sources. Five separate questions tested behavior such as project isolation, memory corrections, and one-off instructions. The results below are anonymized. All bundled demo notes and test fixtures are fictional.

## 微调后的知识命中率从 48.1% 降到 46.8%
## Fine-tuning reduced knowledge coverage from 48.1% to 46.8%

我们用 47 条训练样本和 7 条验证样本对 Qwen3-1.7B 做 LoRA 监督微调，CPU 训练约 58 分钟。基座和微调模型的行为检查项命中率都是 10%，完整通过的行为题均为 0/5。最终，我们把可更新的知识放在 Markdown 和 SQLite 里，并保留来源、日期和更正记录。

We fine-tuned Qwen3-1.7B with LoRA on 47 training and seven validation examples. CPU training took about 58 minutes. Both models passed 10% of the individual behavior checks and 0/5 complete behavior cases. We moved knowledge that changes over time into Markdown and SQLite, where sources, dates, and corrections can be tracked.

## 两种小模型都曾误收尚未确认的事项
## Both small models accepted unconfirmed items

用 1.7B 和 4B 做结构化抽取，平均分别耗时约 25 秒和 65 秒。两者都曾把建议或待确认事项标为已确认决策。因此，发布版用规则检查逐字证据、标题、日期和项目范围，由人审批，Agent 的写权限停在待审核队列。

Structured extraction averaged about 25 seconds on the 1.7B model and 65 seconds on the 4B model. Both sometimes labeled a proposal or pending item as an approved decision. The release uses rules to check source wording, headings, dates, and project scope. A person approves entries, and the agent’s write access stops at the review queue.

## 查到证据之后，模型仍可能漏写
## Retrieved evidence can still be omitted from an answer

| 测量环节 / Stage | 统计对象 / Metric | 实测 / Result |
| --- | --- | --- |
| 强制 1.7B 生成 / Forced 1.7B generation | 答案关键点 / Key points in the answer | 41/79（51.9%） |
| 混合检索 / Hybrid retrieval | 前八条候选中的证据关键点 / Evidence points in the top eight results | 62/79（78.5%）；扩展挂载 / expanded corpus 63/79（79.8%） |
| 混合检索 / Hybrid retrieval | 指定文件出现且引用行号有效 / Expected document present with a valid line reference | 20/20 |
| CPU 快路径 / CPU fast path | HTTP 检索与任务包 P95 / HTTP retrieval and handoff latency, 95th percentile | 约 / approx. 0.1–0.3 s |

强制生成漏掉了 38 个关键点，其中 17 个已经出现在给模型的摘录中。答案得分衡量最后写了什么，证据得分衡量资料有没有被找到。延迟随机器和挂载文档变化。

Forced generation missed 38 key points. Seventeen of those were present in the excerpts given to the model. Answer coverage measures what made it into the response, while evidence recall measures what the search surfaced. Latency varies with the machine and the mounted corpus.

发布版在本机完成检索、预算打包和审核。复杂任务可以由你检查交接包后转给其他模型。系统如何隔离这几项工作，见 [架构说明](architecture.md)。

The release handles retrieval, budgeted handoffs, and review locally. For complex tasks, you can inspect the handoff and pass it to another model. See the [architecture notes](architecture.md) for how those responsibilities are separated.

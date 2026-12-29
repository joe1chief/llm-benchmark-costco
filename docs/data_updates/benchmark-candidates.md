# 从 Tech Reports 发现待审基准

在 GitHub Actions 里手动运行 [Review benchmark candidates](../../.github/workflows/benchmark-candidates.yml)，下载 `benchmark-candidates`。工作流也会在每周一 04:23 UTC 运行，产物保留 30 天。先读 Markdown 清单，再用 JSON 定位具体报告和模型。工作流只有仓库读取权限，候选只写入运行器临时目录并作为附件上传。

## 本地复查

在 Costco 根目录使用 Python 3.11 和一份干净的 Tech Reports 工作副本。以下命令只读两个目录，候选输出到新建的临时目录。

```bash
reports=../awesome-llm-tech-reports
out="$(mktemp -d)"
commit="$(git -C "$reports" rev-parse HEAD)"
git -C "$reports" show "$commit:data/catalog.json" > "$out/reports.json"
args=(--reports "$out/reports.json" --reports-commit "$commit")
python3 scripts/discover_benchmarks.py "${args[@]}" > "$out/benchmark-candidates.json"
python3 scripts/discover_benchmarks.py "${args[@]}" --format markdown > "$out/benchmark-candidates.md"
echo "$out"
```

`--reports-commit` 记录上游完整提交号。本地传入文件时，由调用方确保文件来自该提交。默认比对 `client/public/benchmarks.json`，可用 `--catalog` 指定另一个只读快照。输入损坏、版本不支持或报告来源不合法时，命令返回非零退出码。两份输入的 SHA-256 都保存在 JSON 的 `inputs` 中。

## 怎样复核一个候选

1. 查看 `evidence[].releases[].pointer`，在对应提交的 `data/catalog.json` 中定位 `report.highlights`。用从零开始的半开区间 `span` 截取摘要里的名称和版本。原始链接、报告 ID 和报告修订版分别保留在 `url`、`report_id`、`report_revision`。
2. 根据 `queue` 决定核对重点。对于 `new_benchmark`，先核实是否有独立的数据、任务和评分协议。对于 `protocol_review`，对照 `related_ids` 查版本、别名、子集和评测方法。例如 AutomationBench-AA 与已有 AutomationBench 有相似的名称，摘要中未声明的基准版本保留为 `null`。
3. 回到论文、模型卡和基准作者发布的原文，核实数据构建、任务划分、运行环境与评分方法。所有候选均为 `pending_review`。只有人工核实并决定收录后，才另行按[维护流程](../../skills/update-benchmarks/SKILL.md)制作已审核的输入包。

## 覆盖范围

当前只查版本 1 的报告目录摘要，按 Bench、Eval 等命名模式提取。缺摘要的模型仍计入 `stats.releases`，有摘要的计入 `stats.with_highlights`。仅出现在正文或表格中、使用其他命名方式的基准可能漏检。

名称比较忽略大小写、空格、连字符和下划线，显式版本和变体分开。已收录的同名同版本条目计入 `known_mentions`。一个基准可以有多份证据，一篇论文也可以提出多个基准。每轮按同一规则重建清单，固定输入可重复生成，历史人工判断需另行保存。

用 `python3 -m unittest scripts/test_discover_benchmarks.py` 运行离线测试。

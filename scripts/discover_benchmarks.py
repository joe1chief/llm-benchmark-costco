import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterator, Optional
from urllib.parse import urlsplit


CATALOG = Path(__file__).resolve().parents[1] / "client/public/benchmarks.json"
REPORTS_REPO = "joe1chief/awesome-llm-tech-reports"
MENTION = re.compile(
    r"(?<![\w-])(?P<name>(?P<base>[A-Za-z0-9][A-Za-z0-9_-]{0,64}?(?:[Bb]ench|BENCH|Eval|EVAL|eVal))"
    r"(?: (?:Verified|Lite|Pro|Hard|Full)|(?:[-_](?![vV]\d+\b|\d+\.\d)[A-Za-z0-9]+)*))"
    r"(?:(?:\s+|[-_])(?:[vV](?P<tag>\d+(?:\.\d+)*)|(?P<number>\d{1,2}\.\d+(?:\.\d+)*)"
    r"(?!\s*(?:%|→|->|↑|↓|±|vs\b|versus\b|points?\b|to\s+\d)))(?!\w|\.\d))?"
    r"(?![\w-])"
)
QUEUE_LABELS = {"new_benchmark": "新基准候选", "protocol_review": "版本或协议待核"}


def normalized(value: str) -> str:
    return re.sub(r"[\s_-]+", "", unicodedata.normalize("NFKC", value).casefold())


def required(row: dict, key: str) -> str:
    value = row.get(key) if isinstance(row, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid field {key}")
    return value


def mentions(text: str) -> Iterator[tuple[str, str, Optional[str], int, int]]:
    for match in MENTION.finditer(text):
        base = match["base"]
        if not any(c.isupper() for c in base) or base.lower() == "retrieval":
            continue
        yield match["name"], base, match["tag"] or match["number"], match.start(), match.end()


def excerpt(text: str, start: int, end: int) -> str:
    left = text.rfind(". ", 0, start) + 2
    right = text.find(". ", end)
    sentence = text[left if left > 1 else 0:right + 1 if right >= 0 else len(text)].strip()
    if len(sentence) <= 220:
        return sentence if sentence.endswith((".", "!", "?")) else sentence + "…"
    left = max(0, start - 80)
    right = min(len(text), end + 80)
    return ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")


def catalog_index(rows: list) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a non-empty benchmark catalog")
    names: dict[str, set[str]] = {}
    families: dict[str, set[str]] = {}
    for row in rows:
        name, identifier = required(row, "name"), required(row, "id")
        names.setdefault(normalized(name), set()).add(identifier)
        if row.get("family"):
            families.setdefault(normalized(required(row, "family")), set()).add(identifier)
    return names, families


def discover(reports: dict, catalog: list) -> dict[str, Any]:
    if not isinstance(reports, dict) or reports.get("version") != 1:
        raise ValueError("Expected Tech Reports catalog version 1")
    releases = reports.get("releases")
    if not isinstance(releases, list) or not releases:
        raise ValueError("Expected a non-empty releases list")
    names, families = catalog_index(catalog)
    stats = {"releases": len(releases), "with_highlights": 0, "catalog_entries": len(catalog),
             "known_mentions": 0, "candidate_mentions": 0}
    candidates: dict[str, dict] = {}
    seen_keys = set()
    for index, release in enumerate(releases):
        key, model = required(release, "key"), required(release, "model")
        if key in seen_keys:
            raise ValueError(f"Duplicate release key {key}")
        seen_keys.add(key)
        report = release.get("report")
        if report is None:
            continue
        if not isinstance(report, dict) or not isinstance(report.get("highlights", ""), str):
            raise ValueError(f"Invalid report for {key}")
        text = report.get("highlights", "")
        if not text.strip():
            continue
        stats["with_highlights"] += 1
        url, report_id = required(report, "url"), required(report, "id")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or re.search(r"[\s<>\\]", url):
            raise ValueError(f"Invalid report URL for {key}")
        revision = required(report, "revision") if "revision" in report else None
        for name, base, version, start, end in mentions(text):
            token, root = normalized(name), normalized(base)
            exact = {token} if version is None else {token + version, token + "v" + version}
            if not exact.isdisjoint(names):
                stats["known_mentions"] += 1
                continue
            stats["candidate_mentions"] += 1
            identifier = token + (f"@{version}" if version else "")
            related = names.get(root, set()) | families.get(root, set())
            same_name = names.get(token, set()) | families.get(token, set())
            queue = "protocol_review" if same_name or names.get(root) else "new_benchmark"
            row = candidates.setdefault(identifier, {
                "candidate_id": identifier, "name": name, "version": version,
                "status": "pending_review", "queue": queue,
                "related_ids": sorted(related | same_name), "evidence": [],
            })
            evidence = {
                "report_id": report_id, "report_revision": revision,
                "kind": required(report, "kind"), "url": url, "mention": text[start:end],
                "span": [start, end], "excerpt": excerpt(text, start, end),
            }
            for previous in row["evidence"]:
                if all(previous[k] == value for k, value in evidence.items()):
                    evidence = previous
                    break
            else:
                evidence["releases"] = []
                row["evidence"].append(evidence)
            evidence["releases"].append({
                "key": key, "model": model, "pointer": f"/releases/{index}/report/highlights",
            })

    rows = sorted(candidates.values(), key=lambda r: (r["queue"], r["candidate_id"]))
    for queue in QUEUE_LABELS:
        stats[queue] = sum(row["queue"] == queue for row in rows)
    stats["candidates"] = len(rows)
    return {"schema": "benchmark-candidates/v1", "stats": stats, "candidates": rows}


def escape(value: str) -> str:
    return re.sub(r"([\\|\[\]()*_<>~!])", r"\\\1", " ".join(value.split())).replace(chr(96), "&#96;")


def markdown(result: dict) -> str:
    stats = result["stats"]
    commit = result["inputs"]["reports_commit"]
    link = f"https://github.com/{REPORTS_REPO}/blob/{commit}/data/catalog.json"
    lines = [
        "# Tech Reports 的 benchmark 待审清单", "",
        f"[报告目录 {commit[:8]}]({link}) 共 {stats['releases']} 个模型版本，"
        f"其中 {stats['with_highlights']} 个有摘要。与 Costco 的 {stats['catalog_entries']} 条记录比对后，"
        f"得到 {stats['new_benchmark']} 个新基准候选和 {stats['protocol_review']} 个版本或协议待核项。", "",
        "下列线索来自 report.highlights。收录前需核对原文、数据版本、任务划分和评分方法。"
        "报告版本与基准版本分别记录，摘要未写明的基准版本保留为未知。", "",
    ]
    for queue, title in QUEUE_LABELS.items():
        lines.extend([f"## {title}", ""])
        for row in result["candidates"]:
            if row["queue"] != queue:
                continue
            version = "版本 " + row["version"] if row["version"] else "版本未知"
            lines.append(f"### {escape(row['name'])} · {version}")
            lines.append("")
            if row["related_ids"]:
                ids = "、".join(escape(i) for i in row["related_ids"])
                lines.extend([f"可对照的 Costco ID 为 {ids}。需核实两者的关系。", ""])
            for source in row["evidence"]:
                models = "、".join(escape(ref["model"]) for ref in source["releases"])
                lines.append(f"- [{models}](<{source['url']}>)　{escape(source['excerpt'])}")
            lines.append("")
    return "\n".join(lines).rstrip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Print review candidates from a pinned Tech Reports catalog.")
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--reports-commit", required=True)
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument("--format", choices=["json", "markdown"], default="json")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.reports_commit):
        parser.error("--reports-commit requires the full 40-character Git commit")
    try:
        reports = args.reports.read_bytes()
        catalog = args.catalog.read_bytes()
        result = discover(json.loads(reports), json.loads(catalog))
        result["inputs"] = {
            "reports_repo": REPORTS_REPO, "reports_commit": args.reports_commit,
            "field": "report.highlights", "reports_sha256": hashlib.sha256(reports).hexdigest(),
            "catalog_sha256": hashlib.sha256(catalog).hexdigest(),
        }
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(markdown(result) if args.format == "markdown" else json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

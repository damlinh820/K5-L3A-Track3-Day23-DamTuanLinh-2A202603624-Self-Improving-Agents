from dataclasses import dataclass
import json
from pathlib import Path


class SplitError(ValueError):
    pass


@dataclass
class Cluster:
    key: str
    task_ids: list[str]
    evidence: list[dict]
    hypothesis: str = ""
    split: str = "dev"


def _is_test_result(event: object) -> bool:
    if not isinstance(event, dict):
        return False
    event_type = event.get("type")
    if event_type is not None and event_type != "test_result":
        return False
    return isinstance(event.get("suite"), str) and bool(event["suite"]) and "passed" in event


def load_dev_trace(path: str) -> list[dict]:
    """Đọc tệp UTF-8 JSONL tại path, trả danh sách object theo thứ tự tệp.

    Bỏ dòng trắng, tệp rỗng cho danh sách rỗng. Một dòng thiếu split hoặc
    có split khác dev làm hỏng cả lượt đọc và gây SplitError. Tệp thiếu gây
    OSError, JSON lỗi gây ValueError. Ví dụ 2 dòng dev và 1 dòng trắng cho 2 row.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Tác vụ và trace.
    """
    text = Path(path).read_text(encoding="utf-8")
    rows: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            raise ValueError("Mỗi dòng trace phải là JSON object")
        if obj.get("split") != "dev":
            raise SplitError("Trace chứa dòng không thuộc split dev")
        rows.append(obj)
    return rows


def cluster_failures(rows: list[dict], min_size: int = 3) -> list[Cluster]:
    """Nhận trace dev và kích thước cụm tối thiểu, trả các Cluster tất định.

    Cụm dùng khóa family:tag đầu tiên, chỉ gồm tác vụ trượt, tính task_id
    duy nhất. Evidence lưu tối thiểu 2 event test_result thật dưới dạng
    {task_id, split, event}. hypothesis ban đầu rỗng. Loại cụm nhỏ hoặc
    thiếu evidence. Từ chối split khác dev bằng SplitError và min_size < 1
    bằng ValueError. Ví dụ 3 tác vụ cùng họ và tag đủ evidence tạo 1 cụm
    với min_size=3, còn 2 tác vụ tạo 0 cụm.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Hàm học viên.
    """
    if not isinstance(min_size, int) or isinstance(min_size, bool) or min_size < 1:
        raise ValueError("min_size phải là số nguyên >= 1")

    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Mỗi phần tử trong rows phải là dict")
        if row.get("split") != "dev":
            raise SplitError("cluster_failures chỉ chấp nhận split='dev'")

    groups: dict[str, dict] = {}
    for row in rows:
        if row.get("passed") is not False:
            continue
        task_id = row.get("task_id")
        family = row.get("family")
        if not isinstance(task_id, str) or not task_id or not isinstance(family, str) or not family:
            continue

        tag = None
        failed_tags = row.get("failed_tags")
        if isinstance(failed_tags, list) and failed_tags and isinstance(failed_tags[0], str) and failed_tags[0]:
            tag = failed_tags[0]
        else:
            for ev in row.get("events") or []:
                if _is_test_result(ev) and ev.get("passed") is False:
                    ev_tags = ev.get("failed_tags")
                    if isinstance(ev_tags, list) and ev_tags and isinstance(ev_tags[0], str) and ev_tags[0]:
                        tag = ev_tags[0]
                        break
        if not tag:
            continue

        key = f"{family}:{tag}"
        group = groups.setdefault(key, {"tasks": set(), "evidence": [], "seen_ev": set()})
        group["tasks"].add(task_id)
        for ev in row.get("events") or []:
            if not _is_test_result(ev):
                continue
            ev_sig = (task_id, json.dumps(ev, ensure_ascii=False, sort_keys=True))
            if ev_sig in group["seen_ev"]:
                continue
            group["seen_ev"].add(ev_sig)
            group["evidence"].append({"task_id": task_id, "split": "dev", "event": ev})

    clusters: list[Cluster] = []
    for key, group in groups.items():
        task_ids = sorted(group["tasks"])
        evidence = [
            item
            for _, item in sorted(
                enumerate(group["evidence"]),
                key=lambda pair: (pair[1]["task_id"], pair[0]),
            )
        ]
        if len(task_ids) >= min_size and len(evidence) >= 2:
            clusters.append(Cluster(key=key, task_ids=task_ids, evidence=evidence, hypothesis="", split="dev"))

    clusters.sort(key=lambda c: (-len(c.task_ids), c.key))
    return clusters

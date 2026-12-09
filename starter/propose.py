from dataclasses import asdict
import json
from pathlib import Path
import shutil

from harness.contracts import atomic_text
# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record

_ALLOWED_EVENT_FIELDS = ("suite", "passed", "attempt", "failed_tags")


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if not isinstance(max_cards, int) or isinstance(max_cards, bool):
        raise ValueError("max_cards phải là số nguyên")
    if not isinstance(clusters, list):
        raise ValueError("clusters phải là danh sách")

    for item in clusters:
        if not isinstance(item, dict) or item.get("split") != "dev":
            raise ValueError("Chỉ chấp nhận cụm lỗi từ tập dev")
        for ev_wrap in item.get("evidence") or []:
            if isinstance(ev_wrap, dict) and ev_wrap.get("split", "dev") != "dev":
                raise ValueError("Evidence chứa dữ liệu ngoài dev")

    limit = max(0, min(3, max_cards))
    cards: list[dict] = []
    for cluster in clusters[:limit]:
        events: list[dict] = []
        for ev_wrap in cluster.get("evidence") or []:
            if not isinstance(ev_wrap, dict):
                continue
            raw_ev = ev_wrap.get("event")
            if not isinstance(raw_ev, dict):
                continue
            summary: dict = {}
            for key in _ALLOWED_EVENT_FIELDS:
                if key not in raw_ev:
                    continue
                val = raw_ev[key]
                if key == "failed_tags" and isinstance(val, list):
                    summary[key] = [str(tag) for tag in val if isinstance(tag, str)]
                else:
                    summary[key] = val
            if summary:
                events.append(summary)
        task_ids = cluster.get("task_ids") or []
        cards.append({
            "key": str(cluster.get("key", "")),
            "count": len(task_ids),
            "events": events,
        })

    cfg_root = Path(config_dir)
    config: dict[str, str] = {}
    prompt_path = cfg_root / "system_prompt.md"
    if prompt_path.is_file() and not prompt_path.is_symlink():
        config["system_prompt.md"] = prompt_path.read_text(encoding="utf-8")

    skills_dir = cfg_root / "skills"
    if skills_dir.is_dir() and not skills_dir.is_symlink():
        for skill_path in sorted(skills_dir.glob("*.md"), key=lambda p: p.name):
            if skill_path.is_file() and not skill_path.is_symlink():
                config[skill_path.relative_to(cfg_root).as_posix()] = skill_path.read_text(encoding="utf-8")

    mem_path = cfg_root / "memory.jsonl"
    if mem_path.is_file() and not mem_path.is_symlink():
        config["memory.jsonl"] = mem_path.read_text(encoding="utf-8")

    payload = json.dumps({"split": "dev", "cards": cards, "config": config}, ensure_ascii=False, sort_keys=True)
    return [
        {
            "role": "system",
            "content": (
                "Analyze the dev failure cards and current v0 configuration. "
                "Return one JSON object matching the Proposal schema "
                "(change_type, target_file, content, target_cluster, hypothesis, "
                "predicted_delta_pp, predicted_token_change_pct) with a single focused configuration change."
            ),
        },
        {"role": "user", "content": payload},
    ]


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if not isinstance(proposal, Proposal):
        raise ValueError("proposal phải là đối tượng Proposal")

    # Validate schema, surface, finite predictions, and JSONL constraints even for direct Proposal(...) calls.
    validated = parse_proposal(json.dumps(asdict(proposal), ensure_ascii=False))

    base_dir = Path(base_dir)
    out_dir = Path(out_dir)

    if out_dir.exists() or out_dir.is_symlink():
        raise ValueError("Cần một thay đổi mới và thư mục ứng viên chưa tồn tại")
    if not base_dir.is_dir():
        raise OSError(f"Không tìm thấy thư mục cấu hình gốc: {base_dir}")

    base_target = base_dir / validated.target_file
    if validated.change_type == "edit_prompt":
        before = base_target.read_text(encoding="utf-8")
        after = validated.content
        if not after.strip() or after.replace("\r\n", "\n") == before.replace("\r\n", "\n"):
            raise ValueError("Thay đổi prompt rỗng hoặc trùng với bản gốc")
    elif validated.change_type == "add_skill":
        if base_target.exists() or base_target.is_symlink():
            raise ValueError("Tệp skill đã tồn tại")
        before = ""
        after = validated.content
        if not after.strip():
            raise ValueError("Nội dung skill rỗng")
    elif validated.change_type == "add_memory":
        before = base_target.read_text(encoding="utf-8") if base_target.exists() else ""
        lines = [line for line in validated.content.strip().splitlines() if line.strip()]
        if not lines:
            raise ValueError("Nội dung memory rỗng")
        appended = "\n".join(lines) + "\n"
        if not before or before.endswith("\n"):
            after = before + appended
        else:
            after = before + "\n" + appended
    else:
        raise ValueError(f"change_type không hợp lệ: {validated.change_type}")

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(base_dir, out_dir, symlinks=True)
    atomic_text(out_dir / validated.target_file, after)
    write_candidate_record(out_dir, validated, before, after)
    return out_dir

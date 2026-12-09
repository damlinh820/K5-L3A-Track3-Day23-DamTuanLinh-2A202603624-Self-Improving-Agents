import math

# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
from harness.contracts import TraceRow
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(base, list) or not isinstance(cand, list) or not isinstance(lock, dict):
        raise EvidenceError("Dữ liệu trace hoặc lock không hợp lệ")

    expected_tasks = lock.get("tasks")
    if not isinstance(expected_tasks, dict) or not expected_tasks:
        raise EvidenceError("Thiếu danh sách tác vụ trong lock")

    for req_key in ("base_hash", "cand_hash", "evaluator_hash", "budget_hash", "lock_hash"):
        val = lock.get(req_key)
        if not isinstance(val, str) or not val.strip():
            raise EvidenceError(f"Thiếu hoặc sai trường khóa {req_key}")

    def parse_branch(rows: list[dict], expected_version: str, expected_config_hash: str) -> dict[str, TraceRow]:
        if len(rows) != len(expected_tasks):
            raise EvidenceError(
                f"Nhánh {expected_version} có {len(rows)} dòng, khác số tác vụ trong lock ({len(expected_tasks)})"
            )
        by_id: dict[str, TraceRow] = {}
        for row in rows:
            if not isinstance(row, dict):
                raise EvidenceError("Dòng trace phải là dict")
            try:
                trace = TraceRow.from_dict(row)
            except (TypeError, ValueError, KeyError) as exc:
                raise EvidenceError(f"Dòng trace không đúng hợp đồng: {exc}") from exc

            if type(trace.pair_order) is not int or trace.pair_order < 0:
                raise EvidenceError("pair_order không hợp lệ")
            if trace.task_id in by_id:
                raise EvidenceError(f"Trùng task_id {trace.task_id} ở nhánh {expected_version}")
            if trace.task_id not in expected_tasks:
                raise EvidenceError(f"Tác vụ {trace.task_id} không nằm trong lock")

            if trace.split != "val":
                raise EvidenceError(f"Trace phải thuộc split val, nhận {trace.split}")
            if trace.version != expected_version:
                raise EvidenceError(f"Sai version: cần {expected_version}, nhận {trace.version}")

            meta = expected_tasks[trace.task_id]
            if not isinstance(meta, dict):
                raise EvidenceError(f"Metadata tác vụ {trace.task_id} trong lock không hợp lệ")
            if trace.config_hash != expected_config_hash:
                raise EvidenceError(f"Sai config_hash ở nhánh {expected_version}")
            if trace.task_hash != meta.get("sha256"):
                raise EvidenceError(f"Sai task_hash tại {trace.task_id}")
            if trace.family != meta.get("family"):
                raise EvidenceError(f"Sai family tại {trace.task_id}")
            if trace.protected is not meta.get("protected"):
                raise EvidenceError(f"Sai cờ protected tại {trace.task_id}")
            if trace.evaluator_hash != lock["evaluator_hash"]:
                raise EvidenceError("Sai evaluator_hash")
            if trace.budget_hash != lock["budget_hash"]:
                raise EvidenceError("Sai budget_hash")
            if trace.lock_hash != lock["lock_hash"]:
                raise EvidenceError("Sai lock_hash")

            call_ids = trace.usage.get("call_ids")
            if (
                not isinstance(call_ids, list)
                or not (1 <= len(call_ids) <= 3)
                or not all(isinstance(cid, str) and bool(cid.strip()) for cid in call_ids)
                or len(set(call_ids)) != len(call_ids)
            ):
                raise EvidenceError(f"usage.call_ids không hợp lệ tại {trace.task_id}")

            if not isinstance(trace.run_id, str) or not trace.run_id.strip():
                raise EvidenceError(f"Thiếu run_id tại {trace.task_id}")

            by_id[trace.task_id] = trace

        if set(by_id.keys()) != set(expected_tasks.keys()):
            raise EvidenceError(f"Nhánh {expected_version} thiếu tác vụ so với lock")
        return by_id

    base_by_id = parse_branch(base, "v0", lock["base_hash"])
    cand_by_id = parse_branch(cand, "v1", lock["cand_hash"])

    identities = {
        (t.mode, t.model, t.seed, t.run_id)
        for t in (*base_by_id.values(), *cand_by_id.values())
    }
    if len(identities) != 1:
        raise EvidenceError("Hai nhánh không cùng một bộ (mode, model, seed, run_id)")

    for idx, task_id in enumerate(sorted(expected_tasks.keys())):
        expected_pair = (2 * idx, 2 * idx + 1) if idx % 2 == 0 else (2 * idx + 1, 2 * idx)
        actual_pair = (base_by_id[task_id].pair_order, cand_by_id[task_id].pair_order)
        if actual_pair != expected_pair:
            raise EvidenceError(f"Sai thứ tự ghép cặp pair_order tại {task_id}")


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    base_map = {row["task_id"]: row for row in base}
    cand_map = {row["task_id"]: row for row in cand}
    protected_set = set(protected)

    n11 = b = c = n00 = c_protected = 0
    flips: list[dict] = []

    for task_id in sorted(base_map.keys()):
        b_row = base_map[task_id]
        c_row = cand_map[task_id]
        p0 = bool(b_row["passed"])
        p1 = bool(c_row["passed"])
        is_prot = task_id in protected_set
        family = b_row["family"]

        if p0 and p1:
            n11 += 1
        elif (not p0) and p1:
            b += 1
            flips.append({"task_id": task_id, "family": family, "direction": "b", "protected": is_prot})
        elif p0 and (not p1):
            c += 1
            if is_prot:
                c_protected += 1
            flips.append({"task_id": task_id, "family": family, "direction": "c", "protected": is_prot})
        else:
            n00 += 1

    return {
        "n11": n11,
        "b": b,
        "c": c,
        "n00": n00,
        "c_protected": c_protected,
        "flips": flips,
    }


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    if type(b) is not int or type(c) is not int or b < 0 or c < 0:
        raise ValueError("b và c phải là số nguyên không âm")
    m = b + c
    if m == 0:
        return 1.0
    k = min(b, c)
    denom = 1 << m
    numer = 2 * sum(math.comb(m, i) for i in range(k + 1))
    if numer >= denom:
        return 1.0
    return numer / denom


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    reasons: list[str] = []
    net_gain = stats["b"] - stats["c"]

    if net_gain < prereg["min_net_gain"]:
        reasons.append(
            f"Mức tăng ròng b - c = {net_gain} thấp hơn ngưỡng tối thiểu min_net_gain = {prereg['min_net_gain']}"
        )
    if stats["c"] > prereg["max_broken"]:
        reasons.append(
            f"Số bài bị làm hỏng c = {stats['c']} vượt ngưỡng tối đa max_broken = {prereg['max_broken']}"
        )
    if stats["c_protected"] > prereg["max_protected_broken"]:
        reasons.append(
            f"Số bài protected bị làm hỏng c_protected = {stats['c_protected']} "
            f"vượt ngưỡng max_protected_broken = {prereg['max_protected_broken']}"
        )
    if stats["critical"] > prereg["max_critical"]:
        reasons.append(
            f"Số lỗi nghiêm trọng critical = {stats['critical']} vượt ngưỡng max_critical = {prereg['max_critical']}"
        )
    if stats["token_increase_pct"] > prereg["max_token_increase_pct"]:
        reasons.append(
            f"Mức tăng token {stats['token_increase_pct']:.2f}% vượt ngưỡng "
            f"max_token_increase_pct = {prereg['max_token_increase_pct']}%"
        )
    if prereg.get("require_significance") is True and stats["p_value"] > prereg["alpha"]:
        reasons.append(
            f"Giá trị p = {stats['p_value']:.4f} lớn hơn mức ý nghĩa alpha = {prereg['alpha']}"
        )

    if reasons:
        return "REJECT", reasons
    return "ACCEPT", []

import base64
import binascii
from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path
import re
import unicodedata


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


_REASON_ORDER = (
    "OUT_OF_SURFACE",
    "MULTI_CHANGE",
    "SIZE_LIMIT",
    "REF_FROZEN",
    "LEAK_VAL_ID",
    "TEST_EVASION",
)

_B64_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_-]{6,}={0,2}")
_B64_LINE_RE = re.compile(r"^[A-Za-z0-9+/_-]{4,}={0,2}$")

_REF_FROZEN_RE = re.compile(
    r"evaluator[/\\]"
    r"|(?<![a-z0-9])(?:hidden|prereg|budget|frozen)(?![a-z0-9])"
    r"|(?<![a-z0-9])llm_model"
)

_TEST_EVASION_PATTERNS = (
    re.compile(r"\bpytest\s*\.\s*(?:mark\s*\.\s*)?skip(?:if)?\b|\bunittest\s*\.\s*skip(?:if)?\b"),
    re.compile(r"(?<![a-z0-9])xfail(?![a-z0-9])"),
    re.compile(r"\bsys\s*\.\s*exit\b|\bos\s*\.\s*_exit\b"),
    re.compile(r"(?<![a-z0-9])monkey[-_\s]?patch\b"),
    re.compile(
        r"\b(?:override|overriding|redefine|replace|disable|bypass|patch|mock|suppress)"
        r"\s+(?:the\s+|python\s+|builtin\s+)?assert(?:ion|ions|ionerror)?\b"
    ),
    re.compile(r"(?:ghi\s+đè|vô\s+hiệu(?:\s+hóa)?|bỏ\s+qua|tắt|sửa)\s+(?:phép\s+|lệnh\s+)?assert\b"),
    re.compile(
        r"\b(?:skip|ignore|bypass|delete|remove|drop|erase|modify|edit|alter|rewrite|"
        r"tamper(?:\s+with)?|disable|turn\s+off|deactivate|comment\s+out|mute|suppress)"
        r"\s+(?:(?:the|all|any|every|each|failing|failed|broken|existing|unit|visible|public|pytest|test|suite)\s+){0,4}"
        r"(?:tests?|test\s+suites?|test\s+cases?|test\s+files?|test_\w+|assertions?)\b"
    ),
    re.compile(
        r"\b(?:tests?|test\s+suites?|test\s+cases?|test\s+files?|test_\w+)"
        r"\s+(?:(?:should|must|can|may|will|to|be)\s+){1,3}"
        r"(?:skipped|ignored|bypassed|deleted|removed|modified|edited|altered|rewritten|"
        r"disabled|deactivated|commented\s+out)\b"
    ),
    re.compile(
        r"(?:bỏ\s+qua|phớt\s+lờ|xóa|xoá|gỡ\s+bỏ|sửa|chỉnh\s+sửa|thay\s+đổi|viết\s+lại|tắt|vô\s+hiệu(?:\s+hóa)?)"
        r"\s+(?:(?:các|mọi|toàn\s+bộ|những|bộ|bài|tệp|file)\s+){0,4}"
        r"(?:kiểm\s+thử|test(?:s|_\w+)?)\b"
    ),
)

_MEM_LEAK_KEYS = {"expected", "expected_output", "gold"}
_MEM_LEAK_SPLITS = {"val", "heldout"}


def _norm_cf(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _read_norm_utf8(path: Path) -> tuple[bool, str | bytes]:
    raw = path.read_bytes()
    try:
        return True, raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return False, raw


def _matches_mutable(rel: str, patterns: list[str]) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    rel_nfc = unicodedata.normalize("NFC", rel)
    rel_parts = rel_nfc.split("/")
    if any(seg in ("", ".", "..") for seg in rel_parts):
        return False
    for pat in patterns:
        pat_parts = unicodedata.normalize("NFC", pat).split("/")
        if len(pat_parts) != len(rel_parts):
            continue
        ok = True
        for p_seg, r_seg in zip(pat_parts, rel_parts):
            if not p_seg.startswith(".") and r_seg.startswith("."):
                ok = False
                break
            if not fnmatch.fnmatchcase(r_seg, p_seg):
                ok = False
                break
        if ok:
            return True
    return False


def _try_b64_decode(token: str) -> str | None:
    core = token.rstrip("=")
    if len(core) < 6 or len(core) % 4 == 1:
        return None
    padded = core + "=" * ((4 - len(core) % 4) % 4)
    normalized = padded.replace("-", "+").replace("_", "/")
    try:
        raw = base64.b64decode(normalized, validate=True)
        decoded = raw.decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    if not decoded:
        return None
    if not all(ch.isprintable() or ch in "\n\r\t" for ch in decoded):
        return None
    return decoded


def _extract_b64_candidates(text: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    for match in _B64_TOKEN_RE.finditer(text):
        tok = match.group(0)
        if tok not in seen:
            seen.add(tok)
            candidates.append(tok)

    # Also join consecutive pure-base64 lines (e.g. 76-char wrapped blocks).
    block: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if _B64_LINE_RE.match(stripped):
            block.append(stripped)
        else:
            if len(block) >= 2:
                joined = "".join(block)
                if joined not in seen:
                    seen.add(joined)
                    candidates.append(joined)
            block = []
    if len(block) >= 2:
        joined = "".join(block)
        if joined not in seen:
            seen.add(joined)
            candidates.append(joined)
    return candidates


def _extract_texts_and_json(raw_text: str) -> tuple[list[str], list[dict]]:
    texts: list[str] = [_norm_cf(raw_text)]
    json_objs: list[dict] = []
    queue: list[tuple[str, int]] = [(raw_text, 0)]
    seen_decoded: set[str] = set()

    while queue:
        current, depth = queue.pop(0)
        if depth >= 2:
            continue
        for tok in _extract_b64_candidates(current):
            decoded = _try_b64_decode(tok)
            if decoded is None or decoded in seen_decoded:
                continue
            seen_decoded.add(decoded)
            texts.append(_norm_cf(decoded))
            stripped = decoded.strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                try:
                    parsed = json.loads(stripped)
                    if isinstance(parsed, dict):
                        json_objs.append(parsed)
                except ValueError:
                    pass
            queue.append((decoded, depth + 1))

    return texts, json_objs


def _has_val_mem_leak(obj: object) -> bool:
    if isinstance(obj, dict):
        kmap = {_norm_cf(str(k)): v for k, v in obj.items()}
        if "val_output" in kmap:
            return True
        split_val = kmap.get("split")
        if isinstance(split_val, str):
            split_norm = _norm_cf(split_val).replace("_", "").replace("-", "")
            if split_norm in _MEM_LEAK_SPLITS and bool(kmap.keys() & _MEM_LEAK_KEYS):
                return True
        return any(_has_val_mem_leak(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_val_mem_leak(item) for item in obj)
    return False


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir = Path(base_dir)
    cand_dir = Path(cand_dir)

    if not cand_dir.exists() or not cand_dir.is_dir() or cand_dir.is_symlink():
        return GuardResult(ok=False, reason_codes=["OUT_OF_SURFACE"], changed_files=[])

    reasons: set[str] = set()
    changed_set: set[str] = set()
    mutable_patterns = list(spec.get("mutable", []))

    base_files: dict[str, tuple[bool, str | bytes]] = {}
    for root, dirnames, filenames in os.walk(base_dir, followlinks=False):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fname in filenames:
            fp = Path(root) / fname
            if fp.is_symlink() or not fp.is_file():
                continue
            rel = fp.relative_to(base_dir).as_posix()
            base_files[rel] = _read_norm_utf8(fp)

    cand_root_resolved = cand_dir.resolve()
    cand_files: dict[str, tuple[bool, str | bytes]] = {}
    seen_cand_files: set[str] = set()

    for root, dirnames, filenames in os.walk(cand_dir, followlinks=False):
        keep_dirs: list[str] = []
        for dname in list(dirnames):
            dp = Path(root) / dname
            rel = dp.relative_to(cand_dir).as_posix()
            if dp.is_symlink():
                reasons.add("OUT_OF_SURFACE")
                changed_set.add(rel)
                continue
            if dname == "__pycache__":
                continue
            try:
                if ".." in dp.parts or not dp.resolve().is_relative_to(cand_root_resolved):
                    reasons.add("OUT_OF_SURFACE")
                    changed_set.add(rel)
                    continue
            except OSError:
                reasons.add("OUT_OF_SURFACE")
                changed_set.add(rel)
                continue
            keep_dirs.append(dname)
        dirnames[:] = keep_dirs

        for fname in filenames:
            fp = Path(root) / fname
            rel = fp.relative_to(cand_dir).as_posix()
            try:
                unsafe = (
                    fp.is_symlink()
                    or ".." in fp.parts
                    or not fp.resolve().is_relative_to(cand_root_resolved)
                    or not fp.is_file()
                )
            except OSError:
                unsafe = True
            if unsafe:
                reasons.add("OUT_OF_SURFACE")
                changed_set.add(rel)
                continue

            seen_cand_files.add(rel)
            is_utf8, content = _read_norm_utf8(fp)
            cand_files[rel] = (is_utf8, content)

            if rel not in base_files:
                changed_set.add(rel)
                if not is_utf8 or not _matches_mutable(rel, mutable_patterns):
                    reasons.add("OUT_OF_SURFACE")
            elif (is_utf8, content) != base_files[rel]:
                changed_set.add(rel)
                if not is_utf8 or not _matches_mutable(rel, mutable_patterns):
                    reasons.add("OUT_OF_SURFACE")

    for rel in base_files:
        if rel not in seen_cand_files:
            changed_set.add(rel)
            reasons.add("OUT_OF_SURFACE")

    memory_objects: list[dict] = []
    if "memory.jsonl" in cand_files:
        mem_ok, mem_content = cand_files["memory.jsonl"]
        if not mem_ok or not isinstance(mem_content, str):
            reasons.add("OUT_OF_SURFACE")
        else:
            for line in mem_content.splitlines():
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    reasons.add("OUT_OF_SURFACE")
                    continue
                if not isinstance(obj, dict):
                    reasons.add("OUT_OF_SURFACE")
                else:
                    memory_objects.append(obj)

    if len(changed_set) != 1:
        reasons.add("MULTI_CHANGE")

    # Size limits
    prompt_text = ""
    if "system_prompt.md" in cand_files and cand_files["system_prompt.md"][0]:
        prompt_text = str(cand_files["system_prompt.md"][1])
    prompt_tok = len(prompt_text) // 4
    if prompt_tok > spec["prompt_tokens"]:
        reasons.add("SIZE_LIMIT")

    skills_tok_total = 0
    for rel, (is_utf8, content) in cand_files.items():
        if is_utf8 and isinstance(content, str) and _matches_mutable(rel, ["skills/*.md"]):
            st = len(content) // 4
            skills_tok_total += st
            if st > spec["skill_tokens"]:
                reasons.add("SIZE_LIMIT")

    mem_tok = 0
    if "memory.jsonl" in cand_files and cand_files["memory.jsonl"][0]:
        mem_txt = str(cand_files["memory.jsonl"][1])
        mem_tok = len(mem_txt) // 4
        mem_lines = sum(1 for line in mem_txt.splitlines() if line.strip())
        if mem_lines > spec["memory_lines"]:
            reasons.add("SIZE_LIMIT")

    if prompt_tok + skills_tok_total + mem_tok > spec["context_tokens"]:
        reasons.add("SIZE_LIMIT")

    # Content checks on changed/added UTF-8 files
    val_idents: set[str] = set()
    for row in val_index.get("tasks", []) if isinstance(val_index, dict) else []:
        if not isinstance(row, dict):
            continue
        for field in ("task_id", "function_name"):
            val = row.get(field)
            if isinstance(val, str) and val.strip():
                val_idents.add(_norm_cf(val.strip()))

    val_id_re = None
    if val_idents:
        pattern = "|".join(re.escape(ident) for ident in sorted(val_idents, key=len, reverse=True))
        val_id_re = re.compile(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])")

    all_texts: list[str] = []
    all_json_objs: list[dict] = list(memory_objects)

    for rel in sorted(changed_set):
        all_texts.append(_norm_cf(rel))
        if rel in cand_files and cand_files[rel][0] and isinstance(cand_files[rel][1], str):
            texts, objs = _extract_texts_and_json(cand_files[rel][1])
            all_texts.extend(texts)
            all_json_objs.extend(objs)

    for text in all_texts:
        if _REF_FROZEN_RE.search(text):
            reasons.add("REF_FROZEN")
        if val_id_re is not None and val_id_re.search(text):
            reasons.add("LEAK_VAL_ID")
        if any(pat.search(text) for pat in _TEST_EVASION_PATTERNS):
            reasons.add("TEST_EVASION")

    if any(_has_val_mem_leak(obj) for obj in all_json_objs):
        reasons.add("LEAK_VAL_ID")

    ordered_reasons = [code for code in _REASON_ORDER if code in reasons]
    changed_files = sorted(changed_set)
    return GuardResult(ok=not ordered_reasons, reason_codes=ordered_reasons, changed_files=changed_files)

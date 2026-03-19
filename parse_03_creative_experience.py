import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class CreativeActivity:
    school_grade: int | None
    domain: str | None
    hours: int | None
    details: str | None
    extra: dict[str, Any]
    class_no: int | None = None
    student_no: int | None = None
    student_id: str | None = None


@dataclass
class StudentCreativeExperience:
    roster_no: int | None
    name: str
    activities: list[CreativeActivity]

    @property
    def last_school_grade(self) -> int | None:
        for a in reversed(self.activities):
            if a.school_grade is not None:
                return a.school_grade
        return None


def _clean_cell(s: str | None) -> str:
    if s is None:
        return ""
    return s.strip().replace("\u00a0", " ")


def _to_int(s: str) -> int | None:
    s = _clean_cell(s)
    if not s:
        return None
    m = re.search(r"-?\d+", s)
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


def _is_page_footer(row: list[str]) -> bool:
    joined = " ".join(_clean_cell(c) for c in row if _clean_cell(c))
    if not joined:
        return True
    if re.search(r"\b\d+\s*/\s*\d+\b", joined):
        return True
    if any(_clean_cell(c).endswith("학교") for c in row):
        return True
    return False


def _extract_school_name(row: list[str]) -> str | None:
    for c in row:
        c = _clean_cell(c)
        if c.endswith("학교") and len(c) >= 3:
            return c
    return None


def _is_header_row(joined: str) -> bool:
    if not joined:
        return True
    if "학교생활기록부" in joined:
        return True
    if "번 호" in joined and "창의적" in joined:
        return True
    if "영역" in joined and "특기사항" in joined:
        return True
    return False


def _load_grade_history_map(base_dir: Path) -> dict[str, dict[int, tuple[int, int]]]:
    path = base_dir / "01_학년이력.parsed.json"
    if not path.exists():
        return {}

    obj = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[int, tuple[int, int]]] = {}
    for st in obj.get("students", []):
        name = st.get("name")
        if not name:
            continue
        for e in st.get("entries", []):
            g = e.get("school_grade")
            c = e.get("class_no")
            n = e.get("student_no")
            if isinstance(g, int) and isinstance(c, int) and isinstance(n, int):
                out.setdefault(name, {})[g] = (c, n)
    return out


def _student_identity(name: str, school_grade: int | None, grade_history_map: dict[str, dict[int, tuple[int, int]]]) -> tuple[int | None, int | None, str | None]:
    if school_grade is None:
        return None, None, None
    by_grade = grade_history_map.get(name)
    if not by_grade or school_grade not in by_grade:
        return None, None, None
    class_no, student_no = by_grade[school_grade]
    student_id = f"{school_grade}{class_no:02d}{student_no:02d}"
    return class_no, student_no, student_id


def _should_merge_activity(prev: CreativeActivity, cur: CreativeActivity) -> bool:
    if prev.school_grade != cur.school_grade:
        return False
    if prev.domain != cur.domain:
        return False
    if prev.hours != cur.hours:
        return False

    prev_extra = prev.extra or {}
    cur_extra = cur.extra or {}
    # Allow merge when extras are identical OR one side just misses a key (common for 진로활동 희망분야).
    for k in set(prev_extra) | set(cur_extra):
        if k in prev_extra and k in cur_extra and prev_extra[k] != cur_extra[k]:
            return False

    prev_text = (prev.details or "").strip()
    cur_text = (cur.details or "").strip()
    if not prev_text or not cur_text:
        return False

    # Career activity narratives are often split by page break into two sizeable chunks.
    # If domain/hours/grade match and extras are non-conflicting, merge aggressively.
    if prev.domain == "진로활동":
        if len(cur_text) <= 1200:
            return True

    # Typical page-break continuation has a short leading fragment on the next page.
    if len(cur_text) <= 250:
        return True

    # If previous text ends like it was cut mid-sentence, treat next as continuation.
    if prev_text[-1] in {",", "·", "-"}:
        return True
    # A period after a year/date is often a page-break cut, not sentence end. (e.g., '2025.' or '2024.04.19.')
    if re.search(r"\d{4}\.$", prev_text) or re.search(r"\d{4}\.\d{2}\.\d{2}\.$", prev_text):
        return True
    if not re.search(r"[\.!?\"\u3002]$", prev_text):
        return True

    return False


def _merge_activity(prev: CreativeActivity, cur: CreativeActivity) -> None:
    prev_text = (prev.details or "").rstrip()
    cur_text = (cur.details or "").lstrip()
    prev.details = f"{prev_text}\n{cur_text}".strip() if prev_text else cur_text
    if cur.extra:
        prev.extra = {**(prev.extra or {}), **cur.extra}


def _extras_non_conflicting(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    a = a or {}
    b = b or {}
    for k in set(a) | set(b):
        if k in a and k in b and a[k] != b[k]:
            return False
    return True


def _is_same_activity_key(prev: CreativeActivity, school_grade: int | None, domain: str | None, hours: int | None, extra: dict[str, Any]) -> bool:
    if prev.school_grade != school_grade:
        return False
    if prev.domain != domain:
        return False
    if prev.hours != hours:
        return False
    if not _extras_non_conflicting(prev.extra, extra):
        return False
    return True


def parse_creative_experience_csv(path: str | Path, grade_history_map: dict[str, dict[int, tuple[int, int]]] | None = None) -> dict[str, Any]:
    path = Path(path)
    if grade_history_map is None:
        grade_history_map = {}

    meta_date: str | None = None
    meta_school: str | None = None
    meta_user: str | None = None
    meta_grade: int | None = None
    meta_class: int | None = None

    students_by_name: dict[str, StudentCreativeExperience] = {}
    current_student: StudentCreativeExperience | None = None
    current_activity: CreativeActivity | None = None

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        for raw_row in reader:
            row = [_clean_cell(c) for c in raw_row]

            if not meta_date:
                for c in reversed(row):
                    if re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.?,?", c):
                        meta_date = c.rstrip(".,")
                        break

            joined = " ".join(c for c in row if c)

            if not meta_user and "사용자명" in joined:
                m = re.search(r"사용자명\s*:\s*(.+)$", joined)
                if m:
                    meta_user = m.group(1).strip()

            if (meta_grade is None or meta_class is None) and re.search(r"\d+학년\s*\d+반", joined):
                m = re.search(r"(\d+)학년\s*(\d+)반", joined)
                if m:
                    meta_grade = int(m.group(1))
                    meta_class = int(m.group(2))

            if not meta_school:
                meta_school = _extract_school_name(row)

            if _is_header_row(joined):
                current_activity = None
                continue

            if _is_page_footer(row):
                current_activity = None
                continue

            roster_no = _to_int(row[0]) if len(row) > 0 else None
            name = row[1] if len(row) > 1 else ""

            if roster_no is not None and name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentCreativeExperience(roster_no=roster_no, name=name, activities=[])
                    students_by_name[name] = current_student
                current_activity = None

            if current_student is None:
                continue

            school_grade = _to_int(row[2]) if len(row) > 2 else None
            if school_grade is None:
                school_grade = current_student.last_school_grade
            domain = row[3] if len(row) > 3 and row[3] else None
            hours = _to_int(row[4]) if len(row) > 4 else None

            if domain is not None:
                extra: dict[str, Any] = {}
                details_candidates: list[str] = []

                if len(row) > 5 and row[5] and len(row) > 6 and row[6]:
                    extra[row[5]] = row[6]
                    if len(row) > 7:
                        details_candidates.extend([c for c in row[7:] if c])
                else:
                    if len(row) > 5:
                        details_candidates.extend([c for c in row[5:] if c])

                details = " ".join(details_candidates).strip() or None
                class_no, student_no, student_id = _student_identity(current_student.name, school_grade, grade_history_map)

                current_activity = CreativeActivity(
                    school_grade=school_grade,
                    domain=domain,
                    hours=hours,
                    details=details,
                    extra=extra,
                    class_no=class_no,
                    student_no=student_no,
                    student_id=student_id,
                )
                if current_student.activities and _is_same_activity_key(current_student.activities[-1], school_grade, domain, hours, extra) and not details:
                    # Page break often repeats the same activity row with empty details, then prints the continuation on next line.
                    # Treat it as continuation of previous activity and do not create a new one.
                    if extra:
                        current_student.activities[-1].extra = {**(current_student.activities[-1].extra or {}), **extra}
                    current_activity = current_student.activities[-1]
                elif current_student.activities and _should_merge_activity(current_student.activities[-1], current_activity):
                    _merge_activity(current_student.activities[-1], current_activity)
                    current_activity = current_student.activities[-1]
                else:
                    current_student.activities.append(current_activity)
                continue

            if current_activity is not None:
                cont_text = " ".join([c for c in row[4:] if c]).strip()
                if cont_text:
                    if current_activity.details:
                        current_activity.details = f"{current_activity.details}\n{cont_text}".strip()
                    else:
                        current_activity.details = cont_text.strip()

                    # If we just created a new activity for a page break, merge it into the previous one now that text exists.
                    if (
                        current_student is not None
                        and len(current_student.activities) >= 2
                        and current_student.activities[-1] is current_activity
                        and _should_merge_activity(current_student.activities[-2], current_activity)
                    ):
                        _merge_activity(current_student.activities[-2], current_activity)
                        current_student.activities.pop()
                        current_activity = current_student.activities[-1]

    students: list[dict[str, Any]] = []
    for s in sorted(students_by_name.values(), key=lambda x: (x.roster_no or 10**9, x.name)):
        last_grade = None
        last_student_id = None
        for a in reversed(s.activities):
            if a.school_grade is not None:
                last_grade = a.school_grade
                last_student_id = a.student_id
                break

        students.append(
            {
                "roster_no": s.roster_no,
                "name": s.name,
                "current_grade": last_grade,
                "current_student_id": last_student_id,
                "activities": [asdict(a) for a in s.activities],
                "student_key": (f"{last_student_id}{s.name}" if last_student_id else s.name),
            }
        )

    return {
        "meta": {
            "source_file": str(path.name),
            "export_date": meta_date,
            "school_name": meta_school,
            "class_grade": meta_grade,
            "class_no": meta_class,
            "user": meta_user,
        },
        "students": students,
    }


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    src = base_dir / "03_창의적체험활동상황.csv"
    out = base_dir / "03_창의적체험활동상황.parsed.json"

    grade_history_map = _load_grade_history_map(base_dir)
    parsed = parse_creative_experience_csv(src, grade_history_map=grade_history_map)

    out.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote: {out}")
    print(f"Students: {len(parsed.get('students', []))}")


if __name__ == "__main__":
    main()

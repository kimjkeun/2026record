import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class BehaviorComment:
    school_grade: int | None
    comment: str
    class_no: int | None = None
    student_no: int | None = None
    student_id: str | None = None


@dataclass
class StudentBehavior:
    roster_no: int | None
    name: str
    comments: list[BehaviorComment]

    @property
    def last_school_grade(self) -> int | None:
        for c in reversed(self.comments):
            if c.school_grade is not None:
                return c.school_grade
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


def _extract_school_name(row: list[str]) -> str | None:
    for c in row:
        c = _clean_cell(c)
        if c.endswith("학교") and len(c) >= 3:
            c = re.sub(r"^\([^)]*\)", "", c).strip()
            return c
    return None


def _is_header_row(joined: str) -> bool:
    if not joined:
        return True
    if "학교생활기록부" in joined:
        return True
    if "행동특성" in joined and "종합의견" in joined:
        return True
    if "번 호" in joined and "종 합" in joined:
        return True
    return False


def _is_page_footer(row: list[str]) -> bool:
    cleaned = [_clean_cell(c) for c in row]
    if not any(cleaned):
        return True
    for c in cleaned:
        if re.fullmatch(r"\d+\s*/\s*\d+", c):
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


def _student_identity(
    name: str,
    school_grade: int | None,
    grade_history_map: dict[str, dict[int, tuple[int, int]]],
) -> tuple[int | None, int | None, str | None]:
    if school_grade is None:
        return None, None, None
    by_grade = grade_history_map.get(name)
    if not by_grade or school_grade not in by_grade:
        return None, None, None
    class_no, student_no = by_grade[school_grade]
    student_id = f"{school_grade}{class_no:02d}{student_no:02d}"
    return class_no, student_no, student_id


def _append_comment(student: StudentBehavior, school_grade: int | None, text: str, grade_history_map: dict[str, dict[int, tuple[int, int]]]) -> None:
    text = (text or "").strip()
    if not text:
        return

    if school_grade is None:
        school_grade = student.last_school_grade

    if student.comments and student.comments[-1].school_grade == school_grade:
        student.comments[-1].comment = f"{student.comments[-1].comment}{text}".strip()
        return

    class_no, student_no, student_id = _student_identity(student.name, school_grade, grade_history_map)
    student.comments.append(
        BehaviorComment(
            school_grade=school_grade,
            comment=text,
            class_no=class_no,
            student_no=student_no,
            student_id=student_id,
        )
    )


def parse_behavior_comments_csv(path: str | Path, grade_history_map: dict[str, dict[int, tuple[int, int]]] | None = None) -> dict[str, Any]:
    path = Path(path)
    if grade_history_map is None:
        grade_history_map = {}

    meta_date: str | None = None
    meta_school: str | None = None
    meta_user: str | None = None
    meta_grade: int | None = None
    meta_class: int | None = None

    students_by_name: dict[str, StudentBehavior] = {}
    current_student: StudentBehavior | None = None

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
                continue
            if _is_page_footer(row):
                continue

            roster_no = _to_int(row[0]) if len(row) > 0 else None
            name = row[1] if len(row) > 1 else ""
            school_grade = _to_int(row[2]) if len(row) > 2 else None
            comment_text = row[3] if len(row) > 3 and row[3] else ""

            # New student row
            if roster_no is not None and name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentBehavior(roster_no=roster_no, name=name, comments=[])
                    students_by_name[name] = current_student
                _append_comment(current_student, school_grade, comment_text, grade_history_map)
                continue

            if current_student is None:
                continue

            # Same student, continued row (sometimes repeats name)
            if name and current_student.name != name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentBehavior(roster_no=roster_no, name=name, comments=[])
                    students_by_name[name] = current_student

            if comment_text:
                _append_comment(current_student, school_grade, comment_text, grade_history_map)

    # Merge any split chunks by grade (page break etc.)
    for st in students_by_name.values():
        merged: dict[int | None, BehaviorComment] = {}
        order: list[int | None] = []
        for c in st.comments:
            k = c.school_grade
            if k not in merged:
                merged[k] = BehaviorComment(
                    school_grade=c.school_grade,
                    comment=c.comment,
                    class_no=c.class_no,
                    student_no=c.student_no,
                    student_id=c.student_id,
                )
                order.append(k)
            else:
                merged[k].comment = f"{merged[k].comment}{c.comment}".strip()
        st.comments = [merged[k] for k in order]

    students: list[dict[str, Any]] = []
    for s in sorted(students_by_name.values(), key=lambda x: (x.roster_no or 10**9, x.name)):
        current_grade = None
        current_student_id = None
        for c in reversed(s.comments):
            if current_grade is None and c.school_grade is not None:
                current_grade = c.school_grade
            if c.student_id is not None:
                current_student_id = c.student_id
                break

        students.append(
            {
                "roster_no": s.roster_no,
                "name": s.name,
                "current_grade": current_grade,
                "current_student_id": current_student_id,
                "comments": [asdict(c) for c in s.comments],
                "student_key": (f"{current_student_id}{s.name}" if current_student_id else s.name),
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
    src = base_dir / "07_행동특성및종합의견.csv"
    out = base_dir / "07_행동특성및종합의견.parsed.json"

    grade_history_map = _load_grade_history_map(base_dir)
    parsed = parse_behavior_comments_csv(src, grade_history_map=grade_history_map)

    out.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote: {out}")
    print(f"Students: {len(parsed.get('students', []))}")


if __name__ == "__main__":
    main()

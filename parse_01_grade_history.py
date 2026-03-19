import csv
import json
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


@dataclass
class GradeHistoryEntry:
    school_grade: int | None
    class_no: int | None
    student_no: int | None
    homeroom_teacher: str | None


@dataclass
class StudentGradeHistory:
    roster_no: int | None
    name: str
    entries: list[GradeHistoryEntry]

    @property
    def current(self) -> GradeHistoryEntry | None:
        for e in reversed(self.entries):
            if e.school_grade is not None and e.class_no is not None and e.student_no is not None:
                return e
        return None


def _clean_cell(s: str | None) -> str:
    if s is None:
        return ""
    return s.strip().replace("\u00a0", " ")


def _to_int(s: str) -> int | None:
    s = _clean_cell(s)
    if not s:
        return None
    m = re.search(r"\d+", s)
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
    if "금옥여자고등학교" in joined:
        return True
    if re.search(r"\b\d+\s*/\s*\d+\b", joined):
        return True
    return False


def parse_grade_history_csv(path: str | Path) -> dict[str, Any]:
    path = Path(path)

    meta_date: str | None = None
    meta_school: str | None = None
    meta_user: str | None = None
    meta_grade: int | None = None
    meta_class: int | None = None

    students_by_name: dict[str, StudentGradeHistory] = {}
    current_student: StudentGradeHistory | None = None

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        for raw_row in reader:
            row = [_clean_cell(c) for c in raw_row]

            if not meta_date:
                for c in reversed(row):
                    if re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.?", c):
                        meta_date = c.rstrip(".")
                        break

            joined = " ".join(c for c in row if c)

            if not meta_school and "학교생활기록부" in joined:
                school_candidate = row[-1] if row else ""
                if school_candidate and school_candidate != "/" and school_candidate != "학교생활기록부":
                    meta_school = school_candidate

            if not meta_school and any("학교" in c for c in row):
                for c in row:
                    if c.endswith("학교") and len(c) >= 3:
                        meta_school = c
                        break

            if not meta_user and "사용자명" in joined:
                m = re.search(r"사용자명\s*:\s*(.+)$", joined)
                if m:
                    meta_user = m.group(1).strip()

            if (meta_grade is None or meta_class is None) and re.search(r"\d+학년\s*\d+반", joined):
                m = re.search(r"(\d+)학년\s*(\d+)반", joined)
                if m:
                    meta_grade = int(m.group(1))
                    meta_class = int(m.group(2))

            if not joined:
                continue

            if "번 호" in joined and "성" in joined and "학" in joined and "이" in joined and "력" in joined:
                current_student = None
                continue

            if "담임" in joined and "학" in joined and "년" in joined:
                current_student = None
                continue

            if _is_page_footer(row):
                current_student = None
                continue

            roster_no = _to_int(row[0]) if len(row) > 0 else None
            name = row[1] if len(row) > 1 else ""

            if roster_no is not None and name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentGradeHistory(roster_no=roster_no, name=name, entries=[])
                    students_by_name[name] = current_student

                school_grade = _to_int(row[2]) if len(row) > 2 else None
                class_no = _to_int(row[3]) if len(row) > 3 else None
                student_no = _to_int(row[4]) if len(row) > 4 else None
                homeroom_teacher = row[5] if len(row) > 5 else None

                current_student.entries.append(
                    GradeHistoryEntry(
                        school_grade=school_grade,
                        class_no=class_no,
                        student_no=student_no,
                        homeroom_teacher=homeroom_teacher or None,
                    )
                )
                continue

            if current_student is not None:
                school_grade = _to_int(row[2]) if len(row) > 2 else None
                class_no = _to_int(row[3]) if len(row) > 3 else None
                student_no = _to_int(row[4]) if len(row) > 4 else None
                homeroom_teacher = row[5] if len(row) > 5 else None

                if any(v is not None for v in (school_grade, class_no, student_no)) or (homeroom_teacher and homeroom_teacher != "/"):
                    current_student.entries.append(
                        GradeHistoryEntry(
                            school_grade=school_grade,
                            class_no=class_no,
                            student_no=student_no,
                            homeroom_teacher=homeroom_teacher or None,
                        )
                    )

    students: list[dict[str, Any]] = []
    for s in sorted(students_by_name.values(), key=lambda x: (x.roster_no or 10**9, x.name)):
        current_entry = s.current
        student_id = (
            f"{current_entry.school_grade}{current_entry.class_no:02d}{current_entry.student_no:02d}"
            if current_entry
            and current_entry.school_grade is not None
            and current_entry.class_no is not None
            and current_entry.student_no is not None
            else None
        )
        students.append(
            {
                "roster_no": s.roster_no,
                "name": s.name,
                "current_grade": current_entry.school_grade if current_entry else None,
                "current_class": current_entry.class_no if current_entry else None,
                "current_no": current_entry.student_no if current_entry else None,
                "student_id": student_id,
                "entries": [asdict(e) for e in s.entries],
                "student_key": (f"{student_id}{s.name}" if student_id else s.name),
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
    src = base_dir / "01_학년이력.csv"
    out = base_dir / "01_학년이력.parsed.json"

    parsed = parse_grade_history_csv(src)
    out.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote: {out}")
    print(f"Students: {len(parsed.get('students', []))}")


if __name__ == "__main__":
    main()

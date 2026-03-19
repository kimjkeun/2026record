import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class AttendanceCounts:
    sick: int | None
    unexcused: int | None
    other: int | None


@dataclass
class AttendanceRecord:
    school_grade: int | None
    school_days: int | None
    absence: AttendanceCounts
    late: AttendanceCounts
    early_leave: AttendanceCounts
    result: AttendanceCounts
    note: str | None
    class_no: int | None = None
    student_no: int | None = None
    student_id: str | None = None


@dataclass
class StudentAttendance:
    roster_no: int | None
    name: str
    records: list[AttendanceRecord]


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


def _is_header_row(joined: str) -> bool:
    if not joined:
        return True
    if "학교생활기록부" in joined:
        return True
    if "번 호" in joined and "출결" in joined:
        return True
    if "수업일수" in joined and "결" in joined and "석" in joined:
        return True
    if "질병" in joined and "미인정" in joined and "기타" in joined:
        return True
    return False


def _is_page_footer(row: list[str]) -> bool:
    joined = " ".join(_clean_cell(c) for c in row if _clean_cell(c))
    if not joined:
        return True
    if re.search(r"\b\d+\s*/\s*\d+\b", joined):
        return True
    if any(c.endswith("학교") for c in row):
        return True
    return False


def _extract_school_name(row: list[str]) -> str | None:
    for c in row:
        c = _clean_cell(c)
        if c.endswith("학교") and len(c) >= 3:
            return c
    return None


def _load_grade_history_map(base_dir: Path) -> dict[str, dict[int, tuple[int, int]]]:
    """Return mapping: name -> grade -> (class_no, student_no)."""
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


def parse_attendance_csv(path: str | Path, grade_history_map: dict[str, dict[int, tuple[int, int]]] | None = None) -> dict[str, Any]:
    path = Path(path)
    if grade_history_map is None:
        grade_history_map = {}

    meta_date: str | None = None
    meta_school: str | None = None
    meta_user: str | None = None
    meta_grade: int | None = None
    meta_class: int | None = None

    students_by_name: dict[str, StudentAttendance] = {}
    current_student: StudentAttendance | None = None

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
                    current_student = StudentAttendance(roster_no=roster_no, name=name, records=[])
                    students_by_name[name] = current_student

                rec = _parse_record_row(row, name, grade_history_map)
                if rec is not None:
                    current_student.records.append(rec)
                continue

            if current_student is not None:
                rec = _parse_record_row(row, current_student.name, grade_history_map)
                if rec is not None:
                    current_student.records.append(rec)

    students: list[dict[str, Any]] = []
    for s in sorted(students_by_name.values(), key=lambda x: (x.roster_no or 10**9, x.name)):
        current = None
        for r in reversed(s.records):
            if r.school_grade is not None:
                current = r
                break

        students.append(
            {
                "roster_no": s.roster_no,
                "name": s.name,
                "current_grade": current.school_grade if current else None,
                "current_student_id": current.student_id if current else None,
                "records": [asdict(r) for r in s.records],
                "student_key": (f"{current.student_id}{s.name}" if current and current.student_id else s.name),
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


def _parse_record_row(
    row: list[str],
    name: str,
    grade_history_map: dict[str, dict[int, tuple[int, int]]],
) -> AttendanceRecord | None:
    school_grade = _to_int(row[2]) if len(row) > 2 else None
    if school_grade is None:
        return None

    school_days = _to_int(row[3]) if len(row) > 3 else None

    def c(idx: int) -> int | None:
        return _to_int(row[idx]) if len(row) > idx else None

    absence = AttendanceCounts(sick=c(4), unexcused=c(5), other=c(6))
    late = AttendanceCounts(sick=c(7), unexcused=c(8), other=c(9))
    early_leave = AttendanceCounts(sick=c(10), unexcused=c(11), other=c(12))
    result = AttendanceCounts(sick=c(13), unexcused=c(14), other=c(15))

    note = row[16] if len(row) > 16 and _clean_cell(row[16]) else None

    class_no = None
    student_no = None
    student_id = None

    by_grade = grade_history_map.get(name)
    if by_grade and school_grade in by_grade:
        class_no, student_no = by_grade[school_grade]
        student_id = f"{school_grade}{class_no:02d}{student_no:02d}"

    return AttendanceRecord(
        school_grade=school_grade,
        school_days=school_days,
        absence=absence,
        late=late,
        early_leave=early_leave,
        result=result,
        note=note,
        class_no=class_no,
        student_no=student_no,
        student_id=student_id,
    )


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    src = base_dir / "02_출결상황.csv"
    out = base_dir / "02_출결상황.parsed.json"

    grade_history_map = _load_grade_history_map(base_dir)
    parsed = parse_attendance_csv(src, grade_history_map=grade_history_map)

    out.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote: {out}")
    print(f"Students: {len(parsed.get('students', []))}")


if __name__ == "__main__":
    main()

import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class VolunteerEntry:
    school_grade: int | None
    date_or_period: str | None
    organization: str | None
    activity: str | None
    hours: float | None
    cumulative_grade: float | None
    cumulative_total: float | None
    class_no: int | None = None
    student_no: int | None = None
    student_id: str | None = None


@dataclass
class StudentVolunteer:
    roster_no: int | None
    name: str
    entries: list[VolunteerEntry]

    @property
    def last_school_grade(self) -> int | None:
        for e in reversed(self.entries):
            if e.school_grade is not None:
                return e.school_grade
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


def _to_float(s: str) -> float | None:
    s = _clean_cell(s)
    if not s:
        return None
    # Some cells might contain stray commas/spaces
    s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        if not m:
            return None
        try:
            return float(m.group(0))
        except ValueError:
            return None


def _is_header_row(joined: str) -> bool:
    if not joined:
        return True
    if "학교생활기록부" in joined:
        return True
    if "번 호" in joined and "봉사" in joined:
        return True
    if "일자" in joined and "기간" in joined and "장소" in joined:
        return True
    return False


def _is_page_footer(row: list[str]) -> bool:
    joined = " ".join(_clean_cell(c) for c in row if _clean_cell(c))
    if not joined:
        return True
    # Volunteer rows legitimately contain '(학교)OO학교' in the organization column,
    # so we only consider it a footer when a page-fraction like '1 / 20' exists.
    if re.search(r"\b\d+\s*/\s*\d+\b", joined):
        return True
    return False


def _extract_school_name(row: list[str]) -> str | None:
    for c in row:
        c = _clean_cell(c)
        if c.endswith("학교") and len(c) >= 3:
            # Normalize prefixes like '(학교)OO학교'
            c = re.sub(r"^\([^)]*\)", "", c).strip()
            return c
    return None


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


def _looks_like_date_or_period(s: str) -> bool:
    s = _clean_cell(s)
    if not s:
        return False
    if re.search(r"\d{4}\.\d{2}\.\d{2}\.?", s):
        return True
    return False


def parse_volunteer_csv(path: str | Path, grade_history_map: dict[str, dict[int, tuple[int, int]]] | None = None) -> dict[str, Any]:
    path = Path(path)
    if grade_history_map is None:
        grade_history_map = {}

    meta_date: str | None = None
    meta_school: str | None = None
    meta_user: str | None = None
    meta_grade: int | None = None
    meta_class: int | None = None

    students_by_name: dict[str, StudentVolunteer] = {}
    current_student: StudentVolunteer | None = None
    current_entry: VolunteerEntry | None = None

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
                current_entry = None
                continue

            if _is_page_footer(row):
                current_entry = None
                continue

            roster_no = _to_int(row[0]) if len(row) > 0 else None
            name = row[1] if len(row) > 1 else ""

            # Detect page-break continuation that repeats roster_no/name but only carries remaining activity text.
            possible_continuation_with_name = False
            if roster_no is not None and name and current_student is not None and current_student.name == name:
                school_grade_peek = _to_int(row[2]) if len(row) > 2 else None
                date_peek = row[3] if len(row) > 3 else ""
                org_peek = row[4] if len(row) > 4 else ""
                activity_peek = row[5] if len(row) > 5 else ""
                hours_peek = _to_float(row[6]) if len(row) > 6 else None
                cum_grade_peek = _to_float(row[7]) if len(row) > 7 else None
                cum_total_peek = _to_float(row[8]) if len(row) > 8 else None

                if (
                    (not date_peek)
                    and (not org_peek)
                    and (hours_peek is None and cum_grade_peek is None and cum_total_peek is None)
                    and activity_peek
                    and (school_grade_peek is None or school_grade_peek == current_student.last_school_grade)
                ):
                    possible_continuation_with_name = True

            if roster_no is not None and name and not possible_continuation_with_name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentVolunteer(roster_no=roster_no, name=name, entries=[])
                    students_by_name[name] = current_student
                current_entry = None

            if possible_continuation_with_name and current_student is not None and current_student.entries:
                current_entry = current_student.entries[-1]

            if current_student is None:
                continue

            school_grade = _to_int(row[2]) if len(row) > 2 else None
            if school_grade is None:
                school_grade = current_student.last_school_grade

            date_or_period = row[3] if len(row) > 3 and row[3] else None
            organization = row[4] if len(row) > 4 and row[4] else None
            activity = row[5] if len(row) > 5 and row[5] else None
            hours = _to_float(row[6]) if len(row) > 6 else None
            cum_grade = _to_float(row[7]) if len(row) > 7 else None
            cum_total = _to_float(row[8]) if len(row) > 8 else None

            # Continuation row patterns:
            # - page break can split activity text: activity partially in row[5], remainder appears next row with blanks.
            # - sometimes row[3]..row[5] are empty but row[4]/row[5] contains continuation of previous activity.
            is_continuation = False
            if roster_no is None and not name:
                if current_entry is not None:
                    is_continuation = True

            if is_continuation and current_entry is not None:
                cont_parts: list[str] = []
                if date_or_period and _looks_like_date_or_period(date_or_period):
                    # New entry mistakenly parsed; not a continuation.
                    is_continuation = False
                else:
                    for idx in (3, 4, 5):
                        if len(row) > idx and row[idx]:
                            cont_parts.append(row[idx])
                    # Special case in sample: activity remainder lands in organization column (row[4]) with date empty.
                    if cont_parts:
                        add_text = " ".join(cont_parts).strip()
                        if add_text:
                            if current_entry.activity:
                                current_entry.activity = f"{current_entry.activity}{add_text}" if current_entry.activity.endswith(",") else f"{current_entry.activity} {add_text}"
                            else:
                                current_entry.activity = add_text
                    continue

            # If the row doesn't have a date and doesn't have hours/cum fields, and has only activity fragment, treat as continuation.
            if (
                current_entry is not None
                and (not date_or_period)
                and (not hours and not cum_grade and not cum_total)
                and (activity or organization)
                and (not school_grade or school_grade == current_entry.school_grade)
            ):
                frag = (activity or organization or "").strip()
                if frag:
                    if current_entry.activity:
                        current_entry.activity = f"{current_entry.activity}{frag}" if current_entry.activity.endswith(",") else f"{current_entry.activity} {frag}"
                    else:
                        current_entry.activity = frag
                continue

            # Normal new entry
            class_no, student_no, student_id = _student_identity(current_student.name, school_grade, grade_history_map)
            current_entry = VolunteerEntry(
                school_grade=school_grade,
                date_or_period=date_or_period,
                organization=organization,
                activity=activity,
                hours=hours,
                cumulative_grade=cum_grade,
                cumulative_total=cum_total,
                class_no=class_no,
                student_no=student_no,
                student_id=student_id,
            )
            current_student.entries.append(current_entry)

    students: list[dict[str, Any]] = []
    for s in sorted(students_by_name.values(), key=lambda x: (x.roster_no or 10**9, x.name)):
        current_student_id = None
        current_grade = None
        for e in reversed(s.entries):
            if e.school_grade is not None:
                current_grade = e.school_grade
            if e.student_id is not None:
                current_student_id = e.student_id
                break

        students.append(
            {
                "roster_no": s.roster_no,
                "name": s.name,
                "current_grade": current_grade,
                "current_student_id": current_student_id,
                "entries": [asdict(e) for e in s.entries],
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
    src = base_dir / "04_봉사활동상황.csv"
    out = base_dir / "04_봉사활동상황.parsed.json"

    grade_history_map = _load_grade_history_map(base_dir)
    parsed = parse_volunteer_csv(src, grade_history_map=grade_history_map)

    out.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote: {out}")
    print(f"Students: {len(parsed.get('students', []))}")


if __name__ == "__main__":
    main()

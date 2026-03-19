import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class ScoreStat:
    raw_score: float | None
    subject_avg: float | None
    stddev: float | None


@dataclass
class Achievement:
    level: str | None
    takers: int | None


@dataclass
class SubjectGrade:
    school_grade: int | None
    term: int | None
    subject_group: str | None
    subject_name: str | None
    credits: float | None
    score: ScoreStat
    achievement: Achievement
    rank_grade: int | None
    note: str | None
    class_no: int | None = None
    student_no: int | None = None
    student_id: str | None = None


@dataclass
class StudentSubjectGrades:
    roster_no: int | None
    name: str
    grades: list[SubjectGrade]

    @property
    def last_school_grade(self) -> int | None:
        for g in reversed(self.grades):
            if g.school_grade is not None:
                return g.school_grade
        return None

    @property
    def last_term(self) -> int | None:
        for g in reversed(self.grades):
            if g.term is not None:
                return g.term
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
    if "번 호" in joined and "교과" in joined and "발달" in joined:
        return True
    if "원점수" in joined and "성취도" in joined and "석차" in joined:
        return True
    if "번 호" in joined and "성취도" in joined and "학점수" in joined and "원점수" not in joined:
        return True
    if "이수학점" in joined and "합계" in joined:
        return True
    if "<체육" in joined and "예술" in joined:
        return True
    return False


def _is_page_footer(row: list[str]) -> bool:
    cleaned = [_clean_cell(c) for c in row]
    if not any(cleaned):
        return True
    # Only treat as footer when there is an isolated page fraction cell like '1 / 57'.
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


def _student_identity(name: str, school_grade: int | None, grade_history_map: dict[str, dict[int, tuple[int, int]]]) -> tuple[int | None, int | None, str | None]:
    if school_grade is None:
        return None, None, None
    by_grade = grade_history_map.get(name)
    if not by_grade or school_grade not in by_grade:
        return None, None, None
    class_no, student_no = by_grade[school_grade]
    student_id = f"{school_grade}{class_no:02d}{student_no:02d}"
    return class_no, student_no, student_id


def _parse_score_stat(cell: str) -> ScoreStat:
    cell = _clean_cell(cell)
    if not cell:
        return ScoreStat(raw_score=None, subject_avg=None, stddev=None)

    # Formats like: 73/76.6(18.0)
    m = re.match(r"\s*(?P<raw>-?\d+(?:\.\d+)?)\s*/\s*(?P<avg>-?\d+(?:\.\d+)?)(?:\((?P<std>-?\d+(?:\.\d+)?)\))?\s*", cell)
    if not m:
        return ScoreStat(raw_score=_to_float(cell), subject_avg=None, stddev=None)

    return ScoreStat(
        raw_score=_to_float(m.group("raw")),
        subject_avg=_to_float(m.group("avg")),
        stddev=_to_float(m.group("std") or ""),
    )


def _parse_achievement(cell: str) -> Achievement:
    cell = _clean_cell(cell)
    if not cell:
        return Achievement(level=None, takers=None)

    # Formats like: C(270)
    m = re.match(r"\s*(?P<lvl>[A-E])\s*(?:\((?P<n>\d+)\))?\s*", cell)
    if not m:
        return Achievement(level=cell, takers=None)

    return Achievement(level=m.group("lvl"), takers=_to_int(m.group("n") or ""))


def _is_pe_arts_row(row: list[str]) -> bool:
    """Detect rows from '<체육ㆍ예술>' section.

    Expected columns (rough):
    번 호, 성 명, 학 년, 학기, 교 과, 과 목, 학점수, 성취도, 비고
    """
    if len(row) < 8:
        return False
    # In PE/Arts section, column 7 is a single letter grade without taker-count.
    ach = _clean_cell(row[7])
    if re.fullmatch(r"[A-E]", ach or ""):
        # And the score-stat column (index 7 in main section) doesn't contain '/'
        # because it's just a level.
        return True
    return False


def parse_subject_development_csv(path: str | Path, grade_history_map: dict[str, dict[int, tuple[int, int]]] | None = None) -> dict[str, Any]:
    path = Path(path)
    if grade_history_map is None:
        grade_history_map = {}

    meta_date: str | None = None
    meta_school: str | None = None
    meta_user: str | None = None
    meta_grade: int | None = None
    meta_class: int | None = None

    students_by_name: dict[str, StudentSubjectGrades] = {}
    current_student: StudentSubjectGrades | None = None

    last_subject_group: str | None = None
    last_subject_name: str | None = None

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
                last_subject_group = None
                last_subject_name = None
                continue

            roster_no = _to_int(row[0]) if len(row) > 0 else None
            name = row[1] if len(row) > 1 else ""

            if roster_no is not None and name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentSubjectGrades(roster_no=roster_no, name=name, grades=[])
                    students_by_name[name] = current_student
                last_subject_group = None
                last_subject_name = None

            if current_student is None:
                continue

            school_grade = _to_int(row[2]) if len(row) > 2 else None
            if school_grade is None:
                school_grade = current_student.last_school_grade

            term = _to_int(row[3]) if len(row) > 3 else None
            if term is None:
                term = current_student.last_term

            subject_group = row[4] if len(row) > 4 and row[4] else None
            subject_name = row[5] if len(row) > 5 and row[5] else None

            if subject_group is None:
                subject_group = last_subject_group
            if subject_name is None:
                subject_name = last_subject_name

            # Skip accidental header-like rows
            if subject_group in {"교 과", "교과"} and subject_name in {"과 목", "과목"}:
                continue

            credits = _to_float(row[6]) if len(row) > 6 else None

            if _is_pe_arts_row(row):
                # PE/Arts section: no raw/avg/stddev, no rank grade.
                stat = ScoreStat(raw_score=None, subject_avg=None, stddev=None)
                achieve = Achievement(level=_clean_cell(row[7]) or None, takers=None)
                rank_grade = None
                note = row[8] if len(row) > 8 and row[8] else None
            else:
                stat = _parse_score_stat(row[7] if len(row) > 7 else "")
                achieve = _parse_achievement(row[8] if len(row) > 8 else "")
                rank_grade = _to_int(row[9] if len(row) > 9 else "")
                note = row[10] if len(row) > 10 and row[10] else None

            # Skip totally empty lines (can occur near page breaks)
            if school_grade is None and term is None and subject_group is None and subject_name is None:
                continue

            class_no, student_no, student_id = _student_identity(current_student.name, school_grade, grade_history_map)

            sg = SubjectGrade(
                school_grade=school_grade,
                term=term,
                subject_group=subject_group,
                subject_name=subject_name,
                credits=credits,
                score=stat,
                achievement=achieve,
                rank_grade=rank_grade,
                note=note,
                class_no=class_no,
                student_no=student_no,
                student_id=student_id,
            )
            current_student.grades.append(sg)

            last_subject_group = subject_group
            last_subject_name = subject_name

    students: list[dict[str, Any]] = []
    for s in sorted(students_by_name.values(), key=lambda x: (x.roster_no or 10**9, x.name)):
        current_grade = None
        current_student_id = None
        for g in reversed(s.grades):
            if current_grade is None and g.school_grade is not None:
                current_grade = g.school_grade
            if g.student_id is not None:
                current_student_id = g.student_id
                break

        students.append(
            {
                "roster_no": s.roster_no,
                "name": s.name,
                "current_grade": current_grade,
                "current_student_id": current_student_id,
                "grades": [asdict(g) for g in s.grades],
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
    src = base_dir / "05_교과학습발달상황.csv"
    out = base_dir / "05_교과학습발달상황.parsed.json"

    grade_history_map = _load_grade_history_map(base_dir)
    parsed = parse_subject_development_csv(src, grade_history_map=grade_history_map)

    out.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote: {out}")
    print(f"Students: {len(parsed.get('students', []))}")


if __name__ == "__main__":
    main()

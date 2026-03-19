import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class SubjectNote:
    school_grade: int | None
    note: str
    class_no: int | None = None
    student_no: int | None = None
    student_id: str | None = None


@dataclass
class StudentSubjectNotes:
    roster_no: int | None
    name: str
    notes: list[SubjectNote]

    @property
    def last_school_grade(self) -> int | None:
        for n in reversed(self.notes):
            if n.school_grade is not None:
                return n.school_grade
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
    if "세부능력" in joined and "특기사항" in joined and "학교생활기록부" in joined:
        return True
    if "번 호" in joined and "세부능력" in joined:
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


def _student_identity(name: str, school_grade: int | None, grade_history_map: dict[str, dict[int, tuple[int, int]]]) -> tuple[int | None, int | None, str | None]:
    if school_grade is None:
        return None, None, None
    by_grade = grade_history_map.get(name)
    if not by_grade or school_grade not in by_grade:
        return None, None, None
    class_no, student_no = by_grade[school_grade]
    student_id = f"{school_grade}{class_no:02d}{student_no:02d}"
    return class_no, student_no, student_id


_SUBJECT_LABELS = [
    # Common subjects in 세특
    "국어",
    "수학",
    "영어",
    "한국사",
    "기하",
    "통합사회",
    "통합과학",
    "과학탐구실험",
    "기술·가정",
    "기술・가정",
    "독서",
    "문학",
    "수학Ⅰ",
    "수학Ⅱ",
    "영어Ⅰ",
    "영어 독해와 작문",
    "사회·문화",
    "사회·문화 ",
    "생활과 윤리",
    "지구과학Ⅰ",
    "물리학Ⅰ",
    "화학Ⅰ",
    "생명과학Ⅰ",
    "정보",
    "일본어Ⅰ",
    "세계사",
    "세계 문제와 미래 사회",
    "운동과 건강",
    "체육",
    "미술",
    "음악",
]


def _split_note_by_subject(note: str) -> list[dict[str, str]]:
    """Split a long note into per-subject segments like '국어: ... 수학: ...'.

    Returns list of {"subject": <label>, "text": <segment>}.
    If no subject markers are found, returns a single item with subject="(전체)".
    """

    note = (note or "").strip()
    if not note:
        return []

    labels = sorted({s.strip() for s in _SUBJECT_LABELS if s and s.strip()}, key=len, reverse=True)
    # Match one of the known labels followed by ':' (allow whitespace around ':')
    label_re = "|".join(re.escape(s) for s in labels)
    pattern = re.compile(rf"(?P<label>{label_re})\s*:")

    matches = list(pattern.finditer(note))
    if not matches:
        return [{"subject": "(전체)", "text": note}]

    out: list[dict[str, str]] = []

    # Handle any leading text before first label as '(기타)'
    if matches[0].start() > 0:
        leading = note[: matches[0].start()].strip()
        if leading:
            out.append({"subject": "(기타)", "text": leading})

    for idx, m in enumerate(matches):
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(note)
        seg = note[start:end].strip()
        if seg:
            out.append({"subject": m.group("label").strip(), "text": seg})

    return out


def _append_note(student: StudentSubjectNotes, school_grade: int | None, text: str, grade_history_map: dict[str, dict[int, tuple[int, int]]]) -> None:
    text = text.strip()
    if not text:
        return

    if school_grade is None:
        school_grade = student.last_school_grade

    # Merge into last note if same grade
    if student.notes and student.notes[-1].school_grade == school_grade:
        student.notes[-1].note = f"{student.notes[-1].note}\n{text}".strip()
        return

    class_no, student_no, student_id = _student_identity(student.name, school_grade, grade_history_map)
    student.notes.append(
        SubjectNote(
            school_grade=school_grade,
            note=text,
            class_no=class_no,
            student_no=student_no,
            student_id=student_id,
        )
    )


def parse_subject_notes_csv(path: str | Path, grade_history_map: dict[str, dict[int, tuple[int, int]]] | None = None) -> dict[str, Any]:
    path = Path(path)
    if grade_history_map is None:
        grade_history_map = {}

    meta_date: str | None = None
    meta_school: str | None = None
    meta_user: str | None = None
    meta_grade: int | None = None
    meta_class: int | None = None

    students_by_name: dict[str, StudentSubjectNotes] = {}
    current_student: StudentSubjectNotes | None = None
    career_mode = False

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

            # Section markers
            if "<진로 선택 과목>" in joined:
                career_mode = True
                current_student = None
                continue
            if "<체육" in joined or "<체육ㆍ예술" in joined or "<체육ㆍ예술>" in joined:
                career_mode = False
                current_student = None
                continue

            if _is_header_row(joined):
                continue

            if _is_page_footer(row):
                continue

            roster_no = _to_int(row[0]) if len(row) > 0 else None
            name = row[1] if len(row) > 1 else ""
            school_grade = _to_int(row[2]) if len(row) > 2 else None

            subject_text = ""
            note_text = ""
            if career_mode:
                subject_text = row[3] if len(row) > 3 else ""
                note_text = row[4] if len(row) > 4 and row[4] else ""
                # Some exports keep everything inside the '과 목' cell, leaving the details cell empty.
                if not note_text and subject_text:
                    note_text = subject_text
                elif subject_text and note_text:
                    if not re.match(rf"^{re.escape(subject_text)}\s*:", note_text):
                        note_text = f"{subject_text}: {note_text}".strip()
            else:
                note_text = row[3] if len(row) > 3 and row[3] else ""

            # New student row
            if roster_no is not None and name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentSubjectNotes(roster_no=roster_no, name=name, notes=[])
                    students_by_name[name] = current_student

                _append_note(current_student, school_grade, note_text, grade_history_map)
                continue

            if current_student is None:
                continue

            # Continuation or same-student row
            if name and current_student.name != name:
                current_student = students_by_name.get(name)
                if current_student is None:
                    current_student = StudentSubjectNotes(roster_no=roster_no, name=name, notes=[])
                    students_by_name[name] = current_student

            if note_text:
                _append_note(current_student, school_grade, note_text, grade_history_map)

    # Merge notes that may have been split into multiple chunks across pages.
    for student in students_by_name.values():
        merged: dict[int | None, SubjectNote] = {}
        order: list[int | None] = []
        for n in student.notes:
            key = n.school_grade
            if key not in merged:
                merged[key] = SubjectNote(
                    school_grade=n.school_grade,
                    note=n.note,
                    class_no=n.class_no,
                    student_no=n.student_no,
                    student_id=n.student_id,
                )
                order.append(key)
            else:
                merged[key].note = f"{merged[key].note}\n{n.note}".strip()
        student.notes = [merged[k] for k in order]

    students: list[dict[str, Any]] = []
    for s in sorted(students_by_name.values(), key=lambda x: (x.roster_no or 10**9, x.name)):
        current_grade = None
        current_student_id = None
        for n in reversed(s.notes):
            if current_grade is None and n.school_grade is not None:
                current_grade = n.school_grade
            if n.student_id is not None:
                current_student_id = n.student_id
                break

        notes_out: list[dict[str, Any]] = []
        for n in s.notes:
            nd = asdict(n)
            nd["by_subject"] = _split_note_by_subject(n.note)
            notes_out.append(nd)

        students.append(
            {
                "roster_no": s.roster_no,
                "name": s.name,
                "current_grade": current_grade,
                "current_student_id": current_student_id,
                "notes": notes_out,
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
    src = base_dir / "06_세부능력및특기사항.csv"
    out = base_dir / "06_세부능력및특기사항.parsed.json"

    grade_history_map = _load_grade_history_map(base_dir)
    parsed = parse_subject_notes_csv(src, grade_history_map=grade_history_map)

    out.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote: {out}")
    print(f"Students: {len(parsed.get('students', []))}")


if __name__ == "__main__":
    main()

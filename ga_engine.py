"""
ga_engine.py
Pure Python scheduling engine extracted from the original Tkinter
desktop app (Finalone_1_-1-1_fixed-2.py). No GUI / Tk / openpyxl
dependency here at all -- this module only reads CSVs and runs the
Genetic Algorithm. The Flask backend (app.py) imports this module
and exposes it over HTTP; the CourseTable / TimetableApp Tkinter
classes from the original file were intentionally NOT copied here.
"""
import random
import copy
import threading
import colorsys
import csv
import os
import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta

# Folder that holds department.csv / faculty.csv / courses.csv /
# semester_dates.csv / exam_dates.csv. Overridden by app.py before any
# of the load_*() functions below are called, so the same engine code
# works no matter where the Flask app is launched from.
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _data_path(filename):
    return os.path.join(DATA_DIR, filename)

# ============================================================
# STATIC DATA
# ============================================================

def load_departments():
    departments=[]

    with open(_data_path("department.csv"), "r", encoding="utf-8") as file:
        reader=csv.DictReader(file)

        for row in reader:
            departments.append(row["Department"])

    return departments

DEPARTMENTS = load_departments()

# ---- SHIFTS ------------------------------------------------
# Shift 1 runs all 5 classes. Shift 2 only runs the 3 UG classes.
# Every class in the code is now addressed with a composite key
# "Shift X::Class Name" (see ckey/key_shift/key_class helpers) so that
# "UG 1st Year" in Shift 1 and "UG 1st Year" in Shift 2 are kept as two
# completely separate timetables (different students, different faculty
# assignment, own generation run) even though they share a display name.

SHIFT_LABELS = ["Shift 1", "Shift 2 A", "Shift 2 B"]

# Extra option shown ONLY in the "Lab Timetable" shift dropdown - lets the
# user see every shift's lab hours together in one combined table.
LAB_COMBINED_LABEL = "Shift 1, Shift 2 A & Shift 2 B"

SHIFT_CLASS_LIST = {
    "Shift 1": ["UG 1st Year", "UG 2nd Year", "UG 3rd Year", "PG 1st Year", "PG 2nd Year"],
    "Shift 2 A": ["UG 1st Year", "UG 2nd Year", "UG 3rd Year"],
    "Shift 2 B": ["UG 1st Year", "UG 2nd Year", "UG 3rd Year"],
}

# Shifts that must be generated TOGETHER in one single GA run, because
# they run at the same real clock time AND share the same faculty (the
# same mam teaches the same paper in Shift 2 A and in Shift 2 B). Running
# them in one GA run is what guarantees a faculty is never booked in
# Shift 2 A and Shift 2 B at the same (day, period). Shift 1 has its own
# separate faculty, so it keeps its own independent run exactly as before.
SHIFT_GROUPS = {
    "Shift 1": ["Shift 1"],
    "Shift 2 A": ["Shift 2 A", "Shift 2 B"],
    "Shift 2 B": ["Shift 2 A", "Shift 2 B"],
}

# Shifts whose LAB sessions are NOT hard-capped by the number of physical
# lab rooms. Shift 1 and Shift 2 A keep the original hard rule (their labs
# only ever go where a real lab room is free). Shift 2 B is placed AFTER
# them: its lab hours prefer whatever hours the lab is still free, but if
# no room is left the lab hour still appears in the Master / Student /
# Faculty timetables (that hour is simply taken in their own classroom) -
# it is only left OUT of the Lab Timetable, which lists lab-room usage.
SOFT_LAB_SHIFTS = {"Shift 2 B"}

# Home > Overview > Faculty: Shift 2 B is taught by the SAME mams as
# Shift 2 A, so picking either one in the Overview shows the same Shift 2
# mam names - even before each Shift 2 B paper has been mapped to its own
# mam in Settings > Manage Course.
FACULTY_OVERVIEW_SHARE = {
    "Shift 2 B": ["Shift 2 A"],
    "Shift 2 A": ["Shift 2 B"],
}


def ckey(shift, cname):
    return f"{shift}::{cname}"


def key_shift(k):
    return k.split("::", 1)[0]


def key_class(k):
    return k.split("::", 1)[1]


ALL_KEYS = [ckey(s, c) for s in SHIFT_LABELS for c in SHIFT_CLASS_LIST[s]]

# Only 2 physical lab rooms exist for the whole department, shared by
# whichever classes are running (within the SAME shift, since two
# different shifts never run at the same real clock time). So at any
# given (day, period) inside one shift, at most this many classes may be
# doing a lab session at once.
LAB_ROOMS = 2

CLASS_NAMES = ["UG 1st Year", "UG 2nd Year", "UG 3rd Year", "PG 1st Year", "PG 2nd Year"]

CLASS_TO_YEARKEY = {
    "UG 1st Year": "1st UG",
    "UG 2nd Year": "2nd UG",
    "UG 3rd Year": "3rd UG",
    "PG 1st Year": "1st PG",
    "PG 2nd Year": "2nd PG",
}

# Short labels used in the combined "All Timetable" / "Faculty Timetable"
# views (matches the college's own printed timetable abbreviations).
CLASS_ABBR = {
    "UG 1st Year": "I BSc",
    "UG 2nd Year": "II BSc",
    "UG 3rd Year": "III BSc",
    "PG 1st Year": "I MSc",
    "PG 2nd Year": "II MSc",
}

# ---------------------------------------------------------------------
# SHORT FACULTY NAMES (display only)
# ---------------------------------------------------------------------
# Every name shown on screen / in downloads goes through short_faculty_name().
# courses.csv / faculty.csv are NOT touched, because the GA seed is built
# from those exact spellings - renaming them would regenerate every
# timetable differently. Only what the person SEES is shortened.
#
# Keys are the name with everything except letters/digits removed and
# lower-cased, so "Dr. G. Sujatha", "Dr.G.Sujatha" and "Dr.G. Sujatha"
# all match the same entry. Any other "Dr." name just loses its "Dr.".
FACULTY_SHORT_NAMES = {
    "drpunithaponmalar":   "PP",
    "drppunithaponmalar":  "PP",
    "drgsujatha":          "GS",
    "drgsudha":            "GSU",
    "msgsudha":            "GSU",
    "drasbabyrani":        "ASB",
    "drnsujatha":          "NS",
    "drsuguna":            "SS",
    "drssuguna":           "SS",
    "msnagalakshmi":       "NL",
}


def short_faculty_name(name):
    """Short display name of a faculty (see FACULTY_SHORT_NAMES)."""
    n = (name or "").strip()
    if not n:
        return n
    key = "".join(ch for ch in n.lower() if ch.isalnum())
    short = FACULTY_SHORT_NAMES.get(key)
    if short:
        return short
    # any other "Dr." / "Dr.." prefix is simply dropped
    return re.sub(r"^\s*dr\.*\s*", "", n, flags=re.I)


# Odd / Even semester mapping (all classes run together, so the whole
# college is either in an ODD term or an EVEN term at any given time).
SEM_ODD = {"1st UG": "I", "2nd UG": "III", "3rd UG": "V", "1st PG": "I", "2nd PG": "III"}
SEM_EVEN = {"1st UG": "II", "2nd UG": "IV", "3rd UG": "VI", "1st PG": "II", "2nd PG": "IV"}

def load_faculties():
    faculty=[]

    with open(_data_path("faculty.csv"), "r", encoding="utf-8") as file:
        reader=csv.DictReader(file)

        for row in reader:
            faculty.append(row["FacultyName"])

    return faculty

FACULTIES = load_faculties()

def default_hours_for(course_name):
    """Fallback hours/week, used ONLY when a course in courses.csv has no
    Hours value filled in: an Internship gets 0 hours (so it never
    occupies a slot on the day/period grid), a Lab gets 3 hours/week, and
    every other course gets 1 hour/week."""
    n = course_name.strip().lower()
    if "internship" in n:
        return 0
    if "lab" in n:
        return 3
    return 1


def _norm_key(x):
    """Lower-case with every space removed - "Shift 1" / "shift1" match."""
    return re.sub(r"\s+", "", (x or "")).lower()


_SHIFT_NORM = {_norm_key(x): x for x in SHIFT_LABELS}
_CLASS_NORM = {_norm_key(x): x for x in CLASS_TO_YEARKEY}


def load_courses_csv():
    """Reads courses.csv and builds three parallel structures:

    - COURSE_PRESETS[shift][dept][year_key][sem] -> [course names...]
    - COURSE_HOURS[shift][dept][year_key][sem]    -> {course name: hours}
    - COURSE_FACULTY[shift][dept][year_key][sem]  -> {course name: faculty name}

    courses.csv columns: Shift, Department, Semester, Class, Course, Faculty, Hours
    The "Hours" column is OPTIONAL per row - if it is left blank (or the
    column doesn't exist in the CSV at all), the hours/week for that
    course falls back to default_hours_for(course) automatically.
    The "Faculty" column is also OPTIONAL per row - if it is left blank
    (or the column doesn't exist at all), the faculty is left blank and
    still has to be picked by hand in the app, exactly like before."""

    data = {}
    hours_data = {}
    faculty_data = {}
    rows_data = {}      # every CSV row kept as its OWN entry (see below)

    with open(_data_path("courses.csv"), newline="", encoding="utf-8") as file:

        reader = csv.DictReader(file)

        for row in reader:

            shift = (row.get("Shift") or "").strip()
            dept = (row.get("Department") or "").strip()
            sem = (row.get("Semester") or "").strip()
            cls = (row.get("Class") or "").strip()
            course = (row.get("Course") or "").strip()
            hours_raw = (row.get("Hours") or "").strip()
            faculty_raw = (row.get("Faculty") or "").strip()

            # skip blank / separator rows in the CSV
            if not shift or not dept or not sem or not cls or not course:
                continue

            # Forgive small typing differences made by the admin
            # ("Shift1" / "shift 1", "ug 1st year", "ii") so the row is
            # still used instead of silently landing under an unknown key.
            shift = _SHIFT_NORM.get(_norm_key(shift), shift)
            cls = _CLASS_NORM.get(_norm_key(cls), cls)
            sem = sem.upper()

            # CSV "Class" column stores the long name ("UG 1st Year") but
            # the rest of the app looks courses up by the short year-key
            # ("1st UG") via CLASS_TO_YEARKEY, so convert it here.
            year_key = CLASS_TO_YEARKEY.get(cls, cls)

            if shift not in data:
                data[shift] = {}
                hours_data[shift] = {}
                faculty_data[shift] = {}
                rows_data[shift] = {}

            if dept not in data[shift]:
                data[shift][dept] = {}
                hours_data[shift][dept] = {}
                faculty_data[shift][dept] = {}
                rows_data[shift][dept] = {}

            if year_key not in data[shift][dept]:
                data[shift][dept][year_key] = {}
                hours_data[shift][dept][year_key] = {}
                faculty_data[shift][dept][year_key] = {}
                rows_data[shift][dept][year_key] = {}

            if sem not in data[shift][dept][year_key]:
                data[shift][dept][year_key][sem] = []
                hours_data[shift][dept][year_key][sem] = {}
                faculty_data[shift][dept][year_key][sem] = {}
                rows_data[shift][dept][year_key][sem] = []

            data[shift][dept][year_key][sem].append(course)

            if hours_raw.isdigit():
                hours_data[shift][dept][year_key][sem][course] = int(hours_raw)
            else:
                hours_data[shift][dept][year_key][sem][course] = default_hours_for(course)

            faculty_data[shift][dept][year_key][sem][course] = faculty_raw

            # The same paper can be taught by TWO mams with their own
            # hours (e.g. "Advanced Operating System": Ms. G. Sudha 2 hrs
            # + X 3 hrs = two rows with one course name). The name-keyed
            # dicts above can only remember the LAST such row, so every
            # row is also kept here exactly as the admin entered it.
            rows_data[shift][dept][year_key][sem].append({
                "name": course,
                "faculty": faculty_raw,
                "hours": int(hours_raw) if hours_raw.isdigit() else default_hours_for(course),
            })

    return data, hours_data, faculty_data, rows_data

COURSE_PRESETS, COURSE_HOURS, COURSE_FACULTY, COURSE_ROWS = load_courses_csv()

DEFAULT_COURSES = [f"Subject {i}" for i in range(1, 9)] + ["Lab 1", "Lab 2"]

DAYS = ["I", "II", "III", "IV", "V", "VI"]
PERIODS = ["9:00-9:55", "9:55-10:50", "10:50-11:45", "LUNCH", "12:15-1:10", "1:10-2:05"]
LUNCH_IDX = PERIODS.index("LUNCH")

# ============================================================
# ACADEMIC CALENDAR / DAY-ORDER LOOKUP
# ============================================================
# Day Order (I..VI, same labels as DAYS above) cycles continuously
# through working days only - it does NOT reset every calendar week.
# Working days = Monday-Friday, excluding government holidays below.
# When Day VI is reached, the very next working day starts again at I.
#
# The 4 semester dates below are read from "semester_dates.csv" (same
# folder as this .py file), NOT hardcoded, so they can be updated every
# year just by editing that CSV. Expected file format - header row plus
# exactly one row for ODD and one row for EVEN:
#
#   Semester,StartDate,EndDate
#   ODD,15-06-2026,30-10-2026
#   EVEN,01-12-2026,10-04-2027
#
# Dates must be written as DD-MM-YYYY, same as the "Enter Date" box.

def load_semester_dates():
    """Reads semester_dates.csv and returns
    (odd_start, odd_end, even_start, even_end) as date objects."""
    parsed = {}
    with open(_data_path("semester_dates.csv"), "r", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        for row in reader:
            sem = (row.get("Semester") or "").strip().upper()
            start_raw = (row.get("StartDate") or "").strip()
            end_raw = (row.get("EndDate") or "").strip()
            if sem not in ("ODD", "EVEN") or not start_raw or not end_raw:
                continue
            parsed[sem] = (
                datetime.strptime(start_raw, "%d-%m-%Y").date(),
                datetime.strptime(end_raw, "%d-%m-%Y").date(),
            )

    if "ODD" not in parsed or "EVEN" not in parsed:
        raise ValueError(
            'semester_dates.csv must have one "ODD" row and one "EVEN" row '
            'with StartDate/EndDate columns in DD-MM-YYYY format.'
        )

    return parsed["ODD"][0], parsed["ODD"][1], parsed["EVEN"][0], parsed["EVEN"][1]


ODD_SEM_START, ODD_SEM_END, EVEN_SEM_START, EVEN_SEM_END = load_semester_dates()

# Total working days in one semester (used for the Working-Days-remaining
# and Percentage-complete figures shown under "check Day Order for a date").
TOTAL_WORKING_DAYS = 90

# Tamil Nadu Government holidays that fall inside the two semester
# windows above (source: official 2026 TN Govt holiday list, G.O. Ms.
# No. 708). The Jan/2027 dates (Pongal cluster, Republic Day) follow
# the usual fixed pattern but the state's official 2027 order had not
# been issued yet as of when this list was put together - please
# re-check and edit this dict once that notification is out.
GOVT_HOLIDAYS = {
    date(2026, 6, 26): "Muharram",
    date(2026, 8, 15): "Independence Day",
    date(2026, 8, 26): "Milad-un-Nabi",
    date(2026, 9, 4): "Krishna Jayanthi",
    date(2026, 9, 14): "Vinayakar Chathurthi",
    date(2026, 10, 2): "Gandhi Jayanthi",
    date(2026, 10, 19): "Ayutha Pooja",
    date(2026, 10, 20): "Vijaya Dashami",
    date(2026, 12, 25): "Christmas",
    date(2027, 1, 1): "New Year's Day",
    date(2027, 1, 14): "Bhogi (tentative)",
    date(2027, 1, 15): "Thai Pongal (tentative)",
    date(2027, 1, 16): "Thiruvalluvar Day (tentative)",
    date(2027, 1, 17): "Uzhavar Thirunal (tentative)",
    date(2027, 1, 26): "Republic Day",
}


def get_day_order(target_date):
    """Returns (day_order_label, sem_name, week_no, working_done,
    is_holiday, holiday_reason) for a given calendar date.

    - day_order_label is one of DAYS ("I".."VI"), or None when the date
      itself is not a working day (Saturday / Sunday / a government
      holiday) - in that case is_holiday is True and holiday_reason
      explains why.
    - sem_name / week_no / working_done are still returned even on a
      holiday date, based on how many working days have been completed
      up to (but not including) that date, so Week / Working Days /
      Percentage keep working correctly for holidays too.
    - working_done = how many working days of this semester have been
      completed as of target_date (the college's first working day
      counts as day 1 -> Day Order I).
    - week_no = ceil(working_done / 7) - weeks are counted in blocks of
      7 *working* days from the semester's first working day, not
      calendar weeks (so 3 working days in = Week 1, 12 working days in
      = Week 2, and so on).
    - Returns (None, None, None, None, False, reason) when the date
      falls outside both semester windows entirely.
    """
    if ODD_SEM_START <= target_date <= ODD_SEM_END:
        sem_start, sem_name = ODD_SEM_START, "Odd Semester"
    elif EVEN_SEM_START <= target_date <= EVEN_SEM_END:
        sem_start, sem_name = EVEN_SEM_START, "Even Semester"
    else:
        return None, None, None, None, False, "This date falls outside both semester periods."

    is_holiday = False
    holiday_reason = None
    if target_date.weekday() >= 5:
        is_holiday = True
        holiday_reason = "Saturday" if target_date.weekday() == 5 else "Sunday"
    elif target_date in GOVT_HOLIDAYS:
        is_holiday = True
        holiday_reason = GOVT_HOLIDAYS[target_date]

    # Count working days from the start of this semester up to and
    # including target_date (a holiday date itself never adds to the
    # count), then map onto the I..VI cycle.
    working_day_count = 0
    d = sem_start
    while d <= target_date:
        if d.weekday() < 5 and d not in GOVT_HOLIDAYS:
            working_day_count += 1
        d += timedelta(days=1)

    week_no = max(1, math.ceil(working_day_count / 7)) if working_day_count > 0 else 1

    if is_holiday:
        return None, sem_name, week_no, working_day_count, True, holiday_reason

    order_idx = (working_day_count - 1) % len(DAYS)
    return DAYS[order_idx], sem_name, week_no, working_day_count, False, None


def get_day_order_info(date_str):
    """JSON-friendly wrapper around get_day_order() for the "Day Order"
    web card. Accepts either DD-MM-YYYY (typed input) or YYYY-MM-DD
    (what an HTML <input type="date"> sends) and returns a dict with
    the same Date/Day/Semester/Day-Order, Week/Working-Days/Balance and
    Percentage figures the desktop app's Step 3 panel shows.
    """
    raw = (date_str or "").strip()
    target = None
    for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
        try:
            target = datetime.strptime(raw, fmt).date()
            break
        except ValueError:
            continue
    if target is None:
        return {"ok": False, "error": "Please enter a valid date (DD-MM-YYYY)."}

    order, sem_name, week_no, working_done, is_holiday, reason = get_day_order(target)

    if sem_name is None:
        return {"ok": False, "error": reason}

    order_txt = "Holiday" if is_holiday else order
    remaining = max(0, TOTAL_WORKING_DAYS - working_done)
    completed_for_pct = min(working_done, TOTAL_WORKING_DAYS)
    percent = round((completed_for_pct / TOTAL_WORKING_DAYS) * 100)

    return {
        "ok": True,
        "date": target.strftime("%d-%m-%Y"),
        "weekday": target.strftime("%A"),
        "semester": sem_name,
        "day_order": order_txt,
        "is_holiday": is_holiday,
        "holiday_reason": reason if is_holiday else None,
        "week_no": week_no,
        "working_done": working_done,
        "remaining": remaining,
        "total_working_days": TOTAL_WORKING_DAYS,
        "percent": percent,
    }

# Courses that must NEVER appear twice on the same day (hard rule, never
# relaxed under any circumstance). Matched case-insensitively against the
# course name.
HARD_ONE_PER_DAY = {"language", "english", "tamil"}


def is_hard_one_per_day(course_name):
    n = course_name.strip().lower()
    return any(kw in n for kw in HARD_ONE_PER_DAY)


# Courses that must NEVER be listed on the "Exam Timetable"
#(Labs, Internship, Extension Activity, General Studies, Project, Values Education). Everything
# else - including Language / English - DOES appear on the exam
# timetable. Matched case-insensitively (substring match) against the
# course name.
EXAM_EXCLUDE_KEYWORDS = ["lab", "internship", "extension activity", "general studies", "project", "value education", "tn skills"]


def is_exam_excluded(course_name, is_lab=False, hours=None):
    n = course_name.strip().lower()
    if is_lab:
        return True
    if hours is not None:
        try:
            if float(hours) <= 0:
                return True
        except (TypeError, ValueError):
            pass
    return any(kw in n for kw in EXAM_EXCLUDE_KEYWORDS)


# ---- EXAM DATES (exam_dates.csv) ---------------------------
# Columns required:  ExamType, Semester, DayOrder, Date, Day
#   ExamType -> "Internal 1" / "Internal 2" / "Model"  (must match EXAM_TYPES)
#   Semester -> "ODD" or "EVEN"  (must match the Term dropdown at the top
#                of the app - Odd-semester classes get their dates from
#                the ODD rows, Even-semester classes get theirs from the
#                EVEN rows, for the SAME ExamType)
#   DayOrder -> "I".."VI"  (which day-order of the regular student
#                timetable this exam-date stands in for - this is how the
#                app knows WHICH paper falls on this date: whatever paper
#                that class's 2-hour block landed on for that day-order)
#   Date     -> the real calendar date, e.g. 21.03.2025  (shown as-is)
#   Day      -> weekday name, e.g. Friday  (shown as-is, optional)
#
# One row per exam-date. Each (ExamType, Semester) combination usually
# needs up to 6 rows (DayOrder I..VI), e.g.:
#
#   ExamType,Semester,DayOrder,Date,Day
#   Internal 1,ODD,I,21.03.2025,Friday
#   Internal 1,ODD,II,24.03.2025,Monday
#   Internal 1,ODD,III,25.03.2025,Tuesday
#   Internal 1,ODD,IV,26.03.2025,Wednesday
#   Internal 1,ODD,V,27.03.2025,Thursday
#   Internal 1,ODD,VI,29.03.2025,Saturday
#   Internal 1,EVEN,I,18.08.2025,Monday
#   Internal 1,EVEN,II,19.08.2025,Tuesday
#   ...
#   Internal 2,ODD,I,...
#   Model,EVEN,I,...
#
# The file is OPTIONAL at startup - if it's missing, EXAM_DATES stays
# empty and the Exam Timetable view just shows a message asking for it.
EXAM_TYPES = ["Internal 1", "Internal 2", "Model"]


def load_exam_dates():
    """Returns {(exam_type, term): [ {day_order, date, day}, ... ]}
    term is always "ODD" or "EVEN" (normalized upper-case), matching the
    Term dropdown (self.term_var) already used elsewhere in the app to
    decide which semester's courses to load."""
    data = {}
    if not os.path.exists(_data_path("exam_dates.csv")):
        return data
    with open(_data_path("exam_dates.csv"), newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        for row in reader:
            exam_type = (row.get("ExamType") or "").strip()
            term = (row.get("Semester") or "").strip().upper()
            day_order = (row.get("DayOrder") or "").strip().upper()
            date = (row.get("Date") or "").strip()
            day = (row.get("Day") or "").strip()
            if not exam_type or term not in ("ODD", "EVEN") or not day_order or not date:
                continue
            data.setdefault((exam_type, term), []).append(
                {"day_order": day_order, "date": date, "day": day})
    return data


EXAM_DATES = load_exam_dates()


def reload_data():
    """Re-reads every CSV (courses, faculty, department, semester dates,
    exam dates) from disk and refreshes the module-level caches above.

    Why this exists: all the CSV data is loaded ONCE, when this module
    is first imported (i.e. when the Flask server starts). Editing a
    .csv file afterwards does NOT update those in-memory values, and
    Flask's debug auto-reloader only restarts the server for .py file
    changes - never for .csv changes - so without this function the
    app would keep serving stale/old data until the server process is
    manually stopped and started again. app.py calls this before every
    request so CSV edits show up immediately on the next Generate
    click, no restart needed.
    """
    global DEPARTMENTS, FACULTIES, COURSE_PRESETS, COURSE_HOURS, COURSE_FACULTY, COURSE_ROWS
    global ODD_SEM_START, ODD_SEM_END, EVEN_SEM_START, EVEN_SEM_END, EXAM_DATES

    DEPARTMENTS = load_departments()
    FACULTIES = load_faculties()
    COURSE_PRESETS, COURSE_HOURS, COURSE_FACULTY, COURSE_ROWS = load_courses_csv()
    ODD_SEM_START, ODD_SEM_END, EVEN_SEM_START, EVEN_SEM_END = load_semester_dates()
    EXAM_DATES = load_exam_dates()
    _SHIFT1_LAB_CACHE.clear()
    _FACULTY_CANON.clear()      # rebuilt on next use (see _canon_faculty)


# contiguous runs of teaching periods (used to keep lab blocks from
# spanning across the lunch break)
SEGMENTS = []
_run = []
for _i, _p in enumerate(PERIODS):
    if _p == "LUNCH":
        if _run:
            SEGMENTS.append(_run)
        _run = []
    else:
        _run.append(_i)
if _run:
    SEGMENTS.append(_run)
MAX_BLOCK_LEN = max(len(s) for s in SEGMENTS)

# ---- LANGUAGE / ENGLISH DAY WINDOWS -------------------------
# Language (Tamil) and English must NOT all sit in the same part of the
# day. For every class, HALF the day-orders put both of them in the
# first 3 hours (I, II, III) and the other half put both of them in the
# 4th and 5th hours (IV, V).
#
# Which half of the week gets the morning window is alternated class by
# class (see _class_opts_for below): if every class used the very same
# 3 morning days, a mam who takes Language for 4 different classes would
# need 4 different periods inside the same 3-period morning window on the
# same day, which is impossible. Alternating means roughly half the
# classes are in the morning window and half in the afternoon window on
# any given day, so the same mam always has enough free periods.
LANG_MORNING_PERIODS = frozenset(SEGMENTS[0])                     # hours I, II, III
LANG_AFTERNOON_PERIODS = frozenset(SEGMENTS[-1] if len(SEGMENTS) > 1 else SEGMENTS[0])  # hours IV, V


def lang_allowed_periods(day_index, morning_first):
    """Which periods Language / English may use on this day-order, for a
    class whose week starts with the morning window (`morning_first`) or
    with the afternoon window."""
    first_half = day_index < (len(DAYS) // 2)
    use_morning = first_half if morning_first else (not first_half)
    return LANG_MORNING_PERIODS if use_morning else LANG_AFTERNOON_PERIODS


def _class_opts_for(class_keys):
    """Per-class placement options for ONE generation group:
      - lang_morning_first: alternated class by class (see above),
      - lab_soft: True for classes in a SOFT_LAB_SHIFTS shift, whose lab
        hours are placed without the hard lab-room cap.
    """
    opts = {}
    for i, k in enumerate(class_keys):
        opts[k] = {
            "lang_morning_first": (i % 2 == 0),
            "lab_soft": key_shift(k) in SOFT_LAB_SHIFTS,
        }
    return opts


def _soft_session(class_opts, cname, s):
    """True when this one lab session is placed WITHOUT the hard lab-room cap:
    every Shift 2 B lab, plus any Shift 2 A lab that found no free lab room even
    after the 6-hour 3+3 -> 2+2+2 split (it then stays one continuous block and
    is shown as "(No Lab)" for the hours without a room)."""
    return bool(_opt(class_opts, cname, "lab_soft", False) or s.get("soft_lab"))


def _opt(class_opts, cname, field, default):
    if not class_opts:
        return default
    return class_opts.get(cname, {}).get(field, default)

BG = "#f5f0e8"
HEADER_BG = "#1e3a5f"
TABLE_HDR = "#6b8f5e"
ROW_EVEN = "#eef5fb"
ROW_ODD = "#ffffff"
BTN_OK = "#1e3a5f"
BTN_GEN = "#1e3a5f"
LAB_CLR = "#f5d4a0"
# Used ONLY in the single-Faculty Timetable view (_render_faculty_single):
# every Lab Hour cell, for EVERY faculty, shows this one same dark color
# (instead of the per-class pastel color), so lab periods stand out
# clearly no matter which faculty's timetable is being viewed.
FACULTY_LAB_DARK_CLR = "#1b2a4a"   # dark blue
THEORY_CLR = "#dbe7f0"   # fallback color used when a session has no faculty assigned
FREE_CLR = "#d9f2d9"     # color used for "FREE" cells in the faculty timetable

# Fixed distinct pastel color per CLASS, used only in the combined Faculty
# Timetable view so each class is visually separated no matter which
# faculty is being viewed.
CLASS_COLORS = {
    "UG 1st Year": "#f6c6c6",
    "UG 2nd Year": "#c6e6f6",
    "UG 3rd Year": "#d6f6c6",
    "PG 1st Year": "#f6e3c6",
    "PG 2nd Year": "#e0c6f6",
}

# ============================================================
# FACULTY -> COLOR (different hue per faculty, all light/pastel)
# ============================================================


def generate_faculty_shades(faculty_list, hue_shift=0.0, light=0.83, sat=0.50):
    """Give every distinct faculty their own LIGHT pastel color, but with a
    DIFFERENT hue per faculty (not all one blue family). Lightness and
    saturation are kept the same for everyone so every color stays light
    and easy on the eyes, while the hue spacing (golden-ratio step) keeps
    consecutive faculty visually distinct from one another.

    `hue_shift` rotates the whole palette by a fixed amount. This lets us
    generate a SECOND palette for the same faculty list (e.g. one for
    THEORY sessions, another for LAB sessions) that is still light/pastel
    but visually distinct from the first palette, so a faculty's theory
    paper and their lab no longer end up looking like the same color."""
    colors = {}
    n = len(faculty_list)
    if n == 0:
        return colors

    golden_ratio_conjugate = 0.618033988749895
    start_hue = 0.05          # skip pure red so it doesn't look like a warning color

    for i, fac in enumerate(faculty_list):
        hue = (start_hue + hue_shift + i * golden_ratio_conjugate) % 1.0
        r, g, b = colorsys.hls_to_rgb(hue, light, sat)
        colors[fac] = '#%02x%02x%02x' % (int(r * 255), int(g * 255), int(b * 255))
    return colors


# ============================================================
# GENETIC ALGORITHM CORE  (pure functions, no Tk dependency)
# ============================================================
# All hard-rule logic from the original version is kept exactly as it
# was. The only additions are:
#   1) every function now takes an explicit `class_names` list instead of
#      reading the old global CLASS_NAMES constant, so it can be run once
#      per SHIFT (each shift is generated completely independently, since
#      two shifts never occupy the same real clock time);
#   2) a new hard rule -> at most LAB_ROOMS (2) classes within the SAME
#      shift may be doing a lab at the same (day, period), because only 2
#      physical lab rooms exist.

# ---------------------------------------------------------------------
# FACULTY CONTINUOUS-HOURS RULE (HARD, never relaxed)
# ---------------------------------------------------------------------
# A faculty may teach at most MAX_FACULTY_RUN (3) hours back-to-back on one
# day. After 3 hours there must be one free hour before the next class, so
# 4 hours in a row is never allowed. The lunch break is NOT counted as a
# free hour: hours I, II, III + IV (or II, III, IV + V) are "4 in a row" on
# the printed timetable even though lunch sits between III and IV.
MAX_FACULTY_RUN = 3
_TEACHING_SEQ = [p for p in range(len(PERIODS)) if p != LUNCH_IDX]
FACULTY_RUN_WINDOWS = [tuple(_TEACHING_SEQ[i:i + MAX_FACULTY_RUN + 1])
                       for i in range(len(_TEACHING_SEQ) - MAX_FACULTY_RUN)]


def _is_run_faculty(name):
    """Real teachers only - the \"-\" placeholder is not a person."""
    n = (name or "").strip()
    return bool(n) and n != "-"


def _faculty_run_violations(busy):
    """Number of 4-hours-in-a-row windows fully inside `busy` (a set of
    period indices one faculty is teaching on one day)."""
    return sum(1 for w in FACULTY_RUN_WINDOWS if all(p in busy for p in w))


def faculty_run_violations_in_grids(grids):
    """[(faculty, day_index, window), ...] for every faculty-day in the
    finished `grids` ({class_key: grid}) that has 4 hours in a row. Used as
    the final safety check after a timetable is generated."""
    busy = {}
    for _k, grid in grids.items():
        if grid is None:
            continue
        for d in range(len(DAYS)):
            for p in _TEACHING_SEQ:
                slot = grid[d][p]
                if slot is not None and _is_run_faculty(slot.get("faculty")):
                    busy.setdefault((slot["faculty"], d), set()).add(p)
    out = []
    for (fac, d), ps in busy.items():
        for w in FACULTY_RUN_WINDOWS:
            if all(p in ps for p in w):
                out.append((fac, d, w))
    return out


DAY_PATTERNS = {
    # 1-hour theory periods: any single non-lunch period
    1: [(p,) for p in range(len(PERIODS)) if p != LUNCH_IDX],
    # 2-hour blocks: either two consecutive morning periods, or the two
    # afternoon periods
    2: [(0, 1), (1, 2), (4, 5)],
    # 3-hour blocks: three legal options -
    #   (0, 1, 2) -> the whole morning run, truly back-to-back, no break.
    #   (1, 2, 4) -> hours II, III, IV - periods II and III, then a lunch
    #                break, then IV.
    #   (2, 4, 5) -> hours III, IV, V - period III, then a lunch break,
    #                then IV and V. This one (like (1, 2, 4)) DOES have
    #                the lunch break sitting in the middle (by design -
    #                it's fine for a lab to pause for lunch and continue
    #                afterward), but it still counts as ONE continuous
    #                3-hour lab session for that class/day, same as the
    #                morning option.
    # Having 3 valid patterns instead of 1 raises the weekly capacity for
    # 3-hour labs to 6 days x 2 rooms x 3 patterns = 36 slots (instead of
    # 12), which is the main fix for the lab-room shortage that was
    # leaving the odd class's lab unable to find a slot at all.
    3: [(0, 1, 2), (1, 2, 4), (2, 4, 5)],
}


# ---- SHIFT 1 ONLY: fixed Tamil / English hours + strictly continuous labs ----
# (Shift 2 A / Shift 2 B are NOT touched by anything in this block.)
#
# Period index -> hour:  0 = I, 1 = II, 2 = III, (3 = LUNCH), 4 = IV, 5 = V
# Day index    -> Day Order I..VI  (0..5)
#
# For these two classes the college has already fixed WHICH hour Language
# (Tamil) and English fall in on every Day Order, so the GA does not choose
# them - they are pinned. Everything else (labs, theory, faculty rules,
# lab-room cap ...) is still generated by the GA around these fixed hours.
# Each list has 6 entries = Day Order I, II, III, IV, V, VI.
FIXED_LANG_ENGLISH = {
    ("Shift 1", "UG 1st Year"): {
        "tamil":   [0, 1, 4, 1, 4, 5],
        "english": [1, 2, 5, 0, 2, 4],
    },
    ("Shift 1", "UG 2nd Year"): {
        "tamil":   [4, 5, 0, 5, 0, 1],
        "english": [5, 0, 1, 4, 5, 0],
    },
}

# Any other single course that is also fixed to one (Day Order, hour):
# name keyword -> (day index, period index). Day V = 4, hour IV = period 4.
FIXED_OTHER_COURSES = {
    ("Shift 1", "UG 2nd Year"): {
        "environmental": (4, 4),   # Environmental Studies (EVS): Day V, hour IV
    },
}

# Shifts whose lab blocks must always be ONE truly continuous block:
#   3-hour lab -> hours I-II-III back-to-back (no lunch break in the middle)
#   2-hour lab -> two back-to-back hours (I-II, II-III or IV-V)
# and a lab block is never broken into smaller pieces for these shifts.
STRICT_CONTINUOUS_LAB_SHIFTS = {"Shift 1"}
STRICT_LAB_PATTERNS = {3: [(0, 1, 2)]}


def _pin_language_english(shift, cname, sessions):
    """Stamps the fixed (day, hour) onto the Language(Tamil) and English
    sessions of a class that has an entry in FIXED_LANG_ENGLISH. Each of
    those sessions is a 1-hour block, one per Day Order, so the n-th
    Language session goes to Day Order n, and likewise for English."""
    for s in sessions:
        for kw, (fd, fp) in FIXED_OTHER_COURSES.get((shift, cname), {}).items():
            if (not s.get("is_lab") and s["length"] == 1
                    and (kw in s["name"].strip().lower()
                         or s["name"].strip().lower() == "evs")):
                s["fixed"] = (fd, (fp,))
    fixed = FIXED_LANG_ENGLISH.get((shift, cname))
    if not fixed:
        return
    counters = {"tamil": 0, "english": 0}
    for s in sessions:
        if s.get("is_lab") or s["length"] != 1 or not is_hard_one_per_day(s["name"]):
            continue
        kind = "english" if "english" in s["name"].strip().lower() else "tamil"
        i = counters[kind]
        if i >= len(DAYS):
            continue
        counters[kind] += 1
        s["fixed"] = (i, (fixed[kind][i],))


def split_lab_hours(hours, max_len=MAX_BLOCK_LEN, prefer_two_hour_blocks=False):
    """Split a lab's total weekly hours into separate blocks, each block
    no longer than max_len periods (so it never has to cross lunch),
    and each block ends up on a DIFFERENT day.

    `prefer_two_hour_blocks=True` (used ONLY for Shift 2) lets a lab whose
    hours would otherwise become multiple 3-hour blocks (e.g. 6 -> [3,3])
    split into all 2-hour blocks instead (6 -> [2,2,2]). The 3-hour block
    can use either of the 2 patterns for a 3-hour block - (0,1,2) or
    (2,4,5), see DAY_PATTERNS - so with only LAB_ROOMS (2)
    physical rooms there are just 6 days x 2 rooms = 12 such slots for the
    WHOLE college (both shifts combined). Splitting Shift 2's 6-hour labs
    into 2-hour blocks instead frees up the 2-hour patterns - (0,1), (1,2),
    (4,5) - which have 3x the slots (6 days x 2 rooms x 3 patterns = 36),
    easing the shortage without touching Shift 1 at all.

    Shift 1 NEVER uses this flag - its 6-hour labs always stay [3,3], no
    other option, exactly as before. The LAB_ROOMS=2 hard cap (never more
    than 2 classes in a lab at the same real time, across both shifts) is
    unchanged and still enforced everywhere."""
    hours = max(2, hours)
    if prefer_two_hour_blocks and hours % 2 == 0:
        return [2] * (hours // 2)
    blocks = []
    remaining = hours
    while remaining > 0:
        blk = min(max_len, remaining)
        if remaining - blk == 1 and blk > 2:
            blk -= 1
        blocks.append(blk)
        remaining -= blk
    return blocks


def split_theory_hours(hours, always_one_hour=False):
    """Split a THEORY course's total weekly hours into per-day blocks:

    - `always_one_hour=True` (used for Language / English) -> EVERY hour
      always stays its own separate 1-hour block, on its own day, no
      matter how many total hours/week it has (2 hours -> [1, 1] split
      across 2 different days, 1 hour -> [1] on its own). It must NEVER
      get a 2-hour continuous block.
    - otherwise, hours <= 2 -> every hour stays its own separate 1-hour
      block (each lands on a different day), exactly like before.
    - otherwise, hours > 2  -> ONE 2-hour continuous block (same day,
      back-to-back periods) plus the remaining hours as separate 1-hour
      blocks, each landing on its own different day.

    e.g. (normal theory) 6 hours/week -> [2, 1, 1, 1, 1]  (one day gets a
    2-hr continuous session, the other 4 hours each get their own day.)
    e.g. (normal theory) 3 hours/week -> [2, 1]
    e.g. (normal theory) 2 hours/week -> [1, 1]
    e.g. (normal theory) 1 hour/week  -> [1]
    e.g. (Language/English) 6 hours/week -> [1, 1, 1, 1, 1, 1]
    e.g. (Language/English) 2 hours/week -> [1, 1]
    e.g. (Language/English) 1 hour/week  -> [1]
    """
    hours = max(1, hours)
    if always_one_hour or hours <= 2:
        return [1] * hours
    return [2] + [1] * (hours - 2)


def build_sessions(course_list, shift=None):
    """course_list: list of dicts {name, faculty, hours, is_lab}
    `shift`: "Shift 1" or "Shift 2" - only Shift 2 is allowed to split a
    6-hour (or other even-hour) lab into 2-hour blocks (2,2,2) instead of
    forcing 3-hour blocks (3,3). Shift 1 is untouched - its 6-hour labs
    always stay [3,3], exactly as before.
    Returns list of session dicts: {course_idx, name, faculty, is_lab, length}"""
    sessions = []
    # Every shift now starts from the SAME lab split as Shift 1:
    #   6 hrs -> 3 + 3,   4 hrs -> 2 + 2,   3 or 2 hrs -> one continuous block.
    # Shift 2 A's 6-hour labs are broken into 2 + 2 + 2 ONLY when the 3 + 3
    # really cannot be fitted (see _apply_fallback_split).
    prefer_two = False
    strict_lab = shift in STRICT_CONTINUOUS_LAB_SHIFTS
    for idx, c in enumerate(course_list):
        if c["hours"] <= 0:
            # 0 hrs/week means this course does NOT belong on the
            # classroom day/period grid at all (e.g. "Internship", which
            # happens outside normal class hours). Skip it completely so
            # it never occupies a slot and never shows up in the
            # "could not be scheduled" warning.
            continue
        if c["is_lab"]:
            # .NET Lab must stay 3 + 3 (not 2+2+2) in every shift
            two = prefer_two and c["name"].strip().lower() != ".net lab"
            for length in split_lab_hours(c["hours"], prefer_two_hour_blocks=two):
                sessions.append({"course_idx": idx, "name": c["name"], "faculty": c["faculty"],
                                  "is_lab": True, "length": length,
                                  **({"strict": True} if strict_lab else {})})
        else:
            hours = max(1, min(c["hours"], len(DAYS)))
            # Language / English must NEVER get a 2-hour continuous
            # block - always split into separate 1-hour-per-day blocks,
            # regardless of how many total hours/week it has.
            force_one_hour = is_hard_one_per_day(c["name"])
            for length in split_theory_hours(hours, always_one_hour=force_one_hour):
                sessions.append({"course_idx": idx, "name": c["name"], "faculty": c["faculty"],
                                  "is_lab": False, "length": length})
    return sessions


def _attempt_place(s, occupied_set, course_days_dict, faculty_occ_set, lab_occ_dict, lab_occ_baseline=None, rng=None,
                    lang_morning_first=True, lab_soft=False):
    """Try to find a legal (day, periods) for ONE session under the HARD
    rules (never relaxed):
    1) no overlap within its own class (occupied_set),
    2) the assigned faculty is never double-booked (faculty_occ_set,
       shared across every class IN THE SAME SHIFT),
    3) a course in HARD_ONE_PER_DAY (Language / English) never appears
       twice on the same day,
    4) if this session is a LAB, at most LAB_ROOMS classes (within the
       same shift) may be doing a lab at that same (day, period) - only
       LAB_ROOMS physical lab rooms exist (lab_occ_dict). `lab_occ_baseline`
       (optional) adds in how many of those same LAB_ROOMS are ALREADY
       taken up by a DIFFERENT shift at that (day, period) - since there
       are only LAB_ROOMS physical lab rooms in total for the whole
       college, shared by every shift, not just this one.

    `periods` is an explicit tuple of period-indices for that day (e.g.
    (0,1,2) for a full morning lab, or (2,4,5) for the III/IV/V pattern
    which intentionally pauses for lunch in the middle). Most patterns in
    DAY_PATTERNS are a truly continuous, unbroken run of periods; the one
    exception is the (2,4,5) 3-hour pattern, which is allowed to have the
    lunch break sitting in the middle by design.

    The only thing ever relaxed (and only for courses NOT in
    HARD_ONE_PER_DAY) is a course repeating on the same day. The faculty
    rule and the lab-room rule are NEVER relaxed.

    Returns (day, periods) if a legal slot was found, else None.
    """
    # Fixed hour (Shift 1 Tamil / English): there is only one legal place.
    fx = s.get("fixed")
    if fx:
        fd, fperiods = fx
        if any((fd, p) in occupied_set for p in fperiods):
            return None
        return fx

    special = is_hard_one_per_day(s["name"])
    patterns = DAY_PATTERNS.get(s["length"], [])
    if s.get("strict") and s["is_lab"]:
        patterns = STRICT_LAB_PATTERNS.get(s["length"], patterns)
    all_combos = [(d, periods) for d in range(len(DAYS)) for periods in patterns]
    (rng or random).shuffle(all_combos)

    # Rule 5) Language / English only in that class's window for the day
    # (first 3 hours on half the day-orders, hours IV & V on the other
    # half) - see lang_allowed_periods().
    if special:
        combos = [(d, periods) for d, periods in all_combos
                  if all(p in lang_allowed_periods(d, lang_morning_first) for p in periods)]
    else:
        combos = all_combos

    def faculty_free(d, periods):
        if not s["faculty"]:
            return True
        if not all((s["faculty"], d, p) not in faculty_occ_set for p in periods):
            return False
        # HARD: never 4 teaching hours in a row for this faculty on day d
        if _is_run_faculty(s["faculty"]):
            busy = {p for p in _TEACHING_SEQ if (s["faculty"], d, p) in faculty_occ_set}
            busy.update(periods)
            if _faculty_run_violations(busy):
                return False
        return True

    def lab_free(d, periods):
        if not s["is_lab"] or lab_soft:
            return True
        for p in periods:
            used = lab_occ_dict.get((d, p), 0)
            if lab_occ_baseline:
                used += lab_occ_baseline.get((d, p), 0)
            if used >= LAB_ROOMS:
                return False
        return True

    def _try(combo_list, same_day_rule=True):
        for d, periods in combo_list:
            cells = [(d, p) for p in periods]
            if any(c in occupied_set for c in cells):
                continue
            if same_day_rule and d in course_days_dict.get(s["course_idx"], set()):
                continue
            if not faculty_free(d, periods):
                continue
            if not lab_free(d, periods):
                continue
            return d, periods
        return None

    # pass 1: cell free + same-day rule + faculty free + lab-room free (all hard)
    result = _try(combos)
    if result is not None:
        return result

    # pass 2: relax same-day rule ONLY for non-special courses; faculty
    # rule and lab-room rule stay hard, always.
    if not special:
        return _try(combos, same_day_rule=False)

    # pass 3 (Language / English only): the day-window rule could not be
    # satisfied at all for this session - rather than leave the hour off
    # the timetable completely, allow any period. The same-day rule, the
    # faculty rule and the lab-room rule are still never relaxed.
    return _try(all_combos)


def _commit(assignment, cname, si, s, d, periods, occupied, course_days, faculty_occ, lab_occ, lab_soft=False):
    for p in periods:
        occupied[cname].add((d, p))
    course_days[cname].setdefault(s["course_idx"], set()).add(d)
    if s["faculty"]:
        for p in periods:
            faculty_occ.add((s["faculty"], d, p))
    if s["is_lab"] and not lab_soft:
        # A soft-lab class (Shift 2 B) never reserves one of the physical
        # lab rooms during placement - the rooms are handed out to it
        # afterwards, only from whatever is still free (see _mark_lab_rooms).
        for p in periods:
            lab_occ[(d, p)] = lab_occ.get((d, p), 0) + 1
    assignment[cname][si] = (d, periods)


def random_init_individual(all_sessions, class_names, max_attempts=8, lab_occ_baseline=None, rng=None, class_opts=None):
    """Build one full individual (every class in `class_names`, i.e. one
    shift) together, sharing a single faculty_occ set (no faculty double
    booking) and a single lab_occ counter (no more than LAB_ROOMS classes
    in a lab at the same day/period), both scoped to this one shift.
    `lab_occ_baseline` (optional) additionally reserves however many of
    those LAB_ROOMS are already used up by ANOTHER shift at that same
    (day, period), since the physical lab rooms are shared college-wide.

    KEY FIX: sessions are placed LONGEST-FIRST (3-hour / 2-hour lab blocks
    before 1-hour theory periods). Labs need a full free segment, so if
    short theory sessions grab slots first at random, big lab blocks can
    run out of room and end up unplaced. Placing the hardest-to-fit
    sessions first, while the most slots are still free, fixes that.

    A few random restarts are tried, keeping whichever attempt leaves the
    fewest sessions unplaced (ideally zero)."""
    best_assignment = None
    best_unplaced_count = None

    for _attempt in range(max_attempts):
        global_items = []
        for cname in class_names:
            for i, s in enumerate(all_sessions[cname]):
                global_items.append((cname, i, s))
        (rng or random).shuffle(global_items)
        # fixed-hour sessions (Shift 1 Tamil / English) go in first, then
        # longest blocks first
        global_items.sort(key=lambda x: (0 if x[2].get("fixed") else 1, -x[2]["length"]))

        assignment = {cname: [None] * len(all_sessions[cname]) for cname in class_names}
        occupied = {cname: set() for cname in class_names}
        course_days = {cname: {} for cname in class_names}
        faculty_occ = set()
        lab_occ = {}

        for cname, si, s in global_items:
            soft = _soft_session(class_opts, cname, s)
            result = _attempt_place(s, occupied[cname], course_days[cname], faculty_occ, lab_occ,
                                     lab_occ_baseline, rng=rng,
                                     lang_morning_first=_opt(class_opts, cname, "lang_morning_first", True),
                                     lab_soft=soft)
            if result is not None:
                d, periods = result
                _commit(assignment, cname, si, s, d, periods, occupied, course_days, faculty_occ, lab_occ,
                        lab_soft=soft)

        unplaced_count = sum(1 for cn in class_names for a in assignment[cn] if a is None)
        if best_unplaced_count is None or unplaced_count < best_unplaced_count:
            best_assignment = assignment
            best_unplaced_count = unplaced_count
        if unplaced_count == 0:
            break

    return best_assignment


def _continuous_run_penalty(run, period_slot):
    """Part of the mandatory-break rule: `run` is one maximal list of
    back-to-back period indices a single faculty is teaching on one day
    (no LUNCH or free period inside it). If that run is 3+ periods long
    and is NOT one single continuous lab block, it means the faculty is
    teaching straight through without the required 1-hour break -
    penalize the excess length."""
    if len(run) <= 2:
        return 0
    slot_ids = {id(period_slot[p]) for p in run}
    first_slot = period_slot[run[0]]
    is_one_lab_block = (len(slot_ids) == 1 and first_slot["is_lab"])
    if is_one_lab_block:
        return 0
    return 800 * (len(run) - 2)


# A mam taking ONE paper for 2 continuous hours (a 2-hour THEORY block) is
# NOT compulsory. It is only kept when splitting it into two 1-hour classes
# on different days cannot lower the penalty - see
# soften_continuous_theory() further below. Every 2-hour theory block adds
# this small penalty, which is what the split is measured against.
# Set THEORY_TWO_HOUR_OPTIONAL = False to go back to the old behaviour.
THEORY_TWO_HOUR_OPTIONAL = True
CONTINUOUS_THEORY_BLOCK_PENALTY = 300


# ---------------------------------------------------------------------
# MORNING / AFTERNOON PREFERENCE (soft rule)
# ---------------------------------------------------------------------
# - Ordinary theory papers should sit in the MORNING (hours I-III); the
#   afternoon (hours IV-V, after lunch) is used as little as possible.
# - The short 1-2 hour papers listed below are the ones that go in the
#   AFTERNOON instead, so they fill the hours the big papers leave.
# - Labs and Language / English keep their own rules and are not touched here.
# To add / remove a short paper, edit the list - match is on whole words,
# ignoring capital letters ("Value Education", "EVS", "UGC" ...).
AFTERNOON_PAPERS = ["UGC", "Value Education", "VE", "EVS", "Environmental Studies", "Biometrics"]
_AFTERNOON_PAPERS_RE = re.compile(
    r"\b(" + "|".join(re.escape(n.lower()) for n in AFTERNOON_PAPERS) + r")\b", re.I)
AFTERNOON_THEORY_PENALTY = 80        # per hour a normal theory paper falls after lunch
AFTERNOON_PAPER_MORNING_PENALTY = 80  # per hour a short paper falls before lunch


def prefers_afternoon(name):
    return bool(_AFTERNOON_PAPERS_RE.search(name or ""))


def evaluate(individual, all_sessions, class_names, lab_occ_baseline=None, class_opts=None):
    """Lower is better. 0 == perfect timetable (and nothing left unplaced)."""
    penalty = 0
    grids = {}
    unplaced = {}
    for cname in class_names:
        sessions = all_sessions[cname]
        assignment = individual[cname]
        grid = [[None] * len(PERIODS) for _ in DAYS]
        course_day_count = {}
        missing = []
        for s, slot in zip(sessions, assignment):
            if slot is None:
                # never scheduled (kept this way rather than breaking a
                # hard rule) - heavily penalized so the GA keeps trying
                # to find an arrangement that fits everything in.
                penalty += 5000
                missing.append(s)
                continue
            d, periods = slot
            for p in periods:
                if grid[d][p] is not None:
                    penalty += 1000  # double-booked within the same class
                grid[d][p] = s
            key = (s["course_idx"], d)
            course_day_count[key] = course_day_count.get(key, 0) + 1
        for _key, count in course_day_count.items():
            if count > 1:
                # A course (e.g. a theory paper split as one 2-hour block
                # + separate 1-hour days) landing MORE THAN ONCE on the
                # SAME day is almost always wrong - it means the same
                # faculty/subject shows up twice in one day's order
                # instead of being spread across different days. Weighted
                # as heavily as the other "should basically never happen"
                # soft rules so the GA fights hard to avoid it.
                penalty += 1500 * (count - 1)
        grids[cname] = grid
        if missing:
            unplaced[cname] = missing

    # ------------------------------------------------------------------
    # Same-day rule for THEORY papers: on any one day, a class may have
    # at most ONE paper occupying a 2-hour-or-longer continuous block.
    # Two DIFFERENT theory papers both landing a 2-hour continuous block
    # on the same day is not allowed, even though each one individually
    # is a legal block.
    # ------------------------------------------------------------------
    for cname in class_names:
        grid = grids[cname]
        for d in range(len(DAYS)):
            seen_blocks = set()
            long_block_count = 0
            p = 0
            while p < len(PERIODS):
                if p == LUNCH_IDX:
                    p += 1
                    continue
                slot = grid[d][p]
                if slot is None or slot["is_lab"]:
                    p += 1
                    continue
                span = 1
                while (p + span < len(PERIODS) and p + span != LUNCH_IDX
                       and grid[d][p + span] is slot):
                    span += 1
                if span >= 2 and id(slot) not in seen_blocks:
                    seen_blocks.add(id(slot))
                    long_block_count += 1
                    if THEORY_TWO_HOUR_OPTIONAL:
                        penalty += CONTINUOUS_THEORY_BLOCK_PENALTY
                p += span
            if long_block_count > 1:
                penalty += 4000 * (long_block_count - 1)

    # ------------------------------------------------------------------
    # Language / English day-window rule: on half the day-orders both of
    # them belong in the first 3 hours, on the other half in hours IV & V
    # (see lang_allowed_periods). Placement already enforces this, and
    # only ever drops it when there is genuinely no legal slot left in
    # the right window - this penalty is what makes the GA prefer the
    # arrangements where it did not have to drop it.
    # ------------------------------------------------------------------
    for cname in class_names:
        grid = grids[cname]
        morning_first = _opt(class_opts, cname, "lang_morning_first", True)
        for d in range(len(DAYS)):
            allowed = lang_allowed_periods(d, morning_first)
            for p in range(len(PERIODS)):
                if p == LUNCH_IDX:
                    continue
                slot = grid[d][p]
                if slot is None or not is_hard_one_per_day(slot["name"]):
                    continue
                if slot.get("fixed"):
                    continue
                if p not in allowed:
                    penalty += 400

    # ------------------------------------------------------------------
    # Morning / afternoon preference (see AFTERNOON_PAPERS above): normal
    # theory papers go in the morning, the short 1-2 hour papers after lunch.
    # ------------------------------------------------------------------
    for cname in class_names:
        grid = grids[cname]
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                if p == LUNCH_IDX:
                    continue
                slot = grid[d][p]
                if slot is None or slot["is_lab"] or slot.get("fixed"):
                    continue
                if is_hard_one_per_day(slot["name"]):
                    continue                    # Language / English: own window rule
                afternoon = p in LANG_AFTERNOON_PERIODS
                if prefers_afternoon(slot["name"]):
                    if not afternoon:
                        penalty += AFTERNOON_PAPER_MORNING_PENALTY
                elif afternoon:
                    penalty += AFTERNOON_THEORY_PENALTY

    # ------------------------------------------------------------------
    # Faculty daily-workload soft rule: for EVERY faculty, on EVERY day
    # (across all classes in this shift, since one faculty can teach more
    # than one class):
    #   - a faculty never teaches THEORY continuously for more than 2
    #     hours without a break (structurally guaranteed already, since
    #     every theory session is built at most 2 periods long - see
    #     split_theory_hours), but their TOTAL theory hours that day
    #     (possibly across more than one paper) must not exceed 3,
    #   - a faculty's total LAB hours that day must not exceed 3 (one lab
    #     block, since a lab block is already at most 3 periods long),
    #   - if a faculty already has a lab that day, they may take at most
    #     ONE additional theory class that same day (any number of hours,
    #     still capped at 3 total),
    #   - at least ONE free (non-teaching, non-lunch) period that day.
    # This is enforced as a (heavily weighted) PENALTY rather than a hard
    # placement rule, so the GA is pushed toward - but never blocked from
    # finding - a timetable that satisfies it, exactly like every other
    # soft rule in this function.
    faculty_day = {}
    for cname in class_names:
        grid = grids[cname]
        for d in range(len(DAYS)):
            seen_ids_today = set()
            for p in range(len(PERIODS)):
                if p == LUNCH_IDX:
                    continue
                slot = grid[d][p]
                if slot is None or not slot["faculty"]:
                    continue
                info = faculty_day.setdefault((slot["faculty"], d),
                                               {"lab_hours": 0, "theory_hours": 0,
                                                "theory_sessions": 0, "periods": set(),
                                                "period_slot": {}})
                info["periods"].add(p)
                info["period_slot"][p] = slot
                sid = id(slot)
                if sid not in seen_ids_today:
                    seen_ids_today.add(sid)
                    if slot["is_lab"]:
                        info["lab_hours"] += slot["length"]
                    else:
                        info["theory_hours"] += slot["length"]
                        info["theory_sessions"] += 1

    TEACHING_PERIODS_PER_DAY = len(PERIODS) - 1  # everything except LUNCH
    for (_fac, _d), info in faculty_day.items():
        theory_hours = info["theory_hours"]
        lab_hours = info["lab_hours"]
        theory_sessions = info["theory_sessions"]
        periods_used = len(info["periods"])

        # On a day with NO lab, a faculty's total theory workload should
        # not exceed 2 hours. On a day WITH a lab, they may additionally
        # take at most one extra theory class, with total theory still
        # capped at 3 hours that day (the lab itself is capped separately
        # below at 3 hours).
        theory_cap = 3 if lab_hours > 0 else 2
        if theory_hours > theory_cap:
            penalty += 900 * (theory_hours - theory_cap)
        if lab_hours > 3:
            penalty += 900 * (lab_hours - 3)
        if lab_hours > 0 and theory_sessions > 1:
            penalty += 900 * (theory_sessions - 1)

        free_periods = TEACHING_PERIODS_PER_DAY - periods_used
        if free_periods < 1:
            penalty += 1000 * (1 - free_periods)

        # Mandatory-break rule: a faculty must never teach 3+ periods in
        # a row without at least a 1-hour gap, UNLESS that whole
        # back-to-back run is a single continuous LAB block (which is
        # allowed to run up to 3 periods long by design). Two hours of
        # theory must always be followed by a break before the next
        # class, never straight into a 3rd (or more) period.
        # HARD rule (see FACULTY_RUN_WINDOWS): 4 hours in a row is never OK.
        if _is_run_faculty(_fac):
            penalty += 6000 * _faculty_run_violations(info["periods"])

        ps = sorted(info["periods"])
        run = []
        for p in ps:
            if run and p == run[-1] + 1:
                run.append(p)
            else:
                penalty += _continuous_run_penalty(run, info["period_slot"])
                run = [p]
        penalty += _continuous_run_penalty(run, info["period_slot"])

    # Shift 1 only: a faculty double-booking must never survive in the final
    # timetable (crossover can mix two parents and recreate one), so it is
    # weighted far above every soft rule. Shift 2 keeps its old weight.
    clash_weight = 6000

    # All shifts: one faculty must not take ONE class only in the
    # afternoon (hours IV & V) on every day. If a faculty has 2 or more
    # separate sessions with the same class during the week, at least one
    # of them must fall in the morning (hours I-III).
    if True:
        for cname in class_names:
            grid = grids[cname]
            pair = {}
            for d in range(len(DAYS)):
                for p in range(len(PERIODS)):
                    if p == LUNCH_IDX:
                        continue
                    slot = grid[d][p]
                    if slot is None:
                        continue
                    fac = (slot["faculty"] or "").strip()
                    if not fac or fac == "-":
                        continue
                    info = pair.setdefault(fac, {"sessions": set(), "morning": False})
                    info["sessions"].add(id(slot))
                    if p in LANG_MORNING_PERIODS:
                        info["morning"] = True
            for _fac, info in pair.items():
                if len(info["sessions"]) >= 2 and not info["morning"]:
                    penalty += 3000

    # Faculty-double-booking safety net. With the hard rule now enforced at
    # every placement step this should never actually fire, but it is kept
    # as a defensive check in case of any future code changes.
    for d in range(len(DAYS)):
        for p in range(len(PERIODS)):
            if p == LUNCH_IDX:
                continue
            fac_count = {}
            lab_count = 0
            soft_lab_count = 0
            for cname in class_names:
                slot = grids[cname][d][p]
                if slot and slot["faculty"]:
                    fac_count[slot["faculty"]] = fac_count.get(slot["faculty"], 0) + 1
                if slot and slot["is_lab"]:
                    if _soft_session(class_opts, cname, slot):
                        soft_lab_count += 1
                    else:
                        lab_count += 1
            for _fac, count in fac_count.items():
                if count > 1:
                    penalty += clash_weight * (count - 1)
            # Lab-room safety net: more than LAB_ROOMS classes in a lab at
            # the same time inside this shift - PLUS however many of those
            # same rooms another shift is already using at that same
            # (day, period) - should never happen either. This is only
            # ever reachable via crossover mixing two parents' per-class
            # assignments (the placement functions themselves already
            # enforce this as a hard rule), so it is weighted as heavily
            # as an unplaced session to make sure the GA always prefers
            # ANY individual that respects the single shared lab's real
            # capacity over one that doesn't.
            combined_lab_count = lab_count + (lab_occ_baseline.get((d, p), 0) if lab_occ_baseline else 0)
            if combined_lab_count > LAB_ROOMS:
                penalty += 5000 * (combined_lab_count - LAB_ROOMS)

            # Soft-lab classes (Shift 2 B): their lab hours are ALLOWED to
            # land on an hour where no lab room is left - that hour is then
            # simply taken in their own classroom - but they should still
            # PREFER the hours where the lab is genuinely free. A light
            # penalty (nothing like the hard 5000 above) is what pushes the
            # GA to fill the free lab hours first without ever blocking a
            # placement.
            if soft_lab_count:
                overflow = max(0, combined_lab_count + soft_lab_count - LAB_ROOMS)
                penalty += 250 * overflow
    return penalty, grids, unplaced


def tournament(scored, k=4, rng=None):
    sample = (rng or random).sample(scored, min(k, len(scored)))
    sample.sort(key=lambda x: x[0])
    return sample[0][1]


def crossover(p1, p2, class_names, rng=None):
    child = {}
    for cname in class_names:
        child[cname] = copy.deepcopy(p1[cname] if (rng or random).random() < 0.5 else p2[cname])
    return child


def mutate(ind, all_sessions, class_names, rate=0.2, lab_occ_baseline=None, rng=None, class_opts=None):
    r = rng or random
    order = list(class_names)
    r.shuffle(order)
    for cname in order:
        if r.random() >= rate:
            continue
        sessions = all_sessions[cname]
        assignment = ind[cname]
        if not sessions:
            continue
        movable = [i for i, x in enumerate(sessions) if not x.get("fixed")]
        if not movable:
            continue
        k = r.randint(1, max(1, len(movable) // 3))
        idxs = list(r.sample(movable, min(k, len(movable))))
        # KEY FIX: re-place the longest (hardest-to-fit, e.g. lab blocks)
        # sessions first, so they get first pick of the freed-up slots.
        idxs.sort(key=lambda i: -sessions[i]["length"])
        idxs_set = set(idxs)

        # global faculty occupancy + lab-room occupancy from every class
        # IN THIS SHIFT, EXCLUDING the sessions we are about to re-place,
        # so we can legally re-place them without clashing with any other
        # class's faculty or over-filling the 2 shared lab rooms.
        faculty_occ = set()
        lab_occ = {}
        for cn in class_names:
            secs = all_sessions[cn]
            asg = ind[cn]
            for i, s in enumerate(secs):
                if cn == cname and i in idxs_set:
                    continue
                slot = asg[i]
                if slot is None:
                    continue
                d, periods = slot
                if s["faculty"]:
                    for p in periods:
                        faculty_occ.add((s["faculty"], d, p))
                if s["is_lab"] and not _soft_session(class_opts, cn, s):
                    for p in periods:
                        lab_occ[(d, p)] = lab_occ.get((d, p), 0) + 1

        occupied = set()
        course_days = {}
        for i, s in enumerate(sessions):
            if i in idxs_set:
                continue
            slot = assignment[i]
            if slot is None:
                continue
            d, periods = slot
            for p in periods:
                occupied.add((d, p))
            course_days.setdefault(s["course_idx"], set()).add(d)

        for i in idxs:
            s = sessions[i]
            soft_here = _soft_session(class_opts, cname, s)
            result = _attempt_place(s, occupied, course_days, faculty_occ, lab_occ, lab_occ_baseline, rng=r,
                                     lang_morning_first=_opt(class_opts, cname, "lang_morning_first", True),
                                     lab_soft=soft_here)
            if result is not None:
                d, periods = result
                for p in periods:
                    occupied.add((d, p))
                course_days.setdefault(s["course_idx"], set()).add(d)
                if s["faculty"]:
                    for p in periods:
                        faculty_occ.add((s["faculty"], d, p))
                if s["is_lab"] and not soft_here:
                    for p in periods:
                        lab_occ[(d, p)] = lab_occ.get((d, p), 0) + 1
                assignment[i] = (d, periods)
            else:
                # No further relaxation - leave unplaced rather than break
                # a hard rule (faculty double-booking, lab-room overflow,
                # or Language/English twice in a day).
                assignment[i] = None

        ind[cname] = assignment


def run_ga(all_sessions, class_names, generations=250, pop_size=60, progress_cb=None, lab_occ_baseline=None, rng=None,
            class_opts=None):
    """Runs the GA for ONE shift (`class_names` = that shift's classes)
    and returns (best_individual, best_grids, best_score, best_unplaced).
    `lab_occ_baseline` (optional): a {(day, period): count} dict of how
    many of the LAB_ROOMS physical lab rooms are already committed to a
    DIFFERENT shift at that (day, period) - so this shift's own labs
    never push the COMBINED total (this shift + the other shift) past
    LAB_ROOMS at the same real (day, period).
    `rng` (optional): a `random.Random(seed)` instance to draw all
    randomness from. ALWAYS pass this explicitly from a caller that has
    seeded it - see the big comment above `_run_shift_generation` for
    why: falling back to the global `random` module is only a safety
    net for direct/manual calls, never for the web app's own code
    paths, since the global module is shared (and therefore unsafe)
    across concurrent requests."""
    r = rng or random
    population = [random_init_individual(all_sessions, class_names, lab_occ_baseline=lab_occ_baseline, rng=r,
                                        class_opts=class_opts)
                  for _ in range(pop_size)]

    best_ind, best_grids, best_score, best_unplaced = None, None, None, {}
    for gen in range(generations):
        scored = []
        for ind in population:
            score, grids, unplaced = evaluate(ind, all_sessions, class_names, lab_occ_baseline, class_opts=class_opts)
            scored.append((score, ind, grids, unplaced))
        scored.sort(key=lambda x: x[0])

        if best_score is None or scored[0][0] < best_score:
            best_score = scored[0][0]
            best_ind = copy.deepcopy(scored[0][1])
            best_grids = scored[0][2]
            best_unplaced = scored[0][3]

        if progress_cb and gen % 10 == 0:
            progress_cb(gen, generations, best_score)

        if best_score == 0:
            break

        elite_n = max(2, pop_size // 4)
        elite = [copy.deepcopy(s[1]) for s in scored[:elite_n]]
        new_pop = elite
        pool = [(s[0], s[1]) for s in scored]
        while len(new_pop) < pop_size:
            p1 = tournament(pool, rng=r)
            p2 = tournament(pool, rng=r)
            child = crossover(p1, p2, class_names, rng=r)
            mutate(child, all_sessions, class_names, lab_occ_baseline=lab_occ_baseline, rng=r, class_opts=class_opts)
            new_pop.append(child)
        population = new_pop

    return best_ind, best_grids, best_score, best_unplaced


def _unplaced_count(unplaced):
    return sum(len(v) for v in (unplaced or {}).values())


def _is_better(new_unplaced, new_score, old_unplaced, old_score):
    """Which of two GA results to keep. Getting every session ONTO the
    timetable always wins - a run that leaves nothing unplaced is better
    than a lower-scoring run that drops a class's lab, even though the
    score itself is what the GA optimises."""
    new_n, old_n = _unplaced_count(new_unplaced), _unplaced_count(old_unplaced)
    if new_n != old_n:
        return new_n < old_n
    return new_score < old_score


def _rescue_unplaced(best_grids, class_keys, best_unplaced, class_opts, rng):
    """LAST RESORT, only for sessions the GA could not fit anywhere even
    after every retry and every lab-block split above - previously those
    papers just went MISSING from the timetable and showed up in the
    "Could not be fully scheduled" warning instead.

    The only rule dropped here is the physical lab-room cap: the hour is
    written onto the class's timetable (taken in their own classroom) and
    tagged so that _mark_lab_rooms only gives it a lab room if one really
    is still free, exactly like a Shift 2 B lab hour. Every other hard
    rule - the class's own free cells, no faculty double-booking, and
    Language / English never twice in a day - is still fully respected.

    Returns the sessions that are STILL unplaced (normally none)."""
    occupied = {}
    course_days = {}
    faculty_occ = set()
    for k in class_keys:
        occupied[k] = set()
        course_days[k] = {}
        grid = best_grids.get(k)
        if grid is None:
            continue
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                if p == LUNCH_IDX:
                    continue
                slot = grid[d][p]
                if slot is None:
                    continue
                occupied[k].add((d, p))
                course_days[k].setdefault(slot["course_idx"], set()).add(d)
                if slot["faculty"]:
                    faculty_occ.add((slot["faculty"], d, p))

    def _write(k, session, placement, rescued=True):
        d, periods = placement
        if rescued:
            session["rescued"] = True
        grid = best_grids[k]
        for p in periods:
            grid[d][p] = session
            occupied[k].add((d, p))
            if session["faculty"]:
                faculty_occ.add((session["faculty"], d, p))
        course_days[k].setdefault(session["course_idx"], set()).add(d)

    def _course_days_without(k2, blocker):
        """Which days a course still meets on in class k2, ignoring the
        one session we are about to move."""
        grid = best_grids[k2]
        days = set()
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                if p == LUNCH_IDX:
                    continue
                slot = grid[d][p]
                if slot is not None and slot is not blocker and slot["course_idx"] == blocker["course_idx"]:
                    days.add(d)
        return days

    def _displace_then_place(k, piece):
        """The class has a free hour but the mam is teaching ANOTHER class
        of the same shift at exactly that hour. Try to move that one other
        session somewhere else it legally fits; if (and only if) that
        works, both sessions get a slot and nothing is left off the
        timetable. No hard rule is broken either way."""
        if not piece["faculty"]:
            return False
        grid_k = best_grids[k]
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                if p == LUNCH_IDX or grid_k[d][p] is not None:
                    continue
                if (piece["faculty"], d, p) not in faculty_occ:
                    continue
                for k2 in class_keys:
                    if k2 == k or best_grids.get(k2) is None:
                        continue
                    grid2 = best_grids[k2]
                    blocker = grid2[d][p]
                    if blocker is None or blocker.get("faculty") != piece["faculty"]:
                        continue
                    cells = [(dd, pp) for dd in range(len(DAYS)) for pp in range(len(PERIODS))
                             if pp != LUNCH_IDX and grid2[dd][pp] is blocker]
                    occ2 = occupied[k2] - set(cells)
                    fac2 = faculty_occ - {(blocker["faculty"], dd, pp) for dd, pp in cells}
                    cd2 = {ci: set(ds) for ci, ds in course_days[k2].items()}
                    cd2[blocker["course_idx"]] = _course_days_without(k2, blocker)
                    moved = _attempt_place(
                        blocker, occ2, cd2, fac2, {}, None, rng=rng,
                        lang_morning_first=_opt(class_opts, k2, "lang_morning_first", True),
                        lab_soft=True)
                    if moved is None or moved[0] == d and p in moved[1]:
                        continue
                    for dd, pp in cells:
                        grid2[dd][pp] = None
                        occupied[k2].discard((dd, pp))
                        faculty_occ.discard((blocker["faculty"], dd, pp))
                    course_days[k2][blocker["course_idx"]] = cd2[blocker["course_idx"]]
                    _write(k2, blocker, moved, rescued=False)
                    _write(k, piece, (d, (p,)))
                    return True
        return False

    still = {}
    for k in class_keys:
        grid = best_grids.get(k)
        for s in (best_unplaced or {}).get(k, []):
            if grid is None:
                still.setdefault(k, []).append(s)
                continue
            # Try the block whole first; if the class has no free run of
            # that size left, put it in as separate 1-hour pieces rather
            # than leave the paper off the timetable.
            pieces = [s]
            if s["length"] > 1:
                whole = _attempt_place(
                    s, occupied[k], course_days[k], faculty_occ, {}, None, rng=rng,
                    lang_morning_first=_opt(class_opts, k, "lang_morning_first", True),
                    lab_soft=True)
                if whole is None:
                    pieces = [dict(s, length=1) for _ in range(s["length"])]
                else:
                    _write(k, s, whole)
                    continue

            for piece in pieces:
                result = _attempt_place(
                    piece, occupied[k], course_days[k], faculty_occ, {}, None, rng=rng,
                    lang_morning_first=_opt(class_opts, k, "lang_morning_first", True),
                    lab_soft=True)
                if result is None:
                    if not _displace_then_place(k, piece):
                        still.setdefault(k, []).append(piece)
                else:
                    _write(k, piece, result)
    return still


def _apply_fallback_split(all_sessions, class_keys, unplaced, all_courses=None):
    """The ONLY lab split allowed when a lab could not be fitted:

        a 6-hour lab that could not be placed as 3 + 3 becomes 2 + 2 + 2.

    It applies to Shift 2 A (the hard-lab shift after Shift 1). Shift 1's
    labs are never split, Shift 2 B never fails on lab space (it simply shows
    "(No Lab)"), and 2-hour / 3-hour / 4-hour labs are never broken into
    smaller pieces - a Shift 2 A lab that still has no room is flagged
    `soft_lab`: it stays one continuous block and is marked "(No Lab)" for the
    hours without a lab room.

    Rebuilds `all_sessions` IN PLACE. Returns True if anything changed
    (worth another GA run), else False."""
    changed = False
    for key in class_keys:
        if key_shift(key) in SOFT_LAB_SHIFTS:
            continue
        missing = unplaced.get(key) or []
        done = set()
        for s in missing:
            if not s.get("is_lab") or s.get("strict") or s.get("fixed"):
                continue
            ci = s["course_idx"]
            if ci in done:
                continue
            sessions = all_sessions[key]
            course_blocks = [x for x in sessions if x.get("is_lab") and x["course_idx"] == ci]
            hours = None
            if all_courses and key in all_courses and ci < len(all_courses[key]):
                hours = all_courses[key][ci]["hours"]
            if not (s["length"] == 3 and hours == 6
                    and sorted(x["length"] for x in course_blocks) == [3, 3]
                    and not any(x.get("fixed") for x in course_blocks)):
                # No lab room left and no further split allowed: the block
                # stays ONE continuous block, placed in the class's own room;
                # the hours without a lab room are shown as "(No Lab)".
                if not s.get("soft_lab"):
                    s["soft_lab"] = True
                    changed = True
                continue
            first = next(i for i, x in enumerate(sessions) if x["course_idx"] == ci and x.get("is_lab"))
            template = course_blocks[0]
            sessions[:] = [x for x in sessions if not (x.get("is_lab") and x["course_idx"] == ci)]
            sessions[first:first] = [
                {"course_idx": ci, "name": template["name"], "faculty": template["faculty"],
                 "is_lab": True, "length": 2}
                for _ in range(3)
            ]
            done.add(ci)
            changed = True
    return changed


# ============================================================
# WEB-FACING HELPERS (new — not in the original Tkinter app)
# These build on the pure engine functions above to turn
# "shift + department + term" into a ready-to-render timetable,
# without needing the Tkinter CourseTable UI to hand-pick courses.
# ============================================================

_FACULTY_CANON = {}


def _build_faculty_canon():
    """One person written in several ways in courses.csv ("Dr. N. Sujatha" /
    "Dr.N.Sujatha", "Ms. G. Sudha" / "Dr.. G. Sudha" ...) is ONE faculty.
    Without this the generator saw them as different people, so it could
    double-book them or give them 4 hours in a row. The spelling used in
    faculty.csv wins; the screen already shows short names, so nothing
    visible changes."""
    canon = {}
    for f in FACULTIES:
        canon.setdefault(short_faculty_name(f), f)
    try:
        with open(_data_path("courses.csv"), newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                f = (row.get("Faculty") or "").strip()
                if f:
                    canon.setdefault(short_faculty_name(f), f)
    except OSError:
        pass
    _FACULTY_CANON.clear()
    _FACULTY_CANON.update(canon)


def _canon_faculty(name):
    n = (name or "").strip()
    if not n:
        return n
    if not _FACULTY_CANON:
        _build_faculty_canon()
    return _FACULTY_CANON.get(short_faculty_name(n), n)


def default_course_list_for(shift, dept, cname, term):
    """Course list ({name, faculty, hours, is_lab}) for one class, taken
    from courses.csv presets. Falls back to DEFAULT_COURSES (no faculty
    assigned) if courses.csv has nothing for this shift/dept/class/term,
    so the app still produces a demo timetable on first run."""
    year_key = CLASS_TO_YEARKEY.get(cname, cname)
    sem_map = SEM_ODD if term == "ODD" else SEM_EVEN
    sem = sem_map.get(year_key)

    # Every courses.csv row is its own course, so one paper given to two
    # mams (two rows, same name, own hours) is scheduled as two entries.
    rows = COURSE_ROWS.get(shift, {}).get(dept, {}).get(year_key, {}).get(sem, [])
    if rows:
        return [
            {
                "name": r["name"],
                "faculty": _canon_faculty(r["faculty"]),
                "hours": r["hours"],
                "is_lab": "lab" in r["name"].lower(),
            }
            for r in rows
        ]

    names = COURSE_PRESETS.get(shift, {}).get(dept, {}).get(year_key, {}).get(sem, [])
    hours_map = COURSE_HOURS.get(shift, {}).get(dept, {}).get(year_key, {}).get(sem, {})
    faculty_map = COURSE_FACULTY.get(shift, {}).get(dept, {}).get(year_key, {}).get(sem, {})

    if not names:
        names = DEFAULT_COURSES
        hours_map, faculty_map = {}, {}

    return [
        {
            "name": name,
            "faculty": _canon_faculty(faculty_map.get(name, "")),
            "hours": hours_map.get(name, default_hours_for(name)),
            "is_lab": "lab" in name.lower(),
        }
        for name in names
    ]


def _build_group_sessions(group_shifts, dept, term):
    """Shared course/session-building step for ONE generation group (one
    shift, or the Shift 2 A + Shift 2 B pair that has to be generated
    together - see SHIFT_GROUPS). No GA run yet. Returns (class_keys,
    all_courses, all_sessions, course_colors, lab_colors, seed)."""
    class_keys = []
    all_courses = {}
    for shift in group_shifts:
        for cname in SHIFT_CLASS_LIST.get(shift, []):
            k = ckey(shift, cname)
            class_keys.append(k)
            all_courses[k] = default_course_list_for(shift, dept, cname, term)

    used_faculty = set()
    for courses in all_courses.values():
        for c in courses:
            if c["faculty"]:
                used_faculty.add(c["faculty"])
    ordered = [f for f in FACULTIES if f in used_faculty] + [f for f in used_faculty if f not in FACULTIES]
    course_colors = generate_faculty_shades(ordered, hue_shift=0.0, light=0.86, sat=0.45)
    lab_colors = generate_faculty_shades(ordered, hue_shift=0.5, light=0.80, sat=0.55)

    all_sessions = {k: build_sessions(all_courses[k], shift=key_shift(k)) for k in class_keys}
    for k in class_keys:
        _pin_language_english(key_shift(k), key_class(k), all_sessions[k])

    parts = []
    for k in class_keys:
        for c in all_courses[k]:
            parts.append(f"{k}|{c['name']}|{c['faculty']}|{c['hours']}|{c['is_lab']}")
    signature = "\n".join(sorted(parts))
    seed = int(hashlib.md5(signature.encode("utf-8")).hexdigest(), 16) % (2 ** 32)

    return class_keys, all_courses, all_sessions, course_colors, lab_colors, seed


def _mark_lab_rooms(best_grids, class_keys, lab_occ_baseline=None):
    """Decides which lab sessions actually get one of the LAB_ROOMS
    physical lab rooms, and tags every lab session with
    slot["in_lab_room"] = True / False.

    Shift 1 and Shift 2 A were already placed under the hard lab-room
    cap, so their lab sessions always get a room (in_lab_room = True).
    Shift 2 B was placed WITHOUT that cap, so its lab sessions are given
    whatever room capacity is still left over, block by block: a block
    only counts as "in the lab" if a room is free for EVERY hour of that
    block. Whatever is left over is still a lab hour on the Master /
    Student / Faculty timetables (taken in their own classroom), it just
    never appears on the Lab Timetable."""
    usage = dict(lab_occ_baseline or {})

    hard_blocks = []
    soft_blocks = []
    seen = {}
    for k in class_keys:
        grid = best_grids.get(k)
        if grid is None:
            continue
        shift_soft = key_shift(k) in SOFT_LAB_SHIFTS
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                if p == LUNCH_IDX:
                    continue
                slot = grid[d][p]
                if slot is None or not slot.get("is_lab"):
                    continue
                entry = seen.get(id(slot))
                if entry is None:
                    soft = shift_soft or bool(slot.get("rescued")) or bool(slot.get("soft_lab"))
                    entry = {"key": k, "slot": slot, "cells": [], "soft": soft}
                    seen[id(slot)] = entry
                    (soft_blocks if soft else hard_blocks).append(entry)
                entry["cells"].append((d, p))

    for entry in hard_blocks:
        entry["slot"]["in_lab_room"] = True
        entry["slot"]["no_lab_cells"] = set()
        for cell in entry["cells"]:
            usage[cell] = usage.get(cell, 0) + 1

    # Priority for the leftover lab room: Shift 1 first, then Shift 2 A, then
    # Shift 2 B last. The order is deterministic, so the same generated
    # schedule always hands the leftover room to the same blocks.
    def _prio(e):
        sh = key_shift(e["key"])
        return (SHIFT_LABELS.index(sh) if sh in SHIFT_LABELS else len(SHIFT_LABELS),
                min(e["cells"]), e["key"], e["slot"]["name"])

    soft_blocks.sort(key=_prio)
    for entry in soft_blocks:
        # Hour by hour: even ONE free lab hour is given to this class. Hours
        # where no lab room is left stay a lab paper in the class timetable
        # but are tagged "(No Lab)" and left off the Lab Timetable.
        no_room = set()
        for cell in sorted(entry["cells"]):
            if usage.get(cell, 0) < LAB_ROOMS:
                usage[cell] = usage.get(cell, 0) + 1
            else:
                no_room.add(cell)
        entry["slot"]["no_lab_cells"] = no_room
        entry["slot"]["in_lab_room"] = not no_room


# =====================================================================
# LAB ADJUSTMENTS (applied AFTER the GA has produced its timetable)
# =====================================================================
# These are the college's own manual corrections to the generated Lab
# timetable. They are applied on top of the finished GA result, so every
# other cell of the timetable stays exactly as the GA produced it - only
# the blocks named below are touched (plus, where a target slot is
# already taken, the one or two sessions that have to step aside; those
# are re-seated in the nearest legal free slot, preferably the very slot
# that was just vacated).
#
# Day index: 0..5 = Day Order I..VI.   Period index: 0,1,2 = hours I-III,
# 3 = LUNCH, 4,5 = hours IV-V.
#
# Edit the table below to change/remove an adjustment; to switch the whole
# thing off set LAB_ADJUSTMENTS_ENABLED = False.
LAB_ADJUSTMENTS_ENABLED = True

LAB_ADJUSTMENTS = {
    ("Shift 1", "EVEN"): [
        # 1) II MSc  - the Day II block of "Data Analytics & Latex Lab"
        #              becomes a THEORY class.
        {"op": "to_theory", "class": "PG 2nd Year", "course": "Data Analytics & Latex Lab",
         "day": 1, "fallback_periods": (4, 5)},
        # 2) I MSc   - the Day V block of "Advanced Java Lab" becomes THEORY.
        {"op": "to_theory", "class": "PG 1st Year", "course": "Advanced Java Lab",
         "day": 4, "fallback_periods": (0, 1, 2)},
        # 3) I MSc   - the OTHER (Day VI) lab block moves to Day II, hours I-III.
        {"op": "move", "class": "PG 1st Year", "course": "Advanced Java Lab",
         "prefer_from_day": 5, "to_day": 1, "to_periods": (0, 1, 2)},
        # 4) I MSc   - "VB.NET Lab" (was Day III) -> Day VI, hours IV & V.
        {"op": "move", "class": "PG 1st Year", "course": "VB.NET Lab",
         "prefer_from_day": 2, "to_day": 5, "to_periods": (4, 5)},
    ],
}

# Morning / afternoon rule (Shift 1, Even): when one faculty takes ONE class
# for 5 hours in the lab (3 + 2), the 3 hours sit in the morning (hours
# I-III) and the 2 hours sit AFTER the lunch break (hours IV-V) - never all
# in the morning, never all in the afternoon.
LAB_FIVE_HOUR_SPLIT_SHIFTS = {("Shift 1", "EVEN")}


def _norm_name(x):
    return (x or "").strip().lower()


def _blocks_in_grid(grid):
    """{id(slot): (slot, [(d, p), ...])} for every distinct block in a grid."""
    out = {}
    for d in range(len(DAYS)):
        for p in range(len(PERIODS)):
            slot = grid[d][p]
            if slot is None:
                continue
            ent = out.get(id(slot))
            if ent is None:
                ent = (slot, [])
                out[id(slot)] = ent
            ent[1].append((d, p))
    return out


def _legal_patterns(slot, shift):
    pats = DAY_PATTERNS.get(slot["length"], [(p,) for p in range(len(PERIODS)) if p != LUNCH_IDX])
    if slot.get("is_lab") and shift in STRICT_CONTINUOUS_LAB_SHIFTS:
        pats = STRICT_LAB_PATTERNS.get(slot["length"], pats)
    return pats


def _is_long_theory(slot):
    return (not slot.get("is_lab")) and slot["length"] >= 2


class _Adjuster:
    """Moves whole blocks around inside the finished grids of ONE
    generation group while keeping the hard rules: no class overlap, no
    faculty double-booking, lab-room cap, Language/English window, and
    at most one 2-hour-plus THEORY block per class per day."""

    def __init__(self, grids, class_keys, shift):
        self.grids = grids
        self.keys = [k for k in class_keys if grids.get(k) is not None]
        self.shift = shift
        self.opts = _class_opts_for(class_keys)
        self.notes = []
        self.protected = set()   # ids of blocks already put in their final place

    # ---- helpers -------------------------------------------------
    def _remove(self, key, slot):
        g = self.grids[key]
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                if g[d][p] is slot:
                    g[d][p] = None

    def _put(self, key, slot, d, periods):
        g = self.grids[key]
        for p in periods:
            g[d][p] = slot

    def _faculty_busy(self, faculty, d, p, ignore_ids):
        if not faculty:
            return False
        for k in self.keys:
            s = self.grids[k][d][p]
            if s is not None and id(s) not in ignore_ids and s.get("faculty") == faculty:
                return True
        return False

    def _lab_usage(self, d, p, ignore_ids):
        n = 0
        for k in self.keys:
            if key_shift(k) in SOFT_LAB_SHIFTS:
                continue
            s = self.grids[k][d][p]
            if s is not None and s.get("is_lab") and id(s) not in ignore_ids:
                n += 1
        return n

    def _course_on_day(self, key, slot, d, ignore_ids):
        g = self.grids[key]
        for p in range(len(PERIODS)):
            s = g[d][p]
            if (s is not None and s is not slot and id(s) not in ignore_ids
                    and s["course_idx"] == slot["course_idx"]):
                return True
        return False

    def _long_theory_on_day(self, key, d, ignore_ids, besides=None):
        g = self.grids[key]
        seen = set()
        for p in range(len(PERIODS)):
            s = g[d][p]
            if (s is not None and s is not besides and id(s) not in ignore_ids
                    and id(s) not in seen and _is_long_theory(s)):
                seen.add(id(s))
        return len(seen)

    def _fits(self, key, slot, d, periods, ignore_ids, check_same_day=True):
        g = self.grids[key]
        for p in periods:
            cur = g[d][p]
            if cur is not None and cur is not slot and id(cur) not in ignore_ids:
                return False
            if self._faculty_busy(slot.get("faculty"), d, p, ignore_ids | {id(slot)}):
                return False
            if slot.get("is_lab") and key_shift(key) not in SOFT_LAB_SHIFTS:
                if self._lab_usage(d, p, ignore_ids | {id(slot)}) >= LAB_ROOMS:
                    return False
        if check_same_day and self._course_on_day(key, slot, d, ignore_ids):
            return False
        if is_hard_one_per_day(slot["name"]) and not slot.get("is_lab"):
            allowed = lang_allowed_periods(d, self.opts.get(key, {}).get("lang_morning_first", True))
            if not all(p in allowed for p in periods):
                return False
        if _is_long_theory(slot) and self._long_theory_on_day(key, d, ignore_ids, besides=slot):
            return False
        return True

    # ---- re-seat a block that had to step aside --------------------
    def _reseat(self, key, slot, prefer_cells, depth=1):
        """Find a new legal home for `slot` (already removed from the grid).
        Preferred: windows made only of `prefer_cells` (the slots that were
        just vacated). Otherwise any legal window; then a one-step swap with
        a single other block of the same class; as a last resort a theory
        block is broken into 1-hour pieces."""
        pats = _legal_patterns(slot, self.shift)
        cands = [(d, per) for d in range(len(DAYS)) for per in pats]
        cands.sort(key=lambda c: (0 if all((c[0], p) in prefer_cells for p in c[1]) else 1, c[0], c[1]))
        for check_same_day in (True, False):
            for d, per in cands:
                if self._fits(key, slot, d, per, set(), check_same_day=check_same_day):
                    self._put(key, slot, d, per)
                    return True
        if depth > 0 and not slot.get("fixed"):
            g = self.grids[key]
            for d, per in cands:
                blockers = {}
                for p in per:
                    b = g[d][p]
                    if b is not None:
                        blockers[id(b)] = b
                if len(blockers) != 1:
                    continue
                b = list(blockers.values())[0]
                if b is slot or b.get("fixed") or id(b) in self.protected or b["length"] != slot["length"]:
                    continue
                cells_b = [(dd, pp) for dd in range(len(DAYS)) for pp in range(len(PERIODS)) if g[dd][pp] is b]
                self._remove(key, b)
                if self._fits(key, slot, d, per, set(), check_same_day=False):
                    self._put(key, slot, d, per)
                    if self._reseat(key, b, set(cells_b), depth=depth - 1):
                        return True
                    self._remove(key, slot)
                for (dd, pp) in cells_b:
                    g[dd][pp] = b
        if (not slot.get("is_lab")) and slot["length"] > 1 and not slot.get("fixed"):
            pieces = [dict(slot, length=1) for _ in range(slot["length"])]
            ok_all = True
            placed = []
            for pc in pieces:
                done = False
                one = [(d, (p,)) for d in range(len(DAYS)) for p in range(len(PERIODS)) if p != LUNCH_IDX]
                one.sort(key=lambda c: (0 if (c[0], c[1][0]) in prefer_cells else 1, c[0], c[1]))
                for check_same_day in (True, False):
                    for d, per in one:
                        if self._fits(key, pc, d, per, set(), check_same_day=check_same_day):
                            self._put(key, pc, d, per)
                            placed.append(pc)
                            done = True
                            break
                    if done:
                        break
                if not done:
                    ok_all = False
                    break
            if ok_all:
                return True
            for pc in placed:
                self._remove(key, pc)
        return False

    # ---- the one primitive everything else is built from -----------
    def move(self, key, slot, d, periods, as_theory=False):
        """Put `slot` at (d, periods) in class `key`. Anything standing in the
        way (same class, same faculty elsewhere, lab-room overflow, a second
        long theory block that day) is moved out and re-seated nearby."""
        g = self.grids[key]
        old_cells = {(dd, pp) for dd in range(len(DAYS)) for pp in range(len(PERIODS)) if g[dd][pp] is slot}
        snap = {k: [row[:] for row in self.grids[k]] for k in self.keys}
        was_lab = slot.get("is_lab")
        n_notes = len(self.notes)
        if as_theory:
            slot["is_lab"] = False
            slot["converted_to_theory"] = True
            slot.pop("in_lab_room", None)
        self._remove(key, slot)

        evict = []   # (class key, slot)
        def add_evict(k, s):
            if s is slot or any(e[1] is s for e in evict):
                return
            evict.append((k, s))

        tgt = [(d, p) for p in periods]
        # same class
        for (dd, p) in tgt:
            s = g[dd][p]
            if s is not None:
                add_evict(key, s)
        # same faculty in another class at those hours
        for (dd, p) in tgt:
            for k in self.keys:
                if k == key:
                    continue
                s = self.grids[k][dd][p]
                if s is not None and slot.get("faculty") and s.get("faculty") == slot["faculty"]:
                    add_evict(k, s)
        # lab-room overflow
        if slot.get("is_lab") and key_shift(key) not in SOFT_LAB_SHIFTS:
            ev_ids = {id(e[1]) for e in evict}
            for (dd, p) in tgt:
                while self._lab_usage(dd, p, ev_ids) >= LAB_ROOMS:
                    victim = None
                    for k in self.keys:
                        s = self.grids[k][dd][p]
                        if (s is not None and s.get("is_lab") and k != key and id(s) not in ev_ids
                                and not s.get("fixed") and id(s) not in self.protected
                                and key_shift(k) not in SOFT_LAB_SHIFTS):
                            victim = (k, s)
                            break
                    if victim is None:
                        break
                    add_evict(*victim)
                    ev_ids.add(id(victim[1]))
        # a second long THEORY block on the same day
        if _is_long_theory(slot) or (as_theory and slot["length"] >= 2):
            for p in range(len(PERIODS)):
                s = g[d][p]
                if s is not None and s is not slot and _is_long_theory(s):
                    add_evict(key, s)

        blocked = [e for e in evict if e[1].get("fixed") or id(e[1]) in self.protected]
        if blocked:
            # a pinned (fixed) session is in the way - never move those
            for k, s in blocked:
                self.notes.append(f"{key_class(key)}: '{slot['name']}' could not go to Day {DAYS[d]} - '{s['name']}' is already fixed there")
            # put everything back exactly as it was
            for kk in self.keys:
                self.grids[kk][:] = snap[kk]
            slot["is_lab"] = was_lab
            if was_lab:
                slot.pop("converted_to_theory", None)
            return False

        evicted_cells = set()
        for k, s in evict:
            for dd in range(len(DAYS)):
                for pp in range(len(PERIODS)):
                    if self.grids[k][dd][pp] is s:
                        evicted_cells.add((dd, pp))
            self._remove(k, s)

        self._put(key, slot, d, periods)
        self.protected.add(id(slot))     # nothing re-seated below may push it out again
        prefer = set(old_cells) | evicted_cells
        evict.sort(key=lambda e: -e[1]["length"])
        for k, s in evict:
            if not self._reseat(k, s, prefer):
                # never lose a class hour: undo this whole change instead
                for kk in self.keys:
                    self.grids[kk][:] = snap[kk]
                slot["is_lab"] = was_lab
                if was_lab:
                    slot.pop("converted_to_theory", None)
                self.protected.discard(id(slot))
                del self.notes[n_notes:]
                self.notes.append(f"{key_class(key)}: change for '{slot['name']}' skipped - "
                                  f"'{s['name']}' ({key_class(k)}) had no free legal slot to move into")
                return False
        return True

    def blocks_of(self, key, course):
        out = []
        for _id, (slot, cells) in _blocks_in_grid(self.grids[key]).items():
            if _norm_name(slot["name"]) == _norm_name(course):
                out.append((slot, sorted(cells)))
        out.sort(key=lambda b: b[1][0])
        return out


def apply_lab_adjustments(best_grids, class_keys, shift, term):
    """Applies LAB_ADJUSTMENTS for (shift, term) in place. Returns a list of
    human-readable notes (empty when everything was applied cleanly)."""
    rules = LAB_ADJUSTMENTS.get((shift, term)) if LAB_ADJUSTMENTS_ENABLED else None
    five = (shift, term) in LAB_FIVE_HOUR_SPLIT_SHIFTS and LAB_ADJUSTMENTS_ENABLED
    if not rules and not five:
        return []
    adj = _Adjuster(best_grids, class_keys, shift)

    def key_for(cname):
        for k in adj.keys:
            if key_shift(k) == shift and key_class(k) == cname:
                return k
        return None

    for rule in (rules or []):
        key = key_for(rule["class"])
        if key is None:
            continue
        blocks = adj.blocks_of(key, rule["course"])
        # a lab pinned by LAB_TIMETABLE_FIXED never moves
        blocks = [b for b in blocks if not b[0].get("fixed")]
        if not blocks:
            continue
        if rule["op"] == "to_theory":
            # the block already on that day; otherwise the closest fit
            on_day = [b for b in blocks if b[1][0][0] == rule["day"] and b[0].get("is_lab")]
            if on_day:
                slot = on_day[0][0]
                cells = on_day[0][1]
                adj.move(key, slot, rule["day"], tuple(p for _d, p in cells), as_theory=True)
            else:
                labs = [b for b in blocks if b[0].get("is_lab")]
                if not labs:
                    continue
                fb = tuple(rule["fallback_periods"])
                same_len = [b for b in labs if b[0]["length"] == len(fb)]
                slot = (same_len or labs)[0][0]
                per = fb if slot["length"] == len(fb) else tuple(_legal_patterns(slot, shift)[0])
                adj.move(key, slot, rule["day"], per, as_theory=True)
        elif rule["op"] == "move":
            labs = [b for b in blocks if b[0].get("is_lab")]
            if not labs:
                continue
            tgt_day, tgt_per = rule["to_day"], tuple(rule["to_periods"])
            # already there? nothing to do
            if any(b[1] == [(tgt_day, p) for p in tgt_per] for b in labs):
                continue
            pref = [b for b in labs if b[1][0][0] == rule["prefer_from_day"]]
            usable = [b for b in labs if b[0]["length"] == len(tgt_per)]
            pick = (pref and [b for b in pref if b in usable]) or usable
            if not pick:
                continue
            adj.move(key, pick[0][0], tgt_day, tgt_per)

    if five:
        # 3 hours in the morning, 2 hours after the break - for every
        # (class, faculty, lab) that totals exactly 5 hours.
        for key in list(adj.keys):
            if key_shift(key) != shift:
                continue
            by_course = {}
            for _id, (slot, cells) in _blocks_in_grid(best_grids[key]).items():
                if slot.get("is_lab") or slot.get("converted_to_theory"):
                    by_course.setdefault(slot["course_idx"], []).append((slot, sorted(cells)))
            for _ci, blks in by_course.items():
                if sum(b[0]["length"] for b in blks) != 5:
                    continue
                lens = sorted(b[0]["length"] for b in blks)
                if lens != [2, 3]:
                    continue
                two = [b for b in blks if b[0]["length"] == 2][0]
                if all(p >= 4 for _d, p in two[1]):
                    continue                       # already after the break
                if any(b[0].get("fixed") for b in blks):
                    continue                       # pinned by LAB_TIMETABLE_FIXED
                # find another day where hours IV-V are free for it
                done = False
                for d in range(len(DAYS)):
                    if adj._fits(key, two[0], d, (4, 5), set()):
                        adj.move(key, two[0], d, (4, 5), as_theory=False)
                        done = True
                        break
                if not done:
                    adj.move(key, two[0], two[1][0][0], (4, 5), as_theory=False)
    return adj.notes


# Only 1 physical lab exists (shared by whichever classes are running),
# and Shift 1 and Shift 2 classes run at the SAME real clock times (two
# parallel batches), not one after another - so the (day, period) grid
# positions line up 1-to-1 between the two shifts. Shift 2's lab
# sessions must therefore be generated AFTER Shift 1's, so Shift 2 can
# see exactly which (day, period) slots of the shared lab Shift 1 has
# already used, and never push the COMBINED usage past LAB_ROOMS at the
# same (day, period). This cache avoids re-running Shift 1's GA every
# single time a Shift-2 view is requested for the same department/term
# (the GA is seeded deterministically from the course data, so re-runs
# for the same input always land on the same schedule anyway).
_SHIFT1_LAB_CACHE = {}

# How many times the whole generation pipeline is retried from a fresh
# starting point while any session is still left off the timetable.
MAX_GENERATION_ATTEMPTS = 4

# Finished generation runs, keyed by (group, department, term, shared_lab,
# GA settings, data-seed). See the comment in _run_shift_generation.
_GROUP_GEN_CACHE = {}
# (group, dept, term, seed) combos whose lab adjustments had to be built in as pins
_PIN_FALLBACK = {}

# The web page fires several of its API calls at the same moment (Master
# + Lab + the dropdown lists), and they all need the SAME generation run.
# Without this lock each of those requests would start its own full GA run
# in its own thread before any of them had finished and filled the cache -
# several times the work, on the same one server. With it, the first
# request generates and the others simply wait a moment and reuse it.
_GEN_LOCK = threading.RLock()


def _shift1_lab_occupancy(dept, term, generations, pop_size):
    """{(day, period): count} of the LAB_ROOMS lab rooms that Shift 1 really
    uses at each (day, period). It is read from Shift 1's FINAL timetable
    (the very same one the Master / Lab views show: fixed lab timetable,
    lab adjustments and rescued blocks all included), so whatever Shift 2 A
    and Shift 2 B are given is only ever the room that is left over - at any
    one (day, period) the two lab rooms are never used by more than two
    classes in total, across all shifts."""
    cache_key = (dept, term, generations, pop_size)
    cached = _SHIFT1_LAB_CACHE.get(cache_key)
    if cached is not None:
        return cached

    _cls, _courses, grids, _score, _unpl, _cc, _lc = _run_shift_generation_locked(
        "Shift 1", dept, term, generations, pop_size, True)

    lab_occ = {}
    for cname in SHIFT_CLASS_LIST["Shift 1"]:
        grid = grids.get(ckey("Shift 1", cname))
        if grid is None:
            continue
        seen = set()
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                slot = grid[d][p]
                if slot is not None and slot.get("is_lab") and slot.get("in_lab_room", True):
                    lab_occ[(d, p)] = lab_occ.get((d, p), 0) + 1
    _SHIFT1_LAB_CACHE[cache_key] = lab_occ
    return lab_occ


def _pin_lab_adjustments(sessions_by_class, shift, term, skip=None):
    """FALLBACK for apply_lab_adjustments: when moving the finished blocks
    around could not be done cleanly (e.g. a class is completely full and
    has nowhere to put the session that has to step aside), the very same
    LAB_ADJUSTMENTS are instead written into the sessions BEFORE the GA runs
    - converted blocks become theory sessions and every moved block gets a
    fixed (day, hours) - so the GA simply schedules everything else around
    them. Same end result for the requested labs, guaranteed."""
    rules = LAB_ADJUSTMENTS.get((shift, term)) if LAB_ADJUSTMENTS_ENABLED else None
    if not rules:
        return
    for rule in rules:
        if skip and (rule["class"], _norm_name(rule["course"])) in skip:
            continue
        key = ckey(shift, rule["class"])
        sess = sessions_by_class.get(key)
        if not sess:
            continue
        mine = [s for s in sess if _norm_name(s["name"]) == _norm_name(rule["course"])
                and s.get("is_lab") and not s.get("fixed")]
        if not mine:
            continue
        if rule["op"] == "to_theory":
            per = tuple(rule["fallback_periods"])
            same = [s for s in mine if s["length"] == len(per)]
            s = (same or mine)[0]
            if s["length"] != len(per):
                per = tuple(_legal_patterns(s, shift)[0])
            s["is_lab"] = False
            s["converted_to_theory"] = True
            s["fixed"] = (rule["day"], per)
        elif rule["op"] == "move":
            per = tuple(rule["to_periods"])
            same = [s for s in mine if s["length"] == len(per)]
            if same:
                same[0]["fixed"] = (rule["to_day"], per)


# =====================================================================
# FIXED LAB TIMETABLE  (positions of the labs never change)
# =====================================================================
# This is the college's approved Lab Timetable (Shift 1, EVEN term). Every
# lab block listed here is PINNED to exactly this (Day Order, hours) - the GA
# never moves it, and the LAB_ADJUSTMENTS / 5-hour-split rules above never
# touch it either. The faculty (mam) of each lab still comes from
# courses.csv, and everything else (theory, Tamil/English, faculty rules,
# lab-room cap ...) is generated by the GA around these fixed labs.
#
# Entry format:  (course name, day index, (period indices))
#   day index    : 0..5 = Day Order I..VI
#   period index : 0,1,2 = hours I-III, 3 = LUNCH, 4,5 = hours IV-V
# A course with 2 blocks (e.g. ".NET Lab") simply has 2 entries.
# To stop pinning, set LAB_TIMETABLE_FIXED_ENABLED = False.
LAB_TIMETABLE_FIXED_ENABLED = True

LAB_TIMETABLE_FIXED = {
    ("Shift 1", "EVEN"): {
        "UG 1st Year": [                                   # I BSc
            ("C Lab",                         0, (4, 5)),      # Day I   hours IV-V
            ("Web Design Lab",                1, (4, 5)),      # Day II  hours IV-V
            ("Data Structure Lab",            2, (0, 1, 2)),   # Day III hours I-III
        ],
        "UG 2nd Year": [                                   # II BSc
            ("Java Lab",                      0, (0, 1, 2)),   # Day I   hours I-III
            ("PHP Lab",                       2, (4, 5)),      # Day III hours IV-V
            ("WB Lab",                        5, (4, 5)),      # Day VI  hours IV-V
        ],
        "UG 3rd Year": [                                   # III BSc
            ("Image Processing using MATLAB", 0, (4, 5)),      # Day I   hours IV-V
            (".NET Lab",                      1, (0, 1, 2)),   # Day II  hours I-III
            (".NET Lab",                      4, (0, 1, 2)),   # Day V   hours I-III
        ],
        "PG 1st Year": [                                   # I MSc
            ("VB.NET Lab",                    2, (1, 2)),      # Day III hours II-III
            ("Advanced Java Lab",             4, (0, 1, 2)),   # Day V   hours I-III
            ("Advanced Java Lab",             5, (0, 1, 2)),   # Day VI  hours I-III
        ],
        "PG 2nd Year": [                                   # II MSc
            ("Data Analytics & Latex Lab",    1, (0, 1, 2)),   # Day II  hours I-III
            ("Data Analytics & Latex Lab",    5, (1, 2)),      # Day VI  hours II-III
        ],
    },
}


def _pin_lab_timetable(sessions_by_class, shift, term):
    """Stamps the fixed (day, hours) of LAB_TIMETABLE_FIXED onto the matching
    LAB sessions BEFORE the GA runs, so the GA schedules everything else
    around them. A block is matched by class + course name + block length
    (e.g. the 2-hour block of a 5-hour lab goes to the 2-hour entry)."""
    if not LAB_TIMETABLE_FIXED_ENABLED:
        return
    layout = LAB_TIMETABLE_FIXED.get((shift, term))
    if not layout:
        return
    for cname, blocks in layout.items():
        sess = sessions_by_class.get(ckey(shift, cname))
        if not sess:
            continue
        for course, day, per in blocks:
            per = tuple(per)
            cands = [s for s in sess
                     if s.get("is_lab") and not s.get("fixed")
                     and _norm_name(s["name"]) == _norm_name(course)
                     and s["length"] == len(per)]
            if cands:
                cands[0]["fixed"] = (day, per)
                cands[0]["lab_timetable_fixed"] = True


def _grids_penalty(grids, keys, lab_occ_baseline=None, class_opts=None):
    """evaluate() penalty of a set of FINISHED grids (same rules the GA
    used), so a small change to the grids can be measured exactly."""
    sess, ind = {}, {}
    for k in keys:
        g = grids[k]
        seen = {}
        for d in range(len(DAYS)):
            for p in range(len(PERIODS)):
                s = g[d][p]
                if s is None:
                    continue
                ent = seen.get(id(s))
                if ent is None:
                    ent = seen[id(s)] = [s, d, []]
                ent[2].append(p)
        sess[k] = [e[0] for e in seen.values()]
        ind[k] = [(e[1], tuple(e[2])) for e in seen.values()]
    return evaluate(ind, sess, list(keys), lab_occ_baseline, class_opts=class_opts)[0]


def soften_continuous_theory(best_grids, class_keys, lab_occ_baseline=None, class_opts=None):
    """A 2-hour continuous THEORY block (one mam, one paper, two hours in a
    row) is not compulsory. For every such block this tries to turn it into
    two separate 1-hour classes on different days, by moving ONE of its two
    hours to another day (swapping with a single 1-hour class there, or
    taking a free slot). The change is kept ONLY when it lowers the total
    penalty - so the continuous block stays exactly where splitting cannot
    reduce the penalty. Faculty double-booking is never created, labs and
    fixed hours are never touched. Deterministic (no randomness).
    Returns how many blocks were split."""
    if not THEORY_TWO_HOUR_OPTIONAL:
        return 0
    keys = sorted(k for k in class_keys if best_grids.get(k) is not None)
    if not keys:
        return 0
    cur = _grids_penalty(best_grids, keys, lab_occ_baseline, class_opts)
    nP, nD = len(PERIODS), len(DAYS)
    split = 0

    def fac_free(fac, d, p, own_key):
        # nobody else (another class) is already taking this mam then
        if not fac:
            return True
        for k in keys:
            if k == own_key:
                continue
            o = best_grids[k][d][p]
            if o is not None and o.get("faculty") == fac:
                return False
        return True

    def movable_single(x):
        return (x is not None and not x.get("is_lab") and not x.get("fixed")
                and x["length"] == 1 and not is_hard_one_per_day(x["name"]))

    for k in keys:
        g = best_grids[k]
        blocks, seen = [], set()
        for d in range(nD):
            for p in range(nP):
                s = g[d][p]
                if s is None or id(s) in seen:
                    continue
                seen.add(id(s))
                if (s.get("is_lab") or s.get("fixed") or s["length"] != 2
                        or is_hard_one_per_day(s["name"])):
                    continue
                cells = [(d, pp) for pp in range(nP) if g[d][pp] is s]
                if len(cells) == 2:
                    blocks.append((s, cells))

        for s, cells in blocks:
            (d, p1), (_d, p2) = cells
            if g[d][p1] is not s or g[d][p2] is not s:
                continue
            best = None                       # (penalty, keep_p, give_p, d2, pp, X)
            for d2 in range(nD):
                if d2 == d:
                    continue
                for pp in range(nP):
                    if pp == LUNCH_IDX:
                        continue
                    x = g[d2][pp]
                    if x is not None and not movable_single(x):
                        continue
                    if not fac_free(s.get("faculty"), d2, pp, k):
                        continue
                    for keep_p, give_p in ((p1, p2), (p2, p1)):
                        if x is not None and not fac_free(x.get("faculty"), d, give_p, k):
                            continue
                        a = dict(s, length=1)
                        b = dict(s, length=1)
                        g[d][keep_p], g[d][give_p], g[d2][pp] = a, x, b
                        pen = _grids_penalty(best_grids, keys, lab_occ_baseline, class_opts)
                        g[d][p1], g[d][p2], g[d2][pp] = s, s, x
                        if pen < cur and (best is None or pen < best[0]):
                            best = (pen, keep_p, give_p, d2, pp, x)
            if best is not None:
                pen, keep_p, give_p, d2, pp, x = best
                g[d][keep_p] = dict(s, length=1)
                g[d][give_p] = x
                g[d2][pp] = dict(s, length=1)
                cur = pen
                split += 1
    return split


def _run_shift_generation(shift, dept, term, generations=150, pop_size=50, shared_lab=False, pins=None):
    """Shared pipeline: build courses -> build sessions -> GA -> grids.

    `pins` (optional): the cells chosen on the Customize blueprint. When
    given, the CUSTOMIZED timetable is used instead of the normal one, so
    Master / Student / Faculty / Lab / Exam all come from the same
    customized run. Raises ValueError if the pins cannot be honoured.
    Used by the timetable / faculty / exam views below so all three stay
    consistent with each other (same seed -> same generated schedule).

    `shared_lab` (default False): every shift normally has its own lab
    room and is generated fully independently - this matches the
    department having a separate physical lab per shift. Pass
    `shared_lab=True` ONLY for a department where the shifts genuinely
    share the SAME single lab at the same real clock times - in that
    case Shift 1 is generated first and the Shift 2 shifts are generated
    around Shift 1's lab usage (see _shift1_lab_occupancy) so the
    combined usage of the one shared lab never exceeds LAB_ROOMS at the
    same (day, period).

    Returns (class_names, all_courses, best_grids, best_score, best_unplaced,
    course_colors, lab_colors)."""
    if pins:
        out = _custom_run(shift, dept, term, pins, generations, pop_size, shared_lab)
        if out["errors"]:
            raise ValueError(" | ".join(out["errors"]))
        return out["result"]
    with _GEN_LOCK:
        return _run_shift_generation_locked(shift, dept, term, generations, pop_size, shared_lab)


def _run_shift_generation_locked(shift, dept, term, generations, pop_size, shared_lab, pin_mode=False,
                                 session_hook=None, seed_extra=0):
    shared_lab = True      # Shift 1 / 2 A / 2 B always share the same 2 lab rooms
    group = SHIFT_GROUPS.get(shift, [shift])
    class_keys, all_courses, all_sessions, course_colors, lab_colors, seed = (
        _build_group_sessions(group, dept, term))
    custom = session_hook is not None        # the "Customize" blueprint run
    if custom:
        seed = (seed ^ seed_extra) % (2 ** 32)
        pin_mode = True
    _pin_key = (tuple(group), dept, term, seed)
    if not pin_mode and _pin_key in _PIN_FALLBACK:
        pin_mode = True          # this data already needed the pinned build once

    def _apply_hooks(sess):
        if custom:
            session_hook(sess)
        else:
            # the approved Lab Timetable goes in first, so the old
            # LAB_ADJUSTMENTS below never touch an already-pinned lab
            for _sh in group:
                _pin_lab_timetable(sess, _sh, term)
            if pin_mode:
                for _sh in group:
                    _pin_lab_adjustments(sess, _sh, term)

    _apply_hooks(all_sessions)
    class_opts = _class_opts_for(class_keys)

    # Shift 2 A and Shift 2 B are generated in ONE run (SHIFT_GROUPS), so
    # the very same result serves both of their views - and every other
    # view of the same shift too. The run is fully deterministic (the seed
    # is derived from the course data itself), so caching it changes
    # nothing about the timetable produced; it only stops the app from
    # re-running the whole GA for every single button tap. The seed is
    # part of the cache key, so any edit in Manage Course / Manage Faculty
    # automatically produces a fresh run.
    cache_key = (tuple(group), dept, term, bool(shared_lab), generations, pop_size, seed, bool(pin_mode))
    cached = None if custom else _GROUP_GEN_CACHE.get(cache_key)
    if cached is not None:
        c_courses, c_grids, c_score, c_unplaced, c_cc, c_lc = cached
        return (SHIFT_CLASS_LIST[shift], c_courses, c_grids, c_score,
                {k: v for k, v in (c_unplaced or {}).items() if key_shift(k) == shift},
                c_cc, c_lc)

    lab_occ_baseline = None
    if shared_lab and "Shift 1" not in group:
        lab_occ_baseline = _shift1_lab_occupancy(dept, term, generations, pop_size)

    # A dedicated random.Random(seed) instance, NOT the global `random`
    # module. The global module's state is shared across every thread
    # the web server is running (Flask/waitress serve concurrent
    # requests on a thread pool), so two GA runs happening at the same
    # moment - e.g. the Master/"All" view and the Lab view, which the
    # front-end deliberately fires off together - would otherwise both
    # be pulling from and corrupting the SAME global random sequence.
    # That silently broke the "same seed -> same generated schedule"
    # guarantee this function's docstring promises: two views built
    # from identical course/faculty data could land on two DIFFERENT
    # schedules purely because of how their requests happened to
    # interleave in time. A local `rng` object is only ever touched by
    # the one request that created it, so it stays reproducible no
    # matter what else the server is doing at the same time.
    #
    # The whole pipeline below is tried a few times, each time from a
    # different (but still fixed, so still reproducible) seed, and stops
    # the moment a run gets EVERY session onto the timetable. When the
    # one shared lab is nearly full, whether a run manages to fit the
    # last lab block or not comes down to luck, so simply trying again
    # from another starting point is what reliably clears it.
    best_grids = best_score = best_unplaced = None
    best_sessions = all_sessions

    for attempt in range(MAX_GENERATION_ATTEMPTS):
        if attempt == 0:
            sessions = all_sessions
        else:
            sessions = {k: [dict(x) for x in v] for k, v in
                        _build_group_sessions(group, dept, term)[2].items()}
            _apply_hooks(sessions)
        rng = random.Random(seed + attempt)

        _ind, grids, score, unplaced = run_ga(
            sessions, class_keys, generations=generations, pop_size=pop_size,
            lab_occ_baseline=lab_occ_baseline, rng=rng, class_opts=class_opts)

        retry = 0
        while unplaced and retry < 2:
            retry += 1
            _i2, grids2, score2, unplaced2 = run_ga(
                sessions, class_keys, generations=generations, pop_size=pop_size,
                lab_occ_baseline=lab_occ_baseline, rng=rng, class_opts=class_opts)
            if _is_better(unplaced2, score2, unplaced, score):
                grids, score, unplaced = grids2, score2, unplaced2

        # Last resort for a lab block that still could not find a legal
        # continuous slot (e.g. the shared lab is too full at that point
        # in the week): break that specific lab's block into smaller
        # pieces (3hrs -> 2+1, 2hrs -> 1+1, each still landing on its own
        # separate day) rather than leaving the class without that lab
        # session at all, then run the GA again. When `shared_lab` is on,
        # the shared lab is a genuinely tight resource, so this is
        # repeated - splitting down further each round (3 -> 2+1 ->
        # 1+1+1) - to squeeze the maximum possible fill out of it.
        split_rounds = 4 if shared_lab else 2
        for _ in range(split_rounds):
            if not unplaced:
                break
            if not _apply_fallback_split(sessions, class_keys, unplaced, all_courses):
                break
            _i3, grids3, score3, unplaced3 = run_ga(
                sessions, class_keys, generations=generations, pop_size=pop_size,
                lab_occ_baseline=lab_occ_baseline, rng=rng, class_opts=class_opts)
            if _is_better(unplaced3, score3, unplaced, score):
                grids, score, unplaced = grids3, score3, unplaced3

        # Nothing may be left off the timetable: anything still not fitted
        # is written in now, in a classroom if no lab room is free.
        if unplaced:
            unplaced = _rescue_unplaced(grids, class_keys, unplaced, class_opts, rng)

        if best_unplaced is None or _is_better(unplaced, score, best_unplaced, best_score):
            best_grids, best_score, best_unplaced, best_sessions = grids, score, unplaced, sessions
        if not best_unplaced:
            break

    all_sessions = best_sessions

    # Hand out the physical lab rooms (Shift 1 / Shift 2 A first, then
    # whatever is left to Shift 2 B) - this is what decides which lab
    # hours show up on the Lab Timetable.
    if not pin_mode:
        _adjust_notes = []
        for _sh in group:
            _adjust_notes += apply_lab_adjustments(best_grids, class_keys, _sh, term)
        if _adjust_notes:
            # moving the finished blocks was not possible cleanly -> build the
            # timetable again with the same changes pinned in from the start
            _PIN_FALLBACK[_pin_key] = True
            return _run_shift_generation_locked(shift, dept, term, generations, pop_size, shared_lab,
                                                pin_mode=True)

    # a 2-hour continuous theory block is optional: split it wherever that
    # lowers the penalty (see soften_continuous_theory)
    soften_continuous_theory(best_grids, class_keys, lab_occ_baseline, class_opts)

    _mark_lab_rooms(best_grids, class_keys, lab_occ_baseline)

    if not custom:
        if len(_GROUP_GEN_CACHE) > 12:
            _GROUP_GEN_CACHE.clear()
        _GROUP_GEN_CACHE[cache_key] = (all_courses, best_grids, best_score, best_unplaced,
                                        course_colors, lab_colors)

    return (SHIFT_CLASS_LIST[shift], all_courses, best_grids, best_score,
            {k: v for k, v in (best_unplaced or {}).items() if key_shift(k) == shift},
            course_colors, lab_colors)


def list_faculty_for_shift(shift, dept, term):
    """Faculty names actually used by this shift/department/term's
    courses -- for populating the Faculty Timetable dropdown."""
    class_names = SHIFT_CLASS_LIST[shift]
    fac = set()
    for cname in class_names:
        for c in default_course_list_for(shift, dept, cname, term):
            f = (c["faculty"] or "").strip()
            if _is_real_faculty_name(f):
                fac.add(short_faculty_name(f))
    return sorted(fac)


def _is_real_faculty_name(name):
    """A blank cell, a plain number, or a placeholder dash ("-") in the
    Faculty column of courses.csv (used on rows like Internship /
    Extension Activity, which have no mam at all) is NOT a faculty name
    and must never be listed as one."""
    n = (name or "").strip()
    if not n or n.isdigit():
        return False
    if not n.strip("-–—_. "):
        return False
    return True


def _faculty_csv_order_key(name):
    """Position of a name inside faculty.csv, ignoring spacing/case so
    that "Dr.M.Sumathi" in courses.csv still matches "Dr. M. Sumathi" in
    faculty.csv. Returns None when the name isn't in faculty.csv."""
    def norm(n):
        return "".join((n or "").split()).lower()

    target = norm(name)
    for i, fac in enumerate(FACULTIES):
        if fac.strip() and norm(fac) == target:
            return i
    return None


def list_faculty_for_class_overview(shift, dept, cname):
    """Faculty names teaching ONE class (any term, Odd or Even) --
    used by the Home > Overview > Faculty screen, which only asks for
    Shift + Class (no term / no GA run needed). Kept in the order the
    names appear in the CSV files, NOT alphabetical."""
    fac = []
    for term in ("ODD", "EVEN"):
        for c in default_course_list_for(shift, dept, cname, term):
            f = (c["faculty"] or "").strip()
            if _is_real_faculty_name(f) and f not in fac:
                fac.append(f)
    return fac


def list_faculty_for_shift_overview(shift, dept):
    """Faculty names teaching ANY class in this shift (any term, Odd or
    Even) -- used by the Home > Overview > Faculty screen.

    The order shown is EXACTLY the order the names are listed in
    faculty.csv (i.e. the same order Settings > Manage Faculty shows),
    never alphabetical. Any name that is used in courses.csv but is not
    in faculty.csv at all comes after those, in the order it appears in
    courses.csv."""
    found = []
    for src_shift in [shift] + FACULTY_OVERVIEW_SHARE.get(shift, []):
        for cname in SHIFT_CLASS_LIST.get(src_shift, []):
            for f in list_faculty_for_class_overview(src_shift, dept, cname):
                if f not in found:
                    found.append(f)

    in_faculty_csv = [(f, _faculty_csv_order_key(f)) for f in found]
    ordered = [f for f, i in sorted([x for x in in_faculty_csv if x[1] is not None],
                                     key=lambda x: x[1])]
    ordered += [f for f, i in in_faculty_csv if i is None]
    shown = []
    for f in ordered:
        sf = short_faculty_name(f)
        if sf not in shown:
            shown.append(sf)
    return shown


def get_semester_date_range(term):
    """Returns {"start": "DD-MM-YYYY", "end": "DD-MM-YYYY"} for the
    given term ("ODD"/"EVEN") -- used by Home > Overview > Dates >
    College Dates."""
    if term == "ODD":
        start, end = ODD_SEM_START, ODD_SEM_END
    else:
        start, end = EVEN_SEM_START, EVEN_SEM_END
    return {
        "start": start.strftime("%d-%m-%Y") if start else "",
        "end": end.strftime("%d-%m-%Y") if end else "",
    }


def _parse_display_date(date_str):
    """Best-effort parse of a Date string from exam_dates.csv (usually
    DD.MM.YYYY, sometimes DD-MM-YYYY) into a sortable datetime.date.
    Returns None if it can't be parsed."""
    raw = (date_str or "").strip()
    for fmt in ("%d.%m.%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def get_exam_dates_overview(exam_type, term):
    """Returns [{day_order, date, day}, ...] for the given exam type
    ("Internal 1" / "Internal 2" / "Model") and term ("ODD"/"EVEN"),
    sorted by calendar Date (earliest first) -- used by Home > Overview
    > Dates. Rows whose date can't be parsed fall to the end, ordered
    by Day Order among themselves so nothing just disappears."""
    rows = EXAM_DATES.get((exam_type, term), [])
    order_index = {d: i for i, d in enumerate(DAYS)}

    def sort_key(r):
        parsed = _parse_display_date(r.get("date"))
        if parsed is not None:
            return (0, parsed)
        return (1, order_index.get(r["day_order"], 99))

    return sorted(rows, key=sort_key)


def generate_shift_timetable(shift, dept, term, generations=150, pop_size=50, shared_lab=False, pins=None):
    """Runs the full pipeline for ONE shift and returns a JSON-safe dict
    (one table per class, theory + lab combined, matching the desktop
    app's per-class grid). This is the single-shift, no-cross-shift-
    baseline version -- good enough for the web MVP (one view). The
    desktop app's `_generate()` chains both shifts together with a
    shared lab-room counter; that can be added here later the same way
    if Shift 2 needs to be generated together with Shift 1."""
    class_names, all_courses, best_grids, best_score, best_unplaced, course_colors, lab_colors = (
        _run_shift_generation(shift, dept, term, generations, pop_size, shared_lab, pins=pins))

    def cell_color(slot):
        if slot["is_lab"]:
            return lab_colors.get(slot["faculty"], LAB_CLR) if slot["faculty"] else LAB_CLR
        return course_colors.get(slot["faculty"], THEORY_CLR) if slot["faculty"] else THEORY_CLR

    grids_json = {}
    for cname in class_names:
        grid = best_grids[ckey(shift, cname)]
        day_rows = []
        for d_i, day in enumerate(DAYS):
            row = []
            p_i = 0
            while p_i < len(PERIODS):
                if p_i == LUNCH_IDX:
                    row.append({"lunch": True, "colspan": 1})
                    p_i += 1
                    continue
                slot = grid[d_i][p_i]
                if slot is None:
                    row.append({"empty": True, "colspan": 1})
                    p_i += 1
                    continue
                span = 1
                while (p_i + span < len(PERIODS) and p_i + span != LUNCH_IDX
                       and grid[d_i][p_i + span] is slot):
                    span += 1
                row.append({
                    "name": slot["name"],
                    "faculty": short_faculty_name(slot["faculty"] or ""),
                    "is_lab": slot["is_lab"],
                    "color": cell_color(slot),
                    "colspan": span,
                })
                p_i += span
            day_rows.append({"day": day, "cells": row})
        grids_json[cname] = day_rows

    unplaced_json = []
    for k, missing in (best_unplaced or {}).items():
        for s in missing:
            unplaced_json.append({"class": key_class(k), "course": s["name"], "faculty": short_faculty_name(s["faculty"] or "")})

    return {
        "shift": shift,
        "department": dept,
        "term": term,
        "days": DAYS,
        "periods": PERIODS,
        "lunch_index": LUNCH_IDX,
        "classes": class_names,
        "class_abbr": CLASS_ABBR,
        "grids": grids_json,
        "score": best_score,
        "unplaced": unplaced_json,
    }


def generate_faculty_timetable(shift, dept, term, faculty, generations=150, pop_size=50, shared_lab=False, pins=None):
    """One combined table for ONE faculty across every class in this
    shift: for every day/period, which class they're teaching (or FREE).
    Mirrors the desktop app's _render_faculty_single.

    Shift 2 A and Shift 2 B are taught by the very same mams and are
    already generated together in one GA run (see SHIFT_GROUPS), so
    best_grids below already holds both sections' grids no matter which
    of the two `shift` is. Pulling from every shift in that same group
    (not just the one passed in) means picking either Shift 2 A or
    Shift 2 B for a faculty shows their real combined full-day schedule
    across both sections. Shift 1 has its own separate faculty and its
    group is just itself, so this leaves Shift 1 unchanged."""
    class_names, all_courses, best_grids, best_score, best_unplaced, course_colors, lab_colors = (
        _run_shift_generation(shift, dept, term, generations, pop_size, shared_lab, pins=pins))

    group = SHIFT_GROUPS.get(shift, [shift])
    tag_section = len(group) > 1

    faculty_short = short_faculty_name(faculty)
    combined = [[None] * len(PERIODS) for _ in DAYS]
    for shift_g in group:
        for cname in SHIFT_CLASS_LIST[shift_g]:
            grid = best_grids.get(ckey(shift_g, cname))
            if grid is None:
                continue
            for d in range(len(DAYS)):
                for p in range(len(PERIODS)):
                    slot = grid[d][p]
                    if (slot is not None and slot.get("faculty")
                            and short_faculty_name(slot.get("faculty")) == faculty_short):
                        combined[d][p] = (cname, slot, shift_g)

    day_rows = []
    for d_i, day in enumerate(DAYS):
        row = []
        p_i = 0
        while p_i < len(PERIODS):
            if p_i == LUNCH_IDX:
                row.append({"lunch": True, "colspan": 1})
                p_i += 1
                continue
            cell = combined[d_i][p_i]
            if cell is None:
                row.append({"free": True, "colspan": 1})
                p_i += 1
                continue
            cname, slot, shift_g = cell
            span = 1
            while (p_i + span < len(PERIODS) and p_i + span != LUNCH_IDX
                   and combined[d_i][p_i + span] is not None
                   and combined[d_i][p_i + span][1] is slot
                   and combined[d_i][p_i + span][0] == cname
                   and combined[d_i][p_i + span][2] == shift_g):
                span += 1
            if slot["is_lab"]:
                color = FACULTY_LAB_DARK_CLR
                text_color = "#ffffff"
            else:
                color = CLASS_COLORS.get(cname, THEORY_CLR)
                text_color = "#1a1a1a"
            class_abbr = CLASS_ABBR.get(cname, cname)
            if tag_section:
                class_abbr = f"{class_abbr} ({shift_g.replace('Shift 2 ', '')})"
            row.append({
                "name": slot["name"],
                "class_abbr": class_abbr,
                "is_lab": slot["is_lab"],
                "color": color,
                "text_color": text_color,
                "colspan": span,
            })
            p_i += span
        day_rows.append({"day": day, "cells": row})

    # Workload report printed under the timetable: which class, which paper
    # and how many hours a week this mam takes (straight from courses.csv).
    # Order: II MSc, I MSc, III BSc, II BSc, I BSc (same as the college sheet).
    report_order = ["PG 2nd Year", "PG 1st Year", "UG 3rd Year", "UG 2nd Year", "UG 1st Year"]
    report_rows = []
    for cname in report_order:
        for shift_g in group:
            for c in all_courses.get(ckey(shift_g, cname), []) or []:
                if not c.get("faculty") or short_faculty_name(c["faculty"]) != faculty_short:
                    continue
                if not c.get("hours"):
                    continue
                label = CLASS_ABBR.get(cname, cname)
                if tag_section:
                    label = f"{label} ({shift_g.replace('Shift 2 ', '')})"
                report_rows.append({"class_abbr": label, "subject": c["name"], "hours": c["hours"]})
    report = {
        "faculty": faculty_short,
        "rows": report_rows,
        "total": sum(r["hours"] for r in report_rows),
    }

    return {
        "shift": shift,
        "department": dept,
        "term": term,
        "faculty": faculty_short,
        "report": report,
        "days": DAYS,
        "periods": PERIODS,
        "lunch_index": LUNCH_IDX,
        "grid": day_rows,
        "free_color": FREE_CLR,
    }


def _compute_exam_day_map(grid):
    """For each course, find EVERY day-order it appears on in the real
    timetable, along with the block length (span) and starting period
    index that day. This lets the exam scheduler try every day the
    course genuinely has a continuous 2-hour block, in order, before
    ever falling back to a single-hour occurrence -- and always use
    the REAL hour(s) for whichever day actually gets picked, instead
    of copying a label from a different day.
    Returns {course_name: {day_label: (span, start_period_index)}},
    keeping the longest span seen for a given (course, day) pair."""
    by_course = {}
    for d_i, day in enumerate(DAYS):
        p_i = 0
        while p_i < len(PERIODS):
            if p_i == LUNCH_IDX:
                p_i += 1
                continue
            slot = grid[d_i][p_i]
            if slot is None:
                p_i += 1
                continue
            span = 1
            while (p_i + span < len(PERIODS) and p_i + span != LUNCH_IDX
                   and grid[d_i][p_i + span] is slot):
                span += 1
            name = slot["name"]
            day_map = by_course.setdefault(name, {})
            cur = day_map.get(day)
            if cur is None or span > cur[0]:
                day_map[day] = (span, p_i)
            p_i += span
    return by_course


# Non-lunch period indices, in order -- these are what get numbered
# "Hour I", "Hour II", ... for exam purposes (the lunch slot is skipped).
_EXAM_HOUR_PERIODS = [i for i in range(len(PERIODS)) if i != LUNCH_IDX]
_EXAM_HOUR_ROMANS = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII"]


def _exam_hour_label(start_p_i, span):
    """Given the starting period index (in the regular class grid) and
    how many periods the block spans, return the real exam-hour label,
    e.g. "II" for a single hour or "II & III" for a continuous 2-hour
    block -- based on where that course actually falls in the day,
    not just a plain count from Hour I."""
    if start_p_i is None:
        return ""
    labels = []
    p_i = start_p_i
    covered = 0
    while covered < span and p_i < len(PERIODS):
        if p_i != LUNCH_IDX:
            if p_i in _EXAM_HOUR_PERIODS:
                pos = _EXAM_HOUR_PERIODS.index(p_i)
                labels.append(_EXAM_HOUR_ROMANS[pos] if pos < len(_EXAM_HOUR_ROMANS) else str(pos + 1))
            covered += 1
        p_i += 1
    return " & ".join(labels)


def generate_exam_timetable(shift, dept, term, exam_type, generations=150, pop_size=50, shared_lab=False, pins=None):
    """Cross-class exam schedule for ONE shift + ONE exam type (Internal
    1 / Internal 2 / Model) + term. Mirrors the desktop app's
    _build_exam_schedule + _render_exam_table. Needs exam_dates.csv to
    have rows for (exam_type, term) -- if it doesn't, returns an empty
    date_rows list and the frontend shows a "no dates" message, same as
    the desktop app."""
    class_names, all_courses, best_grids, best_score, best_unplaced, course_colors, lab_colors = (
        _run_shift_generation(shift, dept, term, generations, pop_size, shared_lab, pins=pins))

    date_rows = EXAM_DATES.get((exam_type, term), [])
    result = {
        "shift": shift,
        "department": dept,
        "term": term,
        "exam_type": exam_type,
        "classes": class_names,
        "class_abbr": CLASS_ABBR,
        "date_rows": date_rows,
        "rows": [],
    }
    if not date_rows:
        return result

    all_rows = list(range(len(date_rows)))
    rows_by_day_order = {}
    for idx, row in enumerate(date_rows):
        rows_by_day_order.setdefault(row["day_order"], []).append(idx)

    items = []
    for cname in class_names:
        grid = best_grids.get(ckey(shift, cname))
        if grid is None:
            continue
        courses = all_courses[ckey(shift, cname)]
        exam_map = _compute_exam_day_map(grid)
        for c in courses:
            if is_exam_excluded(c["name"], c.get("is_lab"), c.get("hours")):
                continue
            day_map = exam_map.get(c["name"], {})
            # Every day this course actually meets, ordered so that
            # days with a genuine continuous 2-hour (or longer) block
            # come first -- these are tried first as the exam day. Only
            # if ALL of those days are already taken (by another paper
            # of the same class) do we fall back to a day where the
            # course only has a single-hour occurrence, using that
            # day's own real hour, never a borrowed one.
            day_candidates = sorted(day_map.items(), key=lambda kv: -kv[1][0])
            has_block = bool(day_candidates) and day_candidates[0][1][0] >= 2
            items.append({"class": cname, "course": c["name"], "faculty": c["faculty"],
                           "day_candidates": day_candidates, "has_block": has_block})

    fac_load = {}
    for it in items:
        fac_load[it["faculty"]] = fac_load.get(it["faculty"], 0) + 1
    items.sort(key=lambda it: (not it["has_block"],
                                -fac_load.get(it["faculty"], 0), it["class"], it["course"]))

    # RULE: a class can have AT MOST ONE exam on any given day, no
    # matter which hour it falls at in the real timetable -- so
    # class_rows_used is a simple set of "this row/day is already
    # taken for this class", not a per-hour range. Faculty, on the
    # other hand, genuinely can invigilate/teach different classes at
    # different hours the same day, so faculty availability still uses
    # the exact occupied PERIOD RANGE per (row, faculty). A block with
    # no known start position is treated as occupying the whole day
    # for that faculty (safe fallback for the rare item with no info).
    class_rows_used = {c: set() for c in class_names}
    faculty_rows_used = {}
    cell_map = {}
    class_row_load = {c: {} for c in class_names}  # row -> count, for least-loaded fallback

    def _fac_overlaps(rng, existing):
        if not existing:
            return False
        if rng is None:
            return True
        s, e = rng
        for (os_, oe_) in existing:
            if os_ is None or oe_ is None:
                return True
            if s < oe_ and os_ < e:
                return True
        return False

    for it in items:
        cname, course, fac = it["class"], it["course"], it["faculty"]
        day_candidates = it["day_candidates"]  # [(day_label, (span, start_p_i)), ...] best-first

        chosen = None
        chosen_span = 1
        chosen_start = None

        # Pass 1: try every day the course genuinely meets, best block
        # (longest continuous span) first. A day is only skipped if the
        # class already has an exam there that day, or the faculty is
        # already busy at the overlapping hours that day.
        for day_label, (span, start_p_i) in day_candidates:
            rng = (start_p_i, start_p_i + span)
            for r in rows_by_day_order.get(day_label, []):
                if r in class_rows_used[cname]:
                    continue
                if fac and _fac_overlaps(rng, faculty_rows_used.get(fac, {}).get(r, [])):
                    continue
                chosen, chosen_span, chosen_start = r, span, start_p_i
                break
            if chosen is not None:
                break

        # Pass 2: every day the course meets is already booked for this
        # class (rare) -- fall back to any other free day-order. No
        # real hour is known for that day, so leave the label blank
        # rather than showing a borrowed/incorrect hour.
        if chosen is None:
            for r in all_rows:
                if r in class_rows_used[cname]:
                    continue
                if fac and _fac_overlaps(None, faculty_rows_used.get(fac, {}).get(r, [])):
                    continue
                chosen, chosen_span, chosen_start = r, 1, None
                break

        if chosen is None:
            # Truly every day-order is already used for this class
            # (more theory papers than available exam dates). Last
            # resort: least-loaded day, even if it means a second exam
            # that day.
            chosen = min(all_rows, key=lambda r: class_row_load[cname].get(r, 0))
            chosen_span, chosen_start = 1, None

        hour_label = _exam_hour_label(chosen_start, chosen_span)
        rng = None if chosen_start is None else (chosen_start, chosen_start + chosen_span)

        class_rows_used[cname].add(chosen)
        class_row_load[cname][chosen] = class_row_load[cname].get(chosen, 0) + 1
        if fac:
            faculty_rows_used.setdefault(fac, {}).setdefault(chosen, []).append(rng)
        cell_map.setdefault((chosen, cname), []).append((course, fac, hour_label))

    rows_json = []
    for r_i, row in enumerate(date_rows):
        row_cells = {}
        for cname in class_names:
            entries = cell_map.get((r_i, cname), [])
            row_cells[cname] = [
                {"course": course, "faculty": short_faculty_name(fac or ""), "hour_label": hour_label}
                for course, fac, hour_label in entries
            ]
        rows_json.append({"date": row["date"], "day": row.get("day", ""), "day_order": row.get("day_order", ""), "cells": row_cells})

    result["rows"] = rows_json
    return result


def _cell_no_lab(slot, d, p):
    """True when this lab hour had no lab room left (Shift 2 B, or an hour
    that could not be fitted) - it is shown as a lab paper in the Master /
    Student timetable with "(No Lab)" beside it."""
    return bool(slot.get("is_lab")) and (d, p) in (slot.get("no_lab_cells") or ())


def _shows_on_lab_timetable(slot, d=None, p=None):
    """The Lab Timetable lists LAB-ROOM usage only. A lab hour that could
    not be given a lab room is taken in that class's own classroom instead,
    so it is left off this one view - it still appears everywhere else
    (marked "(No Lab)")."""
    if not slot.get("is_lab"):
        return False
    if d is None or p is None:
        return slot.get("in_lab_room", True)
    return not _cell_no_lab(slot, d, p)


def list_classes_for_shift(shift):
    """Classes in this shift, for the Student Timetable dropdown."""
    return SHIFT_CLASS_LIST.get(shift, [])


def _grid_cells_json(grid, cell_color_fn, lab_only=False):
    """One day-row list ({"day","cells":[...]}) from a single class's
    grid -- shared by the Student Timetable and (per-class-row) by the
    All / Lab Timetable master tables below."""
    any_found = False
    day_rows = []
    for d_i, day in enumerate(DAYS):
        row = []
        p_i = 0
        while p_i < len(PERIODS):
            if p_i == LUNCH_IDX:
                row.append({"lunch": True, "colspan": 1})
                p_i += 1
                continue
            slot = grid[d_i][p_i]
            if slot is None or (lab_only and not _shows_on_lab_timetable(slot, d_i, p_i)):
                row.append({"empty": True, "colspan": 1})
                p_i += 1
                continue
            no_lab = _cell_no_lab(slot, d_i, p_i)
            span = 1
            while (p_i + span < len(PERIODS) and p_i + span != LUNCH_IDX
                   and grid[d_i][p_i + span] is slot
                   and _cell_no_lab(slot, d_i, p_i + span) == no_lab):
                span += 1
            any_found = True
            row.append({
                "name": slot["name"],
                "faculty": short_faculty_name(slot["faculty"] or ""),
                "is_lab": slot["is_lab"],
                "color": cell_color_fn(slot),
                "colspan": span,
                **({"no_lab": True} if no_lab else {}),
            })
            p_i += span
        day_rows.append({"day": day, "cells": row})
    return day_rows, any_found


def generate_student_timetable(shift, dept, term, class_name, generations=150, pop_size=50, shared_lab=False, pins=None):
    """ONE selected class's timetable -- mirrors _render_class_table /
    the desktop app's "Student Timetable" mode."""
    class_names, all_courses, best_grids, best_score, best_unplaced, course_colors, lab_colors = (
        _run_shift_generation(shift, dept, term, generations, pop_size, shared_lab, pins=pins))

    def cell_color(slot):
        if slot["is_lab"]:
            return lab_colors.get(slot["faculty"], LAB_CLR) if slot["faculty"] else LAB_CLR
        return course_colors.get(slot["faculty"], THEORY_CLR) if slot["faculty"] else THEORY_CLR

    grid = best_grids.get(ckey(shift, class_name))
    if grid is None:
        return {"shift": shift, "department": dept, "term": term, "class": class_name,
                "days": DAYS, "periods": PERIODS, "lunch_index": LUNCH_IDX, "rows": [], "found": False}

    rows, _ = _grid_cells_json(grid, cell_color)
    return {
        "shift": shift, "department": dept, "term": term, "class": class_name,
        "days": DAYS, "periods": PERIODS, "lunch_index": LUNCH_IDX,
        "rows": rows, "found": True,
    }


def _master_table_json(shift, dept, term, best_grids, class_names, cell_color, lab_only=False):
    """Shared builder for the "All Timetable" and "Lab Timetable" master
    tables: one block of class-rows per day, day label spans the block
    -- mirrors _render_all_combined / _render_lab_combined."""
    any_found = False
    days_json = []
    for d_i, day in enumerate(DAYS):
        class_rows = []
        for cname in class_names:
            grid = best_grids.get(ckey(shift, cname))
            if grid is None:
                continue
            cells = []
            p_i = 0
            while p_i < len(PERIODS):
                if p_i == LUNCH_IDX:
                    cells.append({"lunch": True, "colspan": 1})
                    p_i += 1
                    continue
                slot = grid[d_i][p_i]
                if slot is None or (lab_only and not _shows_on_lab_timetable(slot, d_i, p_i)):
                    cells.append({"empty": True, "colspan": 1})
                    p_i += 1
                    continue
                no_lab = _cell_no_lab(slot, d_i, p_i)
                span = 1
                while (p_i + span < len(PERIODS) and p_i + span != LUNCH_IDX
                       and grid[d_i][p_i + span] is slot
                       and _cell_no_lab(slot, d_i, p_i + span) == no_lab):
                    span += 1
                any_found = True
                cells.append({
                    "name": slot["name"],
                    "faculty": short_faculty_name(slot["faculty"] or ""),
                    "is_lab": slot["is_lab"],
                    "color": cell_color(slot),
                    "colspan": span,
                    **({"no_lab": True} if no_lab else {}),
                })
                p_i += span
            class_rows.append({"class": cname, "class_abbr": CLASS_ABBR.get(cname, cname), "cells": cells})
        days_json.append({"day": day, "class_rows": class_rows})
    return days_json, any_found


def generate_all_timetable(shift, dept, term, generations=150, pop_size=50, shared_lab=False, pins=None):
    """Master combined table -- every class in the shift, grouped by
    day, matching the college's printed master timetable. Mirrors the
    desktop app's "All Timetable" mode / _render_all_combined."""
    class_names, all_courses, best_grids, best_score, best_unplaced, course_colors, lab_colors = (
        _run_shift_generation(shift, dept, term, generations, pop_size, shared_lab, pins=pins))

    def cell_color(slot):
        if slot["is_lab"]:
            return lab_colors.get(slot["faculty"], LAB_CLR) if slot["faculty"] else LAB_CLR
        return course_colors.get(slot["faculty"], THEORY_CLR) if slot["faculty"] else THEORY_CLR

    days_json, _ = _master_table_json(shift, dept, term, best_grids, class_names, cell_color)

    unplaced_json = []
    for k, missing in (best_unplaced or {}).items():
        for s in missing:
            unplaced_json.append({"class": key_class(k), "course": s["name"], "faculty": short_faculty_name(s["faculty"] or "")})

    return {
        "shift": shift, "department": dept, "term": term,
        "days": DAYS, "periods": PERIODS, "lunch_index": LUNCH_IDX,
        "days_json": days_json, "score": best_score, "unplaced": unplaced_json,
    }


# =====================================================================
# CUSTOMIZE (blueprint) - the user pins Lab / Language / English cells,
# the GA fills every other slot with the normal rules.
# =====================================================================
_HOUR_ROMAN = {0: "I", 1: "II", 2: "III", 4: "IV", 5: "V"}


def _hour_roman(p):
    return _HOUR_ROMAN.get(p, str(p))


def _custom_kind(c):
    """'lab' / 'english' / 'language' / 'theory' - every paper of the class
    can be placed on the blueprint."""
    if c["is_lab"]:
        return "lab"
    if is_hard_one_per_day(c["name"]):
        return "english" if "english" in c["name"].strip().lower() else "language"
    return "theory"


def custom_blueprint(shift, dept, term):
    """Everything the front-end needs to draw the empty blueprint grid: the
    classes of the shift, and for each class the Lab / Language / English
    courses that may be placed in a cell."""
    classes = []
    for cname in SHIFT_CLASS_LIST.get(shift, []):
        opts = []
        for c in default_course_list_for(shift, dept, cname, term):
            if c["hours"] <= 0:
                continue
            kind = _custom_kind(c)
            if kind:
                same = next((o for o in opts if o["name"] == c["name"] and o["kind"] == kind), None)
                if same:   # one paper given to two mams -> one entry, hours added up
                    same["hours"] += c["hours"]
                    continue
                opts.append({"name": c["name"], "kind": kind, "hours": c["hours"],
                             "faculty": short_faculty_name(c["faculty"] or "")})
        classes.append({"class": cname, "class_abbr": CLASS_ABBR.get(cname, cname), "options": opts})
    return {"shift": shift, "department": dept, "term": term,
            "days": DAYS, "periods": PERIODS, "lunch_index": LUNCH_IDX, "classes": classes}


def _runs_from_cells(periods_sorted):
    """Split a sorted list of period indices of ONE day into runs of
    back-to-back hours (the lunch break may sit inside a run, e.g. 1,2,4)."""
    runs = []
    for p in periods_sorted:
        if runs and (p == runs[-1][-1] + 1 or (runs[-1][-1] == LUNCH_IDX - 1 and p == LUNCH_IDX + 1)):
            runs[-1].append(p)
        else:
            runs.append([p])
    return [tuple(r) for r in runs]


def _parse_custom_pins(shift, dept, term, pins):
    """Turns the raw cell pins from the blueprint into runs
    [(class, course, kind, day, periods)], plus a list of error texts."""
    errors = []
    kinds = {}
    for cname in SHIFT_CLASS_LIST.get(shift, []):
        for c in default_course_list_for(shift, dept, cname, term):
            k = _custom_kind(c)
            if k and c["hours"] > 0:
                kinds[(cname, c["name"])] = k
    cells = {}
    for pin in (pins or []):
        try:
            cname, course = pin["class"], pin["course"]
            d, p = int(pin["day"]), int(pin["period"])
        except (KeyError, TypeError, ValueError):
            errors.append("A blueprint cell was not understood.")
            continue
        if (cname, course) not in kinds:
            errors.append(f"{cname}: '{course}' is not a course of this class.")
            continue
        if not (0 <= d < len(DAYS)) or p == LUNCH_IDX or not (0 <= p < len(PERIODS)):
            errors.append(f"{cname}: invalid cell for '{course}'.")
            continue
        cells.setdefault((cname, course, d), set()).add(p)
    # one cell can only hold one course
    seen = {}
    for pin in (pins or []):
        try:
            sig = (pin["class"], int(pin["day"]), int(pin["period"]))
        except (KeyError, TypeError, ValueError):
            continue
        if sig in seen and seen[sig] != pin["course"]:
            errors.append(f"{pin['class']}: Day {DAYS[sig[1]]} hour {_hour_roman(sig[2])} has two different courses.")
        seen[sig] = pin["course"]

    runs = []
    for (cname, course, d), ps in sorted(cells.items()):
        kind = kinds[(cname, course)]
        if kind in ("lab", "theory"):
            for r in _runs_from_cells(sorted(ps)):
                runs.append((cname, course, kind, d, r))
        else:
            if len(ps) > 1:
                errors.append(f"{cname}: '{course}' can be placed only once per day "
                              f"(Day {DAYS[d]} has {len(ps)} hours chosen).")
            for p in sorted(ps)[:1]:
                runs.append((cname, course, kind, d, (p,)))
    return runs, errors


def _assign_custom_runs(sess, shift, runs, errors):
    """Stamps every run onto one matching session as its fixed (day, hours).
    Language / English: one hour each - the session the college fixed for that
    Day Order is the one replaced. Labs: a block of exactly that length."""
    for cname, course, kind, d, per in runs:
        key = ckey(shift, cname)
        lst = sess.get(key) or []
        want_lab = (kind == "lab")
        block_kind = kind in ("lab", "theory")
        cands = [x for x in lst if x["name"] == course and bool(x.get("is_lab")) == want_lab
                 and x["length"] == len(per) and not x.get("_user_fixed")]
        if not cands:
            have = sorted({x["length"] for x in lst if x["name"] == course and bool(x.get("is_lab")) == want_lab})
            if block_kind:
                if kind == "theory" and (not have or len(per) in have):
                    errors.append(f"{cname}: '{course}' has no more hours left to place.")
                else:
                    errors.append(f"{cname}: '{course}' has {'/'.join(str(h) for h in have) or 'no'}-hour block(s) - "
                                  f"you chose {len(per)} hour(s) in a row on Day {DAYS[d]}.")
            else:
                errors.append(f"{cname}: '{course}' has no more hours left to place.")
            continue
        if block_kind:
            pats = _legal_patterns(cands[0], shift)
            if tuple(per) not in [tuple(x) for x in pats]:
                what = "lab" if want_lab else "theory"
                errors.append(f"{cname}: '{course}' - hours {'+'.join(_hour_roman(p) for p in per)} on Day "
                              f"{DAYS[d]} is not an allowed {what} block"
                              + (" (labs run hours I-III, or two hours I-II / II-III / IV-V)." if want_lab
                                 else " (2 hours in a row must be I-II / II-III / IV-V)."))
                continue
            pick = next((x for x in cands if not x.get("fixed")), cands[0])
        else:
            pick = (next((x for x in cands if x.get("fixed") and x["fixed"][0] == d), None)
                    or next((x for x in cands if not x.get("fixed")), None)
                    or cands[0])
        pick["fixed"] = (d, tuple(per))
        pick["_user_fixed"] = True


def _check_fixed_conflicts(sess, shift, errors):
    """Hard-rule checks on the pinned cells (the GA can't repair these)."""
    cell_owner = {}
    fac_owner = {}
    lab_use = {}
    for key, lst in sess.items():
        if key_shift(key) != shift:
            continue
        for x in lst:
            fx = x.get("fixed")
            if not fx:
                continue
            d, per = fx
            for p in per:
                if (key, d, p) in cell_owner and cell_owner[(key, d, p)] is not x:
                    errors.append(f"{key_class(key)}: Day {DAYS[d]} hour {_hour_roman(p)} is already taken by "
                                  f"'{cell_owner[(key, d, p)]['name']}'"
                                  f"{' (fixed Language/English hour)' if not cell_owner[(key, d, p)].get('_user_fixed') else ''}.")
                cell_owner[(key, d, p)] = x
                if x.get("faculty"):
                    fk = (x["faculty"], d, p)
                    if fk in fac_owner and fac_owner[fk][1] is not x:
                        errors.append(f"{x['faculty']} is double-booked on Day {DAYS[d]} hour {_hour_roman(p)} "
                                      f"({key_class(fac_owner[fk][0])} '{fac_owner[fk][1]['name']}' and "
                                      f"{key_class(key)} '{x['name']}').")
                    fac_owner[fk] = (key, x)
                if x.get("is_lab") and key_shift(key) not in SOFT_LAB_SHIFTS:
                    lab_use.setdefault((d, p), set()).add((key, id(x)))
    for (d, p), who in sorted(lab_use.items()):
        if len(who) > LAB_ROOMS:
            errors.append(f"Day {DAYS[d]} hour {_hour_roman(p)}: {len(who)} classes are in the lab - "
                          f"only {LAB_ROOMS} lab rooms exist.")
    # the same lab twice on one day
    per_day = {}
    for key, lst in sess.items():
        if key_shift(key) != shift:
            continue
        for x in lst:
            fx = x.get("fixed")
            if fx and x.get("is_lab"):
                k = (key, x["course_idx"], fx[0])
                per_day[k] = per_day.get(k, 0) + 1
    for (key, _ci, d), n in per_day.items():
        if n > 1:
            errors.append(f"{key_class(key)}: the same lab is placed twice on Day {DAYS[d]}.")


_CUSTOM_RUN_CACHE = {}

# The finished customized run is ALSO saved to a small file on disk. The
# memory cache above lives inside ONE server process only, so when the
# Student / Faculty / Exam request lands on another worker (or the worker was
# restarted) the whole GA used to run AGAIN (up to ~1 minute) and the hosting
# server cut the request off -> "Failed to fetch". With the file, any worker
# can pick the very same customized timetable up in a fraction of a second.
import tempfile
import pickle
_CUSTOM_DISK_DIR = os.path.join(tempfile.gettempdir(), "timetable_custom_runs")
try:
    _st = os.stat(os.path.abspath(__file__))
    _CODE_STAMP = f"{_st.st_size}-{int(_st.st_mtime)}"   # new code -> old files are ignored
except OSError:
    _CODE_STAMP = "0"


def _custom_disk_path(cache_key):
    h = hashlib.md5((repr(cache_key) + _CODE_STAMP).encode("utf-8")).hexdigest()
    return os.path.join(_CUSTOM_DISK_DIR, h + ".pkl")


def _custom_disk_load(cache_key):
    try:
        with open(_custom_disk_path(cache_key), "rb") as f:
            hit = pickle.load(f)
        return hit if isinstance(hit, tuple) and len(hit) == 2 else None
    except Exception:
        return None


def _custom_disk_save(cache_key, value):
    """Best effort - a failure here never breaks the timetable itself."""
    try:
        os.makedirs(_CUSTOM_DISK_DIR, exist_ok=True)
        path = _custom_disk_path(cache_key)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "wb") as f:
            pickle.dump(value, f, protocol=4)
        os.replace(tmp, path)
        files = sorted((os.path.join(_CUSTOM_DISK_DIR, n) for n in os.listdir(_CUSTOM_DISK_DIR)
                        if n.endswith(".pkl")), key=os.path.getmtime)
        for old in files[:-8]:          # keep only the 8 newest runs
            try:
                os.remove(old)
            except OSError:
                pass
    except Exception:
        pass


def _custom_run(shift, dept, term, pins, generations=150, pop_size=50, shared_lab=False):
    """Runs (or re-uses) the customized generation for these pins. Returns
    {"errors": [...]} when the pins cannot be honoured, otherwise
    {"errors": [], "runs": runs, "result": <same tuple as _run_shift_generation>}.
    The finished run is kept in memory, so the five timetable views of one
    customized run do not each have to run the GA again."""
    runs, errors = _parse_custom_pins(shift, dept, term, pins)
    group = SHIFT_GROUPS.get(shift, [shift])
    if not runs and not errors:
        errors.append("Nothing is filled in on the blueprint yet - choose at least one cell, "
                      "or use the normal Generate Timetable above.")
    touched = {(c, _norm_name(course)) for c, course, _k, _d, _p in runs}

    def hook(sess):
        for _sh in group:
            _pin_lab_adjustments(sess, _sh, term, skip=touched)
        _assign_custom_runs(sess, shift, runs, [])

    if not errors:
        # validation pass on a throwaway copy of the sessions (collects messages)
        probe = _build_group_sessions(group, dept, term)[2]
        for _sh in group:
            _pin_lab_adjustments(probe, _sh, term, skip=touched)
        _assign_custom_runs(probe, shift, runs, errors)
        if not errors:
            _check_fixed_conflicts(probe, shift, errors)
    if errors:
        seen = []
        for e in errors:
            if e not in seen:
                seen.append(e)
        return {"errors": seen}

    sig = json.dumps(sorted([c, course, d, list(p)] for c, course, _k, d, p in runs))
    extra = int(hashlib.md5(sig.encode("utf-8")).hexdigest(), 16) % (2 ** 32)
    data_seed = _build_group_sessions(group, dept, term)[5]      # changes when courses / faculty change
    cache_key = (shift, dept, term, bool(shared_lab), generations, pop_size, sig, data_seed)
    with _GEN_LOCK:
        hit = _CUSTOM_RUN_CACHE.get(cache_key)
        if hit is None:
            hit = _custom_disk_load(cache_key)       # computed earlier by another worker / before a restart
            if hit is not None:
                if len(_CUSTOM_RUN_CACHE) > 8:
                    _CUSTOM_RUN_CACHE.clear()
                _CUSTOM_RUN_CACHE[cache_key] = hit
        if hit is None:
            result = _run_shift_generation_locked(shift, dept, term, generations, pop_size, shared_lab,
                                                  session_hook=hook, seed_extra=extra)
            if len(_CUSTOM_RUN_CACHE) > 8:
                _CUSTOM_RUN_CACHE.clear()
            _CUSTOM_RUN_CACHE[cache_key] = (runs, result)
            _custom_disk_save(cache_key, (runs, result))
        else:
            runs, result = hit
    return {"errors": [], "runs": runs, "result": result}


def generate_custom_timetable(shift, dept, term, pins, generations=150, pop_size=50, shared_lab=False):
    """Master timetable where the cells in `pins` (Lab / Language / English,
    chosen by the user on the blueprint) are fixed and the GA fills the rest
    under all the usual rules. Returns {"errors": [...]} if the pins can't
    be honoured."""
    out = _custom_run(shift, dept, term, pins, generations, pop_size, shared_lab)
    if out["errors"]:
        return {"shift": shift, "department": dept, "term": term, "errors": out["errors"]}
    runs = out["runs"]
    class_names, all_courses, best_grids, best_score, best_unplaced, course_colors, lab_colors = out["result"]

    def cell_color(slot):
        if slot["is_lab"]:
            return lab_colors.get(slot["faculty"], LAB_CLR) if slot["faculty"] else LAB_CLR
        return course_colors.get(slot["faculty"], THEORY_CLR) if slot["faculty"] else THEORY_CLR

    days_json, _ = _master_table_json(shift, dept, term, best_grids, class_names, cell_color)
    unplaced_json = []
    for k, missing in (best_unplaced or {}).items():
        for sx in missing:
            unplaced_json.append({"class": key_class(k), "course": sx["name"], "faculty": short_faculty_name(sx["faculty"] or "")})
    return {
        "shift": shift, "department": dept, "term": term, "custom": True,
        "pinned_blocks": len(runs), "errors": [],
        "days": DAYS, "periods": PERIODS, "lunch_index": LUNCH_IDX,
        "days_json": days_json, "score": best_score, "unplaced": unplaced_json,
    }




def generate_lab_timetable(shift, dept, term, generations=150, pop_size=50, shared_lab=False, pins=None):
    """Same master layout as generate_all_timetable, but every non-lab
    cell is blanked so only Lab Hours remain. Mirrors _render_lab_combined."""
    class_names, all_courses, best_grids, best_score, best_unplaced, course_colors, lab_colors = (
        _run_shift_generation(shift, dept, term, generations, pop_size, shared_lab, pins=pins))

    def cell_color(slot):
        return lab_colors.get(slot["faculty"], LAB_CLR) if slot["faculty"] else LAB_CLR

    days_json, any_found = _master_table_json(shift, dept, term, best_grids, class_names, cell_color, lab_only=True)

    return {
        "shift": shift, "department": dept, "term": term,
        "days": DAYS, "periods": PERIODS, "lunch_index": LUNCH_IDX,
        "days_json": days_json, "any_found": any_found,
    }


def generate_lab_timetable_combined(dept, term, generations=150, pop_size=50, shared_lab=False):
    """Every shift's Lab Timetable (Shift 1, Shift 2 A, Shift 2 B)
    generated and returned TOGETHER as one bundle, so the app can show
    all three in ONE single combined table (the LAB_COMBINED_LABEL option
    in the Lab Timetable dropdown), laid out exactly like the Master
    Timetable. Each shift's own lab schedule is unaffected by this -
    `shared_lab` only controls whether the Shift 2 shifts' generation
    itself accounts for Shift 1's lab usage (see _run_shift_generation);
    the combining done here is purely for display/printing."""
    tables = {}
    for shift in SHIFT_LABELS:
        tables[shift] = generate_lab_timetable(shift, dept, term, generations, pop_size, shared_lab)
    return {
        "department": dept, "term": term, "shared_lab": shared_lab,
        "days": DAYS, "periods": PERIODS, "lunch_index": LUNCH_IDX,
        "shifts": list(SHIFT_LABELS), "tables": tables,
        "any_found": any(tables[s]["any_found"] for s in SHIFT_LABELS),
    }

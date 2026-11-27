"""
app.py — Flask web backend for the Automatic Timetable Generator.

This is the web version of the original Tkinter desktop app. It reuses
ga_engine.py (the untouched GA/scheduling logic extracted from the
desktop app) and exposes it as a small JSON API + one HTML page.

Run locally (PC only):
    pip install flask --break-system-packages   (if not already installed)
    python app.py
Then open http://127.0.0.1:5000 in a browser.

Run so your PHONE can reach it too (same WiFi as this PC):
    Just double-click Start_Timetable_App.bat in this folder (Windows).
    It starts the server, shows this PC's WiFi (LAN) IP address, and
    opens the app on the PC automatically. Type that same address into
    your phone's browser, e.g. http://192.168.1.7:5000 - see README.md
    for the one-time Windows Firewall step this needs.
"""
import csv
import functools
import io
import json
import os
import threading
import time
import uuid
from datetime import datetime

from flask import Flask, jsonify, render_template, request, session

import ga_engine

app = Flask(__name__)
# Needed so Flask can sign the admin-login session cookie. Can be
# overridden with an environment variable on Render if you want a
# different secret in production.
app.secret_key = os.environ.get("SECRET_KEY", "timetable-generator-admin-secret")

# ----------------------------------------------------------------
# Admin login (protects Settings -> Manage Faculty / Manage Course /
# Manage Dates). Change these two values to change the admin login.
# ----------------------------------------------------------------
ADMIN_USER_ID = "ADMINPYP"
ADMIN_PASSWORD = "ADMINPYP"


@app.route("/api/admin/login", methods=["POST"])
def api_admin_login():
    body = request.get_json(silent=True) or {}
    user_id = (body.get("user_id") or "").strip()
    password = body.get("password") or ""
    if user_id == ADMIN_USER_ID and password == ADMIN_PASSWORD:
        session["is_admin"] = True
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "Invalid User ID or Password"}), 401


# Staff login: User ID "CSC" with any 4-digit password.
STAFF_USER_ID = "CSC"


@app.route("/api/staff/login", methods=["POST"])
def api_staff_login():
    body = request.get_json(silent=True) or {}
    user_id = (body.get("user_id") or "").strip()
    password = (body.get("password") or "").strip()
    if user_id.upper() == STAFF_USER_ID and len(password) == 4 and password.isdigit():
        session["is_staff"] = True
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "Invalid User ID or Password (password must be 4 digits)"}), 401


@app.route("/api/staff/logout", methods=["POST"])
def api_staff_logout():
    session.pop("is_staff", None)
    return jsonify({"ok": True})


@app.route("/api/admin/logout", methods=["POST"])
def api_admin_logout():
    session.pop("is_admin", None)
    return jsonify({"ok": True})


def admin_required(fn):
    """Route decorator: blocks the request unless /api/admin/login was
    already called successfully in this browser session. Used on every
    Manage Faculty / Manage Course / Manage Dates read+write route."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            return jsonify({"error": "Admin login required"}), 401
        return fn(*args, **kwargs)
    return wrapper

# ----------------------------------------------------------------
# Settings / CSV management (Manage Faculty, Manage Course, Manage
# Dates screens). Each entry describes one editable CSV file: which
# columns it has (and their order on disk), and which columns are
# REQUIRED for a row to be kept (rows missing a required value are
# silently dropped, same as ga_engine already does when reading).
# ----------------------------------------------------------------
CSV_TABLES = {
    "faculty": {
        "filename": "faculty.csv",
        "columns": ["FacultyName"],
        "required": ["FacultyName"],
    },
    "courses": {
        "filename": "courses.csv",
        "columns": ["Shift", "Department", "Semester", "Class", "Course", "Faculty", "Hours"],
        "required": ["Shift", "Department", "Semester", "Class", "Course"],
    },
    "semester_dates": {
        "filename": "semester_dates.csv",
        "columns": ["Semester", "StartDate", "EndDate"],
        "required": ["Semester", "StartDate", "EndDate"],
    },
    "exam_dates": {
        "filename": "exam_dates.csv",
        "columns": ["ExamType", "Semester", "DayOrder", "Date", "Day"],
        "required": ["ExamType", "Semester", "DayOrder", "Date"],
    },
}


def _valid_semesters_for_class(class_name):
    """Semesters that really run for a class: [odd-term sem, even-term sem].
    e.g. PG 2nd Year -> ["III", "IV"], UG 3rd Year -> ["V", "VI"].
    A course row whose Semester is not in this list is never picked up by
    Overview or the timetable generator, so we never let one be saved."""
    year_key = ga_engine.CLASS_TO_YEARKEY.get(class_name, class_name)
    sems = [ga_engine.SEM_ODD.get(year_key), ga_engine.SEM_EVEN.get(year_key)]
    return [x for x in sems if x]


def _csv_path(table):
    return ga_engine._data_path(CSV_TABLES[table]["filename"])


@app.route("/api/settings/options")
def api_settings_options():
    """Dropdown options used by the Manage Course / Manage Dates
    'Add' forms on the Settings screens."""
    return jsonify({
        "shifts": ga_engine.SHIFT_LABELS,
        "departments": ga_engine.DEPARTMENTS,
        "classes_by_shift": ga_engine.SHIFT_CLASS_LIST,
        "semesters": ["I", "II", "III", "IV", "V", "VI"],
        "semesters_by_class": {
            c: _valid_semesters_for_class(c)
            for classes in ga_engine.SHIFT_CLASS_LIST.values() for c in classes
        },
        "terms": ["ODD", "EVEN"],
        "day_orders": ga_engine.DAYS,
        "exam_types": ga_engine.EXAM_TYPES,
        "faculty": ga_engine.FACULTIES,
    })


@app.route("/api/settings/<table>", methods=["GET"])
@admin_required
def api_settings_get(table):
    if table not in CSV_TABLES:
        return jsonify({"error": f"Unknown table '{table}'"}), 404
    cfg = CSV_TABLES[table]
    rows = []
    path = _csv_path(table)
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append({col: (row.get(col) or "").strip() for col in cfg["columns"]})
    return jsonify({"columns": cfg["columns"], "rows": rows})


@app.route("/api/settings/<table>", methods=["POST"])
@admin_required
def api_settings_save(table):
    if table not in CSV_TABLES:
        return jsonify({"error": f"Unknown table '{table}'"}), 404
    cfg = CSV_TABLES[table]
    body = request.get_json(silent=True) or {}
    incoming_rows = body.get("rows")
    if not isinstance(incoming_rows, list):
        return jsonify({"error": "'rows' must be a list"}), 400

    cleaned = []
    for row in incoming_rows:
        if not isinstance(row, dict):
            continue
        clean_row = {col: (row.get(col) or "").strip() for col in cfg["columns"]}
        if all(not clean_row[col] for col in cfg["required"]):
            continue  # fully-blank row, drop silently
        if any(not clean_row[col] for col in cfg["required"]):
            missing = [col for col in cfg["required"] if not clean_row[col]]
            return jsonify({"error": f"Row is missing required value(s): {', '.join(missing)}"}), 400
        cleaned.append(clean_row)

    if table == "courses":
        # Every saved course MUST land on a (shift, class, semester) that the
        # Overview + timetable generator actually reads. Otherwise the row
        # is saved but silently never shows up anywhere.
        problems = []
        for r in cleaned:
            r["Shift"] = ga_engine._SHIFT_NORM.get(ga_engine._norm_key(r["Shift"]), r["Shift"])
            r["Class"] = ga_engine._CLASS_NORM.get(ga_engine._norm_key(r["Class"]), r["Class"])
            r["Semester"] = r["Semester"].upper()
            if r["Shift"] not in ga_engine.SHIFT_LABELS:
                problems.append(f"'{r['Course']}': unknown Shift '{r['Shift']}'")
            elif r["Class"] not in ga_engine.SHIFT_CLASS_LIST.get(r["Shift"], []):
                problems.append(f"'{r['Course']}': {r['Class']} does not exist in {r['Shift']}")
            else:
                valid = _valid_semesters_for_class(r["Class"])
                if r["Semester"] not in valid:
                    problems.append(
                        f"'{r['Course']}' ({r['Class']}): Semester {r['Semester']} is wrong - "
                        f"choose {' or '.join(valid)}")
        if problems:
            more = f" (+{len(problems) - 5} more)" if len(problems) > 5 else ""
            return jsonify({"error": "Fix these rows first: " + "; ".join(problems[:5]) + more}), 400

    if table == "semester_dates":
        sems = {r["Semester"].strip().upper() for r in cleaned}
        if sems != {"ODD", "EVEN"}:
            return jsonify({"error": "semester_dates must have exactly one ODD row and one EVEN row"}), 400
        for r in cleaned:
            for key in ("StartDate", "EndDate"):
                try:
                    datetime.strptime(r[key], "%d-%m-%Y")
                except ValueError:
                    return jsonify({"error": f"'{r[key]}' is not a valid date (use DD-MM-YYYY)"}), 400

    if table == "exam_dates":
        for r in cleaned:
            r["Semester"] = r["Semester"].strip().upper()
            if r["Semester"] not in ("ODD", "EVEN"):
                return jsonify({"error": f"Semester must be ODD or EVEN, got '{r['Semester']}'"}), 400

    # Write the file, then try to reload it into ga_engine. If the new
    # data is bad in a way we didn't already catch above, restore the
    # previous file so the running app never ends up broken.
    path = _csv_path(table)
    backup = None
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            backup = f.read()

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cfg["columns"])
    writer.writeheader()
    for row in cleaned:
        writer.writerow(row)
    with open(path, "w", newline="", encoding="utf-8") as f:
        f.write(buf.getvalue())

    try:
        ga_engine.reload_data()
    except Exception as e:
        if backup is not None:
            with open(path, "w", encoding="utf-8") as f:
                f.write(backup)
            ga_engine.reload_data()
        return jsonify({"error": f"Could not save: {e}"}), 400

    return jsonify({"ok": True, "rows": cleaned})


@app.before_request
def _refresh_data_from_csv():
    """Re-reads all the CSV files before handling any request, so edits
    made to courses.csv / faculty.csv / semester_dates.csv / etc. while
    the server is running are picked up immediately - no server restart
    needed. See ga_engine.reload_data() for why this is necessary."""
    ga_engine.reload_data()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/meta")
def api_meta():
    """Dropdown options for the page: departments, shifts, terms."""
    return jsonify({
        "departments": ga_engine.DEPARTMENTS,
        "shifts": ga_engine.SHIFT_LABELS,
        "terms": ["ODD", "EVEN"],
        "lab_combined_label": ga_engine.LAB_COMBINED_LABEL,
    })


@app.route("/api/overview/faculty", methods=["POST"])
def api_overview_faculty():
    """Home > Overview > Faculty. Body: { "shift" }
    Returns every faculty teaching ANY class in that shift (both
    semesters combined) - no Class picker, no term picker, no GA run,
    just a straight read of courses.csv."""
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")

    if shift not in ga_engine.SHIFT_LABELS:
        return jsonify({"error": f"Unknown shift '{shift}'"}), 400

    faculty = ga_engine.list_faculty_for_shift_overview(shift, dept)
    return jsonify({"shift": shift, "faculty": faculty})


@app.route("/api/overview/courses", methods=["POST"])
def api_overview_courses():
    """Home > Overview > Course. Body: { "term", "shift", "class_name" }
    Returns [{name, faculty, hours, is_lab}, ...] for that
    term/shift/class - the papers straight out of courses.csv."""
    body = request.get_json(silent=True) or {}
    term = body.get("term") or "ODD"
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    class_name = body.get("class_name")

    if term not in ("ODD", "EVEN"):
        return jsonify({"error": f"Unknown term '{term}'"}), 400
    if shift not in ga_engine.SHIFT_LABELS:
        return jsonify({"error": f"Unknown shift '{shift}'"}), 400
    if not class_name or class_name not in ga_engine.SHIFT_CLASS_LIST.get(shift, []):
        return jsonify({"error": "Unknown class for this shift"}), 400

    courses = [dict(c, faculty=ga_engine.short_faculty_name(c.get("faculty") or ""))
               for c in ga_engine.default_course_list_for(shift, dept, class_name, term)]
    return jsonify({"term": term, "shift": shift, "class_name": class_name, "courses": courses})


@app.route("/api/overview/dates", methods=["POST"])
def api_overview_dates():
    """Home > Overview > Dates. Body: { "term", "category" }
    category is one of "College Dates" / "Internal 1" / "Internal 2" / "Model".
    "College Dates" returns {start, end} from semester_dates.csv; the
    exam categories return the rows for that (ExamType, Semester) from
    exam_dates.csv."""
    body = request.get_json(silent=True) or {}
    term = body.get("term") or "ODD"
    category = body.get("category") or "College Dates"

    if term not in ("ODD", "EVEN"):
        return jsonify({"error": f"Unknown term '{term}'"}), 400

    if category == "College Dates":
        rng = ga_engine.get_semester_date_range(term)
        return jsonify({"term": term, "category": category, "start": rng["start"], "end": rng["end"]})

    if category not in ga_engine.EXAM_TYPES:
        return jsonify({"error": f"Unknown category '{category}'"}), 400

    rows = ga_engine.get_exam_dates_overview(category, term)
    return jsonify({"term": term, "category": category, "rows": rows})


def _body_pins(body):
    """Pins of a CUSTOMIZED run (the cells picked on the Customize
    blueprint). When the front-end sends them along with a Master / Student /
    Faculty / Lab / Exam request, that view is built from the customized
    timetable instead of the normal one."""
    pins = body.get("pins")
    return pins if isinstance(pins, list) and pins else None


def _custom_or_error(fn, pins):
    """Runs fn(); a customized run whose pins cannot be honoured is reported
    as a normal 400 error instead of a server error."""
    try:
        return jsonify(fn())
    except ValueError as e:
        if pins:
            return jsonify({"error": str(e)}), 400
        raise


def _validate(shift, term):
    if shift not in ga_engine.SHIFT_LABELS:
        return f"Unknown shift '{shift}'"
    if term not in ("ODD", "EVEN"):
        return f"Unknown term '{term}'"
    return None


# ----------------------------------------------------------------
# FINALIZED timetables (what the normal "User" sees) and customize DRAFTS.
# Both are small JSON files kept next to the CSV files in data/, so they
# survive a server restart (on Render they last until the next deploy -
# see the note in README / the hand-over message).
# ----------------------------------------------------------------
FINALIZED_FILE = "finalized.json"
DRAFTS_FILE = "drafts.json"
MAX_DRAFTS = 5          # the 6th save pushes out the least recently USED draft
_STORE_LOCK = threading.RLock()


def _store_path(filename):
    return ga_engine._data_path(filename)


def _read_store(filename, default):
    path = _store_path(filename)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_store(filename, data):
    path = _store_path(filename)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _build_snapshot(shift, dept, term, shared_lab, pins):
    """Every view the User can open for ONE shift - Master, Student (each
    class), Faculty (each mam), Lab and Exam (each exam type) - taken from
    the very same generated (or customized) timetable the administrator is
    looking at, frozen at this moment."""
    all_data = ga_engine.generate_all_timetable(shift, dept, term, shared_lab=shared_lab, pins=pins)
    lab_data = ga_engine.generate_lab_timetable(shift, dept, term, shared_lab=shared_lab, pins=pins)
    classes = ga_engine.list_classes_for_shift(shift)
    faculty_names = ga_engine.list_faculty_for_shift(shift, dept, term)
    students = {
        c: ga_engine.generate_student_timetable(shift, dept, term, c, shared_lab=shared_lab, pins=pins)
        for c in classes
    }
    faculty = {
        f: ga_engine.generate_faculty_timetable(shift, dept, term, f, shared_lab=shared_lab, pins=pins)
        for f in faculty_names
    }
    exams = {
        t: ga_engine.generate_exam_timetable(shift, dept, term, t, shared_lab=shared_lab, pins=pins)
        for t in ga_engine.EXAM_TYPES
    }
    return {
        "shift": shift,
        "department": dept,
        "term": term,
        "customized": bool(pins),
        "finalized_at": datetime.now().strftime("%d-%m-%Y %H:%M"),
        "all": all_data,
        "lab": lab_data,
        "classes": classes,
        "students": students,
        "faculty_list": faculty_names,
        "faculty": faculty,
        "exam_types": list(ga_engine.EXAM_TYPES),
        "exams": exams,
    }


@app.route("/api/finalize", methods=["POST"])
@admin_required
def api_finalize():
    """Body: { shift, department, term, shared_lab, pins? }
    Freezes this shift's timetable (normal, or the customized one when
    `pins` is sent) so it shows up for the User."""
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    shared_lab = bool(body.get("shared_lab", False))
    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    pins = _body_pins(body)
    try:
        snap = _build_snapshot(shift, dept, term, shared_lab, pins)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    with _STORE_LOCK:
        store = _read_store(FINALIZED_FILE, {})
        if not isinstance(store, dict):
            store = {}
        store[shift] = snap
        _write_store(FINALIZED_FILE, store)
    return jsonify({"ok": True, "shift": shift, "customized": bool(pins),
                    "finalized_at": snap["finalized_at"]})


@app.route("/api/user/shifts")
def api_user_shifts():
    """Shift dropdown of the User's Timetable screen."""
    store = _read_store(FINALIZED_FILE, {})
    return jsonify({
        "shifts": ga_engine.SHIFT_LABELS,
        "finalized": [s for s in ga_engine.SHIFT_LABELS if isinstance(store, dict) and s in store],
    })


@app.route("/api/user/timetable", methods=["POST"])
def api_user_timetable():
    """Body: { shift } -> everything finalized for that shift."""
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    if shift not in ga_engine.SHIFT_LABELS:
        return jsonify({"error": f"Unknown shift '{shift}'"}), 400
    store = _read_store(FINALIZED_FILE, {})
    snap = store.get(shift) if isinstance(store, dict) else None
    if not snap:
        return jsonify({"error": f"No timetable has been finalized for {shift} yet."}), 404
    if body.get("role") == "student":
        # Students never get the Faculty Timetable.
        snap = {k: v for k, v in snap.items() if k not in ("faculty", "faculty_list")}
    return jsonify(snap)


def _load_drafts():
    data = _read_store(DRAFTS_FILE, {"drafts": []})
    drafts = data.get("drafts") if isinstance(data, dict) else None
    return drafts if isinstance(drafts, list) else []


def _draft_public(d):
    return {
        "id": d["id"],
        "label": d.get("label", ""),
        "saved_at": d.get("saved_at", ""),
        "params": d.get("params", {}),
        "pins": d.get("pins", []),
    }


def _sorted_drafts(drafts):
    return sorted(drafts, key=lambda d: d.get("last_used", 0), reverse=True)


@app.route("/api/drafts", methods=["GET"])
@admin_required
def api_drafts_list():
    with _STORE_LOCK:
        drafts = _sorted_drafts(_load_drafts())
    return jsonify({"drafts": [_draft_public(d) for d in drafts], "max": MAX_DRAFTS})


@app.route("/api/drafts", methods=["POST"])
@admin_required
def api_drafts_save():
    """Body: { shift, department, term, shared_lab, pins }. Keeps the
    MAX_DRAFTS most recently used drafts: saving one more removes the draft
    that has gone unused the longest."""
    body = request.get_json(silent=True) or {}
    pins = body.get("pins")
    if not isinstance(pins, list) or not pins:
        return jsonify({"error": "Nothing is filled in on the blueprint, so there is nothing to save."}), 400
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    clean_pins = []
    for p in pins:
        if not isinstance(p, dict):
            continue
        try:
            clean_pins.append({"class": str(p["class"]), "day": int(p["day"]),
                               "period": int(p["period"]), "course": str(p["course"])})
        except (KeyError, TypeError, ValueError):
            continue
    if not clean_pins:
        return jsonify({"error": "No valid cells to save."}), 400
    params = {"department": dept, "shift": shift, "term": term, "shared_lab": bool(body.get("shared_lab", False))}
    sig = json.dumps([params["department"], params["shift"], params["term"],
                      sorted([p["class"], p["day"], p["period"], p["course"]] for p in clean_pins)])
    now = time.time()
    with _STORE_LOCK:
        drafts = _load_drafts()
        for d in drafts:                      # same customization saved again: just refresh it
            if d.get("sig") == sig:
                d["last_used"] = now
                _write_store(DRAFTS_FILE, {"drafts": drafts})
                return jsonify({"ok": True, "duplicate": True, "draft": _draft_public(d), "count": len(drafts)})
        while len(drafts) >= MAX_DRAFTS:
            drafts.remove(min(drafts, key=lambda d: d.get("last_used", 0)))
        draft = {
            "id": uuid.uuid4().hex[:10],
            "sig": sig,
            "label": f"{shift} · {'Odd' if term == 'ODD' else 'Even'} Sem · {len(clean_pins)} slot(s)",
            "saved_at": datetime.now().strftime("%d-%m-%Y %H:%M"),
            "last_used": now,
            "params": params,
            "pins": clean_pins,
        }
        drafts.append(draft)
        _write_store(DRAFTS_FILE, {"drafts": drafts})
    return jsonify({"ok": True, "draft": _draft_public(draft), "count": len(drafts)})


@app.route("/api/drafts/<draft_id>/use", methods=["POST"])
@admin_required
def api_drafts_use(draft_id):
    """Opening a draft counts as using it (it moves to the front of the queue)."""
    with _STORE_LOCK:
        drafts = _load_drafts()
        for d in drafts:
            if d.get("id") == draft_id:
                d["last_used"] = time.time()
                _write_store(DRAFTS_FILE, {"drafts": drafts})
                return jsonify({"ok": True, "draft": _draft_public(d)})
    return jsonify({"error": "Draft not found"}), 404


@app.route("/api/generate", methods=["POST"])
def api_generate():
    """Runs the GA and returns one shift's full timetable (all its
    classes) as JSON, ready for the frontend to render as a table.

    Body (JSON, all optional):
        { "shift": "Shift 1", "department": "Computer Science", "term": "ODD" }
    """
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    shared_lab = bool(body.get("shared_lab", False))

    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400

    result = ga_engine.generate_shift_timetable(shift, dept, term, shared_lab=shared_lab)
    return jsonify(result)


@app.route("/api/all", methods=["POST"])
def api_all():
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    shared_lab = bool(body.get("shared_lab", False))
    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    pins = _body_pins(body)
    return _custom_or_error(
        lambda: ga_engine.generate_all_timetable(shift, dept, term, shared_lab=shared_lab, pins=pins), pins)


@app.route("/api/lab", methods=["POST"])
def api_lab():
    """Body: { "shift", "department", "term", "shared_lab" }
    `shift` can also be ga_engine.LAB_COMBINED_LABEL ("Shift 1 & Shift 2")
    - in that case both shifts' Lab Timetables are generated and
    returned together (use /api/lab-combined directly for the same
    result with clearer field names)."""
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    shared_lab = bool(body.get("shared_lab", False))

    if shift == ga_engine.LAB_COMBINED_LABEL:
        return jsonify(ga_engine.generate_lab_timetable_combined(dept, term, shared_lab=shared_lab))

    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    pins = _body_pins(body)
    return _custom_or_error(
        lambda: ga_engine.generate_lab_timetable(shift, dept, term, shared_lab=shared_lab, pins=pins), pins)


@app.route("/api/lab-combined", methods=["POST"])
def api_lab_combined():
    """Shift 1's and Shift 2's Lab Timetables together in one response,
    for the "Shift 1 & Shift 2" combined print/view option.
    Body: { "department", "term", "shared_lab" }
    """
    body = request.get_json(silent=True) or {}
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    shared_lab = bool(body.get("shared_lab", False))
    if term not in ("ODD", "EVEN"):
        return jsonify({"error": f"Unknown term '{term}'"}), 400
    return jsonify(ga_engine.generate_lab_timetable_combined(dept, term, shared_lab=shared_lab))


@app.route("/api/custom-blueprint", methods=["POST"])
def api_custom_blueprint():
    """Empty blueprint grid for the "Customize" option: classes of the shift
    and, per class, the Lab / Language / English courses that can be placed."""
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    return jsonify(ga_engine.custom_blueprint(shift, dept, term))


@app.route("/api/custom-generate", methods=["POST"])
def api_custom_generate():
    """Body: { shift, department, term, shared_lab,
               pins: [ {class, day (0-5), period (0-5), course}, ... ] }
    The pinned Lab / Language / English cells stay exactly where the user put
    them; every other slot is filled by the normal generator rules."""
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    shared_lab = bool(body.get("shared_lab", False))
    pins = body.get("pins") or []
    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    return jsonify(ga_engine.generate_custom_timetable(shift, dept, term, pins, shared_lab=shared_lab))


@app.route("/api/class-list", methods=["POST"])
def api_class_list():
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    return jsonify({"classes": ga_engine.list_classes_for_shift(shift)})


@app.route("/api/student", methods=["POST"])
def api_student():
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    class_name = body.get("class_name")
    shared_lab = bool(body.get("shared_lab", False))
    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    if not class_name:
        return jsonify({"error": "class_name is required"}), 400
    pins = _body_pins(body)
    return _custom_or_error(
        lambda: ga_engine.generate_student_timetable(shift, dept, term, class_name, shared_lab=shared_lab, pins=pins),
        pins)


@app.route("/api/faculty-list", methods=["POST"])
def api_faculty_list():
    """Faculty names to populate the Faculty Timetable dropdown, for the
    chosen shift/department/term.
    Body: { "shift", "department", "term" }
    """
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"

    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400

    return jsonify({"faculty": ga_engine.list_faculty_for_shift(shift, dept, term)})


@app.route("/api/faculty", methods=["POST"])
def api_faculty():
    """Runs the GA and returns ONE faculty's combined timetable across
    every class in the shift.
    Body: { "shift", "department", "term", "faculty" }
    """
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    faculty = body.get("faculty")
    shared_lab = bool(body.get("shared_lab", False))

    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    if not faculty:
        return jsonify({"error": "faculty is required"}), 400

    pins = _body_pins(body)
    return _custom_or_error(
        lambda: ga_engine.generate_faculty_timetable(shift, dept, term, faculty, shared_lab=shared_lab, pins=pins),
        pins)


@app.route("/api/exam-types")
def api_exam_types():
    return jsonify({"exam_types": ga_engine.EXAM_TYPES})


@app.route("/api/exam", methods=["POST"])
def api_exam():
    """Runs the GA and returns the cross-class Exam Timetable for one
    shift + exam type + term.
    Body: { "shift", "department", "term", "exam_type" }
    """
    body = request.get_json(silent=True) or {}
    shift = body.get("shift") or ga_engine.SHIFT_LABELS[0]
    dept = body.get("department") or (ga_engine.DEPARTMENTS[0] if ga_engine.DEPARTMENTS else "")
    term = body.get("term") or "ODD"
    exam_type = body.get("exam_type") or ga_engine.EXAM_TYPES[0]
    shared_lab = bool(body.get("shared_lab", False))

    err = _validate(shift, term)
    if err:
        return jsonify({"error": err}), 400
    if exam_type not in ga_engine.EXAM_TYPES:
        return jsonify({"error": f"Unknown exam_type '{exam_type}'"}), 400

    pins = _body_pins(body)
    return _custom_or_error(
        lambda: ga_engine.generate_exam_timetable(shift, dept, term, exam_type, shared_lab=shared_lab, pins=pins),
        pins)


@app.route("/api/day-order", methods=["POST"])
def api_day_order():
    """Looks up the Day Order / Week / Working-Days / Percentage for a
    single calendar date.
    Body: { "date": "DD-MM-YYYY" }  (or "YYYY-MM-DD" from a date picker)
    """
    body = request.get_json(silent=True) or {}
    date_str = body.get("date") or ""
    result = ga_engine.get_day_order_info(date_str)
    if not result.get("ok"):
        return jsonify({"error": result.get("error", "Invalid date")}), 400
    return jsonify(result)


def _lan_ip():
    """Best-effort guess at this PC's WiFi/LAN IP address (the one a
    phone on the same network would use), without actually sending any
    traffic anywhere."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    import os
    HOST = "0.0.0.0"   # listen on every network interface, not just this PC
    PORT = int(os.environ.get("PORT", 5000))  # cloud hosts assign PORT dynamically
    ip = _lan_ip()

    print("=" * 60)
    print("  Automatic Timetable Generator")
    print("  On this PC:      http://127.0.0.1:%d" % PORT)
    print("  On phone/other PCs on the SAME WiFi: http://%s:%d" % (ip, PORT))
    print("  (first time on this WiFi? allow the Windows Firewall")
    print("   prompt so other devices are allowed to connect)")
    print("=" * 60)

    try:
        # waitress = a proper production-grade server, more stable than
        # Flask's built-in dev server for something meant to stay running.
        from waitress import serve
        serve(app, host=HOST, port=PORT)
    except ImportError:
        # Fallback if waitress isn't installed yet - still works fine.
        app.run(host=HOST, port=PORT, debug=False)

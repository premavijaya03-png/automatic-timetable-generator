/* =====================================================================
   Automatic Timetable Generator — front-end logic
   Screens: home, timetable, dayorder, settings (+ 3 settings sub-pages)
   ===================================================================== */

// ---------------------------------------------------------------
// Screen navigation
// ---------------------------------------------------------------
const screens = document.querySelectorAll(".screen");
const navStack = ["screen-role"];

// Which role is active. "admin" (Staff > Administrator) gets Overview +
// Timetable + Day Order + Settings; "user" (Staff > User) gets the same
// screens WITHOUT Settings; "student" (Student button) gets what "user"
// gets, except the Faculty Timetable.
let appRole = null;

function showScreen(id) {
  screens.forEach((s) => s.classList.toggle("hidden", s.id !== id));
  window.scrollTo(0, 0);
}

// ---------------------------------------------------------------
// Wire our in-app screen stack to the real browser/phone History API.
// Without this, the phone's own back button (or a browser back
// gesture) has no history entry to land on and jumps straight out of
// the app instead of going back one in-app screen at a time. Every
// goTo() now also pushes a history entry; the phone's back button
// (and our own header back-arrow, via goBack -> history.back()) both
// end up firing the same "popstate" handler below, which is the only
// place that actually pops navStack and swaps the visible screen.
// ---------------------------------------------------------------
if (window.history && history.replaceState) {
  history.replaceState({ screenIndex: 0 }, "", "");
}

function goTo(id) {
  navStack.push(id);
  if (window.history && history.pushState) {
    history.pushState({ screenIndex: navStack.length - 1 }, "", "");
  }
  showScreen(id);
  onScreenEnter(id);
}

function _popNavOnce() {
  if (navStack.length > 1) navStack.pop();
  const id = navStack[navStack.length - 1];
  showScreen(id);
  if (id === "screen-home") loadHomeDayOrderWidget();
  // Back on the welcome screen: the admin session ends, so opening
  // Administrator again always asks for the User ID / Password afresh.
  if (id === "screen-role") resetRole();
}

function goBack() {
  if (navStack.length <= 1) return;
  if (window.history && history.pushState) {
    history.back(); // triggers the popstate handler below
  } else {
    _popNavOnce();
  }
}

window.addEventListener("popstate", () => {
  _popNavOnce();
});

document.querySelectorAll("[data-nav]").forEach((btn) => {
  btn.addEventListener("click", () => goTo(btn.dataset.nav));
});
document.querySelectorAll("[data-back]").forEach((btn) => {
  btn.addEventListener("click", goBack);
});

function onScreenEnter(id) {
  if (id === "screen-home") loadHomeDayOrderWidget();
  if (id === "screen-timetable") loadMetaOnce();
  if (id === "screen-user-timetable") { applyStudentRestrictions(); loadUserTimetableMeta(); }
  if (id === "screen-dayorder") autoLoadTodayDayOrder();
  if (id === "screen-settings-faculty") loadFacultySettings();
  if (id === "screen-settings-course") loadCourseSettings();
  if (id === "screen-settings-dates") loadDatesSettings();
  if (id === "screen-overview-faculty") loadOverviewFacultyMeta();
  if (id === "screen-overview-course") loadOverviewCourseMeta();
  if (id === "screen-overview-dates") loadOverviewDatesMeta();
}

// ---------------------------------------------------------------
// TIMETABLE screen
// ---------------------------------------------------------------
const deptSelect = document.getElementById("tt-dept");
const shiftSelect = document.getElementById("tt-shift");
const termSelect = document.getElementById("tt-term");
const sharedLabCheckbox = document.getElementById("tt-shared-lab");
const generateBtn = document.getElementById("generateBtn");
const finalizeBtn = document.getElementById("finalizeBtn");
const finalizeStatus = document.getElementById("finalizeStatus");
const statusEl = document.getElementById("status");
let outputEl = document.getElementById("output");   // `let`: renderInto() points it at another container for one call
const downloadRow = document.getElementById("downloadRow");
const downloadBtn = document.getElementById("downloadBtn");
const ttSubPanel = document.getElementById("ttSubPanel");
const subtypeButtons = document.querySelectorAll(".subtype-btn");

const VIEW_TITLES = {
  all: "Master Timetable",
  student: "Student Timetable",
  faculty: "Faculty Timetable",
  lab: "Lab Timetable",
  exam: "Exam Timetable",
};

let metaLoaded = false;
let hasGenerated = false;
let activeView = null;
let genParams = null; // {department, shift, term, shared_lab} used for the last successful generate
let cache = { all: null, lab: null, classes: [], faculty: [], examTypes: [] };
let LAB_COMBINED_LABEL = "Shift 1, Shift 2 A & Shift 2 B"; // overwritten from /api/meta once loaded
let allShifts = []; // every shift, from /api/meta

async function loadMetaOnce() {
  if (metaLoaded) return;
  const res = await fetch("/api/meta");
  const meta = await res.json();
  deptSelect.innerHTML = meta.departments.map((d) => `<option value="${d}">${d}</option>`).join("");
  allShifts = meta.shifts || [];
  shiftSelect.innerHTML = allShifts.map((s) => `<option value="${s}">${s}</option>`).join("");
  if (meta.lab_combined_label) LAB_COMBINED_LABEL = meta.lab_combined_label;
  metaLoaded = true;
}

async function callJson(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || `Server error (${res.status})`);
  return res.json();
}

async function runGenerate() {
  generateBtn.disabled = true;
  finalizeBtn.disabled = true;
  finalizeStatus.textContent = "";
  statusEl.textContent = "Running genetic algorithm... this can take a few seconds.";
  outputEl.innerHTML = "";
  ttSubPanel.innerHTML = "";
  downloadRow.classList.add("hidden");
  activeView = null;
  subtypeButtons.forEach((b) => b.classList.remove("active"));

  const base = { department: deptSelect.value, shift: shiftSelect.value, term: termSelect.value, shared_lab: !!sharedLabCheckbox.checked };

  try {
    const [allData, labData, classData, facultyData, examRes] = await Promise.all([
      callJson("/api/all", base),
      callJson("/api/lab", base),
      callJson("/api/class-list", { shift: base.shift }),
      callJson("/api/faculty-list", base),
      fetch("/api/exam-types").then((r) => r.json()),
    ]);

    cache.all = allData;
    cache.lab = labData;
    cache.classes = classData.classes || [];
    cache.faculty = facultyData.faculty || [];
    cache.examTypes = examRes.exam_types || [];
    genParams = base;
    hasGenerated = true;

    subtypeButtons.forEach((b) => (b.disabled = false));
    finalizeBtn.disabled = false;
    statusEl.textContent = `Ready — ${base.shift}, ${base.department}, ${base.term === "ODD" ? "Odd" : "Even"} Semester. Tap a timetable below.`;
  } catch (e) {
    statusEl.textContent = `Error: ${e.message}`;
  } finally {
    generateBtn.disabled = false;
  }
}
generateBtn.addEventListener("click", runGenerate);

async function doFinalize(btn, statusNode, params, pins) {
  btn.disabled = true;
  statusNode.className = "status";
  statusNode.textContent = "Finalizing... please wait.";
  try {
    const body = pins && pins.length ? { ...params, pins } : { ...params };
    const res = await callJson("/api/finalize", body);
    statusNode.textContent = `✅ Finalized — ${res.shift}${res.customized ? " (customized)" : ""} timetable is now visible to Users.`;
  } catch (e) {
    statusNode.textContent = `Error: ${e.message}`;
  } finally {
    btn.disabled = false;
  }
}
finalizeBtn.addEventListener("click", () => {
  if (genParams) doFinalize(finalizeBtn, finalizeStatus, genParams, null);
});

function selectSubtype(view) {
  if (!hasGenerated) return;
  activeView = view;
  subtypeButtons.forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  outputEl.innerHTML = "";
  downloadRow.classList.add("hidden");
  statusEl.textContent = "";
  renderSubPanel(view);
}
subtypeButtons.forEach((b) => b.addEventListener("click", () => selectSubtype(b.dataset.view)));

function renderSubPanel(view) {
  if (view === "all") {
    ttSubPanel.innerHTML = "";
    renderAllTimetable(cache.all);
    downloadRow.classList.remove("hidden");
    return;
  }
  if (view === "lab") {
    const labOptions = (allShifts.length ? allShifts : ["Shift 1"])
      .map((s) => `<option value="${s}">${s}</option>`)
      .join("") + `<option value="${LAB_COMBINED_LABEL}">${LAB_COMBINED_LABEL} (combined)</option>`;
    ttSubPanel.innerHTML = `
      <div class="sub-panel">
        <h3 class="panel-title">Lab Timetable</h3>
        <div class="field-row">
          <label>View
            <select id="subLabSelect">${labOptions}</select>
          </label>
        </div>
        <button class="show-btn" id="subShowBtn">Show Timetable</button>
      </div>`;
    document.getElementById("subLabSelect").value = genParams.shift;
    document.getElementById("subShowBtn").addEventListener("click", async () => {
      const labView = document.getElementById("subLabSelect").value;
      statusEl.textContent = "Loading...";
      try {
        if (labView === LAB_COMBINED_LABEL) {
          const data = await callJson("/api/lab-combined", {
            department: genParams.department, term: genParams.term, shared_lab: genParams.shared_lab,
          });
          renderLabTimetableCombined(data);
        } else {
          const data = await callJson("/api/lab", {
            department: genParams.department, term: genParams.term, shift: labView, shared_lab: genParams.shared_lab,
          });
          renderLabTimetable(data);
        }
        downloadRow.classList.remove("hidden");
        statusEl.textContent = "";
      } catch (e) {
        statusEl.textContent = `Error: ${e.message}`;
      }
    });
    // Show the already-generated shift's lab data right away, no extra tap needed.
    renderLabTimetable(cache.lab);
    downloadRow.classList.remove("hidden");
    return;
  }
  if (view === "student") {
    ttSubPanel.innerHTML = `
      <div class="sub-panel">
        <h3 class="panel-title">Student Timetable</h3>
        <div class="field-row">
          <label>Class
            <select id="subClassSelect">${cache.classes.map((c) => `<option value="${c}">${c}</option>`).join("") || "<option>No classes</option>"}</select>
          </label>
        </div>
        <button class="show-btn" id="subShowBtn">Show Timetable</button>
      </div>`;
    document.getElementById("subShowBtn").addEventListener("click", async () => {
      const className = document.getElementById("subClassSelect").value;
      if (!className) return;
      statusEl.textContent = "Loading...";
      try {
        const data = await callJson("/api/student", { ...genParams, class_name: className });
        renderStudentTimetable(data);
        downloadRow.classList.remove("hidden");
        statusEl.textContent = "";
      } catch (e) {
        statusEl.textContent = `Error: ${e.message}`;
      }
    });
    return;
  }
  if (view === "faculty") {
    ttSubPanel.innerHTML = `
      <div class="sub-panel">
        <h3 class="panel-title">Faculty Timetable</h3>
        <div class="field-row">
          <label>Faculty
            <select id="subFacultySelect">${cache.faculty.map((f) => `<option value="${f}">${f}</option>`).join("") || "<option value=''>No faculty found</option>"}</select>
          </label>
        </div>
        <button class="show-btn" id="subShowBtn" ${cache.faculty.length ? "" : "disabled"}>Show Timetable</button>
      </div>`;
    document.getElementById("subShowBtn").addEventListener("click", async () => {
      const faculty = document.getElementById("subFacultySelect").value;
      if (!faculty) return;
      statusEl.textContent = "Loading...";
      try {
        const data = await callJson("/api/faculty", { ...genParams, faculty });
        renderFacultyTimetable(data);
        downloadRow.classList.remove("hidden");
        statusEl.textContent = "";
      } catch (e) {
        statusEl.textContent = `Error: ${e.message}`;
      }
    });
    return;
  }
  if (view === "exam") {
    ttSubPanel.innerHTML = `
      <div class="sub-panel">
        <h3 class="panel-title">Exam Timetable</h3>
        <div class="field-row">
          <label>Exam Type
            <select id="subExamSelect">${cache.examTypes.map((t) => `<option value="${t}">${t}</option>`).join("")}</select>
          </label>
        </div>
        <button class="show-btn" id="subShowBtn">Show Timetable</button>
      </div>`;
    document.getElementById("subShowBtn").addEventListener("click", async () => {
      const examType = document.getElementById("subExamSelect").value;
      statusEl.textContent = "Loading...";
      try {
        const data = await callJson("/api/exam", { ...genParams, exam_type: examType });
        renderExamTimetable(data);
        downloadRow.classList.remove("hidden");
        statusEl.textContent = "";
      } catch (e) {
        statusEl.textContent = `Error: ${e.message}`;
      }
    });
    return;
  }
}

function periodHeaderRow(periods) {
  return "<tr><th>Day / Time</th>" + periods.map((p) => `<th>${p === "LUNCH" ? "LUNCH BREAK" : p}</th>`).join("") + "</tr>";
}

function cellHtml(cell) {
  if (cell.lunch) return `<td class="lunch">🍽 Lunch</td>`;
  if (cell.empty) return `<td class="empty">—</td>`;
  const facultyLine = cell.faculty ? `<span class="faculty-name">${cell.faculty}</span>` : "";
  const noLab = cell.no_lab ? ` <span class="no-lab-note">(No Lab)</span>` : "";
  return `<td colspan="${cell.colspan}">
      <span class="course-name">${cell.name}${noLab}</span>${facultyLine}
    </td>`;
}

function makeTable(periods) {
  const table = document.createElement("table");
  table.className = "timetable";
  const thead = document.createElement("thead");
  thead.innerHTML = periodHeaderRow(periods);
  table.appendChild(thead);
  return table;
}

function wrapScroll(table) {
  const wrap = document.createElement("div");
  wrap.className = "timetable-scroll";
  wrap.appendChild(table);
  return wrap;
}

// ---------- Master ("All") Timetable ----------
function renderAllTimetable(data) {
  outputEl.innerHTML = "";
  const scoreLine = document.createElement("p");
  scoreLine.className = "score-line";
  scoreLine.textContent =
    data.score === 0
      ? `${data.shift} — ✅ perfect schedule (no clashes)`
      : `${data.shift} — ⚠️ penalty score ${data.score} (some soft preferences unmet)`;
  outputEl.appendChild(scoreLine);

  if (data.unplaced && data.unplaced.length) {
    const warn = document.createElement("div");
    warn.className = "unplaced-warning";
    warn.innerHTML =
      "<strong>Could not be fully scheduled:</strong><br>" +
      data.unplaced.map((u) => `• ${u.class}: ${u.course}${u.faculty ? ` (${u.faculty})` : ""}`).join("<br>");
    outputEl.appendChild(warn);
  }

  const block = document.createElement("div");
  block.className = "class-block";
  const table = document.createElement("table");
  table.className = "timetable";
  const thead = document.createElement("thead");
  thead.innerHTML =
    "<tr><th>Day</th><th>Class</th>" +
    data.periods.map((p) => `<th>${p === "LUNCH" ? "LUNCH BREAK" : p}</th>`).join("") +
    "</tr>";
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  data.days_json.forEach((dayBlock) => {
    dayBlock.class_rows.forEach((crow, idx) => {
      const tr = document.createElement("tr");
      let html = "";
      if (idx === 0) html += `<td class="daycell" rowspan="${dayBlock.class_rows.length}">${dayBlock.day}</td>`;
      html += `<td class="classcell">${crow.class_abbr}</td>`;
      html += crow.cells.map(cellHtml).join("");
      tr.innerHTML = html;
      tbody.appendChild(tr);
    });
  });
  table.appendChild(tbody);
  block.appendChild(wrapScroll(table));
  outputEl.appendChild(block);
}

// ---------- Lab Timetable ----------
function buildLabBlock(data, titleText) {
  const block = document.createElement("div");
  block.className = "class-block";
  if (titleText) {
    const heading = document.createElement("h3");
    heading.textContent = titleText;
    block.appendChild(heading);
  }
  if (!data.any_found) {
    const msg = document.createElement("p");
    msg.className = "unplaced-warning";
    msg.textContent = "No Lab Hours found in this shift's generated timetable.";
    block.appendChild(msg);
    return block;
  }
  const table = document.createElement("table");
  table.className = "timetable";
  const thead = document.createElement("thead");
  thead.innerHTML =
    "<tr><th>Day</th><th>Class</th>" +
    data.periods.map((p) => `<th>${p === "LUNCH" ? "LUNCH BREAK" : p}</th>`).join("") +
    "</tr>";
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  data.days_json.forEach((dayBlock) => {
    dayBlock.class_rows.forEach((crow, idx) => {
      const tr = document.createElement("tr");
      let html = "";
      if (idx === 0) html += `<td class="daycell" rowspan="${dayBlock.class_rows.length}">${dayBlock.day}</td>`;
      html += `<td class="classcell">${crow.class_abbr}</td>`;
      html += crow.cells.map(cellHtml).join("");
      tr.innerHTML = html;
      tbody.appendChild(tr);
    });
  });
  table.appendChild(tbody);
  block.appendChild(wrapScroll(table));
  return block;
}

function renderLabTimetable(data) {
  outputEl.innerHTML = "";
  outputEl.appendChild(buildLabBlock(data, null));
}

function renderLabTimetableCombined(data) {
  outputEl.innerHTML = "";
  const shifts = data.shifts || [];

  if (!data.any_found) {
    const block = document.createElement("div");
    block.className = "class-block";
    const msg = document.createElement("p");
    msg.className = "unplaced-warning";
    msg.textContent = "No Lab Hours found in any shift's generated timetable.";
    block.appendChild(msg);
    outputEl.appendChild(block);
    return;
  }

  const block = document.createElement("div");
  block.className = "class-block";
  const heading = document.createElement("h3");
  heading.textContent = `${shifts.join(", ")} — Lab Timetable`;
  block.appendChild(heading);

  const table = document.createElement("table");
  table.className = "timetable";
  const thead = document.createElement("thead");
  thead.innerHTML =
    "<tr><th>Day</th><th>Class</th>" +
    data.periods.map((p) => `<th>${p === "LUNCH" ? "LUNCH BREAK" : p}</th>`).join("") +
    "</tr>";
  table.appendChild(thead);

  // One block of rows per day, exactly like the Master Timetable, with
  // every shift's classes stacked inside that day.
  const tbody = document.createElement("tbody");
  data.days.forEach((day, d_i) => {
    const rows = [];
    shifts.forEach((shift) => {
      const tbl = data.tables[shift];
      if (!tbl || !tbl.days_json[d_i]) return;
      tbl.days_json[d_i].class_rows.forEach((r) => {
        rows.push({ ...r, class_abbr: `${r.class_abbr} (${shift})` });
      });
    });
    if (!rows.length) return;
    rows.forEach((crow, idx) => {
      const tr = document.createElement("tr");
      let html = "";
      if (idx === 0) html += `<td class="daycell" rowspan="${rows.length}">${day}</td>`;
      html += `<td class="classcell">${crow.class_abbr}</td>`;
      html += crow.cells.map(cellHtml).join("");
      tr.innerHTML = html;
      tbody.appendChild(tr);
    });
  });
  table.appendChild(tbody);
  block.appendChild(wrapScroll(table));
  outputEl.appendChild(block);
}

// ---------- Student Timetable ----------
function renderStudentTimetable(data) {
  outputEl.innerHTML = "";
  if (!data.found) {
    const msg = document.createElement("p");
    msg.className = "unplaced-warning";
    msg.textContent = "No timetable generated for this class yet.";
    outputEl.appendChild(msg);
    return;
  }
  const block = document.createElement("div");
  block.className = "class-block";
  const heading = document.createElement("h3");
  heading.textContent = `${data.shift} — ${data.class}`;
  block.appendChild(heading);

  const table = makeTable(data.periods);
  const tbody = document.createElement("tbody");
  data.rows.forEach((row) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td class="daycell">${row.day}</td>` + row.cells.map(cellHtml).join("");
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  block.appendChild(wrapScroll(table));
  outputEl.appendChild(block);
}

// ---------- Faculty Timetable ----------
function facultyCellHtml(cell, freeColor) {
  if (cell.lunch) return `<td class="lunch">🍽 Lunch</td>`;
  if (cell.free) return `<td>-</td>`;
  return `<td colspan="${cell.colspan}">
      <span class="course-name">${cell.class_abbr}</span>
      <span class="faculty-name">${cell.name}</span>
    </td>`;
}

function renderFacultyTimetable(data) {
  outputEl.innerHTML = "";
  const heading = document.createElement("p");
  heading.className = "score-line";
  heading.textContent = `${data.faculty} — ${data.shift}, ${data.department}`;
  outputEl.appendChild(heading);

  const block = document.createElement("div");
  block.className = "class-block";
  const table = makeTable(data.periods);
  const tbody = document.createElement("tbody");
  data.grid.forEach((row) => {
    const tr = document.createElement("tr");
    tr.innerHTML =
      `<td class="daycell">${row.day}</td>` +
      row.cells.map((c) => facultyCellHtml(c, data.free_color)).join("");
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  block.appendChild(wrapScroll(table));
  outputEl.appendChild(block);

  // Workload report under the timetable (Class / Subject / Hours / TOTAL).
  // It sits inside #output, so the Download button saves it with the table.
  if (data.report) outputEl.appendChild(buildFacultyReport(data.report));
}

function buildFacultyReport(report) {
  const esc = (t) => String(t == null ? "" : t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const wrap = document.createElement("div");
  wrap.className = "faculty-report";
  const rows = (report.rows || []).map((r) =>
    `<tr><td class="fr-class">${esc(r.class_abbr)}</td><td class="fr-subject">${esc(String(r.subject).toUpperCase())}</td><td class="fr-hours">${esc(r.hours)}</td></tr>`
  ).join("");
  wrap.innerHTML = `
    <table>
      <thead>
        <tr><th colspan="3" class="fr-name">${esc(report.faculty)}</th></tr>
        <tr><th>Class</th><th>Subject</th><th>Hours</th></tr>
      </thead>
      <tbody>
        ${rows || `<tr><td colspan="3" class="fr-empty">No papers assigned</td></tr>`}
        <tr class="fr-total"><td colspan="2">TOTAL</td><td class="fr-hours">${esc(report.total)}</td></tr>
      </tbody>
    </table>`;
  return wrap;
}

// ---------- Exam Timetable ----------
function renderExamTimetable(data) {
  outputEl.innerHTML = "";
  if (!data.date_rows || !data.date_rows.length) {
    const msg = document.createElement("p");
    msg.className = "unplaced-warning";
    msg.textContent = `No dates found for "${data.exam_type}" (${data.term} Semester) in exam_dates.csv. Add rows in Settings → Manage Dates → Exam Dates.`;
    outputEl.appendChild(msg);
    return;
  }

  const block = document.createElement("div");
  block.className = "class-block";
  const heading = document.createElement("h3");
  heading.textContent = `${data.exam_type} — ${data.shift}`;
  block.appendChild(heading);

  const table = document.createElement("table");
  table.className = "timetable";
  const thead = document.createElement("thead");
  thead.innerHTML =
    "<tr><th>Date</th>" +
    data.classes.map((c) => `<th>${data.class_abbr[c] || c}</th>`).join("") +
    "</tr>";
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  data.rows.forEach((row) => {
    const tr = document.createElement("tr");
    let cells = `<td class="daycell">${row.date}${row.day ? `<br>${row.day}` : ""}${row.day_order ? `<br>${row.day_order}` : ""}</td>`;
    data.classes.forEach((cname) => {
      const entries = row.cells[cname] || [];
      if (!entries.length) {
        cells += `<td class="empty">---</td>`;
      } else {
        const html = entries
          .map((e) => `<div><b>${e.course}</b><br>${e.faculty || "-"}${e.hour_label ? `<br>${e.hour_label}` : ""}</div>`)
          .join("<hr style='opacity:0.3'>");
        cells += `<td>${html}</td>`;
      }
    });
    tr.innerHTML = cells;
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  block.appendChild(wrapScroll(table));
  outputEl.appendChild(block);
}

// ---------- Download (standalone HTML file) ----------
const DOWNLOAD_TABLE_CSS = `
  body{font-family:Arial,Helvetica,sans-serif;margin:24px;color:#000;background:#fff;}
  h1{font-size:18px;color:#000;margin:0 0 4px;}
  h2.section-title{font-size:16px;color:#000;margin:26px 0 8px;page-break-before:always;}
  .meta{font-size:12px;color:#000;margin:0 0 18px;}
  .class-block{margin-bottom:24px;}
  .class-block h2,.class-block h3{background:#fff;color:#000;margin:0;padding:8px 6px;font-size:15px;}
  table.timetable{border-collapse:collapse;width:100%;}
  table.timetable th,table.timetable td{border:1px solid #000;padding:8px 6px;text-align:center;font-size:12px;vertical-align:middle;background:#fff;color:#000;}
  table.timetable thead th{font-weight:bold;}
  table.timetable td.daycell,table.timetable td.classcell,table.timetable td.lunch{font-weight:bold;}
  table.timetable td .course-name{font-weight:bold;display:block;}
  table.timetable td .faculty-name{display:block;font-size:10.5px;}
  .score-line{font-size:13px;color:#000;margin-bottom:10px;}
  .faculty-report{margin-top:22px;}
  .faculty-report table{border-collapse:collapse;width:100%;max-width:720px;margin:0 auto;}
  .faculty-report th,.faculty-report td{border:1px solid #000;padding:7px 10px;font-size:13px;color:#000;}
  .faculty-report th{background:#fff;font-weight:bold;text-align:center;}
  .faculty-report th.fr-name{font-size:15px;}
  .faculty-report td.fr-class{text-align:left;width:22%;}
  .faculty-report td.fr-subject{text-align:left;}
  .faculty-report td.fr-hours{text-align:center;width:16%;}
  .faculty-report tr.fr-total td{font-weight:bold;text-align:right;}
  .faculty-report tr.fr-total td.fr-hours{text-align:center;}
  .faculty-report td.fr-empty{text-align:center;}
  .faculty-report{page-break-inside:avoid;}
  .unplaced-warning{border:1px solid #000;color:#000;padding:10px 14px;margin-bottom:14px;font-size:12.5px;}
  .day-order-box{border:1px solid #000;padding:16px 20px;}
  .day-order-box h3{background:none;color:#000;padding:0 0 10px;font-size:17px;}
  .day-order-body p{margin:6px 0;font-size:13.5px;}
  @media print { body{margin:8px;} }
`;

function slugify(text) {
  return (text || "file").toString().trim().replace(/[^a-z0-9]+/gi, "_").replace(/^_+|_+$/g, "");
}

function downloadFilename() {
  const parts = [VIEW_TITLES[activeView] || "Timetable"];
  if (genParams) parts.push(genParams.shift);
  return slugify(parts.join("_")) + ".html";
}

function triggerDownload() {
  if (!outputEl.innerHTML.trim()) return;
  const title = VIEW_TITLES[activeView] || "Timetable";
  const stamp = new Date().toLocaleString();
  const fullHtml = `<!DOCTYPE html><html><head><meta charset="UTF-8">
<title>${title}</title>
<style>${DOWNLOAD_TABLE_CSS}</style>
</head><body>
<h1>${title}</h1>
<p class="meta">Automatic Timetable Generator — downloaded ${stamp}</p>
${outputEl.innerHTML}
</body></html>`;

  const blob = new Blob([fullHtml], { type: "text/html" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = downloadFilename();
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
downloadBtn.addEventListener("click", triggerDownload);

// ---------------------------------------------------------------
// DAY ORDER screen
// ---------------------------------------------------------------
const dayOrderDate = document.getElementById("dayOrderDate");
const checkDayOrderBtn = document.getElementById("checkDayOrderBtn");
const doStatus = document.getElementById("doStatus");
const doOutput = document.getElementById("doOutput");

checkDayOrderBtn.addEventListener("click", () => runDayOrderCheck());

async function runDayOrderCheck() {
  if (!dayOrderDate.value) {
    const today = new Date();
    dayOrderDate.value = today.toISOString().slice(0, 10);
  }
  doStatus.textContent = "Checking...";
  doOutput.innerHTML = "";
  try {
    const data = await callJson("/api/day-order", { date: dayOrderDate.value });
    renderDayOrder(data);
    doStatus.textContent = "";
  } catch (e) {
    doStatus.textContent = `Error: ${e.message}`;
  }
}

// Auto-show TODAY's Day Order the moment this screen opens - same idea
// as a phone showing today's date by itself, no tap needed. The date
// box is reset to today every time you come back to this screen; pick
// a different date + "Check Day Order" any time to look up another day.
function autoLoadTodayDayOrder() {
  const today = new Date();
  dayOrderDate.value = today.toISOString().slice(0, 10);
  runDayOrderCheck();
}

function renderDayOrder(data) {
  doOutput.innerHTML = "";
  const box = document.createElement("div");
  box.className = "class-block day-order-box";

  const heading = document.createElement("h3");
  heading.textContent = data.is_holiday
    ? `${data.date} — ${data.weekday} (Holiday)`
    : `${data.date} — ${data.weekday}`;
  box.appendChild(heading);

  const body = document.createElement("div");
  body.className = "day-order-body";

  const dayOrderLine = data.is_holiday
    ? `Day Order: <b>Holiday</b> (${data.holiday_reason})`
    : `Day Order: <b>${data.day_order}</b>`;
  const lines = [
    `Semester: ${data.semester}`,
    dayOrderLine,
    `Week: ${data.week_no}`,
    `No. of Working Days: ${data.working_done}`,
    `Balance Working Days: ${data.remaining}`,
    `Semester Completed: <b>${data.percent}%</b> (${data.working_done}/${data.total_working_days} working days)`,
  ];

  body.innerHTML = lines.map((l) => `<p>${l}</p>`).join("");
  box.appendChild(body);

  const barWrap = document.createElement("div");
  barWrap.className = "day-order-progress";
  const bar = document.createElement("div");
  bar.className = "day-order-progress-fill";
  bar.style.width = `${Math.min(100, data.percent)}%`;
  barWrap.appendChild(bar);
  box.appendChild(barWrap);

  doOutput.appendChild(box);
}

// ---------------------------------------------------------------
// HOME screen — "Today's Day Order" widget
// Shows today's Day Order right on the home screen automatically
// (no tap needed), and re-checks it whenever the app becomes visible
// again (e.g. reopened the next day) so it always reflects "today".
// ---------------------------------------------------------------
const homeDayOrderWidget = document.getElementById("homeDayOrderWidget");
let homeDoLastDate = null;

async function loadHomeDayOrderWidget() {
  if (!homeDayOrderWidget) return;
  const today = new Date();
  const todayStr = today.toISOString().slice(0, 10);
  homeDoLastDate = todayStr;
  homeDayOrderWidget.innerHTML = `<div class="home-do-widget loading">Checking today's Day Order…</div>`;
  try {
    const data = await callJson("/api/day-order", { date: todayStr });
    renderHomeDayOrderWidget(data);
  } catch (e) {
    homeDayOrderWidget.innerHTML = `<div class="home-do-widget loading">Day Order unavailable</div>`;
  }
}

function renderHomeDayOrderWidget(data) {
  const dateLabel = `${data.date} — ${data.weekday}`;
  const orderHtml = data.is_holiday
    ? `<span class="home-do-order holiday">Holiday</span>`
    : `<span class="home-do-order">Day ${data.day_order}</span>`;
  homeDayOrderWidget.innerHTML = `
    <div class="home-do-widget">
      <div class="home-do-left">
        <span class="home-do-date">${dateLabel}</span>
      </div>
      ${orderHtml}
    </div>`;
  updateAppIconBadge(data);
}

// Best-effort: put today's Day Order number on the app's HOME-SCREEN
// icon badge (the little red dot with a number you see on Mail/Messages
// app icons). This is NOT the same as a clock face redrawing itself —
// no web app (installed/PWA or not) is allowed to repaint its own
// home-screen icon artwork; the OS never exposes that to a website for
// security reasons, on Android, iOS or desktop. The Badge API below is
// the closest real equivalent: it can only show a plain number (no
// "IV", no roman numerals), and only works once this app is actually
// installed to the home screen, and only on platforms that support it
// (Chrome/Edge on Windows/ChromeOS/Android; not supported on iOS
// Safari at all). Where it isn't supported this silently does nothing
// — the in-app widget above is still the reliable way to see the Day
// Order.
function updateAppIconBadge(data) {
  if (!("setAppBadge" in navigator)) return;
  try {
    if (data.is_holiday) {
      navigator.clearAppBadge().catch(() => {});
      return;
    }
    const romanToNum = { I: 1, II: 2, III: 3, IV: 4, V: 5, VI: 6 };
    const n = romanToNum[data.day_order];
    if (n) navigator.setAppBadge(n).catch(() => {});
  } catch (e) {
    /* Badge API not available on this platform - ignore */
  }
}

// Re-check if the calendar date has rolled over while the app was
// open in the background (mirrors how a phone's app icon updates
// its date on its own overnight).
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  const nowStr = new Date().toISOString().slice(0, 10);
  if (nowStr !== homeDoLastDate) loadHomeDayOrderWidget();
});

// ---------------------------------------------------------------
// OVERVIEW — Faculty / Course / Dates (read-only, no login needed)
// ---------------------------------------------------------------
const ovFacShift = document.getElementById("ovFacShift");
const ovFacultyOutput = document.getElementById("ovFacultyOutput");
const ovCourseTerm = document.getElementById("ovCourseTerm");
const ovCourseShift = document.getElementById("ovCourseShift");
const ovCourseClass = document.getElementById("ovCourseClass");
const ovCourseOutput = document.getElementById("ovCourseOutput");
const ovDatesTerm = document.getElementById("ovDatesTerm");
const ovDatesCategory = document.getElementById("ovDatesCategory");
const ovDatesOutput = document.getElementById("ovDatesOutput");

let overviewMetaLoaded = false;
let overviewClassesByShift = {};

async function ensureOverviewMeta() {
  if (overviewMetaLoaded) return;
  const res = await fetch("/api/settings/options");
  const data = await res.json();
  overviewClassesByShift = data.classes_by_shift || {};
  const shiftOptions = (data.shifts || []).map((s) => `<option value="${s}">${s}</option>`).join("");
  if (ovFacShift) ovFacShift.innerHTML = shiftOptions;
  if (ovCourseShift) ovCourseShift.innerHTML = shiftOptions;
  overviewMetaLoaded = true;
}

function populateOverviewClassDropdown(selectEl, shift) {
  const classes = overviewClassesByShift[shift] || [];
  selectEl.innerHTML = classes.map((c) => `<option value="${c}">${c}</option>`).join("");
}

// ---- Overview: Faculty ----
async function loadOverviewFacultyMeta() {
  await ensureOverviewMeta();
  await refreshOverviewFaculty();
}

async function refreshOverviewFaculty() {
  const shift = ovFacShift.value;
  if (!shift) { ovFacultyOutput.innerHTML = ""; return; }
  ovFacultyOutput.innerHTML = `<p class="status">Loading...</p>`;
  try {
    const data = await callJson("/api/overview/faculty", { shift });
    const fac = data.faculty || [];
    if (!fac.length) {
      ovFacultyOutput.innerHTML = `<p class="small-note">No faculty found for ${shift}.</p>`;
      return;
    }
    ovFacultyOutput.innerHTML = `
      <div class="class-block">
        <h3>${shift}</h3>
        <div style="padding:12px 14px;">
          ${fac.map((f) => `<div class="edit-row"><span style="flex:1;">${f}</span></div>`).join("")}
        </div>
      </div>`;
  } catch (e) {
    ovFacultyOutput.innerHTML = `<p class="unplaced-warning">Error: ${e.message}</p>`;
  }
}
if (ovFacShift) {
  ovFacShift.addEventListener("change", refreshOverviewFaculty);
}

// ---- Overview: Course ----
async function loadOverviewCourseMeta() {
  await ensureOverviewMeta();
  populateOverviewClassDropdown(ovCourseClass, ovCourseShift.value);
  await refreshOverviewCourse();
}

async function refreshOverviewCourse() {
  const term = ovCourseTerm.value;
  const shift = ovCourseShift.value;
  const className = ovCourseClass.value;
  if (!className) { ovCourseOutput.innerHTML = ""; return; }
  ovCourseOutput.innerHTML = `<p class="status">Loading...</p>`;
  try {
    const data = await callJson("/api/overview/courses", { term, shift, class_name: className });
    const courses = data.courses || [];
    if (!courses.length) {
      ovCourseOutput.innerHTML = `<p class="small-note">No papers found for ${shift} — ${className} (${term === "ODD" ? "Odd" : "Even"} Semester).</p>`;
      return;
    }
    const rows = courses.map((c) => `
      <tr>
        <td style="text-align:left;">${c.name}</td>
        <td>${c.faculty || "-"}</td>
        <td>${c.hours}</td>
      </tr>`).join("");
    ovCourseOutput.innerHTML = `
      <div class="class-block">
        <h3>${shift} — ${className} (${term === "ODD" ? "Odd" : "Even"} Semester)</h3>
        <div class="timetable-scroll">
          <table class="timetable">
            <thead><tr><th>Paper</th><th>Faculty</th><th>Hours / Week</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>`;
  } catch (e) {
    ovCourseOutput.innerHTML = `<p class="unplaced-warning">Error: ${e.message}</p>`;
  }
}
if (ovCourseShift) {
  ovCourseTerm.addEventListener("change", refreshOverviewCourse);
  ovCourseShift.addEventListener("change", () => {
    populateOverviewClassDropdown(ovCourseClass, ovCourseShift.value);
    refreshOverviewCourse();
  });
  ovCourseClass.addEventListener("change", refreshOverviewCourse);
}

// ---- Overview: Dates ----
function loadOverviewDatesMeta() {
  refreshOverviewDates();
}

async function refreshOverviewDates() {
  const term = ovDatesTerm.value;
  const category = ovDatesCategory.value;
  ovDatesOutput.innerHTML = `<p class="status">Loading...</p>`;
  try {
    const data = await callJson("/api/overview/dates", { term, category });
    const termLabel = term === "ODD" ? "Odd" : "Even";
    if (category === "College Dates") {
      if (!data.start && !data.end) {
        ovDatesOutput.innerHTML = `<p class="small-note">No dates set yet for ${termLabel} Semester.</p>`;
        return;
      }
      ovDatesOutput.innerHTML = `
        <div class="class-block">
          <h3>College Dates — ${termLabel} Semester</h3>
          <div style="padding:14px 16px;">
            <p>Starting Date: <b>${data.start || "-"}</b></p>
            <p>Ending Date: <b>${data.end || "-"}</b></p>
          </div>
        </div>`;
      return;
    }
    const rows = data.rows || [];
    if (!rows.length) {
      ovDatesOutput.innerHTML = `<p class="small-note">No ${category} dates found for ${termLabel} Semester.</p>`;
      return;
    }
    const trs = rows.map((r) => `<tr><td>${r.day_order}</td><td>${r.date}</td><td>${r.day || "-"}</td></tr>`).join("");
    ovDatesOutput.innerHTML = `
      <div class="class-block">
        <h3>${category} — ${termLabel} Semester</h3>
        <div class="timetable-scroll">
          <table class="timetable">
            <thead><tr><th>Day Order</th><th>Date</th><th>Day</th></tr></thead>
            <tbody>${trs}</tbody>
          </table>
        </div>
      </div>`;
  } catch (e) {
    ovDatesOutput.innerHTML = `<p class="unplaced-warning">Error: ${e.message}</p>`;
  }
}
if (ovDatesTerm) {
  ovDatesTerm.addEventListener("change", refreshOverviewDates);
  ovDatesCategory.addEventListener("change", refreshOverviewDates);
}

// ---------------------------------------------------------------
// SETTINGS — Admin login (protects Manage Faculty / Course / Dates)
// ---------------------------------------------------------------
const adminUserId = document.getElementById("adminUserId");
const adminPassword = document.getElementById("adminPassword");
const adminLoginBtn = document.getElementById("adminLoginBtn");
const adminLoginStatus = document.getElementById("adminLoginStatus");

function isAuthError(data) {
  return !!(data && data.error === "Admin login required");
}

function goToAdminLogin() {
  if (navStack[navStack.length - 1] !== "screen-settings-login") {
    goTo("screen-settings-login");
  }
}

if (adminLoginBtn) {
  adminLoginBtn.addEventListener("click", async () => {
    const userId = adminUserId.value.trim();
    const password = adminPassword.value;
    adminLoginBtn.disabled = true;
    adminLoginStatus.textContent = "Checking...";
    adminLoginStatus.className = "save-status";
    try {
      const res = await fetch("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId, password }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        adminLoginStatus.textContent = data.error || "Invalid User ID or Password";
        adminLoginStatus.className = "save-status err";
        return;
      }
      adminUserId.value = "";
      adminPassword.value = "";
      adminLoginStatus.textContent = "";
      applyRole("admin");
      goTo("screen-home");
    } catch (e) {
      adminLoginStatus.textContent = `Error: ${e.message}`;
      adminLoginStatus.className = "save-status err";
    } finally {
      adminLoginBtn.disabled = false;
    }
  });
  [adminUserId, adminPassword].forEach((el) => {
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter") adminLoginBtn.click();
    });
  });
}

// ---------------------------------------------------------------
// WELCOME screen — Administrator / Normal User
// ---------------------------------------------------------------
const roleAdminBtn = document.getElementById("roleAdminBtn");
const roleUserBtn = document.getElementById("roleUserBtn");
const roleStudentBtn = document.getElementById("roleStudentBtn");
const roleStaffBtn = document.getElementById("roleStaffBtn");
const homeSettingsRow = document.getElementById("homeSettingsRow");

function applyRole(role) {
  appRole = role;
  // Settings is an Administrator-only screen.
  if (homeSettingsRow) homeSettingsRow.classList.toggle("hidden", role !== "admin");
  applyStudentRestrictions();
}

// A student never sees the Faculty Timetable.
function applyStudentRestrictions() {
  const hide = appRole === "student";
  document.querySelectorAll('.ut-btn[data-uview="faculty"]').forEach((b) => b.classList.toggle("hidden", hide));
}

function resetRole() {
  applyRole(null);
  fetch("/api/admin/logout", { method: "POST" }).catch(() => {});
  fetch("/api/staff/logout", { method: "POST" }).catch(() => {});
}

applyRole(null);

if (roleStudentBtn) {
  roleStudentBtn.addEventListener("click", () => {
    applyRole("student");
    goTo("screen-home");
  });
}
if (roleStaffBtn) {
  roleStaffBtn.addEventListener("click", () => goTo("screen-staff-login"));
}
if (roleAdminBtn) {
  roleAdminBtn.addEventListener("click", () => goTo("screen-settings-login"));
}
const homeTimetableRow = document.getElementById("homeTimetableRow");
if (homeTimetableRow) {
  homeTimetableRow.addEventListener("click", () =>
    goTo(appRole === "user" || appRole === "student" ? "screen-user-timetable" : "screen-timetable"));
}
if (roleUserBtn) {
  roleUserBtn.addEventListener("click", () => {
    applyRole("user");
    goTo("screen-home");
  });
}

// ---------------------------------------------------------------
// STAFF login (User ID "CSC" + any 4-digit password)
// ---------------------------------------------------------------
const staffUserId = document.getElementById("staffUserId");
const staffPassword = document.getElementById("staffPassword");
const staffLoginBtn = document.getElementById("staffLoginBtn");
const staffLoginStatus = document.getElementById("staffLoginStatus");

if (staffLoginBtn) {
  staffLoginBtn.addEventListener("click", async () => {
    staffLoginBtn.disabled = true;
    staffLoginStatus.textContent = "Checking...";
    staffLoginStatus.className = "save-status";
    try {
      const res = await fetch("/api/staff/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: staffUserId.value.trim(), password: staffPassword.value }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        staffLoginStatus.textContent = data.error || "Invalid User ID or Password";
        staffLoginStatus.className = "save-status err";
        return;
      }
      staffUserId.value = "";
      staffPassword.value = "";
      staffLoginStatus.textContent = "";
      goTo("screen-staff-role");
    } catch (e) {
      staffLoginStatus.textContent = `Error: ${e.message}`;
      staffLoginStatus.className = "save-status err";
    } finally {
      staffLoginBtn.disabled = false;
    }
  });
  [staffUserId, staffPassword].forEach((el) => {
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter") staffLoginBtn.click();
    });
  });
}

// ---------------------------------------------------------------
// SETTINGS — Manage Faculty
// ---------------------------------------------------------------
const facultyList = document.getElementById("facultyList");
const addFacultyBtn = document.getElementById("addFacultyBtn");
const saveFacultyBtn = document.getElementById("saveFacultyBtn");
const facultySaveStatus = document.getElementById("facultySaveStatus");
let facultyLoaded = false;

async function loadFacultySettings(force) {
  if (facultyLoaded && !force) return;
  facultyList.innerHTML = "<p class='status'>Loading...</p>";
  const res = await fetch("/api/settings/faculty");
  const data = await res.json();
  if (isAuthError(data)) { goToAdminLogin(); return; }
  facultyList.innerHTML = "";
  (data.rows || []).forEach((r) => addFacultyRow(r.FacultyName));
  facultyLoaded = true;
  facultySaveStatus.textContent = "";
}

function addFacultyRow(value) {
  const row = document.createElement("div");
  row.className = "edit-row";
  row.innerHTML = `
    <input type="text" value="${(value || "").replace(/"/g, "&quot;")}" placeholder="Faculty name">
    <button class="icon-btn" title="Delete">🗑</button>`;
  row.querySelector(".icon-btn").addEventListener("click", () => row.remove());
  facultyList.appendChild(row);
}

addFacultyBtn.addEventListener("click", () => addFacultyRow(""));

saveFacultyBtn.addEventListener("click", async () => {
  const rows = Array.from(facultyList.querySelectorAll(".edit-row input")).map((inp) => ({
    FacultyName: inp.value.trim(),
  }));
  saveFacultyBtn.disabled = true;
  facultySaveStatus.textContent = "Saving...";
  facultySaveStatus.className = "save-status";
  try {
    const res = await fetch("/api/settings/faculty", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rows }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Save failed");
    facultySaveStatus.textContent = "Saved ✓ — used the next time you generate a timetable.";
    facultySaveStatus.className = "save-status ok";
    metaLoaded = false; // department/shift lists unaffected but keep consistent
    facultyLoaded = false;
    loadFacultySettings(true);
  } catch (e) {
    facultySaveStatus.textContent = `Error: ${e.message}`;
    facultySaveStatus.className = "save-status err";
  } finally {
    saveFacultyBtn.disabled = false;
  }
});

// ---------------------------------------------------------------
// SETTINGS — Manage Course
// ---------------------------------------------------------------
const courseList = document.getElementById("courseList");
const addCourseBtn = document.getElementById("addCourseBtn");
const saveCourseBtn = document.getElementById("saveCourseBtn");
const courseSaveStatus = document.getElementById("courseSaveStatus");
const courseFilterShift = document.getElementById("courseFilterShift");
const courseFilterClass = document.getElementById("courseFilterClass");

let courseLoaded = false;
let courseRows = []; // full dataset kept in memory, each with a stable _id
let courseOptions = null; // {shifts, departments, classes_by_shift, semesters}
let courseIdSeq = 0;

async function loadCourseSettings(force) {
  if (courseLoaded && !force) return;
  courseList.innerHTML = "<p class='status'>Loading...</p>";
  const [optRes, dataRes] = await Promise.all([
    fetch("/api/settings/options").then((r) => r.json()),
    fetch("/api/settings/courses").then((r) => r.json()),
  ]);
  if (isAuthError(dataRes)) { goToAdminLogin(); return; }
  courseOptions = optRes;
  courseRows = (dataRes.rows || []).map((r) => ({ ...r, _id: courseIdSeq++ }));

  courseFilterShift.innerHTML =
    `<option value="">All Shifts</option>` +
    courseOptions.shifts.map((s) => `<option value="${s}">${s}</option>`).join("");
  refreshCourseClassFilter();
  courseFilterShift.addEventListener("change", refreshCourseClassFilter);
  courseFilterClass.addEventListener("change", renderCourseList);

  courseLoaded = true;
  courseSaveStatus.textContent = "";
  renderCourseList();
}

function refreshCourseClassFilter() {
  const shift = courseFilterShift.value;
  const classes = shift ? (courseOptions.classes_by_shift[shift] || []) : uniqueClassesAcrossShifts();
  courseFilterClass.innerHTML = `<option value="">All Classes</option>` + classes.map((c) => `<option value="${c}">${c}</option>`).join("");
  renderCourseList();
}

function uniqueClassesAcrossShifts() {
  const set = new Set();
  Object.values(courseOptions.classes_by_shift).forEach((arr) => arr.forEach((c) => set.add(c)));
  return Array.from(set);
}

function renderCourseList() {
  const shift = courseFilterShift.value;
  const cls = courseFilterClass.value;
  courseList.innerHTML = "";
  const filtered = courseRows.filter(
    (r) => (!shift || r.Shift === shift) && (!cls || r.Class === cls)
  );
  if (!filtered.length) {
    courseList.innerHTML = `<p class="small-note">No courses match this filter.</p>`;
    return;
  }
  filtered.forEach((row) => courseList.appendChild(buildCourseCard(row)));
}

function facultySelectHtml(current) {
  const list = (courseOptions && courseOptions.faculty) || [];
  const opts = list.slice();
  if (current && !opts.includes(current)) opts.push(current); // keep an existing value visible even if it's no longer in faculty.csv
  return (
    `<select data-field="Faculty">` +
    `<option value="">-- Select --</option>` +
    opts.map((f) => `<option value="${escapeAttr(f)}" ${f === current ? "selected" : ""}>${f}</option>`).join("") +
    `</select>`
  );
}

function semesterSelectHtml(row) {
  // Only the semesters that really run for this class (PG 2nd Year -> III / IV),
  // so a course can never be saved on a semester that Overview / timetable ignore.
  const valid = (courseOptions.semesters_by_class && courseOptions.semesters_by_class[row.Class]) || courseOptions.semesters;
  const label = (s, i) => `Sem ${s}` + (valid.length === 2 ? (i === 0 ? " (Odd)" : " (Even)") : "");
  let opts = valid.map((s, i) => `<option value="${s}" ${s === row.Semester ? "selected" : ""}>${label(s, i)}</option>`).join("");
  if (row.Semester && !valid.includes(row.Semester)) {
    opts = `<option value="${escapeAttr(row.Semester)}" selected>Sem ${row.Semester} ⚠ wrong</option>` + opts;
  }
  return `<select data-field="Semester">${opts}</select>`;
}

function buildCourseCard(row) {
  const card = document.createElement("div");
  card.className = "course-card";
  card.dataset.id = row._id;
  const validSems = (courseOptions.semesters_by_class && courseOptions.semesters_by_class[row.Class]) || courseOptions.semesters;
  if (row.Semester && !validSems.includes(row.Semester)) card.classList.add("invalid");
  card.innerHTML = `
    <div class="course-row-top">
      <span class="course-tag">${row.Shift} • ${row.Class}</span>
      <button class="icon-btn" title="Delete">🗑</button>
    </div>
    <div class="course-fields">
      <div class="field-course"><label>Course</label><input type="text" data-field="Course" value="${escapeAttr(row.Course)}"></div>
      <div class="field-faculty"><label>Faculty</label>${facultySelectHtml(row.Faculty)}</div>
      <div class="field-sem"><label>Semester</label>${semesterSelectHtml(row)}</div>
      <div class="field-hours"><label>Hours</label><input type="text" data-field="Hours" value="${escapeAttr(row.Hours)}"></div>
    </div>`;
  card.querySelectorAll("input, select").forEach((inp) => {
    inp.addEventListener("input", () => {
      const target = courseRows.find((r) => r._id === row._id);
      if (target) target[inp.dataset.field] = inp.value;
      if (inp.dataset.field === "Semester") card.classList.remove("invalid");
    });
  });
  card.querySelector(".icon-btn").addEventListener("click", () => {
    courseRows = courseRows.filter((r) => r._id !== row._id);
    card.remove();
  });
  return card;
}

function escapeAttr(v) {
  return (v || "").toString().replace(/"/g, "&quot;");
}

addCourseBtn.addEventListener("click", () => {
  const shift = courseFilterShift.value || (courseOptions.shifts[0] || "");
  const cls = courseFilterClass.value || ((courseOptions.classes_by_shift[shift] || [])[0] || "");
  const newRow = {
    _id: courseIdSeq++,
    Shift: shift,
    Department: (courseOptions.departments[0] || ""),
    Semester: (((courseOptions.semesters_by_class || {})[cls] || courseOptions.semesters)[0] || "I"),
    Class: cls,
    Course: "",
    Faculty: "",
    Hours: "",
  };
  courseRows.push(newRow);
  courseList.appendChild(buildCourseCard(newRow));
});

saveCourseBtn.addEventListener("click", async () => {
  saveCourseBtn.disabled = true;
  courseSaveStatus.textContent = "Saving...";
  courseSaveStatus.className = "save-status";
  try {
    const rows = courseRows.map(({ _id, ...rest }) => rest);
    const res = await fetch("/api/settings/courses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rows }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Save failed");
    courseSaveStatus.textContent = "Saved ✓ — used the next time you generate a timetable.";
    courseSaveStatus.className = "save-status ok";
    courseLoaded = false;
    loadCourseSettings(true);
  } catch (e) {
    courseSaveStatus.textContent = `Error: ${e.message}`;
    courseSaveStatus.className = "save-status err";
  } finally {
    saveCourseBtn.disabled = false;
  }
});

// ---------------------------------------------------------------
// SETTINGS — Manage Dates (Semester Dates + Exam Dates tabs)
// ---------------------------------------------------------------
const tabSemesterBtn = document.getElementById("tabSemesterBtn");
const tabExamBtn = document.getElementById("tabExamBtn");
const semesterDatesPanel = document.getElementById("semesterDatesPanel");
const examDatesPanel = document.getElementById("examDatesPanel");
const semesterDatesList = document.getElementById("semesterDatesList");
const saveSemesterDatesBtn = document.getElementById("saveSemesterDatesBtn");
const semesterDatesSaveStatus = document.getElementById("semesterDatesSaveStatus");
const examDatesList = document.getElementById("examDatesList");
const examTypeFilter = document.getElementById("examTypeFilter");
const addExamDateBtn = document.getElementById("addExamDateBtn");
const saveExamDatesBtn = document.getElementById("saveExamDatesBtn");
const examDatesSaveStatus = document.getElementById("examDatesSaveStatus");

let datesLoaded = false;
let examDateRows = [];
let examDateIdSeq = 0;
let examTypeOptions = [];
let currentExamTypeFilter = "";

tabSemesterBtn.addEventListener("click", () => {
  tabSemesterBtn.classList.add("active");
  tabExamBtn.classList.remove("active");
  semesterDatesPanel.classList.remove("hidden");
  examDatesPanel.classList.add("hidden");
});
tabExamBtn.addEventListener("click", () => {
  tabExamBtn.classList.add("active");
  tabSemesterBtn.classList.remove("active");
  examDatesPanel.classList.remove("hidden");
  semesterDatesPanel.classList.add("hidden");
});

async function loadDatesSettings(force) {
  if (datesLoaded && !force) return;
  semesterDatesList.innerHTML = "<p class='status'>Loading...</p>";
  examDatesList.innerHTML = "";
  const [optRes, semRes, examRes] = await Promise.all([
    fetch("/api/settings/options").then((r) => r.json()),
    fetch("/api/settings/semester_dates").then((r) => r.json()),
    fetch("/api/settings/exam_dates").then((r) => r.json()),
  ]);
  if (isAuthError(semRes) || isAuthError(examRes)) { goToAdminLogin(); return; }

  examTypeOptions = optRes.exam_types || [];
  if (examTypeFilter) {
    examTypeFilter.innerHTML = examTypeOptions.map((t) => `<option value="${t}">${t}</option>`).join("");
    if (!currentExamTypeFilter || !examTypeOptions.includes(currentExamTypeFilter)) {
      currentExamTypeFilter = examTypeOptions[0] || "";
    }
    examTypeFilter.value = currentExamTypeFilter;
  }

  semesterDatesList.innerHTML = "";
  const semRows = semRes.rows && semRes.rows.length ? semRes.rows : [
    { Semester: "ODD", StartDate: "", EndDate: "" },
    { Semester: "EVEN", StartDate: "", EndDate: "" },
  ];
  semRows.forEach((r) => semesterDatesList.appendChild(buildSemesterDateRow(r)));

  examDateRows = (examRes.rows || []).map((r) => ({ ...r, _id: examDateIdSeq++ }));
  renderExamDatesList();

  datesLoaded = true;
  semesterDatesSaveStatus.textContent = "";
  examDatesSaveStatus.textContent = "";
}

if (examTypeFilter) {
  examTypeFilter.addEventListener("change", () => {
    currentExamTypeFilter = examTypeFilter.value;
    renderExamDatesList();
  });
}

function buildSemesterDateRow(row) {
  const wrap = document.createElement("div");
  wrap.className = "course-card";
  wrap.dataset.semester = row.Semester;
  wrap.innerHTML = `
    <div class="course-tag">${row.Semester === "ODD" ? "Odd Semester" : "Even Semester"}</div>
    <div class="course-fields">
      <div class="field-course"><label>Start Date (DD-MM-YYYY)</label><input type="text" data-field="StartDate" value="${escapeAttr(row.StartDate)}" placeholder="15-06-2026"></div>
      <div class="field-course"><label>End Date (DD-MM-YYYY)</label><input type="text" data-field="EndDate" value="${escapeAttr(row.EndDate)}" placeholder="30-10-2026"></div>
    </div>`;
  return wrap;
}

saveSemesterDatesBtn.addEventListener("click", async () => {
  const rows = Array.from(semesterDatesList.children).map((card) => ({
    Semester: card.dataset.semester,
    StartDate: card.querySelector('[data-field="StartDate"]').value.trim(),
    EndDate: card.querySelector('[data-field="EndDate"]').value.trim(),
  }));
  saveSemesterDatesBtn.disabled = true;
  semesterDatesSaveStatus.textContent = "Saving...";
  semesterDatesSaveStatus.className = "save-status";
  try {
    const res = await fetch("/api/settings/semester_dates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rows }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Save failed");
    semesterDatesSaveStatus.textContent = "Saved ✓";
    semesterDatesSaveStatus.className = "save-status ok";
  } catch (e) {
    semesterDatesSaveStatus.textContent = `Error: ${e.message}`;
    semesterDatesSaveStatus.className = "save-status err";
  } finally {
    saveSemesterDatesBtn.disabled = false;
  }
});

function renderExamDatesList() {
  examDatesList.innerHTML = "";
  const filtered = examDateRows.filter((r) => !currentExamTypeFilter || r.ExamType === currentExamTypeFilter);
  if (!filtered.length) {
    examDatesList.innerHTML = `<p class="small-note">No ${currentExamTypeFilter || "exam"} dates yet — add one below.</p>`;
    return;
  }
  filtered.forEach((row) => examDatesList.appendChild(buildExamDateCard(row)));
}

function examCardTag(target) {
  return `${target.ExamType || currentExamTypeFilter || "New"} • ${target.Semester || ""} • Day ${target.DayOrder || ""}`;
}

function buildExamDateCard(row) {
  const card = document.createElement("div");
  card.className = "course-card";
  card.dataset.id = row._id;
  // Field order: Semester first, then Date, then Day Order + Day
  // together on the next row. Day Order and Day are NOT manually
  // selectable anymore - they are pure read-only outputs, filled in
  // automatically from the Date (see autoFillExamDateRow below), so
  // there's no way to accidentally pick a Day Order that doesn't
  // actually match the typed date.
  card.innerHTML = `
    <div class="course-row-top">
      <span class="course-tag">${examCardTag(row)}</span>
      <button class="icon-btn" title="Delete">🗑</button>
    </div>
    <div class="course-fields">
      <div class="field-hours"><label>Semester</label>
        <select data-field="Semester"><option value="ODD" ${row.Semester === "ODD" ? "selected" : ""}>ODD</option><option value="EVEN" ${row.Semester === "EVEN" ? "selected" : ""}>EVEN</option></select>
      </div>
      <div class="field-course"><label>Date</label><input type="text" data-field="Date" value="${escapeAttr(row.Date)}" placeholder="21.08.2026"></div>
      <div class="field-hours"><label>Day Order</label><input type="text" data-field="DayOrder" value="${escapeAttr(row.DayOrder)}" placeholder="Auto" readonly></div>
      <div class="field-course"><label>Day</label><input type="text" data-field="Day" value="${escapeAttr(row.Day)}" placeholder="Auto" readonly></div>
    </div>`;

  const dateInput = card.querySelector('[data-field="Date"]');

  card.querySelectorAll("input:not([readonly]), select").forEach((inp) => {
    inp.addEventListener("input", () => {
      const target = examDateRows.find((r) => r._id === row._id);
      if (target) {
        target[inp.dataset.field] = inp.value;
        card.querySelector(".course-tag").textContent = examCardTag(target);
      }
    });
    inp.addEventListener("change", () => inp.dispatchEvent(new Event("input")));
  });

  // Auto-fill Day Order + Day (and Semester, as a sanity check) the
  // moment a Date is typed in, using the same Day-Order lookup the
  // Home > Day Order screen uses - no need to work them out by hand.
  dateInput.addEventListener("change", () => autoFillExamDateRow(row._id, card));

  card.querySelector(".icon-btn").addEventListener("click", () => {
    examDateRows = examDateRows.filter((r) => r._id !== row._id);
    card.remove();
    if (!examDatesList.children.length) renderExamDatesList();
  });
  return card;
}

async function autoFillExamDateRow(rowId, card) {
  const target = examDateRows.find((r) => r._id === rowId);
  if (!target) return;
  const raw = (target.Date || "").trim();
  const dayOrderInput = card.querySelector('[data-field="DayOrder"]');
  const dayInput = card.querySelector('[data-field="Day"]');
  if (!raw) {
    target.DayOrder = "";
    target.Day = "";
    if (dayOrderInput) dayOrderInput.value = "";
    if (dayInput) dayInput.value = "";
    card.querySelector(".course-tag").textContent = examCardTag(target);
    return;
  }
  // exam_dates.csv dates are typed like 21.08.2026 (dots); the Day
  // Order lookup expects DD-MM-YYYY, so just swap the separators.
  const normalized = raw.replace(/\./g, "-");
  try {
    const data = await callJson("/api/day-order", { date: normalized });
    if (data.is_holiday || !data.day_order) {
      // Holiday / unresolvable date - Day Order and Day have no valid
      // value to show, so clear them instead of leaving a stale one.
      target.DayOrder = "";
      target.Day = data.is_holiday ? (data.weekday || "") : "";
      if (dayOrderInput) dayOrderInput.value = target.DayOrder;
      if (dayInput) dayInput.value = target.Day;
      card.querySelector(".course-tag").textContent = examCardTag(target);
      return;
    }
    target.DayOrder = data.day_order;
    target.Day = data.weekday || "";
    target.Semester = data.semester === "Even Semester" ? "EVEN" : "ODD";

    const semSelect = card.querySelector('[data-field="Semester"]');
    if (semSelect) semSelect.value = target.Semester;
    if (dayOrderInput) dayOrderInput.value = target.DayOrder;
    if (dayInput) dayInput.value = target.Day;
    card.querySelector(".course-tag").textContent = examCardTag(target);
  } catch (e) {
    // Couldn't work it out automatically (e.g. date outside both
    // semester windows) - clear Day Order/Day rather than show a
    // wrong value; the Date itself is still saved as typed.
    target.DayOrder = "";
    target.Day = "";
    if (dayOrderInput) dayOrderInput.value = "";
    if (dayInput) dayInput.value = "";
    card.querySelector(".course-tag").textContent = examCardTag(target);
  }
}

addExamDateBtn.addEventListener("click", () => {
  const newRow = { _id: examDateIdSeq++, ExamType: currentExamTypeFilter || (examTypeOptions[0] || ""), Semester: "ODD", DayOrder: "I", Date: "", Day: "" };
  examDateRows.push(newRow);
  if (examDatesList.querySelector(".small-note")) examDatesList.innerHTML = "";
  examDatesList.appendChild(buildExamDateCard(newRow));
});

saveExamDatesBtn.addEventListener("click", async () => {
  saveExamDatesBtn.disabled = true;
  examDatesSaveStatus.textContent = "Saving...";
  examDatesSaveStatus.className = "save-status";
  try {
    const rows = examDateRows.map(({ _id, ...rest }) => rest);
    const res = await fetch("/api/settings/exam_dates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rows }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Save failed");
    examDatesSaveStatus.textContent = "Saved ✓";
    examDatesSaveStatus.className = "save-status ok";
    datesLoaded = false;
    loadDatesSettings(true);
  } catch (e) {
    examDatesSaveStatus.textContent = `Error: ${e.message}`;
    examDatesSaveStatus.className = "save-status err";
  } finally {
    saveExamDatesBtn.disabled = false;
  }
});


// ---------------------------------------------------------------
// CUSTOMIZE (blueprint): the user fills only the Lab / Language /
// English cells they want; every other slot is filled by the
// generator with its normal rules.
// ---------------------------------------------------------------
const openBlueprintBtn = document.getElementById("openBlueprintBtn");
const blueprintWrap = document.getElementById("blueprintWrap");
const blueprintTable = document.getElementById("blueprintTable");
const blueprintCounts = document.getElementById("blueprintCounts");
const customGenerateBtn = document.getElementById("customGenerateBtn");
const blueprintClearBtn = document.getElementById("blueprintClearBtn");
const customStatus = document.getElementById("customStatus");
const customErrors = document.getElementById("customErrors");
const customOutput = document.getElementById("customOutput");
const customDownloadRow = document.getElementById("customDownloadRow");
const customDownloadBtn = document.getElementById("customDownloadBtn");

let blueprintData = null;   // last /api/custom-blueprint response
let blueprintParams = null; // {department, shift, term, shared_lab} the blueprint was opened for

function currentTimetableParams() {
  return { department: deptSelect.value, shift: shiftSelect.value, term: termSelect.value, shared_lab: !!sharedLabCheckbox.checked };
}

function bpEscape(t) {
  return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

async function openBlueprint() {
  const params = currentTimetableParams();
  customStatus.textContent = "";
  customErrors.innerHTML = "";
  openBlueprintBtn.disabled = true;
  try {
    blueprintData = await callJson("/api/custom-blueprint", params);
    blueprintParams = params;
    renderBlueprint(blueprintData);
    blueprintWrap.classList.remove("hidden");
    customOutput.innerHTML = "";
    customDownloadRow.classList.add("hidden");
    closeCustomViewer();
  } catch (e) {
    blueprintWrap.classList.remove("hidden");
    customStatus.textContent = `Error: ${e.message}`;
  } finally {
    openBlueprintBtn.disabled = false;
  }
}
openBlueprintBtn.addEventListener("click", openBlueprint);

function renderBlueprint(data) {
  const periods = data.periods;
  let html = `<div class="timetable-scroll"><table class="timetable blueprint"><thead><tr><th>Day</th><th>Class</th>` +
    periods.map((p) => `<th>${p === "LUNCH" ? "LUNCH BREAK" : p}</th>`).join("") + `</tr></thead><tbody>`;
  data.days.forEach((day, d) => {
    data.classes.forEach((cls, idx) => {
      html += `<tr>`;
      if (idx === 0) html += `<td class="daycell" rowspan="${data.classes.length}">${day}</td>`;
      html += `<td class="classcell">${bpEscape(cls.class_abbr)}</td>`;
      periods.forEach((p, pi) => {
        if (pi === data.lunch_index) { html += `<td class="lunch">🍽 Lunch</td>`; return; }
        if (!cls.options.length) { html += `<td class="empty">—</td>`; return; }
        html += `<td class="bp-cell"><select class="bp-sel bp-none" data-class="${bpEscape(cls.class)}" data-day="${d}" data-period="${pi}">` +
          `<option value="">—</option>` +
          cls.options.map((o) => `<option value="${bpEscape(o.name)}" data-kind="${o.kind}">${bpEscape(o.name)}</option>`).join("") +
          `</select></td>`;
      });
      html += `</tr>`;
    });
  });
  html += `</tbody></table></div>`;
  blueprintTable.innerHTML = html;
  blueprintTable.querySelectorAll("select.bp-sel").forEach((sel) => sel.addEventListener("change", () => {
    styleBlueprintSelect(sel);
    updateBlueprintCounts();
  }));
  updateBlueprintCounts();
}

function styleBlueprintSelect(sel) {
  sel.classList.remove("kind-lab", "kind-language", "kind-english", "kind-theory", "bp-none");
  const opt = sel.options[sel.selectedIndex];
  const kind = opt && opt.dataset ? opt.dataset.kind : "";
  sel.classList.add(kind ? `kind-${kind}` : "bp-none");
}

function collectBlueprintPins() {
  const pins = [];
  blueprintTable.querySelectorAll("select.bp-sel").forEach((sel) => {
    if (!sel.value) return;
    pins.push({ class: sel.dataset.class, day: Number(sel.dataset.day), period: Number(sel.dataset.period), course: sel.value });
  });
  return pins;
}

function updateBlueprintCounts() {
  if (!blueprintData) return;
  const pins = collectBlueprintPins();
  const used = {};
  pins.forEach((p) => { const k = p.class + "||" + p.course; used[k] = (used[k] || 0) + 1; });
  const lines = [];
  blueprintData.classes.forEach((cls) => {
    const parts = [];
    cls.options.forEach((o) => {
      const n = used[cls.class + "||" + o.name] || 0;
      if (!n) return;
      const cls2 = n > o.hours ? "over" : (n === o.hours ? "full" : "");
      parts.push(`<span class="${cls2}">${bpEscape(o.name)} ${n}/${o.hours} hr</span>`);
    });
    if (parts.length) lines.push(`<strong>${bpEscape(cls.class_abbr)}</strong>: ${parts.join(" · ")}`);
  });
  blueprintCounts.innerHTML = lines.length
    ? "Chosen so far — " + lines.join("<br>")
    : "No cells chosen yet. Pick a paper or lab in any cell above.";
}

blueprintClearBtn.addEventListener("click", () => {
  blueprintTable.querySelectorAll("select.bp-sel").forEach((sel) => { sel.value = ""; styleBlueprintSelect(sel); });
  customErrors.innerHTML = "";
  customStatus.textContent = "";
  updateBlueprintCounts();
});

customGenerateBtn.addEventListener("click", async () => {
  if (!blueprintData || !blueprintParams) return;
  const pins = collectBlueprintPins();
  customErrors.innerHTML = "";
  customOutput.innerHTML = "";
  customDownloadRow.classList.add("hidden");
  closeCustomViewer();
  if (!pins.length) {
    customErrors.innerHTML = `<div class="bp-errors">Nothing is filled in yet — choose at least one cell, or just use the normal timetable above.</div>`;
    return;
  }
  // "Do you want to save?"  Yes -> keep this customization as a draft.
  if (await askSave()) await saveDraft(pins);
  customGenerateBtn.disabled = true;
  customStatus.textContent = "Filling the remaining slots... this can take a few seconds.";
  try {
    const data = await callJson("/api/custom-generate", { ...blueprintParams, pins });
    if (data.errors && data.errors.length) {
      customStatus.textContent = "";
      customErrors.innerHTML = `<div class="bp-errors"><strong>Please fix these and generate again:</strong><br>` +
        data.errors.map((e) => `• ${bpEscape(e)}`).join("<br>") + `</div>`;
      return;
    }
    customStatus.textContent = `Done — ${data.pinned_blocks} block(s) kept exactly where you placed them, all other slots filled automatically.`;
    customRun = { params: { ...blueprintParams }, pins, master: data, classes: [], faculty: [], examTypes: [] };
    openCustomViewer();
  } catch (e) {
    customStatus.textContent = `Error: ${e.message}`;
  } finally {
    customGenerateBtn.disabled = false;
  }
});

function renderCustomResult(data) {
  customOutput.innerHTML = "";
  const scoreLine = document.createElement("p");
  scoreLine.className = "score-line";
  scoreLine.textContent = `${data.shift} (customized) — ` +
    (data.score === 0 ? "✅ perfect schedule (no clashes)" : `⚠️ penalty score ${data.score} (some soft preferences unmet)`);
  customOutput.appendChild(scoreLine);
  if (data.unplaced && data.unplaced.length) {
    const warn = document.createElement("div");
    warn.className = "unplaced-warning";
    warn.innerHTML = "<strong>Could not be fully scheduled:</strong><br>" +
      data.unplaced.map((u) => `• ${bpEscape(u.class)}: ${bpEscape(u.course)}${u.faculty ? ` (${bpEscape(u.faculty)})` : ""}`).join("<br>");
    customOutput.appendChild(warn);
  }
  const block = document.createElement("div");
  block.className = "class-block";
  const table = document.createElement("table");
  table.className = "timetable";
  table.innerHTML = "<thead><tr><th>Day</th><th>Class</th>" +
    data.periods.map((p) => `<th>${p === "LUNCH" ? "LUNCH BREAK" : p}</th>`).join("") + "</tr></thead>";
  const tbody = document.createElement("tbody");
  data.days_json.forEach((dayBlock) => {
    dayBlock.class_rows.forEach((crow, idx) => {
      const tr = document.createElement("tr");
      let html = "";
      if (idx === 0) html += `<td class="daycell" rowspan="${dayBlock.class_rows.length}">${dayBlock.day}</td>`;
      html += `<td class="classcell">${crow.class_abbr}</td>` + crow.cells.map(cellHtml).join("");
      tr.innerHTML = html;
      tbody.appendChild(tr);
    });
  });
  table.appendChild(tbody);
  block.appendChild(wrapScroll(table));
  customOutput.appendChild(block);
}

customDownloadBtn.addEventListener("click", () => {
  if (!customOutput.innerHTML.trim()) return;
  const title = "Customized Master Timetable";
  const fullHtml = `<!DOCTYPE html><html><head><meta charset="UTF-8">
<title>${title}</title>
<style>${DOWNLOAD_TABLE_CSS}</style>
</head><body>
<h1>${title}</h1>
<p class="meta">Automatic Timetable Generator — downloaded ${new Date().toLocaleString()}</p>
${customOutput.innerHTML}
</body></html>`;
  const blob = new Blob([fullHtml], { type: "text/html" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = slugify(`Customized_Master_Timetable_${blueprintParams ? blueprintParams.shift : ""}`) + ".html";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
});


// ---------------------------------------------------------------
// CUSTOMIZE -> all five timetables of the customized run
// (Master / Student / Faculty / Lab / Exam): pick one, view, download.
// Every request carries the same pins, so all five come from the SAME
// customized timetable; the render functions above are reused as they are.
// ---------------------------------------------------------------
const customViewer = document.getElementById("customViewer");
const customViewButtons = document.querySelectorAll(".cv-btn");
const customSubPanel = document.getElementById("customSubPanel");
const customViewStatus = document.getElementById("customViewStatus");
const customViewDownloadRow = document.getElementById("customViewDownloadRow");
const customViewDownloadBtn = document.getElementById("customViewDownloadBtn");
const customViewOutput = document.getElementById("customViewOutput");

let customRun = null;        // { params, pins, master, classes, faculty, examTypes } of the last customized run
let customActiveView = null;

// The render functions write into `outputEl`; point it at the customize
// container just for that one (synchronous) call.
function renderInto(container, fn, ...args) {
  const prev = outputEl;
  outputEl = container;
  try { fn(...args); } finally { outputEl = prev; }
}

const customFinalizeBtn = document.getElementById("customFinalizeBtn");
const customFinalizeStatus = document.getElementById("customFinalizeStatus");
customFinalizeBtn.addEventListener("click", () => {
  if (customRun) doFinalize(customFinalizeBtn, customFinalizeStatus, customRun.params, customRun.pins);
});

function closeCustomViewer() {
  customFinalizeBtn.classList.add("hidden");
  customFinalizeStatus.textContent = "";
  customRun = null;
  customActiveView = null;
  customViewer.classList.add("hidden");
  customSubPanel.innerHTML = "";
  customViewOutput.innerHTML = "";
  customViewStatus.textContent = "";
  customViewDownloadRow.classList.add("hidden");
  customViewButtons.forEach((b) => b.classList.remove("active"));
}

async function openCustomViewer() {
  const run = customRun;
  customFinalizeBtn.classList.remove("hidden");
  customFinalizeBtn.disabled = false;
  customFinalizeStatus.textContent = "";
  customViewer.classList.remove("hidden");
  customSubPanel.innerHTML = "";
  customViewOutput.innerHTML = "";
  customViewDownloadRow.classList.add("hidden");
  customViewButtons.forEach((b) => b.classList.remove("active"));
  customViewStatus.textContent = "Loading class / faculty lists...";
  try {
    const [classData, facultyData, examRes] = await Promise.all([
      callJson("/api/class-list", { shift: run.params.shift }),
      callJson("/api/faculty-list", run.params),
      fetch("/api/exam-types").then((r) => r.json()),
    ]);
    if (customRun !== run) return;           // a newer run replaced this one
    run.classes = classData.classes || [];
    run.faculty = facultyData.faculty || [];
    run.examTypes = examRes.exam_types || [];
    customViewStatus.textContent = "";
  } catch (e) {
    customViewStatus.textContent = `Error: ${e.message}`;
  }
  selectCustomView("all");
  customViewer.scrollIntoView({ behavior: "smooth", block: "start" });
}

function selectCustomView(view) {
  if (!customRun) return;
  customActiveView = view;
  customViewButtons.forEach((b) => b.classList.toggle("active", b.dataset.cview === view));
  customViewOutput.innerHTML = "";
  customViewDownloadRow.classList.add("hidden");
  customViewStatus.textContent = "";
  renderCustomSubPanel(view);
}
customViewButtons.forEach((b) => b.addEventListener("click", () => selectCustomView(b.dataset.cview)));

async function loadCustomView(url, extra, renderFn) {
  const run = customRun;
  customViewStatus.textContent = "Loading...";
  try {
    const data = await callJson(url, { ...run.params, pins: run.pins, ...extra });
    if (customRun !== run) return;
    renderInto(customViewOutput, renderFn, data);
    customViewDownloadRow.classList.remove("hidden");
    customViewStatus.textContent = "";
  } catch (e) {
    customViewStatus.textContent = `Error: ${e.message}`;
  }
}

function renderCustomSubPanel(view) {
  const run = customRun;
  if (view === "all") {
    customSubPanel.innerHTML = "";
    renderInto(customViewOutput, renderAllTimetable, run.master);
    customViewDownloadRow.classList.remove("hidden");
    return;
  }
  if (view === "lab") {
    customSubPanel.innerHTML = `<div class="sub-panel"><h3 class="panel-title">Lab Timetable</h3>
      <p class="small-note" style="margin:0;">Lab hours of this customized run (${bpEscape(run.params.shift)}).</p></div>`;
    loadCustomView("/api/lab", {}, renderLabTimetable);
    return;
  }
  if (view === "student") {
    customSubPanel.innerHTML = `
      <div class="sub-panel">
        <h3 class="panel-title">Student Timetable</h3>
        <div class="field-row"><label>Class
          <select id="cSubClassSelect">${run.classes.map((c) => `<option value="${bpEscape(c)}">${bpEscape(c)}</option>`).join("") || "<option value=''>No classes</option>"}</select>
        </label></div>
        <button class="show-btn" id="cSubShowBtn">Show Timetable</button>
      </div>`;
    document.getElementById("cSubShowBtn").addEventListener("click", () => {
      const className = document.getElementById("cSubClassSelect").value;
      if (className) loadCustomView("/api/student", { class_name: className }, renderStudentTimetable);
    });
    return;
  }
  if (view === "faculty") {
    customSubPanel.innerHTML = `
      <div class="sub-panel">
        <h3 class="panel-title">Faculty Timetable</h3>
        <div class="field-row"><label>Faculty
          <select id="cSubFacultySelect">${run.faculty.map((f) => `<option value="${bpEscape(f)}">${bpEscape(f)}</option>`).join("") || "<option value=''>No faculty found</option>"}</select>
        </label></div>
        <button class="show-btn" id="cSubShowBtn" ${run.faculty.length ? "" : "disabled"}>Show Timetable</button>
      </div>`;
    document.getElementById("cSubShowBtn").addEventListener("click", () => {
      const faculty = document.getElementById("cSubFacultySelect").value;
      if (faculty) loadCustomView("/api/faculty", { faculty }, renderFacultyTimetable);
    });
    return;
  }
  if (view === "exam") {
    customSubPanel.innerHTML = `
      <div class="sub-panel">
        <h3 class="panel-title">Exam Timetable</h3>
        <div class="field-row"><label>Exam Type
          <select id="cSubExamSelect">${run.examTypes.map((t) => `<option value="${bpEscape(t)}">${bpEscape(t)}</option>`).join("")}</select>
        </label></div>
        <button class="show-btn" id="cSubShowBtn">Show Timetable</button>
      </div>`;
    document.getElementById("cSubShowBtn").addEventListener("click", () => {
      const examType = document.getElementById("cSubExamSelect").value;
      loadCustomView("/api/exam", { exam_type: examType }, renderExamTimetable);
    });
  }
}

customViewDownloadBtn.addEventListener("click", () => {
  if (!customViewOutput.innerHTML.trim()) return;
  const title = `Customized ${VIEW_TITLES[customActiveView] || "Timetable"}`;
  const fullHtml = `<!DOCTYPE html><html><head><meta charset="UTF-8">
<title>${title}</title>
<style>${DOWNLOAD_TABLE_CSS}</style>
</head><body>
<h1>${title}</h1>
<p class="meta">Automatic Timetable Generator — downloaded ${new Date().toLocaleString()}</p>
${customViewOutput.innerHTML}
</body></html>`;
  const blob = new Blob([fullHtml], { type: "text/html" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = slugify(`${title}_${customRun ? customRun.params.shift : ""}`) + ".html";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
});


// ---------------------------------------------------------------
// CUSTOMIZE: "Do you want to save?" popup + DRAFTS (max 5, least
// recently used one is pushed out by the 6th)
// ---------------------------------------------------------------
const saveModal = document.getElementById("saveModal");
function askSave() {
  return new Promise((resolve) => {
    saveModal.classList.remove("hidden");
    const done = (v) => {
      saveModal.classList.add("hidden");
      document.getElementById("saveYesBtn").onclick = null;
      document.getElementById("saveNoBtn").onclick = null;
      resolve(v);
    };
    document.getElementById("saveYesBtn").onclick = () => done(true);
    document.getElementById("saveNoBtn").onclick = () => done(false);
  });
}

async function saveDraft(pins) {
  try {
    const res = await callJson("/api/drafts", { ...blueprintParams, pins });
    customStatus.textContent = res.duplicate ? "Draft already saved (moved to the top)." : "Draft saved.";
  } catch (e) {
    customStatus.textContent = `Could not save draft: ${e.message}`;
  }
}

const draftBtn = document.getElementById("draftBtn");
const draftList = document.getElementById("draftList");

async function toggleDraftList() {
  if (!draftList.classList.contains("hidden")) { draftList.classList.add("hidden"); return; }
  draftList.innerHTML = `<div class="draft-empty">Loading...</div>`;
  draftList.classList.remove("hidden");
  try {
    const res = await fetch("/api/drafts");
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load drafts");
    if (!data.drafts.length) {
      draftList.innerHTML = `<div class="draft-empty">No drafts saved yet.</div>`;
      return;
    }
    draftList.innerHTML = data.drafts.map((d, i) =>
      `<button class="draft-item" data-id="${bpEscape(d.id)}">Draft ${i + 1} — ${bpEscape(d.label)}<small>${bpEscape(d.saved_at)}</small></button>`
    ).join("");
    draftList.querySelectorAll(".draft-item").forEach((b) =>
      b.addEventListener("click", () => loadDraft(b.dataset.id)));
  } catch (e) {
    draftList.innerHTML = `<div class="draft-empty">${bpEscape(e.message)}</div>`;
  }
}
draftBtn.addEventListener("click", toggleDraftList);

async function loadDraft(id) {
  draftList.classList.add("hidden");
  customStatus.textContent = "Loading draft...";
  try {
    const res = await fetch(`/api/drafts/${encodeURIComponent(id)}/use`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not open draft");
    const d = data.draft;
    if (d.params.department) deptSelect.value = d.params.department;
    shiftSelect.value = d.params.shift;
    termSelect.value = d.params.term;
    sharedLabCheckbox.checked = !!d.params.shared_lab;
    await openBlueprint();
    let missing = 0;
    d.pins.forEach((p) => {
      const sel = blueprintTable.querySelector(
        `select.bp-sel[data-class="${CSS.escape(p.class)}"][data-day="${p.day}"][data-period="${p.period}"]`);
      if (!sel || ![...sel.options].some((o) => o.value === p.course)) { missing++; return; }
      sel.value = p.course;
      styleBlueprintSelect(sel);
    });
    updateBlueprintCounts();
    customStatus.textContent = missing
      ? `Draft loaded (${missing} cell(s) no longer exist and were skipped).`
      : "Draft loaded — you can change it or generate with these slots.";
  } catch (e) {
    customStatus.textContent = `Error: ${e.message}`;
  }
}

// ---------------------------------------------------------------
// USER: Timetable (only what the administrator has FINALIZED)
// ---------------------------------------------------------------
const utShift = document.getElementById("ut-shift");
const utShowBtn = document.getElementById("utShowBtn");
const utStatus = document.getElementById("utStatus");
const utOptions = document.getElementById("utOptions");
const utSubPanel = document.getElementById("utSubPanel");
const utOutput = document.getElementById("utOutput");
const utDownloadRow = document.getElementById("utDownloadRow");
const utButtons = document.querySelectorAll(".ut-btn");
let utLoaded = false;
let utData = null;      // finalized snapshot of the shown shift
let utView = null;

async function loadUserTimetableMeta() {
  if (utLoaded) return;
  try {
    const res = await fetch("/api/user/shifts");
    const meta = await res.json();
    utShift.innerHTML = meta.shifts.map((x) => `<option value="${x}">${x}</option>`).join("");
    utLoaded = true;
  } catch (e) {
    utStatus.textContent = `Error: ${e.message}`;
  }
}

utShift.addEventListener("change", () => {
  utData = null; utView = null;
  utOptions.classList.add("hidden");
  utStatus.textContent = "";
});

utShowBtn.addEventListener("click", async () => {
  utStatus.textContent = "Loading...";
  utOptions.classList.add("hidden");
  utData = null; utView = null;
  try {
    utData = await callJson("/api/user/timetable", { shift: utShift.value, role: appRole });
    utStatus.textContent = `${utData.shift} — ${utData.department}, ${utData.term === "ODD" ? "Odd" : "Even"} Semester (finalized ${utData.finalized_at})`;
    utOptions.classList.remove("hidden");
    utSubPanel.innerHTML = "";
    utOutput.innerHTML = "";
    utDownloadRow.classList.add("hidden");
    utButtons.forEach((b) => b.classList.remove("active"));
  } catch (e) {
    utStatus.textContent = e.message;
  }
});

utButtons.forEach((b) => b.addEventListener("click", () => selectUserView(b.dataset.uview)));

function userShowButton(onClick) {
  document.getElementById("uSubShowBtn").addEventListener("click", onClick);
}

function selectUserView(view) {
  if (!utData) return;
  utView = view;
  utButtons.forEach((b) => b.classList.toggle("active", b.dataset.uview === view));
  utOutput.innerHTML = "";
  utDownloadRow.classList.add("hidden");
  const show = (fn, data) => { renderInto(utOutput, fn, data); utDownloadRow.classList.remove("hidden"); };
  const picker = (title, label, items) => {
    utSubPanel.innerHTML = `<div class="sub-panel"><h3 class="panel-title">${title}</h3>
      <div class="field-row"><label>${label}
        <select id="uSubSelect">${items.map((i) => `<option value="${bpEscape(i)}">${bpEscape(i)}</option>`).join("") || "<option value=''>None</option>"}</select>
      </label></div>
      <button class="show-btn" id="uSubShowBtn" ${items.length ? "" : "disabled"}>Show Timetable</button></div>`;
  };
  if (view === "all") { utSubPanel.innerHTML = ""; show(renderAllTimetable, utData.all); return; }
  if (view === "lab") { utSubPanel.innerHTML = ""; show(renderLabTimetable, utData.lab); return; }
  if (view === "student") {
    picker("Student Timetable", "Class", utData.classes);
    userShowButton(() => { const v = document.getElementById("uSubSelect").value; if (v) show(renderStudentTimetable, utData.students[v]); });
    return;
  }
  if (view === "faculty") {
    if (appRole === "student") return;
    picker("Faculty Timetable", "Faculty", utData.faculty_list);
    userShowButton(() => { const v = document.getElementById("uSubSelect").value; if (v) show(renderFacultyTimetable, utData.faculty[v]); });
    return;
  }
  if (view === "exam") {
    picker("Exam Timetable", "Exam Type", utData.exam_types);
    userShowButton(() => { const v = document.getElementById("uSubSelect").value; if (v) show(renderExamTimetable, utData.exams[v]); });
  }
}

function saveHtmlFile(title, bodyHtml, filename) {
  const fullHtml = `<!DOCTYPE html><html><head><meta charset="UTF-8">
<title>${title}</title>
<style>${DOWNLOAD_TABLE_CSS}</style>
</head><body>
${bodyHtml}
</body></html>`;
  const blob = new Blob([fullHtml], { type: "text/html" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

document.getElementById("utDownloadBtn").addEventListener("click", () => {
  if (!utOutput.innerHTML.trim() || !utData) return;
  const title = VIEW_TITLES[utView] || "Timetable";
  saveHtmlFile(title,
    `<h1>${title}</h1><p class="meta">${utData.shift} — downloaded ${new Date().toLocaleString()}</p>${utOutput.innerHTML}`,
    slugify(`${title}_${utData.shift}`) + ".html");
});

document.getElementById("utDownloadAllBtn").addEventListener("click", () => {
  if (!utData) return;
  const tmp = document.createElement("div");
  const sections = [];
  const grab = (heading, fn, data) => {
    renderInto(tmp, fn, data);
    sections.push(`<h2 class="section-title">${bpEscape(heading)}</h2>${tmp.innerHTML}`);
  };
  grab("Master Timetable", renderAllTimetable, utData.all);
  utData.classes.forEach((c) => grab(`Student Timetable — ${c}`, renderStudentTimetable, utData.students[c]));
  if (appRole !== "student" && utData.faculty_list) {
    utData.faculty_list.forEach((f) => grab(`Faculty Timetable — ${f}`, renderFacultyTimetable, utData.faculty[f]));
  }
  grab("Lab Timetable", renderLabTimetable, utData.lab);
  utData.exam_types.forEach((t) => grab(`Exam Timetable — ${t}`, renderExamTimetable, utData.exams[t]));
  saveHtmlFile("All Timetables",
    `<h1>All Timetables — ${bpEscape(utData.shift)}</h1><p class="meta">${bpEscape(utData.department)}, ${utData.term === "ODD" ? "Odd" : "Even"} Semester — downloaded ${new Date().toLocaleString()}</p>${sections.join("")}`,
    slugify(`All_Timetables_${utData.shift}`) + ".html");
});

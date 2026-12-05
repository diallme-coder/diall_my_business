/* Small progressive enhancements. Every page works without JavaScript except the slot picker. */
(function () {
  "use strict";
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  // Dismiss flash messages
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-dismiss]");
    if (btn) btn.parentElement.remove();
  });

  // Filters that apply as soon as they change (no inline JavaScript, so a strict CSP can block injected scripts)
  $$("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

  // Confirm dangerous actions
  $$("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      if (!window.confirm(form.getAttribute("data-confirm"))) e.preventDefault();
    });
  });

  // Public mobile menu
  var navToggle = $("[data-nav-toggle]");
  if (navToggle) navToggle.addEventListener("click", function () {
    var nav = $("[data-nav]");
    var open = nav.classList.toggle("open");
    navToggle.setAttribute("aria-expanded", open ? "true" : "false");
  });

  // Portal mobile sidebar
  var sideToggle = $("[data-sidebar-toggle]");
  var sidebar = $("[data-sidebar]"), backdrop = $("[data-sidebar-backdrop]");
  function closeSide() { sidebar.classList.remove("open"); backdrop.classList.remove("open"); }
  if (sideToggle) {
    sideToggle.addEventListener("click", function () { sidebar.classList.add("open"); backdrop.classList.add("open"); });
    backdrop.addEventListener("click", closeSide);
  }

  // Booking: date strip + time slots
  var booking = $("[data-booking]");
  if (booking) {
    var slotsBox = $("[data-slots]", booking), startInput = $("[data-start]", booking);
    var summary = $("[data-summary]", booking), submit = $("[data-submit]", booking);
    var chosenDay = null, chosenLabel = "";
    function updateSummary() {
      var type = $("input[name=appt_type]:checked", booking);
      var typeLabel = type ? type.closest("label").querySelector("strong").textContent : "";
      if (startInput.value && chosenDay) {
        summary.hidden = false;
        summary.textContent = "Requesting: " + typeLabel + " on " + chosenDay + " at " + chosenLabel;
      } else { summary.hidden = true; }
      if (submit) submit.disabled = !startInput.value;
    }
    function loadSlots(btn) {
      $$(".day-btn", booking).forEach(function (b) { b.classList.remove("on"); b.setAttribute("aria-checked", "false"); });
      btn.classList.add("on"); btn.setAttribute("aria-checked", "true");
      var d = new Date(btn.getAttribute("data-day") + "T12:00:00");
      chosenDay = d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
      startInput.value = ""; updateSummary();
      slotsBox.innerHTML = '<p class="muted">Loading times…</p>';
      fetch("/api/slots?date=" + encodeURIComponent(btn.getAttribute("data-day")), { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          slotsBox.innerHTML = "";
          if (!data.slots.length) { slotsBox.innerHTML = '<p class="muted">No times left on this day. Please pick another date.</p>'; return; }
          data.slots.forEach(function (s) {
            var b = document.createElement("button");
            b.type = "button"; b.className = "slot-btn"; b.textContent = s.label;
            b.addEventListener("click", function () {
              $$(".slot-btn", slotsBox).forEach(function (x) { x.classList.remove("on"); });
              b.classList.add("on"); startInput.value = s.value; chosenLabel = s.label; updateSummary();
            });
            slotsBox.appendChild(b);
          });
        })
        .catch(function () { slotsBox.innerHTML = '<p class="muted">Could not load times. Please refresh the page.</p>'; });
    }
    $$(".day-btn", booking).forEach(function (btn) { btn.addEventListener("click", function () { loadSlots(btn); }); });
    // Medicare topics need a Scope of Appointment
    var topic = $("select[name=topic]", booking), soa = $("[data-soa]", booking);
    if (topic && soa) {
      var syncSoa = function () { soa.hidden = topic.value !== "Medicare"; };
      topic.addEventListener("change", syncSoa); syncSoa();
    }
    $$("input[name=appt_type]", booking).forEach(function (r) { r.addEventListener("change", updateSummary); });
    var first = $(".day-btn", booking);
    if (first) loadSlots(first);
    booking.addEventListener("submit", function (e) {
      if (!startInput.value) { e.preventDefault(); alert("Please choose a date and time."); }
    });
  }

  // Upload dropzone: show chosen file names, drag highlight
  $$("[data-dropzone]").forEach(function (zone) {
    var input = $("input[type=file]", zone), out = $("[data-dz-files]", zone);
    input.addEventListener("change", function () {
      out.textContent = Array.prototype.map.call(input.files, function (f) { return f.name; }).join(", ");
    });
    ["dragenter", "dragover"].forEach(function (ev) { zone.addEventListener(ev, function () { zone.classList.add("drag"); }); });
    ["dragleave", "drop"].forEach(function (ev) { zone.addEventListener(ev, function () { zone.classList.remove("drag"); }); });
  });

  // CMS repeaters: add / remove rows and renumber field names before saving
  $$("[data-repeater]").forEach(function (rep) {
    var name = rep.getAttribute("data-repeater"), rows = $("[data-rows]", rep), tpl = $("[data-row-template]", rep);
    $("[data-add-row]", rep).addEventListener("click", function () {
      rows.appendChild(tpl.content.cloneNode(true));
      renumber();
      var last = rows.lastElementChild; if (last) { var f = $("input, textarea", last); if (f) f.focus(); }
    });
    rep.addEventListener("click", function (e) {
      if (e.target.closest("[data-remove-row]")) { e.target.closest(".repeat-row").remove(); renumber(); }
    });
    function renumber() {
      $$(".repeat-row", rows).forEach(function (row, i) {
        $$("[data-name]", row).forEach(function (f) { f.name = name + "-" + i + "-" + f.getAttribute("data-name"); });
      });
    }
    renumber();
  });

  // Staff/admin form: show permissions only for staff role
  var roleSelect = $("[data-role]"), perms = $("[data-perms]");
  if (roleSelect && perms) {
    var sync = function () { perms.style.display = roleSelect.value === "staff" ? "" : "none"; };
    roleSelect.addEventListener("change", sync); sync();
  }

  // Backups: "Save to external disk" lets the admin pick the folder (e.g. an external drive)
  var saveBtn = $("[data-save-external]");
  if (saveBtn && window.showSaveFilePicker && window.fetch) {
    saveBtn.addEventListener("click", function (e) {
      e.preventDefault();
      var form = saveBtn.form, status = $("[data-backup-status]");
      var stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, "").replace("T", "-");
      window.showSaveFilePicker({
        suggestedName: "broker-backup-" + stamp + "-manual.zip",
        types: [{ description: "Backup file", accept: { "application/zip": [".zip"] } }]
      }).then(function (handle) {
        saveBtn.disabled = true;
        status.textContent = "Creating the backup… this can take a few minutes with many documents.";
        return fetch(form.action, {
          method: "POST", body: new FormData(form), credentials: "same-origin",
          headers: { "X-Requested-With": "fetch" }
        }).then(function (r) {
          if (!r.ok) {
            return r.json().catch(function () { return {}; }).then(function (j) {
              throw new Error(j.error || ("Backup failed (" + r.status + ")"));
            });
          }
          status.textContent = "Saving to your disk…";
          return handle.createWritable().then(function (w) { return r.body.pipeTo(w); });
        }).then(function () {
          status.textContent = "✓ Backup saved as " + handle.name + ". Keep the drive somewhere safe.";
        });
      }).catch(function (err) {
        if (err && err.name === "AbortError") return;          // the admin closed the save window
        status.textContent = "⚠ " + (err && err.message ? err.message : "Backup failed.");
      }).then(function () { saveBtn.disabled = false; });
    });
  }

  // Enrollment: the date only applies to "Enrolled"
  var enrSelect = $("[data-enrollment-status]"), enrDate = $("[data-enrolled-at]");
  if (enrSelect && enrDate) {
    enrSelect.addEventListener("change", function () {
      var enrolled = enrSelect.value === "enrolled";
      enrDate.disabled = !enrolled;
      if (!enrolled) enrDate.value = "";
    });
  }

  // Light / dark mode toggle (portal). The choice is remembered on this device.
  var modeBtn = $("[data-mode-toggle]");
  if (modeBtn) {
    var syncLabel = function () {
      var dark = document.documentElement.getAttribute("data-mode") === "dark";
      modeBtn.setAttribute("aria-pressed", dark ? "true" : "false");
      modeBtn.title = dark ? "Switch to light mode" : "Switch to dark mode";
    };
    syncLabel();
    modeBtn.addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-mode") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-mode", next);
      try { localStorage.setItem("portal-mode", next); } catch (e) { /* not saved */ }
      syncLabel();
    });
  }

  // Copy placeholder chips
  $$("[data-copy]").forEach(function (chip) {
    chip.addEventListener("click", function () {
      if (navigator.clipboard) navigator.clipboard.writeText(chip.getAttribute("data-copy"));
      var old = chip.textContent; chip.textContent = "Copied!"; setTimeout(function () { chip.textContent = old; }, 900);
    });
  });
})();

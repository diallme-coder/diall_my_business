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

  // Booking: month calendar + time list (like a scheduling page)
  var booking = $("[data-booking]");
  if (booking) {
    var slotsBox = $("[data-slots]", booking), startInput = $("[data-start]", booking);
    var summary = $("[data-summary]", booking), submit = $("[data-submit]", booking);
    var sched = $("[data-scheduler]", booking);
    var sumDate = $("[data-sum-date]", booking), sumTime = $("[data-sum-time]", booking), timesDay = $("[data-times-day]", booking);
    var chosenDay = null, chosenLabel = "", loadToken = 0;
    var fmtDay = function (iso, opts) { return new Date(iso + "T12:00:00").toLocaleDateString(undefined, opts); };
    function updateSummary() {
      var type = $("input[name=appt_type]:checked", booking);
      var typeLabel = type ? type.closest("label").querySelector("strong").textContent : "";
      if (sumTime) sumTime.textContent = startInput.value && chosenLabel ? chosenLabel : "Choose a time";
      if (summary) {
        if (startInput.value && chosenDay) {
          summary.hidden = false;
          summary.textContent = "Requesting: " + typeLabel + " on " + chosenDay + " at " + chosenLabel;
        } else { summary.hidden = true; }
      }
      if (submit) submit.disabled = !startInput.value;
    }
    function showMonth(key) {
      $$("[data-month]", booking).forEach(function (m) { m.hidden = m.getAttribute("data-month") !== key; });
    }
    function selectDay(btn, keepStart) {
      var iso = btn.getAttribute("data-day");
      $$(".cal-day", booking).forEach(function (b) { b.classList.remove("on"); b.setAttribute("aria-pressed", "false"); });
      btn.classList.add("on"); btn.setAttribute("aria-pressed", "true");
      chosenDay = fmtDay(iso, { weekday: "long", month: "long", day: "numeric" });
      if (sumDate) sumDate.textContent = fmtDay(iso, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
      if (timesDay) timesDay.textContent = chosenDay;
      var wanted = keepStart ? startInput.value : "";
      startInput.value = ""; chosenLabel = ""; updateSummary();
      slotsBox.innerHTML = '<p class="muted small">Loading times…</p>';
      var token = ++loadToken;
      fetch("/api/slots?date=" + encodeURIComponent(iso), { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (token !== loadToken) return;            // a newer day was clicked meanwhile
          slotsBox.innerHTML = "";
          if (!data.slots.length) { slotsBox.innerHTML = '<p class="muted small">No times left on this day. Please pick another date.</p>'; return; }
          data.slots.forEach(function (s) {
            var b = document.createElement("button");
            b.type = "button"; b.className = "time-btn"; b.textContent = s.label;
            b.setAttribute("aria-pressed", "false");
            var choose = function () {
              $$(".time-btn", slotsBox).forEach(function (x) { x.classList.remove("on"); x.setAttribute("aria-pressed", "false"); });
              b.classList.add("on"); b.setAttribute("aria-pressed", "true");
              startInput.value = s.value; chosenLabel = s.label; updateSummary();
            };
            b.addEventListener("click", choose);
            slotsBox.appendChild(b);
            if (wanted && s.value === wanted) choose();
          });
        })
        .catch(function () { slotsBox.innerHTML = '<p class="muted small">Could not load times. Please refresh the page.</p>'; });
    }
    $$(".cal-day", booking).forEach(function (btn) { btn.addEventListener("click", function () { selectDay(btn, false); }); });
    $$("[data-month-go]", booking).forEach(function (a) {
      a.addEventListener("click", function () { var k = a.getAttribute("data-month-go"); if (k) showMonth(k); });
    });
    if (sched) {
      var initial = sched.getAttribute("data-initial-day");
      var startBtn = (initial && $('.cal-day[data-day="' + initial + '"]', booking)) || $(".cal-day", booking);
      if (startBtn) {
        showMonth(startBtn.closest("[data-month]").getAttribute("data-month"));
        selectDay(startBtn, !!sched.getAttribute("data-initial-start"));
      }
    }
    // Medicare topics need a Scope of Appointment
    var topic = $("select[name=topic]", booking), soa = $("[data-soa]", booking);
    if (topic && soa) {
      var medicareTopics = ["Medicare"];
      try { medicareTopics = JSON.parse(topic.getAttribute("data-medicare-topics") || "[\"Medicare\"]"); } catch (e) { /* keep default */ }
      var syncSoa = function () { soa.hidden = medicareTopics.indexOf(topic.value) === -1; };
      topic.addEventListener("change", syncSoa); syncSoa();
    }
    $$("input[name=appt_type]", booking).forEach(function (r) { r.addEventListener("change", updateSummary); });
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

  // Collapsible sidebar (desktop). Remembered on this device; mode.js applies it before paint.
  var collapseBtn = $("[data-side-collapse]");
  if (collapseBtn) {
    var syncSide = function () {
      var c = document.documentElement.getAttribute("data-side") === "collapsed";
      collapseBtn.setAttribute("aria-pressed", c ? "true" : "false");
      collapseBtn.setAttribute("aria-label", c ? "Expand menu" : "Collapse menu");
      collapseBtn.title = c ? "Expand menu" : "Collapse menu";
    };
    syncSide();
    collapseBtn.addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-side") === "collapsed" ? "open" : "collapsed";
      document.documentElement.setAttribute("data-side", next);
      try { localStorage.setItem("portal-side", next); } catch (e) { /* not saved */ }
      syncSide();
    });
  }

  // Live counts: poll a small JSON endpoint while the page is visible; no full page reloads.
  var live = $("[data-live-config]");
  if (live && window.fetch) {
    var last = {}, timer = null, failures = 0;
    var setText = function (key, value) {
      $$('[data-live="' + key + '"]').forEach(function (el) {
        el.textContent = value;
        if (key === "unread") el.hidden = !value;
      });
    };
    var toast = function (text, href) {
      var old = $(".toast"); if (old) old.remove();
      var t = document.createElement("div");
      t.className = "toast"; t.setAttribute("role", "status");
      var span = document.createElement("span"); span.textContent = text; t.appendChild(span);
      if (href) { var a = document.createElement("a"); a.href = href; a.textContent = "Review"; t.appendChild(a); }
      document.body.appendChild(t);
      setTimeout(function () { t.remove(); }, 8000);
    };
    var poll = function () {
      if (document.hidden) return;
      fetch(live.getAttribute("data-url"), { credentials: "same-origin", headers: { "Accept": "application/json" } })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (d) {
          failures = 0;
          Object.keys(d).forEach(function (k) { setText(k, d[k]); });
          if (last.pending !== undefined && d.pending > last.pending) {
            var n = d.pending - last.pending;
            toast(n + " new appointment request" + (n > 1 ? "s" : ""), live.getAttribute("data-pending-url"));
          }
          last = d;
          var pill = $("[data-live-status]"); if (pill) pill.hidden = false;
        })
        .catch(function () {
          failures += 1;
          var pill = $("[data-live-status]"); if (pill) pill.hidden = true;
          if (failures >= 5) clearInterval(timer);   // signed out or offline: stop quietly
        });
    };
    poll();
    timer = setInterval(poll, 30000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });
  }

  // Data tables: click a column heading to sort; long tables are split into pages of 25.
  $$("table[data-table]").forEach(function (table) {
    var tbody = table.tBodies[0];
    if (!tbody) return;
    var rows = Array.prototype.slice.call(tbody.rows);
    if (rows.length < 2) return;
    var pageSize = parseInt(table.getAttribute("data-page-size") || "25", 10);
    var page = 0, pager = null;
    var cellValue = function (row, i) {
      var c = row.cells[i]; if (!c) return "";
      return c.getAttribute("data-sort") !== null ? c.getAttribute("data-sort") : c.textContent.trim().toLowerCase();
    };
    var render = function () {
      var pages = Math.ceil(rows.length / pageSize);
      if (page >= pages) page = pages - 1;
      rows.forEach(function (r, i) {
        tbody.appendChild(r);
        r.hidden = pages > 1 && (i < page * pageSize || i >= (page + 1) * pageSize);
      });
      if (pages <= 1) { if (pager) pager.hidden = true; return; }
      if (!pager) {
        pager = document.createElement("nav");
        pager.className = "pager"; pager.setAttribute("aria-label", "Table pages");
        (table.closest(".table-wrap") || table).insertAdjacentElement("afterend", pager);
      }
      pager.hidden = false;
      pager.innerHTML = "";
      var info = document.createElement("span");
      info.textContent = "Showing " + (page * pageSize + 1) + "–" + Math.min((page + 1) * pageSize, rows.length) + " of " + rows.length;
      var btns = document.createElement("span"); btns.className = "pager-btns";
      var mk = function (label, target, current, disabled) {
        var b = document.createElement("button");
        b.type = "button"; b.className = "btn btn-light btn-sm"; b.textContent = label;
        if (current) b.setAttribute("aria-current", "true");
        b.disabled = !!disabled;
        b.addEventListener("click", function () { page = target; render(); table.scrollIntoView({ block: "nearest" }); });
        btns.appendChild(b);
      };
      mk("‹ Prev", page - 1, false, page === 0);
      for (var p = 0; p < pages; p++) {
        if (pages > 7 && Math.abs(p - page) > 2 && p !== 0 && p !== pages - 1) continue;
        mk(String(p + 1), p, p === page);
      }
      mk("Next ›", page + 1, false, page === pages - 1);
      pager.appendChild(info); pager.appendChild(btns);
    };
    $$("thead th", table).forEach(function (th, i) {
      if (th.hasAttribute("data-nosort") || !th.textContent.trim()) return;
      th.setAttribute("data-sort-col", ""); th.tabIndex = 0;
      th.setAttribute("aria-sort", "none");
      var sort = function () {
        var dir = th.getAttribute("aria-sort") === "ascending" ? "descending" : "ascending";
        $$("thead th", table).forEach(function (o) { if (o.hasAttribute("data-sort-col")) o.setAttribute("aria-sort", "none"); });
        th.setAttribute("aria-sort", dir);
        rows.sort(function (a, b) {
          var x = cellValue(a, i), y = cellValue(b, i);
          var cmp = x.localeCompare(y, undefined, { numeric: true, sensitivity: "base" });
          return dir === "ascending" ? cmp : -cmp;
        });
        page = 0; render();
      };
      th.addEventListener("click", sort);
      th.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sort(); } });
    });
    render();
  });

  // Inactivity sign-out (customers and staff 30 min, admins 60 min). The server enforces the limit;
  // this shows a warning 2 minutes before, keeps the session alive while the person is active, and
  // shares activity between open tabs.
  var idle = $("[data-idle-config]");
  if (idle && window.fetch) {
    var total = parseInt(idle.getAttribute("data-total"), 10) * 1000;
    var KEY = "portal-server-seen", WARN = 120000, PING_EVERY = 60000;
    var dialog = $("[data-idle-dialog]"), countdown = $("[data-idle-countdown]");
    var logoutForm = $("[data-idle-logout]");
    var csrfInput = $("input[name=csrf_token]", logoutForm);
    var store = {
      get: function () { try { return parseInt(localStorage.getItem(KEY) || "0", 10); } catch (e) { return 0; } },
      set: function (v) { try { localStorage.setItem(KEY, String(v)); } catch (e) { /* this tab only */ } }
    };
    var localSeen = Date.now() - (total - parseInt(idle.getAttribute("data-left"), 10) * 1000);
    store.set(Math.max(store.get(), localSeen));
    var lastSeen = function () { return Math.max(store.get(), localSeen); };
    var pinging = false, ended = false;
    var signOut = function () {
      if (ended) return; ended = true;
      logoutForm.submit();
    };
    var ping = function () {
      if (pinging || ended) return; pinging = true;
      fetch(idle.getAttribute("data-keepalive-url"), {
        method: "POST", credentials: "same-origin",
        headers: { "X-CSRF-Token": csrfInput ? csrfInput.value : "", "Accept": "application/json" }
      }).then(function (r) {
        pinging = false;
        if (r.status === 401) { ended = true; window.location = idle.getAttribute("data-login-url"); return; }
        if (r.ok) { localSeen = Date.now(); store.set(localSeen); hide(); }
      }).catch(function () { pinging = false; });
    };
    var show = function () {
      if (!dialog.hidden) return;
      dialog.hidden = false;
      var stay = $("[data-idle-stay]", dialog); if (stay) stay.focus();
    };
    var hide = function () { dialog.hidden = true; };
    var onActivity = function () {
      if (ended || !dialog.hidden) return;          // while the warning is open, only its buttons count
      if (Date.now() - lastSeen() > PING_EVERY) ping();
    };
    ["keydown", "mousedown", "touchstart", "scroll", "wheel"].forEach(function (ev) {
      document.addEventListener(ev, onActivity, { passive: true, capture: true });
    });
    $("[data-idle-stay]", dialog).addEventListener("click", ping);
    $("[data-idle-signout]", dialog).addEventListener("click", signOut);
    dialog.addEventListener("keydown", function (e) { if (e.key === "Escape") ping(); });
    var tick = function () {
      if (ended) return;
      var left = lastSeen() + total - Date.now();
      if (left <= 0) { signOut(); return; }
      if (left <= WARN) {
        show();
        var s = Math.ceil(left / 1000);
        countdown.textContent = Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
      } else if (!dialog.hidden) {
        hide();                                      // another tab kept the session alive
      }
    };
    setInterval(tick, 1000);
    window.addEventListener("storage", function (e) { if (e.key === KEY) tick(); });
  }

  // Home page motion: 3D tilt that follows the pointer, pause when off screen, reveal sections on scroll.
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if ("IntersectionObserver" in window) {
    var sceneObs = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { e.target.classList.toggle("paused", !e.isIntersecting); });
    });
    $$("[data-hero-scene]").forEach(function (sc) { sceneObs.observe(sc); });
  }
  $$("[data-tilt]").forEach(function (stage) {
    if (reduceMotion || !window.matchMedia("(pointer: fine)").matches) return;
    var hero = stage.closest(".hero, .page-hero") || document.body, frame = null;
    hero.addEventListener("pointermove", function (e) {
      if (frame) return;
      frame = requestAnimationFrame(function () {
        frame = null;
        var r = hero.getBoundingClientRect();
        var x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
        stage.style.setProperty("--ry", (x * 14).toFixed(2) + "deg");
        stage.style.setProperty("--rx", (-y * 10).toFixed(2) + "deg");
      });
    });
    hero.addEventListener("pointerleave", function () {
      stage.style.setProperty("--ry", "0deg"); stage.style.setProperty("--rx", "0deg");
    });
  });
  var revealEls = $$("[data-reveal]");
  if (revealEls.length && "IntersectionObserver" in window && !reduceMotion) {
    document.documentElement.classList.add("reveal-ready");
    var ro = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        var siblings = Array.prototype.indexOf.call(e.target.parentNode.children, e.target);
        e.target.style.transitionDelay = Math.min(siblings, 4) * 60 + "ms";   // motion system: 60 ms stagger, max 4 steps
        e.target.classList.add("in"); ro.unobserve(e.target);
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.12 });
    revealEls.forEach(function (el) { ro.observe(el); });
  }

  // Copy placeholder chips
  $$("[data-copy]").forEach(function (chip) {
    chip.addEventListener("click", function () {
      if (navigator.clipboard) navigator.clipboard.writeText(chip.getAttribute("data-copy"));
      var old = chip.textContent; chip.textContent = "Copied!"; setTimeout(function () { chip.textContent = old; }, 900);
    });
  });
})();

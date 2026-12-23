/* TV photo audio app - settings page. Plain ES2017. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var PAGE = 10;
  var s = null;
  var browse = "", allFolders = [], page = 0;
  var dirty = false;

  function esc(x) {
    return String(x).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }
  function getJSON(url) {
    return fetch(url, { cache: "no-store", credentials: "same-origin" }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) { throw new Error(j.error || r.status); } return j; });
    });
  }
  function msg(text, cls) { $("saveMsg").textContent = text; $("saveMsg").className = cls || "muted"; }
  function changed() { dirty = true; msg(t("unsaved")); }

  function render() {
    setLang(s.lang);
    Array.prototype.forEach.call(document.querySelectorAll('input[name="lang"]'), function (r) {
      r.checked = r.value === s.lang;
    });
    $("photoDir").textContent = s.photo_dir || "/";
    $("recursive").checked = !!s.recursive;
    var cap = s.caption || "date";
    $("capDate").checked = cap === "date" || cap === "both";
    $("capFolder").checked = cap === "folder" || cap === "both";
    $("blurBg").checked = s.blur_bg !== false;
    Array.prototype.forEach.call(document.querySelectorAll('input[name="quality"]'), function (r) {
      r.checked = r.value === (s.quality || "fhd");
    });
    applyTheme(s.theme || "blue");
    Array.prototype.forEach.call(document.querySelectorAll('input[name="theme"]'), function (r) {
      r.checked = r.value === (s.theme || "blue");
    });
    Array.prototype.forEach.call(document.querySelectorAll('input[name="dsrc"]'), function (r) {
      r.checked = r.value === (s.date_source || "folders");
    });
    renderDates();
    $("interval").value = s.interval;
    $("rescan").value = String(s.rescan_minutes || 60);
    $("spotify").value = s.spotify_name;
    $("spotifyIdle").value = String(s.spotify_idle_minutes === undefined ? 5 : s.spotify_idle_minutes);
    renderCount();
    renderRadios();
    renderAccount();
    renderFolders();
  }

  function renderCount() {
    $("photoCount").textContent = typeof s.photo_count === "number" ?
      t("photoCount", { n: s.photo_count.toLocaleString(s.lang) }) : "";
    $("notAllowed").hidden = !s.folder_not_allowed;
    renderScan();
  }

  // ---------- last / next search for new photos ----------
  function when(sec, bare) {      // bare: "21:11" instead of "today at 21:11"
    var d = new Date(sec * 1000), now = new Date();
    var hm = d.getHours() + ":" + ("0" + d.getMinutes()).slice(-2);
    if (d.toDateString() === now.toDateString()) { return bare ? hm : t("today", { t: hm }); }
    return s.lang === "cs" ? d.getDate() + ". " + (d.getMonth() + 1) + ". " + hm :
      d.toLocaleDateString("en", { month: "short", day: "numeric" }) + " " + hm;
  }
  var scanPoll = null;
  function renderScan() {
    var busy = !!s.scanning;
    $("scanBtn").disabled = busy;
    if (busy) { $("scanState").textContent = t("scanRunning"); return; }
    $("scanState").textContent = s.scanned_at ?
      t("scanState", { when: when(s.scanned_at), next: when(s.scanned_at + (s.rescan_minutes || 60) * 60, true) }) :
      t("scanNever");
  }
  function pollScan() {
    clearTimeout(scanPoll);
    getJSON("api/settings").then(function (j) {
      s.scanning = j.scanning; s.scanned_at = j.scanned_at;
      s.photo_count = j.photo_count; s.folder_count = j.folder_count;
      renderCount();
      if (j.scanning) { scanPoll = setTimeout(pollScan, 3000); }
    }).catch(function () { scanPoll = setTimeout(pollScan, 5000); });
  }
  $("scanBtn").addEventListener("click", function () {
    s.scanning = true; renderScan();
    fetch("api/rescan", { method: "POST", credentials: "same-origin" })
      .then(function () { scanPoll = setTimeout(pollScan, 1500); })
      .catch(function () { s.scanning = false; renderScan(); });
  });

  // ---------- photo dates ----------
  function num(n) { return (n || 0).toLocaleString(s.lang); }
  function renderDates() {
    var fs = s.folder_stats, ex = s.exif;
    var useExif = (s.date_source || "folders") === "exif";
    $("exifState").textContent = useExif && ex ?
      t("exifProgress", { k: num(ex.known), n: num(ex.total) }) + (ex.running ? " " + t("exifRunning") : "") : "";
    if (!fs) { $("folderStats").textContent = ""; $("folderEx").innerHTML = ""; return; }
    $("folderStats").textContent = t("folderStats", { f: num(fs.folders), d: num(fs.day), m: num(fs.month),
      y: num(fs.year), x: num(fs.none) }) + " " +
      t("folderOrder", { o: t(fs.order && fs.order.first === "dm" ? "orderDm" : "orderMd") });
    $("folderEx").innerHTML = fs.examples && fs.examples.length ?
      '<div class="muted">' + t("folderExamples") + '</div><ul class="dates-ex">' +
      fs.examples.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>" : "";
  }
  Array.prototype.forEach.call(document.querySelectorAll('input[name="dsrc"]'), function (r) {
    r.addEventListener("change", function () { s.date_source = r.value; renderDates(); changed(); });
  });
  // while the dates are being read from the photos, show the progress
  setInterval(function () {
    if (!s || s.date_source !== "exif" || dirty) { return; }
    getJSON("api/settings").then(function (j) {
      s.exif = j.exif; s.folder_stats = j.folder_stats; renderDates();
    }).catch(function () { /* ignore */ });
  }, 15000);

  Array.prototype.forEach.call(document.querySelectorAll('input[name="quality"]'), function (r) {
    r.addEventListener("change", changed);
  });

  // ---------- colour profile (shown at once, saved with Save) ----------
  Array.prototype.forEach.call(document.querySelectorAll('input[name="theme"]'), function (r) {
    r.addEventListener("change", function () { s.theme = r.value; applyTheme(s.theme); changed(); });
  });

  // ---------- language ----------
  Array.prototype.forEach.call(document.querySelectorAll('input[name="lang"]'), function (r) {
    r.addEventListener("change", function () { s.lang = r.value; render(); changed(); });
  });

  // ---------- radios ----------
  var editing = -1;   // index of the radio being edited
  function renderRadios() {
    var ul = $("radios");
    if (!s.radios.length) { ul.innerHTML = '<li class="muted">' + t("noRadios") + "</li>"; return; }
    ul.innerHTML = s.radios.map(function (r, i) {
      if (r.none) {   // fixed "No music" item: can only be moved
        return '<li class="radio-row"><span class="fixed">' + esc(t("noMusicFixed", { name: s.spotify_name || "TV Photos" })) + "</span>" +
          (i > 0 ? '<span class="btns"><button class="ghost" data-act="up" data-i="' + i + '">' + t("moveUp") +
            "</button></span>" : "") + "</li>";
      }
      if (i === editing) {
        return '<li class="radio-row edit-row">' +
          '<input type="text" id="editName" value="' + esc(r.name) + '" placeholder="' + esc(t("namePh")) + '">' +
          '<input type="url" id="editUrl" value="' + esc(r.url) + '" placeholder="https://…">' +
          '<span class="btns">' +
          '<button class="ghost" data-act="testEdit" data-i="' + i + '">' + t("testAudio") + "</button>" +
          '<button data-act="apply" data-i="' + i + '">' + t("apply") + "</button>" +
          '<button class="ghost" data-act="cancel" data-i="' + i + '">' + t("cancel") + "</button></span></li>";
      }
      return '<li class="radio-row"><span>' + esc(r.name) + "<br><small>" + esc(r.url) + "</small></span>" +
        '<span class="btns">' +
        '<button class="ghost" data-act="test" data-i="' + i + '">' + t("testAudio") + "</button>" +
        '<button class="ghost" data-act="edit" data-i="' + i + '">' + t("edit") + "</button>" +
        (i > 0 ? '<button class="ghost" data-act="up" data-i="' + i + '">' + t("moveUp") + "</button>" : "") +
        '<button class="danger" data-act="del" data-i="' + i + '">' + t("del") + "</button></span></li>";
    }).join("");
    if (editing >= 0) { $("editName").focus(); }
  }

  $("radios").addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b) { return; }
    var i = +b.getAttribute("data-i");
    var act = b.getAttribute("data-act");
    if (act === "test") { testPlay(s.radios[i].url, b); return; }
    if (act === "testEdit") { testPlay($("editUrl").value.trim(), b); return; }
    stopPreview();
    if (act === "edit") { editing = i; renderRadios(); return; }
    if (act === "cancel") { editing = -1; renderRadios(); return; }
    if (act === "apply") {
      var n = $("editName").value.trim(), u = $("editUrl").value.trim();
      if (!n || !/^https?:\/\//.test(u)) { alert(t("manualError")); return; }
      s.radios[i] = { name: n, url: u };
      editing = -1;
    }
    if (act === "del") { s.radios.splice(i, 1); editing = -1; }
    if (act === "up" && i > 0) { var x = s.radios[i - 1]; s.radios[i - 1] = s.radios[i]; s.radios[i] = x; editing = -1; }
    renderRadios(); changed();
  });

  // short preview of a stream
  var preview = new Audio();
  var previewBtn = null;
  function stopPreview() {
    preview.pause();
    if (previewBtn) { previewBtn.textContent = t("testAudio"); previewBtn = null; }
  }
  function testPlay(url, btn) {
    if (previewBtn === btn) { stopPreview(); return; }
    stopPreview();
    preview.src = url;
    previewBtn = btn;
    btn.textContent = t("stopAudio");
    preview.play().catch(function () { btn.textContent = t("testFailed"); previewBtn = null; });
  }

  // ---------- folders (10 per page) ----------
  function loadFolders(path) {
    getJSON("api/folders?path=" + encodeURIComponent(path)).then(function (j) {
      browse = j.path; allFolders = j.folders; page = 0;
      renderFolders();
    }).catch(function (e) {
      $("folders").innerHTML = '<li class="err">' + esc(t("folderError", { e: e.message })) + "</li>";
      $("pager").hidden = true;
      if (path) { loadFolders(""); }
    });
  }
  function renderFolders() {
    $("browsePath").textContent = "/" + browse;
    var pages = Math.max(1, Math.ceil(allFolders.length / PAGE));
    if (page >= pages) { page = pages - 1; }
    var part = allFolders.slice(page * PAGE, page * PAGE + PAGE);
    $("folders").innerHTML = part.length ? part.map(function (f) {
      return '<li><span class="folder" data-f="' + esc(f) + '">📁 ' + esc(f) + "</span></li>";
    }).join("") : '<li class="muted">' + t("noSubfolders") + "</li>";
    $("pager").hidden = pages < 2;
    $("pageInfo").textContent = t("pageOf", { p: page + 1, n: pages, c: allFolders.length });
    $("prevPage").disabled = page === 0;
    $("nextPage").disabled = page >= pages - 1;
  }
  $("prevPage").addEventListener("click", function () { if (page > 0) { page--; renderFolders(); } });
  $("nextPage").addEventListener("click", function () { page++; renderFolders(); });
  $("folders").addEventListener("click", function (e) {
    var f = e.target.closest(".folder");
    if (f) { loadFolders((browse ? browse + "/" : "") + f.getAttribute("data-f")); }
  });
  $("upBtn").addEventListener("click", function () {
    loadFolders(browse.split("/").slice(0, -1).join("/"));
  });
  $("pickBtn").addEventListener("click", function () {
    s.photo_dir = browse; $("photoDir").textContent = browse || "/"; changed();
  });

  ["recursive", "capDate", "capFolder", "blurBg", "interval", "rescan", "spotify", "spotifyIdle"].forEach(function (id) {
    $(id).addEventListener("change", changed);
  });

  // ---------- radio search ----------
  var lastResults = [];
  function doSearch() {
    var q = $("search").value.trim();
    if (q.length < 2) { return; }
    $("searchMsg").textContent = t("searching");
    $("results").innerHTML = "";
    getJSON("api/radio/search?q=" + encodeURIComponent(q)).then(function (list) {
      lastResults = list;
      $("searchMsg").textContent = list.length ? t("results") : t("nothing");
      $("results").innerHTML = list.map(function (r, i) {
        return '<li class="radio-row"><span>' + esc(r.name) + " <small>" + esc(r.country) + " · " + esc(r.codec) +
          (r.bitrate ? " " + r.bitrate + " kbps" : "") + "</small></span>" +
          '<span class="btns"><button class="ghost" data-act="test" data-i="' + i + '">' + t("testAudio") + "</button>" +
          '<button data-act="add" data-i="' + i + '">' + t("add") + "</button></span></li>";
      }).join("");
    }).catch(function () { $("searchMsg").innerHTML = '<span class="err">' + t("radioDbDown") + "</span>"; });
  }
  $("searchBtn").addEventListener("click", doSearch);
  $("search").addEventListener("keydown", function (e) { if (e.keyCode === 13) { doSearch(); } });
  $("results").addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b) { return; }
    var r = lastResults[+b.getAttribute("data-i")];
    if (b.getAttribute("data-act") === "test") { testPlay(r.url, b); return; }
    s.radios.push({ name: r.name, url: r.url });
    b.textContent = t("added"); b.disabled = true;
    renderRadios(); changed();
  });
  $("manBtn").addEventListener("click", function () {
    var n = $("manName").value.trim(), u = $("manUrl").value.trim();
    if (!n || !/^https?:\/\//.test(u)) { alert(t("manualError")); return; }
    s.radios.push({ name: n, url: u });
    $("manName").value = ""; $("manUrl").value = "";
    renderRadios(); changed();
  });

  // ---------- NAS account ----------
  function renderAccount() {
    var list = (s.shares || []).join(", ") || "–";
    $("accountState").textContent = s.user ? t("accountUser", { u: s.user, s: list }) : t("accountGuest", { s: list });
    $("accountState").className = s.user ? "ok" : "muted";
    $("loginLink").hidden = !!s.user;
    $("logoutBtn").hidden = !s.user;
  }
  $("logoutBtn").addEventListener("click", function () {
    fetch("api/logout", { method: "POST", credentials: "same-origin" }).then(function () { location.reload(); });
  });

  // ---------- save ----------
  function save(close) {
    stopPreview();
    var body = {
      theme: s.theme || "blue",
      lang: s.lang, photo_dir: s.photo_dir, radios: s.radios,
      recursive: $("recursive").checked,
      caption: $("capDate").checked ? ($("capFolder").checked ? "both" : "date") :
        ($("capFolder").checked ? "folder" : "none"),
      date_source: s.date_source || "folders",
      blur_bg: $("blurBg").checked,
      quality: (document.querySelector('input[name="quality"]:checked') || { value: "fhd" }).value,
      interval: +$("interval").value || 10,
      rescan_minutes: +$("rescan").value,
      spotify_name: $("spotify").value,
      spotify_idle_minutes: +$("spotifyIdle").value
    };
    fetch("api/settings", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) {
        if (r.status === 403) { $("notAllowed").hidden = false; throw new Error(t("folderNotAllowed")); }
        if (!r.ok) { throw new Error(r.status); }
        dirty = false;
        if (close) { location.href = "./"; return; }
        msg(t("savedCounting"), "ok");
        setTimeout(reloadCount, 1500);
      })
      .catch(function (e) { msg(t("saveFailed", { e: e.message }), "err"); });
  }
  $("saveBtn").addEventListener("click", function () { save(false); });
  $("saveCloseBtn").addEventListener("click", function () { save(true); });
  $("backBtn").addEventListener("click", function () { location.href = "./"; });   // unsaved changes: the browser asks

  function reloadCount() {
    getJSON("api/settings").then(function (j) {
      s.photo_count = j.photo_count; s.folder_not_allowed = j.folder_not_allowed; renderCount();
      s.exif = j.exif; s.folder_stats = j.folder_stats; renderDates();
      msg(t("saved"), "ok");
    });
  }

  window.addEventListener("beforeunload", function (e) { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

  // ---------- Spotify receiver status ----------
  function spotifyStatus() {
    var el = $("spotifyStatus");
    fetch(location.protocol + "//" + location.hostname + ":8092/now", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (n) {
        var track = (n.name || "") + (n.artists ? " – " + n.artists : "");
        if (!n.running) { el.textContent = t("spotifyStarting"); el.className = "err"; return; }
        el.textContent = n.state === "playing" && track ? t("spotifyPlaying", { track: track }) :
          t("spotifyOk", { name: n.speaker || s.spotify_name });
        el.className = "ok";
      })
      .catch(function () { el.textContent = t("spotifyDown"); el.className = "err"; });
  }

  getJSON("api/settings").then(function (j) {
    s = j; render();
    spotifyStatus();
    setInterval(spotifyStatus, 10000);
    loadFolders(s.photo_dir || "");
  });
})();

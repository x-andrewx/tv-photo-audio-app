/* TV photo audio app - TV page. Plain ES2017 (the 2021 Samsung TV browser is an older Chromium). */
(function () {
  "use strict";

  var settings = null;
  // {type: "radio", index: n, photos: {mode, year}} | {type: "photos", photos: {mode, year}}
  // photos.mode: "random" | "today" (this day in earlier years) | "year"
  var mode = null;
  var startedAt = 0;
  var timer = null;
  var shown = [];           // shown photos, for "previous"
  var pos = -1;
  var upcoming = null;      // next photo, already loaded: {item, url, ready, failed}
  var activeLayer = 0;
  var captionTimer = null, infoTimer = null, audioRetry = null;
  // Spotify receiver (spotify.py, same container tv-photo-audio-app) on port 8092
  var SPOTIFY = location.protocol + "//" + location.hostname + ":8092";
  var nowTimer = null, nowTrack = "", nowState = null, nowInfo = null, nowBadgeTimer = null;

  var $ = function (id) { return document.getElementById(id); };
  var audio = $("audio");
  var layers = [$("layerA"), $("layerB")];

  function api(url) {
    return fetch(url, { cache: "no-store", credentials: "same-origin" }).then(function (r) {
      if (!r.ok) { throw new Error("HTTP " + r.status); }
      return r.json();
    });
  }

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }

  // ---------- menu: quick start + launch picker (what to watch, what to listen to) ----------

  var SEL_KEY = "tvpa.selection";
  var sel = { photos: "random", year: 0, music: "" };   // music = radio name, or "none"

  function loadSel() {
    try { var x = JSON.parse(localStorage.getItem(SEL_KEY) || "{}"); if (x && x.photos) { sel = x; } } catch (e) { /* ignore */ }
  }
  function saveSel() {
    try { localStorage.setItem(SEL_KEY, JSON.stringify(sel)); } catch (e) { /* ignore */ }
  }
  function musicKey(r) { return r.none ? "none" : r.name; }
  function musicName(r) { return r.none ? t("noMusic") : r.name; }
  function musicIndex() {
    for (var i = 0; i < settings.radios.length; i++) {
      if (musicKey(settings.radios[i]) === sel.music) { return i; }
    }
    return 0;
  }
  function yearList() { return settings.years || []; }
  function yearEntry() {
    var ys = yearList();
    for (var i = 0; i < ys.length; i++) { if (ys[i].year === sel.year) { return ys[i]; } }
    return ys[0] || null;
  }
  function count(n) { return t("nPhotos", { n: (n || 0).toLocaleString(getLang()) }); }

  function photoChoiceName(p, year) {
    if (p === "today") { return t("modeToday"); }
    if (p === "year") { return t("modeYear", { y: year }); }
    return t("modeRandom");
  }

  function buildMenu() {
    loadSel();
    var n = settings.photo_count;
    var who = settings.user ? t("whoUser", { user: settings.user }) : t("whoGuest");
    $("photoInfo").textContent = n ? t("photosIn", { who: who, n: n.toLocaleString(getLang()),
      d: (settings.folder_count || 0).toLocaleString(getLang()), dir: settings.photo_dir }) :
      t("noPhotosIn", { dir: settings.photo_dir });
    var first = settings.radios[0];
    $("quickSub").textContent = t("modeRandom") + " · " + (first ? musicName(first) : t("noMusic"));
    renderChips();
    $("quick").focus();
  }

  function renderChips() {
    var ye = yearEntry();
    if (ye) { sel.year = ye.year; } else if (sel.photos === "year") { sel.photos = "random"; }
    var todaySub = settings.today_count ?
      (settings.today_window ? t("nPhotosWin", { n: settings.today_count.toLocaleString(getLang()), w: settings.today_window }) :
        count(settings.today_count)) : t("noneToday");
    var html = chip("photos", "random", t("modeRandom"), count(settings.photo_count), sel.photos === "random") +
      chip("photos", "today", t("modeToday"), todaySub, sel.photos === "today");
    if (ye) {
      html += '<button class="nav chip arrow" data-act="yearPrev" aria-label="' + esc(t("yearOlder")) + '">◀</button>' +
        chip("photos", "year", t("modeYear", { y: ye.year }), count(ye.count), sel.photos === "year") +
        '<button class="nav chip arrow" data-act="yearNext" aria-label="' + esc(t("yearNewer")) + '">▶</button>';
    }
    $("photoChips").innerHTML = html;
    var mi = musicIndex();
    sel.music = settings.radios[mi] ? musicKey(settings.radios[mi]) : "none";
    $("musicChips").innerHTML = settings.radios.map(function (r, i) {
      return chip("music", String(i), musicName(r),
        r.none ? t("noMusicSub", { name: esc(settings.spotify_name || "TV Photos") }) : t("radioSub"), i === mi);
    }).join("");
    var m = settings.radios[mi];
    $("playSub").textContent = photoChoiceName(sel.photos, sel.year) + " · " + (m ? musicName(m) : t("noMusic"));
  }

  function chip(group, value, title, sub, on) {
    return '<button class="nav chip' + (on ? " sel" : "") + '" data-group="' + group + '" data-value="' + esc(value) + '">' +
      esc(title) + "<small>" + sub + "</small></button>";
  }

  function stepYear(dir) {       // dir -1 = older, +1 = newer (the list is newest first)
    var ys = yearList();
    if (!ys.length) { return; }
    var i = 0;
    for (var k = 0; k < ys.length; k++) { if (ys[k].year === sel.year) { i = k; } }
    i = Math.max(0, Math.min(ys.length - 1, i - dir));
    sel.year = ys[i].year;
    sel.photos = "year";
  }

  function onMenuClick(e) {
    var b = e.target.closest ? e.target.closest("button") : null;
    if (!b || mode) { return; }
    var act = b.getAttribute("data-act"), group = b.getAttribute("data-group");
    var keep = null;   // which button keeps focus after the chips are redrawn
    if (b.id === "settingsBtn") { location.href = "settings.html"; return; }
    if (b.id === "quick") { launch("random", 0, 0); return; }
    if (b.id === "play") { launch(sel.photos, sel.year, musicIndex()); return; }
    if (act === "yearPrev" || act === "yearNext") {
      stepYear(act === "yearPrev" ? -1 : 1);
      keep = '[data-act="' + act + '"]';
    } else if (group === "photos") {
      sel.photos = b.getAttribute("data-value");
      keep = '[data-group="photos"][data-value="' + sel.photos + '"]';
    } else if (group === "music") {
      var r = settings.radios[+b.getAttribute("data-value")];
      if (r) { sel.music = musicKey(r); }
      keep = '[data-group="music"][data-value="' + b.getAttribute("data-value") + '"]';
    } else { return; }
    saveSel();
    renderChips();
    var f = document.querySelector(keep);
    if (f) { f.focus(); }
  }
  $("menu").addEventListener("click", onMenuClick);

  function launch(photos, year, musicI) {
    var r = settings.radios[musicI];
    var p = { mode: photos, year: year };
    if (r && !r.none) { start({ type: "radio", index: musicI, photos: p }); }
    else { start({ type: "photos", photos: p }); }
  }

  // spatial navigation between the menu buttons with the remote's arrow keys
  function moveFocus(dx, dy) {
    var tiles = Array.prototype.slice.call(document.querySelectorAll("#menu .nav"));
    var cur = document.activeElement;
    if (tiles.indexOf(cur) < 0) { tiles[0].focus(); return; }
    var a = cur.getBoundingClientRect();
    var ax = a.left + a.width / 2, ay = a.top + a.height / 2;
    var best = null, bestScore = Infinity;
    tiles.forEach(function (el) {
      if (el === cur) { return; }
      var b = el.getBoundingClientRect();
      var vx = b.left + b.width / 2 - ax, vy = b.top + b.height / 2 - ay;
      var along = dx ? vx * dx : vy * dy;
      if (along <= 1) { return; }
      var across = dx ? Math.abs(vy) : Math.abs(vx);
      var score = along + across * 2;
      if (score < bestScore) { bestScore = score; best = el; }
    });
    if (best) { best.focus(); }
  }

  // ---------- dates for the caption ----------

  // "2019-08-15", "2019-08-15/2019-08-16", "2019-08", "2019" -> readable text
  function formatDate(iso) {
    if (!iso) { return ""; }
    var parts = iso.split("/");
    var a = parts[0].split("-").map(Number), b = parts[1] ? parts[1].split("-").map(Number) : null;
    var months = t("monthNames").split(",");
    var cs = getLang() === "cs";
    function full(x) { return cs ? x[2] + ". " + x[1] + ". " + x[0] : months[x[1] - 1].slice(0, 3) + " " + x[2] + ", " + x[0]; }
    if (a.length === 1) { return String(a[0]); }
    if (a.length === 2) { return months[a[1] - 1] + " " + a[0]; }
    if (!b) { return full(a); }
    if (cs && a[0] === b[0] && a[1] === b[1]) { return a[2] + ".–" + b[2] + ". " + a[1] + ". " + a[0]; }
    if (cs && a[0] === b[0]) { return a[2] + ". " + a[1] + ". – " + b[2] + ". " + b[1] + ". " + b[0]; }
    return full(a) + " – " + full(b);
  }

  function captionText(item) {
    var c = settings.caption || "date";
    var d = formatDate(item.date), f = item.folder || "";
    if (c === "date") { return d; }
    if (c === "folder") { return f; }
    if (c === "both") { return [d, f].filter(Boolean).join("\n"); }   // date above, folder below
    return "";
  }


  // ---------- slideshow ----------

  function start(m) {
    mode = m;
    startedAt = Date.now();
    // the chosen tile keeps focus while hidden; the TV would "click" it again on OK
    if (document.activeElement && document.activeElement.blur) { document.activeElement.blur(); }
    $("menu").hidden = true;
    $("show").hidden = false;
    history.pushState({ show: true }, "");
    var el = document.documentElement;
    var fs = el.requestFullscreen || el.webkitRequestFullscreen;
    if (fs) {
      try {
        var p = fs.call(el);
        if (p && p.catch) { p.catch(function () { /* fullscreen refused: keep going */ }); }
      } catch (e) { /* ignore */ }
    }
    if (m.type === "radio") { playRadio(m.index); } else { playSpotify(); }
    shown = []; pos = -1; upcoming = null;
    nowState = null;
    pollNow();
    advance();
  }

  function stop() {
    clearTimeout(timer);
    clearTimeout(nowTimer);
    stopAudio();
    mode = null; upcoming = null;
    $("now").hidden = true;
    clearTimeout(infoTimer);
    $("info").hidden = true; $("bar").hidden = true; $("caption").style.visibility = "";
    $("show").hidden = true;
    $("menu").hidden = false;
    layers.forEach(function (l) { l.classList.remove("on"); l.style.backgroundImage = ""; });
    var ex = document.exitFullscreen || document.webkitExitFullscreen;
    if ((document.fullscreenElement || document.webkitFullscreenElement) && ex) { ex.call(document); }
    refresh();
  }

  // the quality is part of the address, so a changed setting is not hidden by the browser cache
  function photoUrl(item) { return "photo?p=" + encodeURIComponent(item.path) + "&q=" + (settings.quality || "fhd"); }
  // tiny copy of the photo; stretched over the screen it becomes a soft blurred background
  function blurUrl(item) { return "photo?p=" + encodeURIComponent(item.path) + "&blur=1"; }

  // Ask the server for the next random photo and load it in the background,
  // so it is ready (shrunk and downloaded) when its turn comes.
  function prefetch() {
    var slot = { item: null, ready: false, failed: false, waiting: null };
    upcoming = slot;
    api("api/next" + photoQuery()).then(function (item) {
      slot.item = item;
      var pending = settings.blur_bg !== false ? 2 : 1;
      var done = function () {
        if (--pending === 0) { slot.ready = !slot.failed; if (slot.waiting) { slot.waiting(); } }
      };
      var img = new Image();
      img.onload = done;
      img.onerror = function () { slot.failed = true; pending = 1; done(); };
      img.src = photoUrl(item);
      if (settings.blur_bg !== false) {
        var bg = new Image();
        bg.onload = function () { item.blur = true; done(); };
        bg.onerror = done;                     // no blurred copy (e.g. no Pillow): plain black
        bg.src = blurUrl(item);
      }
    }).catch(function () {
      slot.failed = true;
      if (slot.waiting) { slot.waiting(); }
    });
  }

  function display(item) {
    var next = layers[1 - activeLayer];
    if (item.blur && settings.blur_bg !== false) {
      // photo on top, darkening in the middle, blurred copy covering the whole screen below
      next.style.backgroundImage = 'url("' + photoUrl(item) + '"), linear-gradient(rgba(0,0,0,.35), rgba(0,0,0,.35)), url("' +
        blurUrl(item) + '")';
      next.style.backgroundSize = "contain, cover, cover";
    } else {
      next.style.backgroundImage = 'url("' + photoUrl(item) + '")';
      next.style.backgroundSize = "contain";
    }
    next.classList.add("on");
    layers[activeLayer].classList.remove("on");
    activeLayer = 1 - activeLayer;
    showCaption(captionText(item));
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(advance, (settings.interval || 10) * 1000);
  }

  function advance() {
    if (!mode) { return; }
    clearTimeout(timer);
    if (pos < shown.length - 1) {          // moving forward again after "previous"
      pos++;
      display(shown[pos]);
      schedule();
      return;
    }
    if (!upcoming) { prefetch(); }
    var slot = upcoming;
    var go = function () {
      if (!mode || upcoming !== slot) { return; }
      if (slot.failed || !slot.item) {
        upcoming = null;
        if (!shown.length) { toast(t("noPhotosToast")); }
        timer = setTimeout(advance, shown.length ? 2000 : 15000);
        return;
      }
      shown.push(slot.item);
      if (shown.length > 50) { shown.shift(); }
      pos = shown.length - 1;
      display(slot.item);
      prefetch();                          // start preparing the following photo right away
      schedule();
    };
    if (slot.ready || slot.failed) { go(); } else { slot.waiting = go; }
  }

  function previous() {
    if (pos > 0) { clearTimeout(timer); pos--; display(shown[pos]); schedule(); }
  }

  // the caption (date and/or folder, as chosen in the settings) stays on while the photo is shown
  function showCaption(text) {
    var c = $("caption");
    clearTimeout(captionTimer);
    c.textContent = text || "";
    c.style.opacity = text ? 1 : 0;
  }

  // today's date of the TV, so "this day" follows the TV's clock
  function todayMd() { var d = new Date(); return (d.getMonth() + 1) + "-" + d.getDate(); }

  function photoQuery() {
    var p = (mode && mode.photos) || { mode: "random" };
    if (p.mode === "today") { return "?mode=today&md=" + todayMd(); }
    if (p.mode === "year") { return "?mode=year&year=" + p.year; }
    return "";
  }

  // indexes of the real radios (not the "No music" item)
  function radioIndexes() {
    var out = [];
    settings.radios.forEach(function (r, i) { if (!r.none) { out.push(i); } });
    return out;
  }

  function showInfo() {
    var lines = [];
    if (mode.type === "radio") { lines.push("📻 " + esc(settings.radios[mode.index].name)); }
    else if (nowInfo && nowInfo.state === "playing") { lines.push("🎵 Spotify: " + esc(trackText(nowInfo))); }
    else { lines.push("🖼️ " + t("onlyPhotos") + " · " + t("spotifyHint", { name: esc(settings.spotify_name || "TV Photos") })); }
    var it = shown[pos];
    if (it && it.date) { lines.push("📅 " + esc(formatDate(it.date))); }
    if (it) { lines.push("📁 " + esc(it.path)); }
    lines.push("<small>" + t("showHint") + "</small>");
    // The TV browser keeps the arrow keys for its pointer (hidden in fullscreen, shown after OK),
    // so the slideshow is controlled by a wide button bar across the bottom of the screen.
    var btns =
      '<button data-act="prev">◀ ' + t("btnPrev") + "</button>" +
      '<button data-act="next">' + t("btnNext") + " ▶</button>";
    if (mode.type === "radio" && radioIndexes().length > 1) {
      btns += '<button data-act="radioPrev">▲ ' + t("btnRadioPrev") + "</button>" +
        '<button data-act="radioNext">▼ ' + t("btnRadioNext") + "</button>";
    }
    btns += '<button data-act="menu">↩ ' + t("btnMenu") + "</button>";
    var i = $("info"), bar = $("bar");
    i.innerHTML = lines.join("<br>");
    bar.innerHTML = btns;
    i.hidden = false;
    bar.hidden = false;
    $("caption").style.visibility = "hidden";   // it would show through the button bar
    clearTimeout(infoTimer);
    infoTimer = setTimeout(function () { i.hidden = true; bar.hidden = true; $("caption").style.visibility = ""; }, 10000);
  }

  function infoAction(act) {
    if (act === "prev") { previous(); }
    else if (act === "next") { advance(); }
    else if (act === "radioPrev") { switchRadio(-1); return; }   // switchRadio redraws the panel
    else if (act === "radioNext") { switchRadio(1); return; }
    else if (act === "menu") { $("info").hidden = true; $("bar").hidden = true; $("caption").style.visibility = ""; history.back(); return; }
    showInfo();
  }

  function toast(msg, good) {
    var el = $("toast");
    el.textContent = msg;
    el.className = good ? "good" : "";
    el.hidden = false;
    setTimeout(function () { el.hidden = true; }, 6000);
  }

  // ---------- audio ----------

  function playRadio(i) {
    var r = settings.radios[i];
    if (!r) { return; }
    clearTimeout(audioRetry);
    audio.src = r.url;
    var p = audio.play();
    if (p && p.catch) { p.catch(function () { /* handled by the error event */ }); }
  }

  // "Photos only" always listens to the Spotify receiver: silence until someone
  // sends music from the Spotify app to the speaker named in the settings.
  function playSpotify() {
    clearTimeout(audioRetry);
    audio.src = SPOTIFY + "/stream.mp3?t=" + Date.now();
    var p = audio.play();
    if (p && p.catch) { p.catch(function () { /* handled by the error event */ }); }
  }

  function trackText(n) {
    return (n.name || "") + (n.artists ? " – " + n.artists : "");
  }

  // Ask the receiver what is playing: show the song, and switch from radio to Spotify
  // when someone starts Spotify on our speaker.
  function pollNow() {
    clearTimeout(nowTimer);
    if (!mode) { return; }
    fetch(SPOTIFY + "/now", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (n) {
      if (!mode) { return; }
      var was = nowState;
      nowInfo = n;
      nowState = n.state || "stopped";
      if (mode.type === "radio" && was !== null && was !== "playing" && nowState === "playing") {
        mode.type = "photos";          // keep the chosen photos (random / this day / year)
        playSpotify();
        toast(t("spotifyOn"), true);
      }
      var track = trackText(n);
      if (nowState === "playing" && mode.type !== "radio" && track && track !== nowTrack) {
        nowTrack = track;
        showNow(n);
      }
    }).catch(function () { nowInfo = null; }).then(function () {
      nowTimer = setTimeout(pollNow, 4000);
    });
  }

  function showNow(n) {
    var el = $("now");
    el.innerHTML = (n.cover ? '<img src="' + esc(n.cover) + '" alt="">' : "") +
      "<span><b>" + esc(n.name || "") + "</b><br>" + esc(n.artists || "") + "</span>";
    el.hidden = false;
    clearTimeout(nowBadgeTimer);
    nowBadgeTimer = setTimeout(function () { el.hidden = true; }, 8000);
  }

  function stopAudio() {
    clearTimeout(audioRetry);
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }

  function retryAudio() {
    if (!mode) { return; }
    clearTimeout(audioRetry);
    if (mode.type === "radio") {
      audioRetry = setTimeout(function () { playRadio(mode.index); }, 5000);
    } else {
      audioRetry = setTimeout(playSpotify, 20000);   // receiver not running: try again quietly
    }
  }

  audio.addEventListener("error", function () {
    if (!mode || paused) { return; }    // paused: the stream was closed on purpose
    if (mode.type === "radio") { toast(t("radioRetry")); }
    retryAudio();
  });
  audio.addEventListener("ended", function () { if (!paused) { retryAudio(); } });

  function switchRadio(step) {
    var ri = radioIndexes();
    if (!mode || mode.type !== "radio" || ri.length < 2) { return; }
    var k = ri.indexOf(mode.index), n = ri.length;
    mode.index = ri[((k < 0 ? 0 : k) + step + n) % n];
    playRadio(mode.index);
    showInfo();
  }

  // ---------- keys (TV remote = arrows, Enter, Back) ----------

  function isOk(e) {
    return e.keyCode === 13 || e.keyCode === 10 || e.key === "Enter" || e.key === "Accept" || e.key === "Select";
  }
  var okDown = false;  // the TV browser may send OK only as keyup, or as a click

  document.addEventListener("keyup", function (e) {
    if (!mode || !isOk(e)) { return; }
    // the OK that pressed Play in the menu is released after the slideshow started: ignore it
    if (!okDown && Date.now() - startedAt > 800) { showInfo(); }
    okDown = false;
    e.preventDefault();
  });

  document.addEventListener("keydown", function (e) {
    var k = isOk(e) ? 13 : e.keyCode;
    if (!mode) {
      if (k === 37) { moveFocus(-1, 0); } else if (k === 39) { moveFocus(1, 0); }
      else if (k === 38) { moveFocus(0, -1); } else if (k === 40) { moveFocus(0, 1); }
      else { return; }
      e.preventDefault();
      return;
    }
    if (k === 39) { advance(); }
    else if (k === 37) { previous(); }
    else if (k === 38) { switchRadio(-1); }
    else if (k === 40) { switchRadio(1); }
    else if (k === 13) { okDown = true; showInfo(); }
    else if (k === 27 || k === 8 || k === 10009) { history.back(); }
    else { return; }
    e.preventDefault();
  });

  window.addEventListener("popstate", function () { if (mode) { stop(); } });

  // The TV browser uses the first Back press only to leave fullscreen and does not pass the key
  // to the page. So leaving fullscreen during the slideshow means: back to the menu.
  var wasFullscreen = false;
  function onFullscreenChange() {
    var fs = !!(document.fullscreenElement || document.webkitFullscreenElement);
    if (fs) { wasFullscreen = true; return; }
    if (wasFullscreen && mode && !paused) { history.back(); }   // popstate then calls stop()
    wasFullscreen = false;
  }
  document.addEventListener("fullscreenchange", onFullscreenChange);
  document.addEventListener("webkitfullscreenchange", onFullscreenChange);

  // ---------- TV switched to another app: pause, continue when the browser is back ----------
  var paused = false;
  function pauseAll() {
    if (!mode || paused) { return; }
    paused = true;
    clearTimeout(timer);
    clearTimeout(nowTimer);
    clearTimeout(audioRetry);
    audio.pause();
    // close the stream, so the Spotify speaker knows nobody listens (resumeAll reopens it)
    audio.removeAttribute("src");
    audio.load();
  }
  function resumeAll() {
    if (!mode || !paused) { return; }
    paused = false;
    // a live stream must be reopened, otherwise it would play old buffered sound
    if (mode.type === "radio") { playRadio(mode.index); } else { playSpotify(); }
    nowState = null;
    pollNow();
    schedule();
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) { pauseAll(); } else { resumeAll(); }
  });
  window.addEventListener("pagehide", pauseAll);
  window.addEventListener("pageshow", function () { if (!document.hidden) { resumeAll(); } });
  // OK on the TV can arrive as a mouse click (pointer mode) anywhere on the page
  document.addEventListener("click", function (e) {
    if (!mode) { return; }
    e.preventDefault();
    e.stopPropagation();
    var b = e.target && e.target.closest ? e.target.closest("[data-act]") : null;
    if (b && !$("bar").hidden) { infoAction(b.getAttribute("data-act")); } else { showInfo(); }
  }, true);

  // ---------- start ----------

  function refresh() {
    return api("api/settings?md=" + todayMd()).then(function (s) {
      settings = s;
      setLang(s.lang);
      buildMenu();
    }).catch(function () { $("photoInfo").textContent = t("serverDown"); });
  }

  $("photoInfo").textContent = "…";
  refresh();
})();

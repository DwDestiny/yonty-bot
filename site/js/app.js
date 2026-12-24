/* Yonty Bot 官网交互引擎（纯经典脚本，零 ES 模块，file:// 与 GitHub Pages 子路径表现一致）
 * Input:  site/js/data.js 挂出的 window.YONTY_DATA（按 <html lang> 取 en / zh）与页面上的 data-* 钩子
 * Output: 主题、移动抽屉、复制、双档对话、Verify-Gate、60fps 影片分镜、5 家引擎、YCP 抽屉、Quickstart、Docs Hub
 * Pos:    官网唯一的正式交互脚本。媒体路径一律按 document.body[data-asset-base] 拼接，影片载入失败退回静态画板；
 *         预览脚手架不再渲染也不再监听，只保留 ?theme=dark|light 便于深浅色直达与视觉回归截图。
 */
(function () {
  "use strict";

  var DATA = window.YONTY_DATA || {};
  var lang = (document.documentElement.getAttribute("lang") || "en").toLowerCase().indexOf("zh") === 0 ? "zh" : "en";
  var t = DATA[lang] || DATA.en || {};
  var ui = lang === "zh"
    ? { play: "播放", pause: "暂停", on: "字幕开", off: "字幕关", broken: "影片不可用 · 展示静态画板", still: "已按减少动效暂停 · 点播放", caps: "字幕" }
    : { play: "Play", pause: "Pause", on: "Captions on", off: "Captions off", broken: "Video unavailable · still plates", still: "Reduced motion · press Play", caps: "Captions" };

  function all(sel, scope) { return Array.prototype.slice.call((scope ? scope : document).querySelectorAll(sel)); }
  function one(sel, scope) { return (scope ? scope : document).querySelector(sel); }
  function byId(id) { return document.getElementById(id); }
  function setText(el, v) { if (el) el.textContent = v === null || v === undefined ? "" : String(v); }
  function mark(el, cls, on) { if (el) el.classList.toggle(cls, !!on); }
  function pressed(el, on) { if (el) el.setAttribute("aria-pressed", on ? "true" : "false"); }

  // 一组标签/步骤按钮的高亮：选中状态只在一个地方写，避免各模块各写一套
  function eachActive(list, isActive, attr) {
    for (var i = 0; i < list.length; i++) {
      var on = !!isActive(list[i]);
      mark(list[i], "is-active", on); list[i].setAttribute(attr || "aria-pressed", on ? "true" : "false");
    }
  }
  function isCurrent(attr, value) {
    return function (el) { return Number.isNaN(Number(value)) ? el.getAttribute(attr) === value : Number(el.getAttribute(attr)) === Number(value); };
  }

  // 页面根目录前缀：site/index.html 是 "./"，site/zh/index.html 与 site/docs/index.html 是 "../"
  function asset(path) {
    var base = String((document.body && document.body.getAttribute("data-asset-base")) || "./").trim();
    if (!base) base = "./";
    if (base.charAt(base.length - 1) !== "/") base += "/";
    var rel = String(path || "").replace(/^\.?\//, "");
    return rel ? base + rel : "";
  }

  /* ---------- Light / Dark 主题（默认 light，localStorage 读不到就用默认） ---------- */
  var rootEl = document.documentElement;
  var THEME_KEY = "yonty-theme";

  function syncThemeColor() {
    var meta = one('meta[name="theme-color"]');
    if (!meta) return;
    var token = "";
    try { token = (window.getComputedStyle(rootEl).getPropertyValue("--bg-canvas") || "").trim(); } catch (e) { token = ""; }
    if (token) meta.setAttribute("content", token);   // 色值只取设计令牌，不在这里写字面量
  }

  function syncThemeButtons() {
    var isDark = rootEl.getAttribute("data-theme") === "dark";
    var btns = all("[data-theme-toggle]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].setAttribute("aria-pressed", isDark ? "true" : "false");
      var sun = one(".icon-sun", btns[i]), moon = one(".icon-moon", btns[i]);
      if (sun) sun.style.display = isDark ? "block" : "none";
      if (moon) moon.style.display = isDark ? "none" : "block";
    }
    syncThemeColor();
  }

  function applyTheme(name) {
    rootEl.setAttribute("data-theme", name === "dark" ? "dark" : "light");
    syncThemeButtons();
  }

  var themeBtns = all("[data-theme-toggle]");
  for (var tb = 0; tb < themeBtns.length; tb++) {
    themeBtns[tb].addEventListener("click", function () {
      var next = rootEl.getAttribute("data-theme") === "dark" ? "light" : "dark";
      try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
      applyTheme(next);
    });
  }

  // ?theme=dark|light 直达优先（视觉回归截图用），其次 localStorage，最后默认 light
  var themeFromUrl = null, savedTheme = null;
  try { themeFromUrl = new URLSearchParams(window.location.search).get("theme"); } catch (e) { themeFromUrl = null; }
  try { savedTheme = localStorage.getItem(THEME_KEY); } catch (e) { savedTheme = null; }
  applyTheme(themeFromUrl === "dark" || themeFromUrl === "light" ? themeFromUrl : (savedTheme === "dark" ? "dark" : "light"));

  /* ---------- 顶栏滚动发丝线与移动抽屉（ESC / 点外部关闭 / 恢复焦点） ---------- */
  var topbar = one(".topbar");
  if (topbar) window.addEventListener("scroll", function () { mark(topbar, "is-scrolled", window.scrollY > 12); }, { passive: true });

  var menuBtn = one("[data-mobile-menu]"), drawer = one(".mobile-drawer");
  function isOpen() { return !!(drawer && drawer.classList.contains("is-open")); }
  function closeDrawer() {
    if (!drawer) return;
    drawer.classList.remove("is-open");
    if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
  }
  if (menuBtn && drawer) {
    menuBtn.addEventListener("click", function () {
      var open = drawer.classList.toggle("is-open");
      menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    var drawerLinks = all("a", drawer);
    for (var dl = 0; dl < drawerLinks.length; dl++) drawerLinks[dl].addEventListener("click", closeDrawer);
    document.addEventListener("keydown", function (ev) {
      if ((ev.key !== "Escape" && ev.key !== "Esc") || !isOpen()) return;
      closeDrawer();
      menuBtn.focus();   // 收起后焦点回到开抽屉的按钮
    });
    document.addEventListener("click", function (ev) {
      if (!isOpen() || drawer.contains(ev.target) || menuBtn.contains(ev.target)) return;
      closeDrawer();
    });
  }

  /* ---------- 一键复制（navigator.clipboard + fallbackCopy 回退） ---------- */
  function fallbackCopy(text, done) {
    var area = document.createElement("textarea");
    area.value = text; area.setAttribute("readonly", ""); area.style.position = "fixed"; area.style.left = "-9999px";
    document.body.appendChild(area); area.select();
    // execCommand 返回 false 就是没复制成功：不当成功报，回执只说真发生了的
    var ok = false;
    try { ok = !!document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(area);
    if (ok) done();
  }

  function copyText(text, btn) {
    var original = btn.getAttribute("data-copy-label") || t.copy || "Copy";
    function done() {
      btn.textContent = t.copied || original;
      btn.classList.add("is-copied");
      setTimeout(function () { btn.textContent = original; btn.classList.remove("is-copied"); }, 1600);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, function () { fallbackCopy(text, done); });
    else fallbackCopy(text, done);   // file:// 或旧浏览器没有 clipboard API 时走回退
  }

  document.addEventListener("click", function (ev) {
    var btn = ev.target && ev.target.closest ? ev.target.closest("[data-copy-target], [data-copy-text]") : null;
    if (!btn) return;
    var raw = btn.getAttribute("data-copy-text");
    if (!raw) {
      var target = one(btn.getAttribute("data-copy-target") || "");
      raw = target ? (target.textContent || "").trim() : "";
    }
    if (raw) copyText(raw, btn);
  });

  /* ---------- Dual-Gear 主控对话（日常 / 战斗脸） ---------- */
  var chatBody = byId("chat-body"), chatBadge = byId("chat-mode-badge");

  function renderGear(key) {
    var g = (t.gear || {})[key];
    if (!g || !chatBody) return;
    if (chatBadge) {
      chatBadge.className = g.badgeClass || "badge badge--neutral";
      chatBadge.textContent = "";
      var dot = document.createElement("span");
      dot.className = g.dotClass || "dot"; dot.setAttribute("aria-hidden", "true");
      chatBadge.appendChild(dot); chatBadge.appendChild(document.createTextNode(" " + g.modeLabel));
    }
    setText(byId("chat-group-title"), g.groupTitle); setText(byId("chat-group-meta"), g.groupMeta);
    setText(byId("chat-foot-left"), g.footerLeft); setText(byId("chat-foot-right"), g.footerRight);

    chatBody.textContent = "";
    var messages = g.messages || [];
    for (var i = 0; i < messages.length; i++) {
      var m = messages[i];
      var kind = String(m.kind || "");
      var wrap = document.createElement("div");
      wrap.className = "msg" + (kind.indexOf("bot") >= 0 ? " msg--bot" : "") + (kind.indexOf("warm") >= 0 ? " msg--warm" : "") +
        (kind.indexOf("alert") >= 0 ? " msg--alert" : "");
      var who = document.createElement("div");
      who.className = "msg__who"; who.textContent = m.who + " · " + m.meta;
      var bubble = document.createElement("div");
      bubble.className = "msg__bubble"; bubble.textContent = m.text;
      if (m.code) {
        var code = document.createElement("span");
        code.className = "msg__code"; code.textContent = m.code;
        bubble.appendChild(document.createElement("br")); bubble.appendChild(code);
      }
      wrap.appendChild(who); wrap.appendChild(bubble); chatBody.appendChild(wrap);
    }

    eachActive(all("[data-gear]"), isCurrent("data-gear", key));
  }

  var gearBtns = all("[data-gear]");
  for (var gb = 0; gb < gearBtns.length; gb++) {
    gearBtns[gb].addEventListener("click", function () { renderGear(this.getAttribute("data-gear")); });
  }
  if (chatBody) renderGear("daily");

  /* ---------- Verify-Gate 模拟器（4 步 + No verify cmd + 2x fail -> BLOCKED） ---------- */
  var gateStatus = byId("gate-status"), currentGate = 2;   // 默认停在签名帧「1 failed · rework 1/2」
  function gateList() { return t.gate || []; }

  function renderGate(item, activeIndex) {
    if (!item || !gateStatus) return;
    gateStatus.className = item.badgeClass || "badge badge--neutral";
    gateStatus.textContent = item.status;
    setText(byId("gate-cmd"), item.cmd); setText(byId("gate-out"), item.out); setText(byId("gate-note"), item.note);
    eachActive(all("[data-gate-step]"), isCurrent("data-gate-step", activeIndex));
  }

  var gateSteps = all("[data-gate-step]");
  for (var gs = 0; gs < gateSteps.length; gs++) {
    gateSteps[gs].addEventListener("click", function () {
      currentGate = Number(this.getAttribute("data-gate-step"));
      renderGate(gateList()[currentGate], currentGate);
    });
  }
  var gateNext = one("[data-gate-next]");
  if (gateNext) {
    gateNext.addEventListener("click", function () {
      var list = gateList();
      if (!list.length) return;
      currentGate = (currentGate + 1) % list.length;
      renderGate(list[currentGate], currentGate);
    });
  }
  var gateReset = one("[data-gate-reset]");
  if (gateReset) gateReset.addEventListener("click", function () { currentGate = 0; renderGate(gateList()[0], 0); });
  var gateEdges = all("[data-gate-edge]");
  for (var ge = 0; ge < gateEdges.length; ge++) {
    gateEdges[ge].addEventListener("click", function () {
      var edge = (t.gateEdge || {})[this.getAttribute("data-gate-edge")];
      if (edge) renderGate(edge, -1);
    });
  }
  if (gateStatus) renderGate(gateList()[currentGate], currentGate);

  /* ---------- 60fps 影片分镜联动（跳转 seekSec / 自动高亮 / 播放暂停 / 字幕开关） ---------- */
  var chapters = t.chapters || [];
  var filmVideo = one('video[data-demo-slot="walkthrough"]');
  var filmImg = byId("film-poster-img"), filmHeading = byId("film-heading");
  var media = { poster: "assets/media/walkthrough-poster.webp", webm: "assets/media/walkthrough.webm",
    mp4: "assets/media/walkthrough.mp4", en: "assets/media/walkthrough.en.vtt", zh: "assets/media/walkthrough.zh.vtt" };
  var reducedMotion = false;
  try { reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (e) { reducedMotion = false; }

  var videoReady = false, videoBroken = false, captionsOn = false, playBtn = null, capBtn = null;
  var pendingSeek = null;   // 元数据还没到时先记下要跳的秒数，loadedmetadata 后再跳
  var seekGraceUntil = 0;   // 手动跳转的宽限窗：不支持 HTTP Range 的静态服务器会把 currentTime 钳回 0

  function fmt(sec) {
    if (typeof sec !== "number" || !isFinite(sec) || sec < 0) return "0:00";
    var whole = Math.floor(sec), rest = whole % 60;
    return Math.floor(whole / 60) + ":" + (rest < 10 ? "0" : "") + rest;
  }
  function setFilmStatus(text) { setText(one("[data-film-status]") || one(".film-controls__status"), text); }
  function showVideo(on) { mark(filmVideo, "is-ready", !!on && videoReady && !videoBroken); }

  // 章节跳转：readyState >= 1 才允许写 currentTime，否则先记下来（过早写会抛 InvalidStateError）
  function seekTo(sec) {
    if (!filmVideo || videoBroken || sec === null || !isFinite(sec)) return;
    var at = Math.max(0, sec);
    if (at > 0.5) seekGraceUntil = Date.now() + 1200;   // 只在真跳向非零秒数时开窗，回第 1 章照常同步
    if (filmVideo.readyState >= 1) { try { filmVideo.currentTime = at; } catch (e) {} } else pendingSeek = at;
  }

  // 按章节起点算当前章：时间落在区间里就用那一章（末尾稍作宽容，避免边界抖动）
  function chapterAt(time) {
    var idx = 0;
    for (var i = 0; i < chapters.length; i++) if (typeof chapters[i].seekSec === "number" && time + 0.15 >= chapters[i].seekSec) idx = i;
    return idx;
  }

  function renderChapter(idx) {
    var ch = chapters[idx];
    if (!ch || !filmHeading) return;
    if (filmImg) {
      // 静态画板：影片不可用或减少动效时展示的清晰首帧
      filmImg.src = asset(ch.plate || ch.poster);
      filmImg.alt = ch.alt || "";
    }
    setText(byId("film-kicker"), ch.kicker);
    filmHeading.textContent = ch.heading;
    setText(byId("film-log"), ch.log);
    var progress = byId("film-progress-fill");
    if (progress) progress.style.width = ch.progress || "0%";
    // 章节点高亮：播放中的 timeupdate 与点击共用一份，不会两处写不同状态
    eachActive(all("[data-chapter]"), isCurrent("data-chapter", idx));
  }

  function syncPlayBtn() {
    var playing = !!(filmVideo && !filmVideo.paused && !filmVideo.ended);
    if (!playBtn) return;
    pressed(playBtn, playing); mark(playBtn, "is-playing", playing);
    playBtn.setAttribute("aria-label", playing ? ui.pause : ui.play);
    if (!playBtn.children.length) playBtn.textContent = playing ? ui.pause : ui.play;
  }

  function syncCapBtn() {
    if (!capBtn) return;
    pressed(capBtn, captionsOn);
    capBtn.setAttribute("aria-label", ui.caps + " · " + (captionsOn ? ui.on : ui.off));
    if (!capBtn.children.length) capBtn.textContent = captionsOn ? ui.on : ui.off;
  }

  function togglePlay() {
    if (!filmVideo || videoBroken) return;
    if (filmVideo.paused || filmVideo.ended) {
      showVideo(true);
      var started = filmVideo.play();
      if (started && started.catch) started.catch(function () {});   // 自动播放被拒就停在静态画板，不报错
    } else filmVideo.pause();
    syncPlayBtn();
  }

  function applyCaptions(on) {
    captionsOn = !!on;
    var tracks = filmVideo && filmVideo.textTracks;
    if (tracks) {
      for (var i = 0; i < tracks.length; i++) {
        var tag = String(tracks[i].language || "").toLowerCase();
        tracks[i].mode = captionsOn && (!tag || tag.indexOf(lang.slice(0, 2)) === 0) ? "showing" : "disabled";
      }
    }
    syncCapBtn();
  }

  // 影片载入失败：退回清晰静态画板，控件置灰，控制台零报错
  function videoFailed() {
    if (videoBroken) return;
    videoBroken = true; videoReady = false;
    showVideo(false); setFilmStatus(ui.broken);
    if (playBtn) playBtn.disabled = true;
    if (capBtn) capBtn.disabled = true;
  }

  // <source> 逐个失败也走 error：还有备用源时不算坏，全部失败（NETWORK_NO_SOURCE）才退回画板
  function onMediaError() { if (filmVideo && filmVideo.networkState === 3) videoFailed(); }

  function mountVideo() {
    if (!filmVideo) return;
    if (!filmVideo.getAttribute("poster")) filmVideo.setAttribute("poster", asset(media.poster));
    var sources = all("source", filmVideo);
    var hasSrc = !!filmVideo.getAttribute("src");
    for (var i = 0; i < sources.length; i++) if (sources[i].getAttribute("src")) hasSrc = true;
    if (!hasSrc) {
      var variants = [[media.webm, "video/webm"], [media.mp4, "video/mp4"]];
      for (var s = 0; s < variants.length; s++) {
        var src = document.createElement("source");
        src.setAttribute("src", asset(variants[s][0])); src.setAttribute("type", variants[s][1]);
        src.addEventListener("error", onMediaError); filmVideo.appendChild(src);
      }
      sources = all("source", filmVideo);
    }

    if (!all("track", filmVideo).length) {
      // 页面没挂字幕轨道时补当前语言 + 对侧语言两条，默认那条跟 <html lang> 走
      var langs = lang === "zh"
        ? [[media.zh, "zh", "简体中文"], [media.en, "en", "English"]]
        : [[media.en, "en", "English"], [media.zh, "zh", "简体中文"]];
      for (var k = 0; k < langs.length; k++) {
        var track = document.createElement("track");
        track.setAttribute("kind", "captions"); track.setAttribute("srclang", langs[k][1]);
        track.setAttribute("label", langs[k][2]); track.setAttribute("src", asset(langs[k][0]));
        if (k === 0) track.setAttribute("default", "");
        filmVideo.appendChild(track);
      }
    }

    filmVideo.addEventListener("error", onMediaError);
    for (var e = 0; e < sources.length; e++) sources[e].addEventListener("error", onMediaError);
    filmVideo.addEventListener("loadedmetadata", function () {
      if (pendingSeek !== null) { try { filmVideo.currentTime = pendingSeek; } catch (err) {} pendingSeek = null; }
    });
    filmVideo.addEventListener("canplay", function () {
      videoReady = true;
      if (!reducedMotion) showVideo(true);
      syncPlayBtn();
    });
    filmVideo.addEventListener("play", function () { showVideo(true); syncPlayBtn(); });
    filmVideo.addEventListener("pause", syncPlayBtn);
    filmVideo.addEventListener("ended", syncPlayBtn);
    filmVideo.addEventListener("timeupdate", function () {
      var time = filmVideo.currentTime || 0;
      // 宽限窗内仍停在 0 附近 = 服务器不支持 Range 把跳转回弹了，标题/高亮不跟着弹回第 1 章
      var bounced = seekGraceUntil > 0 && Date.now() < seekGraceUntil && time <= 0.5;
      if (!bounced) { seekGraceUntil = 0; renderChapter(chapterAt(time)); }
      setFilmStatus(fmt(time) + " / " + fmt(filmVideo.duration));
    });

    if (reducedMotion) {
      // 减少动效偏好：不自动播，停在清晰静态首帧，用户手动点了才放
      filmVideo.removeAttribute("autoplay");
      filmVideo.autoplay = false;
      try { filmVideo.pause(); } catch (e) {}
      setFilmStatus(ui.still);
    }
    applyCaptions(!!one("track[default]", filmVideo));
  }

  // 页面控制条上的按钮：先认语义属性，再按 aria-label / 文字里有没有 play|pause|caption|字幕 归类
  function controlRole(btn) {
    var sig = " " + (btn.textContent || "");
    for (var i = 0; i < btn.attributes.length; i++) sig += " " + btn.attributes[i].name + "=" + btn.attributes[i].value;
    if (/caption|subtitle|字幕/i.test(sig)) return "captions";
    if (/play|pause|播放|暂停/i.test(sig)) return "play";
    return "";
  }

  (function bindControls() {
    if (!filmVideo) return;   // 页面没有影片就一个按钮都不碰：文档页顶栏按钮的 aria-label / 文字 / 事件原样保留
    var found = all("[data-demo-play], [data-play-toggle], [data-film-play], [data-demo-captions], [data-caption-toggle], [data-film-captions], .film-control");
    for (var i = 0; i < found.length; i++) {
      var role = controlRole(found[i]);
      if (role === "captions" && !capBtn) capBtn = found[i];
      else if (role === "play" && !playBtn) playBtn = found[i];
    }
    // 页面给了控制条却没语义属性（纯图标按钮）时，按位置兜底：第一个是播放，第二个是字幕
    if (!playBtn || !capBtn) {
      var bar = one(".film-controls") || one("[data-film-controls]");
      var inBar = bar ? all("button", bar) : [];   // 只在这个控制条内部找，绝不回落到全页按钮
      if (!playBtn && inBar[0]) playBtn = inBar[0];
      if (!capBtn && inBar[1] && inBar[1] !== playBtn) capBtn = inBar[1];
    }
    if (!one(".film-controls")) {
      // 页面没给控制条就补一条最小的，播放暂停与字幕开关在任何页面都在
      var bar = document.createElement("div");
      bar.className = "film-controls";
      playBtn = document.createElement("button");
      playBtn.type = "button"; playBtn.className = "film-control"; playBtn.setAttribute("data-demo-play", "");
      capBtn = document.createElement("button");
      capBtn.type = "button"; capBtn.className = "film-control"; capBtn.setAttribute("data-demo-captions", "");
      var status = document.createElement("span");
      status.className = "film-controls__status"; status.setAttribute("data-film-status", "");
      bar.appendChild(playBtn); bar.appendChild(capBtn); bar.appendChild(status);
      var host = one(".film-stage");
      if (!host) host = document.body;
      if (host) host.appendChild(bar);
    }
    if (playBtn) playBtn.addEventListener("click", togglePlay);
    if (capBtn) capBtn.addEventListener("click", function () { applyCaptions(!captionsOn); });
  })();

  var chapterBtns = all("[data-chapter]");
  for (var cb = 0; cb < chapterBtns.length; cb++) {
    chapterBtns[cb].addEventListener("click", function () {
      var idx = Number(this.getAttribute("data-chapter"));
      var seekAttr = this.getAttribute("data-seek");
      renderChapter(idx);
      if (filmVideo && !videoBroken) {
        // 章节按钮写了 data-seek 就用它，否则回到数据层的 seekSec
        var target = seekAttr !== null && seekAttr !== "" ? Number(seekAttr)
          : (chapters[idx] && typeof chapters[idx].seekSec === "number" ? chapters[idx].seekSec : null);
        seekTo(target);
      }
      // 减少动效偏好下停在清晰静态画板，等用户自己点播放
      if (!reducedMotion) showVideo(true);
    });
  }

  mountVideo(); syncPlayBtn(); syncCapBtn();
  if (chapters.length) renderChapter(chapterAt(filmVideo && !videoBroken ? filmVideo.currentTime || 0 : 0));

  /* ---------- 5 家编程引擎（descParts 逐段渲染，不拼 innerHTML） ---------- */
  var engTitle = byId("engine-title"), engDesc = byId("engine-desc");

  function renderEngine(key) {
    var e = (t.engines || {})[key];
    if (!e || !engTitle) return;
    engTitle.textContent = e.title;
    var engBadge = byId("engine-badge");
    if (engBadge) {
      engBadge.className = e.badgeClass || "badge badge--neutral";
      engBadge.textContent = e.badge;
    }
    if (engDesc) {
      engDesc.textContent = "";
      // 纯文本走 createTextNode，行内命令走 <code>：说明里的尖括号和引号原样当文字，不会被当成标签
      var parts = e.descParts || [];
      for (var p = 0; p < parts.length; p++) {
        if (typeof parts[p] === "string") {
          engDesc.appendChild(document.createTextNode(parts[p]));
        } else if (parts[p] && parts[p].code) {
          var codeEl = document.createElement("code");
          codeEl.textContent = parts[p].code; engDesc.appendChild(codeEl);
        }
      }
    }
    setText(byId("engine-role"), e.role); setText(byId("engine-guards"), e.guards);
    setText(byId("engine-updates"), e.updates); setText(byId("engine-caveat"), e.caveat);
    eachActive(all("[data-engine]"), isCurrent("data-engine", key), "aria-selected");
  }

  var engineTabs = all("[data-engine]");
  for (var et = 0; et < engineTabs.length; et++) {
    engineTabs[et].addEventListener("click", function () { renderEngine(this.getAttribute("data-engine")); });
  }
  // 首屏按页面标好的当前标签渲染一次：初始文案和点回来的内容同一份来源，不会对不上
  var initialEngine = engineTabs.filter(function (b) { return b.classList.contains("is-active") || b.getAttribute("aria-selected") === "true"; })[0];
  if (initialEngine) renderEngine(initialEngine.getAttribute("data-engine"));

  /* ---------- YCP v1：11 方法 / 8 事件抽屉 ---------- */
  var protoToggle = one("[data-proto-toggle]"), protoCatalog = byId("proto-catalog");
  if (protoToggle && protoCatalog) {
    // 展开态以 DOM 实际 hidden 为准，首屏先对齐一次，回执里的 aria-expanded 不是猜的
    protoToggle.setAttribute("aria-expanded", protoCatalog.hidden ? "false" : "true");
    protoToggle.addEventListener("click", function () {
      protoCatalog.hidden = !protoCatalog.hidden;
      protoToggle.setAttribute("aria-expanded", protoCatalog.hidden ? "false" : "true");
    });
  }

  // 页面自己写了 11 方法 / 8 事件就保留；没写就按数据层补，说明放 title
  function renderChips(sel, items, eventStyle) {
    var box = one(sel);
    if (!box || box.children.length || !items) return;
    for (var i = 0; i < items.length; i++) {
      var chip = document.createElement("span");
      chip.className = "token-chip" + (eventStyle ? " token-chip--event" : "");
      chip.textContent = items[i].name;
      if (items[i].desc) chip.title = items[i].desc;
      box.appendChild(chip);
    }
  }
  renderChips("[data-ycp-methods]", (t.ycp || {}).methods, false);
  renderChips("[data-ycp-events]", (t.ycp || {}).events, true);

  /* ---------- Quickstart 4 个标签页 ---------- */
  var qsCode = byId("qs-code");

  function renderQuickstart(key) {
    var q = (t.quickstart || {})[key];
    if (!q || !qsCode) return;
    // 4 个标签页共用同一个代码块与说明位，切页只换内容不换 DOM
    setText(byId("qs-label"), q.label); setText(byId("qs-note"), q.note);
    qsCode.textContent = q.code;
    eachActive(all("[data-qs]"), isCurrent("data-qs", key), "aria-selected");
  }

  var qsTabs = all("[data-qs]");
  for (var qt = 0; qt < qsTabs.length; qt++) qsTabs[qt].addEventListener("click", function () { renderQuickstart(this.getAttribute("data-qs")); });
  var initialQs = qsTabs.filter(function (b) { return b.classList.contains("is-active") || b.getAttribute("aria-selected") === "true"; })[0];
  if (initialQs) renderQuickstart(initialQs.getAttribute("data-qs"));

  /* ---------- Docs Hub：分类筛选 + 实时搜索 + 清空 ---------- */
  var docFilterBtns = all("[data-doc-filter]"), docSearch = byId("docs-search");
  var docCards = all("[data-doc-category]"), docsEmpty = byId("docs-empty");
  var activeDocCat = "all";

  function searchTerm() { return docSearch ? String(docSearch.value || "").trim().toLowerCase() : ""; }

  function visibleDocs() {
    var shown = 0;
    for (var i = 0; i < docCards.length; i++) if (docCards[i].style.display !== "none") shown++;
    return shown;
  }

  function syncDocFilters() { eachActive(docFilterBtns, isCurrent("data-doc-filter", activeDocCat)); }

  function filterDocs() {
    if (!docCards.length) return;
    var q = searchTerm(), shown = 0;
    for (var i = 0; i < docCards.length; i++) {
      var card = docCards[i];
      var okCat = activeDocCat === "all" || card.getAttribute("data-doc-category") === activeDocCat;
      var show = okCat && (!q || (card.textContent || "").toLowerCase().indexOf(q) >= 0);
      card.style.display = show ? "" : "none";
      if (show) shown++;
    }
    mark(docsEmpty, "is-visible", shown === 0);
  }
  for (var df = 0; df < docFilterBtns.length; df++) {
    docFilterBtns[df].addEventListener("click", function () {
      var nextCat = this.getAttribute("data-doc-filter");
      // 搜出 0 条时点 All guides：先把搜索框清空，否则点了还是 0 条
      if (nextCat === "all" && searchTerm() && visibleDocs() === 0) docSearch.value = "";
      activeDocCat = nextCat;
      syncDocFilters(); filterDocs();
    });
  }
  if (docSearch) docSearch.addEventListener("input", filterDocs);

  var clearBtns = all("[data-docs-clear]");
  for (var cs = 0; cs < clearBtns.length; cs++) {
    clearBtns[cs].addEventListener("click", function () {
      // 清空按钮把分类也带回 All，否则只清搜索仍可能 0 条
      activeDocCat = "all";
      if (docSearch) docSearch.value = "";
      syncDocFilters(); filterDocs();
    });
  }
  if (docCards.length) filterDocs();
})();

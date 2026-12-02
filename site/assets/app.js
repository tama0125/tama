/* 高野先生のコラム帳 */
(() => {
  "use strict";

  const STORE_KEY = "takano-column-notebook.v1";
  const PREF_KEY = "takano-column-notebook.prefs";
  const PAGE = 30;
  const $ = (s, el = document) => el.querySelector(s);

  // ---------------------------------------------------------------- storage
  const safeGet = (k) => { try { return JSON.parse(localStorage.getItem(k) || "null"); } catch { return null; } };
  const safeSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode など */ } };

  const user = Object.assign({ saved: {}, read: {}, notes: {}, manual: [], lastVisit: null }, safeGet(STORE_KEY) || {});
  const prefs = Object.assign({ theme: "", font: "", view: "all", sort: "new" }, safeGet(PREF_KEY) || {});
  const saveUser = () => safeSet(STORE_KEY, user);
  const savePrefs = () => safeSet(PREF_KEY, prefs);

  // ---------------------------------------------------------------- state
  let data = { articles: [], updatedAt: null };
  let all = [];
  const state = { q: "", view: prefs.view || "all", tag: "", year: "", sort: prefs.sort || "new", limit: PAGE };
  const prevVisit = user.lastVisit;

  // ---------------------------------------------------------------- text utils
  const norm = (s) => (s || "")
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[ァ-ヶ]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0x60)) // カタカナ→ひらがな
    .replace(/[癌]/g, "がん")
    .replace(/\s+/g, " ");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtDate = (d) => {
    if (!d) return "";
    const [y, m, day] = d.split("-").map(Number);
    return `${y}年${m}月${day}日`;
  };
  const idFromUrl = (u) => {
    const m = /\/article\/(\d{8}-[A-Za-z0-9]+)/.exec(u || "");
    return m ? m[1] : null;
  };

  function highlight(text, terms) {
    let out = esc(text);
    if (!terms.length) return out;
    // 正規化前後で長さが変わる文字があるので、原文に対して素朴に一致を探す
    for (const t of terms) {
      if (!t) continue;
      const re = new RegExp(t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
      out = out.replace(/(^|>)([^<]+)/g, (_, a, seg) => a + seg.replace(re, (m) => `<mark>${m}</mark>`));
    }
    return out;
  }

  // ---------------------------------------------------------------- theme
  function applyTheme() {
    const r = document.documentElement;
    if (prefs.theme) r.dataset.theme = prefs.theme; else delete r.dataset.theme;
    if (prefs.font) r.dataset.font = prefs.font; else delete r.dataset.font;
  }
  applyTheme();

  // ---------------------------------------------------------------- data
  async function load() {
    try {
      const res = await fetch("data/articles.json", { cache: "no-cache" });
      if (res.ok) data = await res.json();
    } catch (e) {
      console.warn("articles.json を読み込めませんでした", e);
    }
    merge();
    handleIncoming();
    buildFilters();
    render();
    renderPick();
    user.lastVisit = new Date().toISOString().slice(0, 10);
    saveUser();
  }

  function merge() {
    const map = new Map();
    for (const a of data.articles || []) map.set(a.id, { ...a, tags: a.tags || [] });
    for (const m of user.manual || []) {
      if (!map.has(m.id)) map.set(m.id, { ...m, manual: true, tags: m.tags || [] });
    }
    all = [...map.values()];
    all.forEach((a) => {
      a._hay = norm([a.title, a.description, (a.tags || []).join(" "), user.notes[a.id] || "", a.no ? `第${a.no}回` : ""].join(" "));
      a._new = !!(prevVisit && a.firstSeen && a.firstSeen > prevVisit && !a.manual);
    });
  }

  // ---------------------------------------------------------------- filters
  function buildFilters() {
    const counts = new Map();
    all.forEach((a) => (a.tags || []).forEach((t) => counts.set(t, (counts.get(t) || 0) + 1)));
    const tags = [...counts.entries()].sort((a, b) => b[1] - a[1]);
    const box = $("#tags");
    box.innerHTML = "";
    if (tags.length) {
      box.append(chip("すべてのテーマ", ""));
      tags.forEach(([t, n]) => box.append(chip(`${t} ${n}`, t)));
    }
    const years = [...new Set(all.map((a) => (a.date || "").slice(0, 4)).filter(Boolean))].sort().reverse();
    const ysel = $("#year");
    ysel.innerHTML = '<option value="">すべての年</option>' + years.map((y) => `<option value="${y}">${y}年</option>`).join("");
    ysel.value = state.year;
    $("#sort").value = state.sort;
    syncChips();
  }
  function chip(label, tag) {
    const b = document.createElement("button");
    b.className = "chip";
    b.type = "button";
    b.textContent = label;
    b.dataset.tag = tag;
    b.addEventListener("click", () => { state.tag = state.tag === tag ? "" : tag; state.limit = PAGE; syncChips(); render(); showResults(); });
    return b;
  }
  function syncChips() {
    document.querySelectorAll("#tags .chip").forEach((c) => c.setAttribute("aria-pressed", String(c.dataset.tag === state.tag)));
  }

  function filtered() {
    const terms = norm(state.q).split(" ").filter(Boolean);
    let list = all.filter((a) => {
      if (state.view === "saved" && !user.saved[a.id]) return false;
      if (state.view === "read" && !user.read[a.id]) return false;
      if (state.view === "unread" && user.read[a.id]) return false;
      if (state.tag && !(a.tags || []).includes(state.tag)) return false;
      if (state.year && !(a.date || "").startsWith(state.year)) return false;
      return terms.every((t) => a._hay.includes(t));
    });
    const byDate = (a, b) => (a.date || "").localeCompare(b.date || "") || a.id.localeCompare(b.id);
    if (state.sort === "old") list.sort(byDate);
    else if (state.sort === "saved") list.sort((a, b) => (user.saved[b.id] || 0) - (user.saved[a.id] || 0) || byDate(b, a));
    else list.sort((a, b) => byDate(b, a));
    return list;
  }

  // ---------------------------------------------------------------- render
  const ICON = {
    save: '<svg viewBox="0 0 24 24"><path d="M6 3h12v18l-6-4-6 4z"/></svg>',
    done: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 10"/></svg>',
    note: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>',
    open: '<svg viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>',
    leaf: '<svg viewBox="0 0 64 64" class="leaf-big"><path d="M12 52C12 28 28 12 54 10c0 26-16 42-40 42z"/><path d="M12 52L38 26"/></svg>',
  };

  function render() {
    const list = filtered();
    const terms = norm(state.q).split(" ").filter(Boolean);
    const rawTerms = state.q.trim().split(/\s+/).filter(Boolean);
    const ul = $("#list");
    ul.innerHTML = list.slice(0, state.limit).map((a) => cardHTML(a, rawTerms.length ? rawTerms : terms)).join("");
    $("#more").hidden = list.length <= state.limit;
    $("#more").textContent = `もっと見る（残り ${list.length - state.limit} 件）`;
    renderStats();
    renderEmpty(list.length);
    const parts = [];
    if (state.q) parts.push(`「${state.q}」`);
    if (state.tag) parts.push(`テーマ：${state.tag}`);
    if (state.year) parts.push(`${state.year}年`);
    const rl = $("#result-line");
    rl.classList.toggle("is-filtered", parts.length > 0);
    rl.innerHTML = !all.length ? "" : parts.length
      ? `<span class="rl-icon" aria-hidden="true">↓</span><span><b>${esc(parts.join("・"))}</b> の記事 <b>${list.length}</b> 件</span><button type="button" class="rl-clear" data-clear>✕ 条件を解除</button>`
      : `${list.length} 件`;
    document.querySelectorAll(".tabs [role=tab]").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.view === state.view)));
  }

  function cardHTML(a, terms) {
    const saved = !!user.saved[a.id], read = !!user.read[a.id], note = user.notes[a.id];
    const cls = ["card", saved && "is-saved", read && "is-read"].filter(Boolean).join(" ");
    return `<li class="${cls}" data-id="${esc(a.id)}">
      <div class="card-meta">
        ${a.no ? `<span class="no">第${a.no}回</span>` : ""}
        <time datetime="${esc(a.date || "")}">${fmtDate(a.date)}</time>
        ${a._new ? '<span class="badge new">NEW</span>' : ""}
        ${read ? '<span class="badge read">読了</span>' : ""}
        ${a.manual ? '<span class="badge manual">手動追加</span>' : ""}
      </div>
      <a class="card-title" href="${esc(a.url)}" target="_blank" rel="noopener" data-act="visit">${highlight(a.title || "(タイトル未取得)", terms)}</a>
      ${a.description ? `<p class="card-desc">${highlight(a.description, terms)}</p>` : ""}
      ${note ? `<p class="card-note">${highlight(note, terms)}</p>` : ""}
      ${(a.tags || []).length ? `<div class="card-tags">${a.tags.map((t) => `<button type="button" data-act="tag" data-tag="${esc(t)}">#${esc(t)}</button>`).join("")}</div>` : ""}
      <div class="card-actions">
        <button type="button" class="act save" data-act="save" aria-pressed="${saved}">${ICON.save}<span>${saved ? "あとで読む済" : "あとで読む"}</span></button>
        <button type="button" class="act done" data-act="read" aria-pressed="${read}">${ICON.done}<span>${read ? "読んだ" : "<span class=lbl-long>読んだら</span>チェック"}</span></button>
        <button type="button" class="act" data-act="note">${ICON.note}<span>メモ</span></button>
        <a class="act open" href="${esc(a.url)}" target="_blank" rel="noopener" data-act="visit">${ICON.open}<span>読む</span></a>
      </div>
    </li>`;
  }

  function renderStats() {
    const total = all.length;
    const nRead = all.filter((a) => user.read[a.id]).length;
    const nSaved = all.filter((a) => user.saved[a.id]).length;
    const pct = total ? Math.round((nRead / total) * 100) : 0;
    $("#stats").innerHTML = total ? `
      <div class="stat"><div class="ring" style="--p:${pct}"><span>${pct}%</span></div>
        <div class="stat-text">読んだ記事<br><b>${nRead}</b> / ${total} 回</div></div>
      <div class="stat"><div class="stat-text">あとで読む<br><b>${nSaved}</b> 件</div></div>` : "";
    $("#c-all").textContent = total || "";
    $("#c-saved").textContent = nSaved || "";
    $("#c-read").textContent = nRead || "";
    $("#c-unread").textContent = total - nRead || "";
    const u = data.updatedAt ? new Date(data.updatedAt) : null;
    $("#updated").textContent = u && !isNaN(u) ? `記事一覧の最終確認：${u.getFullYear()}年${u.getMonth() + 1}月${u.getDate()}日（毎日自動で新しい回を確認しています）` : "";
  }

  function renderEmpty(n) {
    const el = $("#empty");
    el.hidden = n > 0;
    if (n > 0) return;
    let h = "", p = "";
    if (!all.length) {
      h = "記事一覧を準備しています";
      p = "初回の自動収集が終わると、ここに連載の記事が並びます。しばらくしてから開き直してください。<br>先に読みたい記事があれば、右上の「…」→「記事を手動で追加する」から登録できます。";
    } else if (state.view === "saved" && !state.q && !state.tag && !state.year) {
      h = "「あとで読む」はまだ空っぽです";
      p = "気になる記事のしおりマークを押すと、ここに集まります。<br>急がなくて大丈夫。読みたいときに、読みたいものから。";
    } else if (state.view === "read" && !state.q && !state.tag && !state.year) {
      h = "まだ「読んだ」記事はありません";
      p = "読み終えたら「読んだらチェック」を押してみてください。";
    } else if (state.view === "unread" && !state.q && !state.tag && !state.year) {
      h = "すべて読み終えました";
      p = "おつかれさまでした。新しい回が出たら、ここにお知らせします。";
    } else {
      h = "見つかりませんでした";
      p = "ことばを短くしたり、ひらがなにしたりすると見つかるかもしれません。";
    }
    el.innerHTML = `${ICON.leaf}<h3>${h}</h3><p>${p}</p>`;
  }

  function renderPick(shuffle = false) {
    const box = $("#pick");
    const pool = all.filter((a) => !user.read[a.id]);
    const src = pool.length ? pool : all;
    if (!src.length) { box.hidden = true; return; }
    box.hidden = false;
    // 1日1編。シャッフルボタンでランダムに変更
    let idx;
    if (shuffle) idx = Math.floor(Math.random() * src.length);
    else {
      const d = new Date();
      const seed = d.getFullYear() * 400 + d.getMonth() * 32 + d.getDate();
      idx = (seed * 2654435761 >>> 0) % src.length;
    }
    const a = src[idx];
    $("#pick-body").innerHTML = `<div class="pick-body fade-in" data-id="${esc(a.id)}">
      <a class="pick-title" href="${esc(a.url)}" target="_blank" rel="noopener" data-act="visit">${esc(a.title)}</a>
      <p class="pick-desc">${a.no ? `第${a.no}回・` : ""}${fmtDate(a.date)}${a.description ? `　${esc(a.description.slice(0, 80))}${a.description.length > 80 ? "…" : ""}` : ""}</p>
      <div class="card-actions" style="position:relative;z-index:1">
        <button type="button" class="act save" data-act="save" aria-pressed="${!!user.saved[a.id]}">${ICON.save}<span>${user.saved[a.id] ? "あとで読む済" : "あとで読む"}</span></button>
      </div></div>`;
  }

  // ---------------------------------------------------------------- actions
  function toggleSaved(id) {
    if (user.saved[id]) delete user.saved[id];
    else user.saved[id] = Date.now();
    saveUser();
    toast(user.saved[id] ? "あとで読むに入れました" : "あとで読むから外しました");
  }
  function toggleRead(id) {
    if (user.read[id]) delete user.read[id];
    else { user.read[id] = Date.now(); }
    saveUser();
    if (user.read[id]) {
      const n = all.filter((a) => user.read[a.id]).length;
      toast(n % 10 === 0 ? `${n}本目、読了です。ひと息ついてくださいね` : "読んだ記録をつけました");
    }
  }

  function onListClick(e) {
    const t = e.target.closest("[data-act]");
    if (!t) return;
    const host = t.closest("[data-id]");
    const id = host?.dataset.id;
    const act = t.dataset.act;
    if (act === "tag") { state.tag = t.dataset.tag; state.limit = PAGE; syncChips(); render(); showResults(); return; }
    if (!id) return;
    if (act === "save") { toggleSaved(id); rerenderKeepScroll(); bump(id, "save"); }
    else if (act === "read") { toggleRead(id); rerenderKeepScroll(); bump(id, "done"); }
    else if (act === "note") openNote(id);
    else if (act === "visit") { /* リンクはそのまま開く */ }
  }
  function rerenderKeepScroll() {
    const y = window.scrollY;
    render(); renderPick(false);
    window.scrollTo(0, y);
  }
  function bump(id, cls) {
    document.querySelectorAll(`[data-id="${CSS.escape(id)}"] .act.${cls} svg`).forEach((s) => { s.classList.remove("pop"); void s.offsetWidth; s.classList.add("pop"); });
  }

  // ---- note
  let noteId = null;
  function openNote(id) {
    noteId = id;
    const a = all.find((x) => x.id === id);
    $("#note-title").textContent = a ? a.title : "";
    $("#note-text").value = user.notes[id] || "";
    $("#note").showModal();
  }
  $("#note").addEventListener("close", () => {
    if ($("#note").returnValue !== "ok" || !noteId) return;
    const v = $("#note-text").value.trim();
    if (v) user.notes[noteId] = v; else delete user.notes[noteId];
    saveUser(); merge(); render();
    toast(v ? "メモを保存しました" : "メモを消しました");
  });

  // ---- add
  function openAdd(pref = {}) {
    const f = $("#add-form");
    f.reset();
    f.url.value = pref.url || "";
    f.title.value = cleanTitle(pref.title || "");
    $("#add").showModal();
  }
  $("#add").addEventListener("close", () => {
    if ($("#add").returnValue !== "ok") return;
    const f = $("#add-form");
    addManual(f.url.value.trim(), f.title.value.trim(), f.date.value);
  });
  function addManual(url, title, date) {
    const id = idFromUrl(url) || "manual-" + Math.abs([...url].reduce((h, c) => (h * 31 + c.charCodeAt(0)) | 0, 7)).toString(36);
    const existing = all.find((a) => a.id === id);
    if (!existing) {
      const d = date || (/^(\d{4})(\d{2})(\d{2})/.exec(id) || []).slice(1).join("-") || "";
      user.manual.push({ id, url, title: cleanTitle(title) || url, date: d, description: "", tags: [] });
    }
    user.saved[id] = user.saved[id] || Date.now();
    saveUser(); merge(); buildFilters(); render(); renderPick();
    toast(existing ? "一覧にある記事でした。あとで読むに入れました" : "追加して、あとで読むに入れました");
  }
  const cleanTitle = (t) => (t || "").split(/\s+[|｜:：]\s+|[|｜]/).filter((x) => !/ヨミドクター|読売新聞|yomiDr/i.test(x))[0]?.trim() || t;

  // ---- 共有・取り込み (#list=...)、ブックマークレット・共有ターゲット (?add=)
  function handleIncoming() {
    const params = new URLSearchParams(location.search);
    const addUrl = params.get("add") || params.get("url") || (params.get("text") || "").match(/https?:\/\/\S+/)?.[0];
    if (addUrl) {
      history.replaceState(null, "", location.pathname + location.hash);
      openAdd({ url: addUrl, title: params.get("title") || "" });
    }
    const m = /[#&]list=([^&]+)/.exec(location.hash);
    if (m) {
      const ids = decodeURIComponent(m[1]).split(",").map(expandId).filter(Boolean);
      const known = ids.filter((id) => all.some((a) => a.id === id));
      history.replaceState(null, "", location.pathname + location.search);
      if (known.length) showImportBanner(known);
    }
  }
  // 記事IDを短くして共有URLを短くする: 20200709-OYTET50003 → 200709.OYTET50003
  const shortId = (id) => id.replace(/^20(\d{6})-/, "$1.");
  const expandId = (s) => (/^\d{6}\./.test(s) ? "20" + s.replace(".", "-") : s);

  function showImportBanner(ids) {
    const fresh = ids.filter((id) => !user.saved[id]);
    const box = $("#banner");
    box.innerHTML = `<div class="banner fade-in"><p>🌿 共有された「あとで読む」リスト（${ids.length}件）を受け取りました。${fresh.length ? `あなたのリストに ${fresh.length} 件を追加しますか？` : "すべてすでにリストに入っています。"}</p>
      <div class="actions">${fresh.length ? '<button class="primary" id="imp-yes">取り込む</button>' : ""}<button class="ghost" id="imp-view">中身を見る</button><button class="ghost" id="imp-no">閉じる</button></div></div>`;
    $("#imp-yes")?.addEventListener("click", () => { const now = Date.now(); fresh.forEach((id, i) => (user.saved[id] = now - i)); saveUser(); box.innerHTML = ""; setView("saved"); toast(`${fresh.length} 件を取り込みました`); });
    $("#imp-view").addEventListener("click", () => {
      state.q = ""; $("#q").value = "";
      const set = new Set(ids);
      const html = all.filter((a) => set.has(a.id)).map((a) => `<li><a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.title)}</a> <small>${fmtDate(a.date)}</small></li>`).join("");
      info("共有されたリスト", `<ol style="padding-left:1.2em;margin:0">${html}</ol>`);
    });
    $("#imp-no").addEventListener("click", () => (box.innerHTML = ""));
  }

  async function share(url, title, text) {
    if (navigator.share) {
      try { await navigator.share({ url, title, text }); return; } catch (e) { if (e.name === "AbortError") return; }
    }
    try { await navigator.clipboard.writeText(url); toast("リンクをコピーしました"); }
    catch { info("リンク", `<p>このリンクを共有してください。</p><input readonly value="${esc(url)}" style="width:100%" onclick="this.select()">`); }
  }
  const baseUrl = () => location.origin + location.pathname;

  function shareList() {
    const ids = Object.keys(user.saved).filter((id) => all.some((a) => a.id === id && !a.manual));
    if (!ids.length) { toast("あとで読むが空なので、共有できるものがありません"); return; }
    const url = `${baseUrl()}#list=${ids.map(shortId).join(",")}`;
    share(url, "あとで読むリスト｜高野先生のコラム帳", `高野先生のコラムから、あとで読みたい ${ids.length} 本をまとめました。`);
  }

  function exportData() {
    const blob = new Blob([JSON.stringify({ app: "takano-column-notebook", version: 1, exportedAt: new Date().toISOString(), ...user }, null, 1)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `takano-column-backup-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    toast("バックアップを書き出しました");
  }
  $("#import-file").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      const d = JSON.parse(await f.text());
      if (!d || typeof d !== "object" || !d.saved) throw new Error("形式が違います");
      // 上書きではなく合わせる
      Object.assign(user.saved, d.saved || {});
      Object.assign(user.read, d.read || {});
      Object.assign(user.notes, d.notes || {});
      for (const m of d.manual || []) if (!user.manual.some((x) => x.id === m.id)) user.manual.push(m);
      saveUser(); merge(); buildFilters(); render(); renderPick();
      toast("バックアップから復元しました");
    } catch (err) {
      info("読み込めませんでした", `<p>このアプリで書き出したバックアップファイルを選んでください。</p><p><small>${esc(err.message)}</small></p>`);
    }
    e.target.value = "";
  });

  function showBookmarklet() {
    const app = baseUrl();
    const code = `javascript:(()=>{window.open('${app}?add='+encodeURIComponent(location.href)+'&title='+encodeURIComponent(document.title))})()`;
    info("記事ページから追加するボタン", `
      <p>下の緑のボタンを、パソコンのブラウザのブックマークバーへドラッグしてください。ヨミドクターの記事を開いているときにそのブックマークを押すと、このアプリの「記事を追加」画面がタイトル入りで開きます。</p>
      <p><a class="bm-link" href="${esc(code)}" onclick="event.preventDefault()">＋コラム帳へ</a></p>
      <p class="hint">スマートフォン（Android）では、このアプリをホーム画面に追加すると、記事の「共有」メニューから直接送れます。</p>`);
  }

  // ---------------------------------------------------------------- ui helpers
  let toastTimer;
  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("show"), 2200);
  }
  function info(title, html) {
    $("#info-title").textContent = title;
    $("#info-body").innerHTML = html;
    $("#info").showModal();
  }
  function setView(v) {
    state.view = v; state.limit = PAGE; prefs.view = v; savePrefs(); render(); showResults();
  }

  // 絞り込みを変えたら、結果の先頭が見える位置までスクロールし、結果を軽く光らせる
  function showResults() {
    const rl = $("#result-line");
    const controlsH = $(".controls").getBoundingClientRect().height;
    const target = window.scrollY + rl.getBoundingClientRect().top - controlsH - 8;
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (Math.abs(target - window.scrollY) > 24) window.scrollTo({ top: Math.max(0, target), behavior: reduce ? "auto" : "smooth" });
    rl.classList.remove("flash"); void rl.offsetWidth; rl.classList.add("flash");
    const ul = $("#list");
    ul.classList.remove("refresh"); void ul.offsetWidth; ul.classList.add("refresh");
  }

  // ---------------------------------------------------------------- events
  let qTimer;
  $("#q").addEventListener("input", (e) => {
    clearTimeout(qTimer);
    qTimer = setTimeout(() => { state.q = e.target.value; state.limit = PAGE; render(); }, 120);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/input|textarea|select/i.test(document.activeElement.tagName)) { e.preventDefault(); $("#q").focus(); }
    if (e.key === "Escape" && document.activeElement === $("#q")) { $("#q").value = ""; state.q = ""; render(); }
  });
  document.querySelectorAll(".tabs [role=tab]").forEach((t) => t.addEventListener("click", () => setView(t.dataset.view)));
  $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; prefs.sort = state.sort; savePrefs(); render(); showResults(); });
  $("#year").addEventListener("change", (e) => { state.year = e.target.value; state.limit = PAGE; render(); showResults(); });
  $("#q").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); clearTimeout(qTimer); state.q = e.target.value; render(); e.target.blur(); showResults(); } });
  $("#result-line").addEventListener("click", (e) => {
    if (!e.target.closest("[data-clear]")) return;
    state.tag = ""; state.year = ""; state.q = ""; $("#q").value = ""; $("#year").value = ""; state.limit = PAGE;
    syncChips(); render(); showResults();
  });
  $("#more").addEventListener("click", () => { state.limit += PAGE; render(); });
  $("#list").addEventListener("click", onListClick);
  $("#pick").addEventListener("click", onListClick);
  $("#btn-shuffle").addEventListener("click", () => renderPick(true));
  $("#btn-share").addEventListener("click", () => share(baseUrl(), "高野先生のコラム帳", "Dr.高野の「腫瘍内科医になんでも聞いてみよう」を検索して、あとで読む記事をためておけるページです。"));
  $("#btn-theme").addEventListener("click", () => {
    const dark = prefs.theme ? prefs.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    prefs.theme = dark ? "light" : "dark"; savePrefs(); applyTheme();
  });
  $("#btn-menu").addEventListener("click", () => $("#menu").showModal());
  $("#menu").addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]");
    if (!b) return;
    $("#menu").close();
    ({
      "share-list": shareList,
      add: () => openAdd(),
      export: exportData,
      import: () => $("#import-file").click(),
      font: () => { prefs.font = prefs.font === "large" ? "" : "large"; savePrefs(); applyTheme(); toast(prefs.font ? "文字を大きめにしました" : "文字を標準に戻しました"); },
      bookmarklet: showBookmarklet,
    })[b.dataset.act]?.();
  });
  // ダイアログの外側をタップで閉じる
  document.querySelectorAll("dialog").forEach((d) => d.addEventListener("click", (e) => { if (e.target === d) d.close("cancel"); }));
  // 別タブでの変更を反映
  window.addEventListener("storage", (e) => {
    if (e.key !== STORE_KEY) return;
    Object.assign(user, safeGet(STORE_KEY) || {});
    merge(); render();
  });

  if ("serviceWorker" in navigator && location.protocol === "https:") {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }

  load();
})();

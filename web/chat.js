/* 小玄问数 · 对话页逻辑（零依赖，严格按 PRD §5.4 / §5.5 判定与渲染） */
(function () {
  "use strict";

  var app = document.getElementById("app");
  var stream = document.getElementById("stream");
  var input = document.getElementById("question");
  var sendBtn = document.getElementById("send");
  var chips = Array.prototype.slice.call(document.querySelectorAll(".xx-chip"));
  var identitySelect = document.getElementById("identity-select");
  var currentIdentityId = (identitySelect && identitySelect.value) || "admin";
  var isPending = false;
  var suggestionsData = null;
  var lastFocus = null;

  var TEXT = {
    ERROR_LLM: "暂时无法回答，请稍后重试",
    ERROR_GUARD: "该问题涉及敏感信息或超出查询范围，未执行查询",
    ERROR_SQL: "查询暂时无法完成，换个说法试试",
    EMPTY: "未查到符合条件的数据"
  };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function scrollBottom() {
    requestAnimationFrame(function () {
      stream.scrollTop = stream.scrollHeight;
    });
  }

  function updateSendState() {
    sendBtn.disabled = isPending || input.value.trim().length === 0;
  }

  function setPending(value) {
    isPending = value;
    app.classList.toggle("is-pending", value);
    input.readOnly = value;
    if (identitySelect) identitySelect.disabled = value;
    chips.forEach(function (c) { c.disabled = value; });
    updateSendState();
  }

  function loadIdentities() {
    if (!identitySelect) return;
    fetch("/api/identities")
      .then(function (resp) {
        if (!resp.ok) throw new Error("http error");
        return resp.json();
      })
      .then(function (data) {
        var items = Array.isArray(data && data.identities) ? data.identities : [];
        if (items.length === 0) return;
        identitySelect.replaceChildren();
        items.forEach(function (item) {
          var opt = document.createElement("option");
          opt.value = String(item.id);
          opt.textContent = String(item.label || item.id);
          identitySelect.appendChild(opt);
        });
        var hasCurrent = items.some(function (item) { return item.id === currentIdentityId; });
        if (!hasCurrent) currentIdentityId = data["default"] || items[0].id;
        identitySelect.value = currentIdentityId;
      })
      .catch(function () { /* 保留 HTML 静态兜底选项 */ });
  }

  if (identitySelect) {
    identitySelect.addEventListener("change", function () {
      currentIdentityId = identitySelect.value || "admin";
    });
    loadIdentities();
  }

  function appendUser(text) {
    var msg = el("div", "xx-msg xx-msg--user");
    msg.appendChild(el("div", "xx-bubble xx-bubble--user", text));
    stream.appendChild(msg);
    return msg;
  }

  function appendLoading() {
    var msg = el("div", "xx-msg xx-msg--ai");
    msg.appendChild(el("div", "xx-avatar", "玄"));
    var bubble = el("div", "xx-bubble xx-bubble--ai");
    var state = el("div", "xx-state xx-state--loading");
    var dots = el("span", "xx-dots");
    dots.appendChild(el("i"));
    dots.appendChild(el("i"));
    dots.appendChild(el("i"));
    state.appendChild(dots);
    state.appendChild(el("span", "xx-state__text", "正在查询…"));
    bubble.appendChild(state);
    msg.appendChild(bubble);
    stream.appendChild(msg);
    return msg;
  }

  /* PRD §5.4：只看 payload 结构；先看异常，再看 result；不看问题文本、不调 LLM。 */
  function classify(p) {
    if (!p || typeof p !== "object") return "ERROR_LLM";
    if (typeof p.error === "string" && p.error.length > 0) return "ERROR_LLM";
    var guard = p.guard || {};
    if (guard.blocked === true) return "ERROR_GUARD";
    var result = p.result || {};
    if (result.error != null && String(result.error).length > 0) return "ERROR_SQL";
    var rows = Array.isArray(result.rows) ? result.rows : [];
    var columns = Array.isArray(result.columns) ? result.columns : [];
    if (rows.length === 0) return "EMPTY";
    if (columns.length === 1 && rows.length === 1 && Array.isArray(rows[0]) && rows[0].length === 1) {
      return "SINGLE";
    }
    return "TABLE";
  }

  function displayCell(v) {
    return v === null || v === undefined ? "—" : String(v);
  }

  /* 结果表头中文字段字典（不修改数据键、排序与查询；中文保留、未知回退原文） */
  function columnLabel(c) {
    if (window.XxFieldLabels && typeof window.XxFieldLabels.resolveLabel === "function") {
      return window.XxFieldLabels.resolveLabel(c);
    }
    return displayCell(c);
  }

  function renderSingle(result) {
    var wrap = el("div", "xx-answer");
    var columns = Array.isArray(result.columns) ? result.columns : [];
    var rows = Array.isArray(result.rows) ? result.rows : [];
    var label = columns.length > 0 ? columnLabel(columns[0]) : "";
    var raw = rows.length > 0 && Array.isArray(rows[0]) ? rows[0][0] : null;
    wrap.appendChild(el("div", "xx-answer__label", label));
    var value = el("div", "xx-answer__value", displayCell(raw));
    if (raw === null || raw === undefined) value.classList.add("is-null");
    wrap.appendChild(value);
    // A-1：默认不渲染 definition 副文案，仅保留空插槽。
    wrap.appendChild(el("div", "xx-answer__definition"));
    return wrap;
  }

  function renderTable(result) {
    var wrap = el("div", "xx-answer");
    var tableWrap = el("div", "xx-table-wrap");
    var table = el("table", "xx-table");
    var columns = Array.isArray(result.columns) ? result.columns : [];
    var rows = Array.isArray(result.rows) ? result.rows : [];

    var thead = el("thead");
    var htr = el("tr");
    columns.forEach(function (c) { htr.appendChild(el("th", null, columnLabel(c))); });
    thead.appendChild(htr);
    table.appendChild(thead);

    var tbody = el("tbody");
    rows.forEach(function (row) {
      var cells = Array.isArray(row) ? row : [];
      var tr = el("tr");
      columns.forEach(function (_, idx) {
        var v = cells[idx];
        var td = el("td", null, displayCell(v));
        if (v === null || v === undefined) td.classList.add("is-null");
        else if (typeof v === "number") td.classList.add("xx-table__num");
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    tableWrap.appendChild(table);
    wrap.appendChild(tableWrap);
    return wrap;
  }

  function renderState(kind, payload) {
    var wrap = el("div", "xx-answer");
    var box = el("div", "xx-state");
    if (kind === "EMPTY") {
      box.className = "xx-state xx-state--empty";
      box.appendChild(el("span", "xx-state__text", TEXT[kind]));
    } else {
      box.classList.add("xx-state--error");
      if (kind === "ERROR_GUARD") box.classList.add("is-guard");
      box.appendChild(el("span", "xx-state__icon", "!"));
      var textWrap = el("div", "xx-state__text");
      textWrap.appendChild(document.createTextNode(TEXT[kind]));
      if (kind === "ERROR_GUARD") {
        var guard = (payload && payload.guard) || {};
        var reasons = Array.isArray(guard.reasons) ? guard.reasons : [];
        // 只展示安全的中文原因摘要，过滤任何疑似 SQL 片段，绝不显示原始 SQL/密钥。
        var safe = reasons.filter(function (r) {
          return typeof r === "string" && r.length <= 60 &&
            !/(select|insert|update|delete|drop|create|from|where)/i.test(r);
        });
        if (safe.length > 0) {
          var ul = el("ul", "xx-state__reasons");
          safe.forEach(function (r) { ul.appendChild(el("li", null, "· " + r)); });
          textWrap.appendChild(ul);
        }
      }
      box.appendChild(textWrap);
    }
    wrap.appendChild(box);
    return wrap;
  }

  function securityBadge(sec) {
    var value = String(sec || "").toLowerCase();
    var cls = "xx-badge";
    if (value === "public" || value === "internal" || value === "sensitive") {
      cls += " xx-badge--" + value;
    }
    return el("span", cls, value || "—");
  }

  /* 白名单渲染：recall.columns[] 只取 table/field/cn_name/security/score/recall_source。 */
  function buildRecall(payload) {
    var root = el("div", "xx-recall");
    var toggle = el("button", "xx-recall__toggle", "查看召回 ▾");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    var panel = el("div", "xx-recall__panel");
    panel.hidden = true;

    var recall = (payload && payload.recall) || {};
    var tables = Array.isArray(recall.tables) ? recall.tables : [];
    var columns = Array.isArray(recall.columns) ? recall.columns : [];

    if (tables.length === 0 && columns.length === 0) {
      panel.appendChild(el("div", "xx-muted", "本次未召回到字段"));
    } else {
      if (tables.length > 0) {
        var g1 = el("div", "xx-recall__group");
        g1.appendChild(el("div", "xx-recall__group-title", "召回表"));
        tables.forEach(function (t) { g1.appendChild(el("span", "xx-recall__table-chip", String(t))); });
        panel.appendChild(g1);
      }
      if (columns.length > 0) {
        var g2 = el("div", "xx-recall__group");
        g2.appendChild(el("div", "xx-recall__group-title", "召回字段"));
        columns.forEach(function (item) {
          var c = item || {};
          var card = el("div", "xx-recall__field");
          var l1 = el("div", "xx-recall__field-line1");
          l1.appendChild(el("span", "xx-recall__field-name", c.cn_name == null ? "—" : String(c.cn_name)));
          l1.appendChild(securityBadge(c.security));
          card.appendChild(l1);

          var l2 = el("div", "xx-recall__field-line2");
          var left = el("span", "xx-recall__field-id");
          var idText = [c.table, c.field].filter(function (x) { return x != null && x !== ""; }).join(".") || "—";
          left.appendChild(document.createTextNode(idText));
          if (c.recall_source != null && c.recall_source !== "") {
            left.appendChild(el("span", "xx-recall__source", "·" + String(c.recall_source)));
          }
          l2.appendChild(left);
          var num = Number(c.score);
          l2.appendChild(el("span", "xx-recall__score", Number.isFinite(num) ? num.toFixed(3) : "—"));
          card.appendChild(l2);
          g2.appendChild(card);
        });
        panel.appendChild(g2);
      }
    }

    // 展开/收起不改变滚动位置：此处理器不调用任何 scroll。
    toggle.addEventListener("click", function () {
      var open = panel.hidden;
      panel.hidden = !open;
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.textContent = open ? "收起召回 ▴" : "查看召回 ▾";
    });

    root.appendChild(toggle);
    root.appendChild(panel);
    return root;
  }

  function renderAnswer(payload, loadingNode) {
    var bubble = loadingNode.querySelector(".xx-bubble");
    if (!bubble) return;
    bubble.replaceChildren();
    var kind = classify(payload);
    var result = (payload && payload.result) || {};
    if (kind === "SINGLE") bubble.appendChild(renderSingle(result));
    else if (kind === "TABLE") bubble.appendChild(renderTable(result));
    else bubble.appendChild(renderState(kind, payload));
    bubble.appendChild(buildRecall(payload));
  }

  function ask(raw) {
    if (isPending) return;
    var query = String(raw == null ? "" : raw).trim();
    if (!query) return;

    setPending(true);
    input.value = "";
    appendUser(query);
    var loadingNode = appendLoading();
    scrollBottom();

    fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: query, identity_id: currentIdentityId })
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error("http error");
        return resp.json();
      })
      .then(function (payload) {
        renderAnswer(payload, loadingNode);
      })
      .catch(function () {
        // 网络失败 / 非 200 统一归入 ERROR_LLM 文案，不白屏、不暴露细节。
        renderAnswer(null, loadingNode);
      })
      .then(function () {
        setPending(false);
        scrollBottom();
      });
  }

  chips.forEach(function (chip) {
    chip.addEventListener("click", function () { ask(chip.getAttribute("data-query")); });
  });

  /* ------------------------------------------------------------------
   * 固定查询 50 条：全部内容来自 GET /api/suggestions，前端不写死文案。
   * 默认只渲染前 default_count(3) 条 chip；「全部 50 条」打开弹窗按类别分组。
   * ------------------------------------------------------------------ */
  var modal = document.getElementById("suggestions-modal");
  var modalList = document.getElementById("suggestions-list");
  var modalOpenBtn = document.getElementById("suggestions-open");
  var chipsList = document.getElementById("suggestions-chips");

  function bindChips() {
    chips = Array.prototype.slice.call(document.querySelectorAll(".xx-chip"));
    chips.forEach(function (chip) {
      chip.addEventListener("click", function () { ask(chip.getAttribute("data-query")); });
    });
  }

  function renderChips(items, count) {
    if (!chipsList || !items.length) return;
    chipsList.replaceChildren();
    items.slice(0, count).forEach(function (item) {
      var btn = el("button", "xx-chip", item.text);
      btn.type = "button";
      btn.setAttribute("data-query", String(item.text));
      chipsList.appendChild(btn);
    });
    bindChips();
  }

  function renderSuggestList(data) {
    if (!modalList) return;
    var items = Array.isArray(data && data.items) ? data.items : [];
    var order = [];
    var grouped = {};
    items.forEach(function (item) {
      var cat = item.category ? String(item.category) : "其他";
      if (!grouped[cat]) { grouped[cat] = []; order.push(cat); }
      grouped[cat].push(item);
    });
    modalList.replaceChildren();
    order.forEach(function (cat) {
      var group = el("div", "xx-suggest__group");
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", cat);
      group.appendChild(el("div", "xx-suggest__group-title", cat));
      grouped[cat].forEach(function (item) {
        var btn = el("button", "xx-suggest__item", String(item.text));
        btn.type = "button";
        btn.setAttribute("data-query", String(item.text));
        btn.addEventListener("click", function () {
          closeModal();
          ask(item.text);
        });
        group.appendChild(btn);
      });
      modalList.appendChild(group);
    });
  }

  function openModal() {
    if (!modal) return;
    lastFocus = document.activeElement;
    modal.hidden = false;
    modal.setAttribute("aria-modal", "true");
    document.body.classList.add("is-modal-open");
    var first = modal.querySelector("button:not([disabled])");
    if (first && first.focus) first.focus();
  }

  function closeModal() {
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    document.body.classList.remove("is-modal-open");
    if (lastFocus && lastFocus.focus) lastFocus.focus();
    lastFocus = null;
  }

  if (modal) {
    modal.setAttribute("aria-modal", "true");
    Array.prototype.forEach.call(modal.querySelectorAll("[data-close]"), function (node) {
      node.addEventListener("click", closeModal);
    });
  }
  if (modalOpenBtn) modalOpenBtn.addEventListener("click", openModal);

  document.addEventListener("keydown", function (e) {
    if (!modal || modal.hidden) return;
    if (e.key === "Escape") {
      e.preventDefault();
      closeModal();
      return;
    }
    // 焦点管理：Tab 在弹窗内循环，不跑到背景页面。
    if (e.key === "Tab") {
      var focusables = Array.prototype.slice.call(
        modal.querySelectorAll("button:not([disabled])")
      );
      if (focusables.length === 0) return;
      var first = focusables[0];
      var last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
  });

  function loadSuggestions() {
    fetch("/api/suggestions")
      .then(function (resp) {
        if (!resp.ok) throw new Error("http error");
        return resp.json();
      })
      .then(function (data) {
        var items = Array.isArray(data && data.items) ? data.items : [];
        if (items.length === 0) return;
        suggestionsData = data;
        renderChips(items, Number(data.default_count) || 3);
        renderSuggestList(data);
      })
      .catch(function () { /* 接口失败时保留 HTML 里的 3 条静态 chip 兜底 */ });
  }

  loadSuggestions();

  sendBtn.addEventListener("click", function () { ask(input.value); });
  input.addEventListener("input", updateSendState);
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") {
      e.preventDefault();
      ask(input.value);
    }
  });

  updateSendState();
})();

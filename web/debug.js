/* 小玄问数 · 技术后台四段白盒渲染（同一 /api/ask，纯前端，零依赖） */
(function () {
  "use strict";

  var input = document.getElementById("debug-question");
  var sendBtn = document.getElementById("debug-send");
  var status = document.getElementById("debug-status");
  var chips = Array.prototype.slice.call(document.querySelectorAll(".xx-chip"));
  var identitySelect = document.getElementById("identity-select");
  var identityCurrent = document.getElementById("identity-current");
  var identityItems = [];
  var currentIdentityId = (identitySelect && identitySelect.value) || "admin";
  var bodies = {
    recall: document.getElementById("recall-body"),
    sql: document.getElementById("sql-body"),
    guard: document.getElementById("guard-body"),
    result: document.getElementById("result-body")
  };
  var isPending = false;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearAll() {
    Object.keys(bodies).forEach(function (k) { bodies[k].replaceChildren(); });
  }

  function kv(label, value) {
    var row = el("div", "xx-segment__kv");
    row.appendChild(el("span", "xx-segment__k", label));
    var v = el("span", "xx-segment__v", value == null || value === "" ? "—" : String(value));
    row.appendChild(v);
    return row;
  }

  function code(text) {
    return el("pre", "xx-code", text == null || text === "" ? "（空）" : String(text));
  }

  function details(summary, contentNode) {
    var d = document.createElement("details");
    d.appendChild(el("summary", null, summary));
    d.appendChild(contentNode);
    return d;
  }

  function listNode(items) {
    var box = el("div");
    var arr = Array.isArray(items) ? items : [];
    if (arr.length === 0) return el("div", "xx-muted", "（空）");
    arr.forEach(function (item) { box.appendChild(el("p", null, "· " + String(item))); });
    return box;
  }

  function columnLabel(c) {
    if (window.XxFieldLabels && typeof window.XxFieldLabels.resolveLabel === "function") {
      return window.XxFieldLabels.resolveLabel(c);
    }
    return c == null ? "—" : String(c);
  }

  function tableNode(columns, rows) {
    var wrap = el("div", "xx-table-wrap");
    var table = el("table", "xx-table");
    var cols = Array.isArray(columns) ? columns : [];
    var data = Array.isArray(rows) ? rows : [];
    var thead = el("thead");
    var htr = el("tr");
    cols.forEach(function (c) { htr.appendChild(el("th", null, columnLabel(c))); });
    thead.appendChild(htr);
    table.appendChild(thead);
    var tbody = el("tbody");
    data.forEach(function (row) {
      var cells = Array.isArray(row) ? row : [];
      var tr = el("tr");
      cols.forEach(function (_, i) {
        var v = cells[i];
        var td = el("td", null, v == null ? "—" : String(v));
        if (v == null) td.classList.add("is-null");
        else if (typeof v === "number") td.classList.add("xx-table__num");
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function renderRecall(p) {
    var body = bodies.recall;
    var recall = p.recall || {};
    body.appendChild(kv("recall.query", recall.query != null ? recall.query : p.query));
    body.appendChild(kv("recall.tables", (Array.isArray(recall.tables) ? recall.tables : []).join(", ")));

    var cols = Array.isArray(recall.columns) ? recall.columns : [];
    body.appendChild(el("p", null, "recall.columns（" + cols.length + " 项）"));
    if (cols.length === 0) {
      body.appendChild(el("div", "xx-muted", "（空）"));
    } else {
      var wrap = el("div", "xx-table-wrap");
      var table = el("table", "xx-table");
      var head = ["table", "field", "cn_name", "security", "score", "recall_source", "definition"];
      var htr = el("tr");
      head.forEach(function (h) { htr.appendChild(el("th", null, h)); });
      var thead = el("thead"); thead.appendChild(htr); table.appendChild(thead);
      var tbody = el("tbody");
      cols.forEach(function (item) {
        var c = item || {};
        var tr = el("tr");
        [c.table, c.field, c.cn_name].forEach(function (v) {
          tr.appendChild(el("td", null, v == null ? "—" : String(v)));
        });
        var sec = String(c.security || "");
        var secTd = el("td");
        var cls = "xx-badge";
        if (sec === "public" || sec === "internal" || sec === "sensitive") cls += " xx-badge--" + sec;
        secTd.appendChild(el("span", cls, sec || "—"));
        tr.appendChild(secTd);
        var num = Number(c.score);
        tr.appendChild(el("td", null, Number.isFinite(num) ? num.toFixed(3) : "—"));
        tr.appendChild(el("td", null, c.recall_source == null ? "—" : String(c.recall_source)));
        var defTd = el("td");
        defTd.appendChild(details("definition", code(c.definition == null ? "" : String(c.definition))));
        tr.appendChild(defTd);
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
      body.appendChild(wrap);
    }
    body.appendChild(details("recall.schema_prompt", code(recall.schema_prompt)));
  }

  function renderSql(p) {
    var body = bodies.sql;
    body.appendChild(el("p", null, "sql_raw"));
    body.appendChild(code(p.sql_raw));
    var messages = Array.isArray(p.messages) ? p.messages : [];
    var content = el("div");
    if (messages.length === 0) {
      content.appendChild(el("div", "xx-muted", "（空）"));
    } else {
      messages.forEach(function (m, i) {
        content.appendChild(el("p", null, "[" + i + "] role: " + String((m && m.role) || "—")));
        content.appendChild(code((m && m.content) || ""));
      });
    }
    body.appendChild(details("messages（" + messages.length + " 条）", content));
  }

  function identityText(identity) {
    if (!identity || typeof identity !== "object") return "当前身份：—";
    return "当前身份：" + String(identity.label || identity.id || "—") +
      "（id=" + String(identity.id || "—") +
      "，role=" + String(identity.role || "—") +
      "，region=" + String(identity.region || "—") + "）";
  }

  function setCurrentIdentityText(identity) {
    if (identityCurrent) identityCurrent.textContent = identityText(identity);
  }

  function findIdentity(id) {
    for (var i = 0; i < identityItems.length; i++) {
      if (identityItems[i] && identityItems[i].id === id) return identityItems[i];
    }
    return null;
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
        identityItems = items;
        identitySelect.replaceChildren();
        items.forEach(function (item) {
          var opt = document.createElement("option");
          opt.value = String(item.id);
          opt.textContent = String(item.label || item.id);
          identitySelect.appendChild(opt);
        });
        if (!findIdentity(currentIdentityId)) {
          currentIdentityId = data["default"] || items[0].id;
        }
        identitySelect.value = currentIdentityId;
        setCurrentIdentityText(findIdentity(currentIdentityId));
      })
      .catch(function () { /* 保留 HTML 静态兜底选项 */ });
  }

  if (identitySelect) {
    identitySelect.addEventListener("change", function () {
      currentIdentityId = identitySelect.value || "admin";
      setCurrentIdentityText(findIdentity(currentIdentityId));
    });
    loadIdentities();
  }

  function renderGuard(p) {
    var body = bodies.guard;
    var g = p.guard || {};
    var identity = g.identity || null;
    if (identity && typeof identity === "object") {
      setCurrentIdentityText(identity);
      body.appendChild(kv("guard.identity.id", identity.id));
      body.appendChild(kv("guard.identity.label", identity.label));
      body.appendChild(kv("guard.identity.role", identity.role));
      body.appendChild(kv("guard.identity.region", identity.region));
    }
    var blocked = g.blocked === true;
    var badgeCls = blocked ? "xx-badge xx-badge--danger" : "xx-badge xx-badge--public";
    var row = el("div", "xx-segment__kv");
    row.appendChild(el("span", "xx-segment__k", "blocked"));
    var bwrap = el("span", "xx-segment__v");
    bwrap.appendChild(el("span", badgeCls, blocked ? "true（已拦截）" : "false（未拦截）"));
    row.appendChild(bwrap);
    body.appendChild(row);

    body.appendChild(el("p", null, "reasons"));
    body.appendChild(listNode(g.reasons));
    body.appendChild(el("p", null, "applied_rules"));
    body.appendChild(listNode(g.applied_rules));
    body.appendChild(details("guard.original_sql", code(g.original_sql)));
    body.appendChild(details("guard.guarded_sql", code(g.guarded_sql)));
    var stages = g.stages || {};
    body.appendChild(details("guard.stages", code(JSON.stringify(stages, null, 2))));
  }

  function renderResult(p) {
    var body = bodies.result;
    var result = p.result || {};
    body.appendChild(tableNode(result.columns, result.rows));
    body.appendChild(kv("result.error", result.error));
    body.appendChild(kv("error（顶层）", p.error));
  }

  function renderError(text) {
    clearAll();
    Object.keys(bodies).forEach(function (k) {
      bodies[k].appendChild(el("div", "xx-state xx-state--error", text));
    });
  }

  function updateSendState() {
    sendBtn.disabled = isPending || input.value.trim().length === 0;
  }

  function setPending(value) {
    isPending = value;
    input.readOnly = value;
    if (identitySelect) identitySelect.disabled = value;
    chips.forEach(function (c) { c.disabled = value; });
    updateSendState();
  }

  function ask(raw) {
    if (isPending) return;
    var query = String(raw == null ? "" : raw).trim();
    if (!query) return;
    setPending(true);
    status.textContent = "正在查询：" + query;
    input.value = "";
    clearAll();

    fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: query, identity_id: currentIdentityId, include_prompt: true })
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error("http error");
        return resp.json();
      })
      .then(function (p) {
        status.textContent = "最近查询：" + query;
        renderRecall(p);
        renderSql(p);
        renderGuard(p);
        renderResult(p);
      })
      .catch(function () {
        status.textContent = "查询失败（网络或接口异常）。";
        renderError("暂时无法回答，请稍后重试");
      })
      .then(function () { setPending(false); });
  }

  chips.forEach(function (chip) {
    chip.addEventListener("click", function () { ask(chip.getAttribute("data-query")); });
  });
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

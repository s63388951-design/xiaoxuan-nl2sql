/* 小玄问数 · 结果表头中文字段字典（真实字段字典优先，别名/模式兜底，中文保留，未知回退原文）
 * 不修改任何数据键、排序或查询结果；仅用于表格/单值结果的可视表头。
 */
(function () {
  "use strict";

  var API_LABELS = {};

  // 与 semantic_layer.json 字段卡片一致的精简展示名（脚本加载即可用，接口返回后以接口为准）。
  var CORE = {
    session_id: "会话编号",
    group_name: "集团",
    project_name: "项目名称",
    region: "地区",
    check_dimension: "质检维度",
    check_status: "质检状态",
    model_hit: "模型命中问题",
    human_confirmed: "人工复核确认",
    is_timely: "响应及时率",
    quality_score: "质检得分",
    check_month: "月份",
    owner_phone: "业主联系电话",
    project_level: "项目等级",
    managed_area_wan: "管理面积(万平方米)",
    manager: "项目负责人",
    total_score: "总分",
    service_score: "服务得分",
    dimension: "质检维度",
    score: "维度得分"
  };

  var ALIASES = {
    project: "项目名称",
    projectname: "项目名称",
    project_title: "项目名称",
    xiangmu: "项目名称",
    group: "集团",
    groupname: "集团",
    region_name: "地区",
    area: "地区",
    city: "地区",
    manager_name: "项目负责人",
    project_manager: "项目负责人",
    responsible_person: "项目负责人",
    month: "月份",
    date: "月份",
    check_date: "月份",
    session_count: "会话数",
    total_sessions: "会话数",
    session_total: "会话数",
    project_count: "项目数",
    total_projects: "项目数",
    timely_rate: "响应及时率",
    response_timeliness_rate: "响应及时率",
    response_timely_rate: "响应及时率",
    response_rate: "响应及时率",
    on_time_rate: "响应及时率",
    timely_rate_pct: "响应及时率",
    accuracy: "质检准确率",
    accuracy_rate: "质检准确率",
    quality_accuracy_rate: "质检准确率",
    false_positive_rate: "误报率",
    false_alarm_rate: "误报率",
    misreport_rate: "误报率",
    avg_quality_score: "平均质检得分",
    average_quality_score: "平均质检得分",
    avg_total_score: "平均总分",
    average_total_score: "平均总分",
    avg_service_score: "平均服务得分",
    average_service_score: "平均服务得分",
    avg_response_time: "平均响应时效",
    average_response_time: "平均响应时效",
    avg_score: "平均得分",
    average_score: "平均得分",
    total: "合计"
  };

  var DIM_KEYWORDS = {
    service_attitude: "服务态度",
    response_time: "响应时效",
    record_standard: "问题记录规范",
    fee_transparency: "费用透明",
    elevator: "电梯运行",
    escalator: "电梯运行",
    environment: "环境卫生",
    greening: "绿化养护",
    order_maintenance: "秩序维护",
    security: "秩序维护",
    facility: "设施维修",
    repair: "设施维修",
    parking: "停车管理",
    fire_safety: "消防管理",
    fire: "消防管理",
    community: "社区文化活动"
  };

  function normalizeKey(raw) {
    var s = String(raw == null ? "" : raw).trim().toLowerCase();
    // 去掉 表名. 前缀（如 inspections.project_name）
    s = s.replace(/^[a-z_][a-z0-9_]*\./, "");
    s = s.replace(/[\s\-]+/g, "_");
    s = s.replace(/[`"'()]/g, "");
    s = s.replace(/\*/g, "_star");
    return s;
  }

  function hasChinese(text) {
    return /[\u4e00-\u9fff]/.test(text);
  }

  function resolveLabel(raw) {
    var text = raw == null ? "" : String(raw);
    if (!text.trim()) return text;
    if (hasChinese(text)) return text; // 中文表头原样保留
    var key = normalizeKey(text);
    if (API_LABELS[key]) return API_LABELS[key];
    if (CORE[key]) return CORE[key];
    if (ALIASES[key]) return ALIASES[key];

    // 行数类聚合别名（COUNT(*) 在不同驱动下列名可能是 count_star() / count 等）
    if (key === "count" || key === "count_star" || key === "count_star_" || key === "cnt" ||
        key === "n" || key === "total_count" || key === "row_count" || /^count_/.test(key)) {
      return "数量";
    }

    // avg_/average_ 前缀：维度平均得分或平均 + 字段中文
    var m = key.match(/^(?:avg|average)_(.+)$/);
    if (m) {
      var rest = m[1];
      if (ALIASES["avg_" + rest]) return ALIASES["avg_" + rest];
      var base = rest.replace(/_(score|value|avg)$/, "");
      for (var dimKey in DIM_KEYWORDS) {
        if (Object.prototype.hasOwnProperty.call(DIM_KEYWORDS, dimKey) && base.indexOf(dimKey) >= 0) {
          return DIM_KEYWORDS[dimKey] + "平均得分";
        }
      }
      var restLabel = ALIASES[rest] || CORE[rest];
      if (restLabel) return "平均" + restLabel;
    }

    // 常见比率别名
    if (key.indexOf("rate") >= 0) {
      if (key.indexOf("timely") >= 0 || key.indexOf("on_time") >= 0) return "响应及时率";
      if (key.indexOf("accuracy") >= 0) return "质检准确率";
      if (key.indexOf("false_positive") >= 0 || key.indexOf("false_alarm") >= 0 || key.indexOf("misreport") >= 0) return "误报率";
    }

    return text; // 未知字段回退原文
  }

  function load() {
    if (typeof fetch !== "function") return Promise.resolve(API_LABELS);
    return fetch("/api/field-labels")
      .then(function (resp) {
        if (!resp.ok) throw new Error("http error");
        return resp.json();
      })
      .then(function (data) {
        if (data && data.labels && typeof data.labels === "object") {
          API_LABELS = data.labels;
        }
        return API_LABELS;
      })
      .catch(function () { return API_LABELS; });
  }

  window.XxFieldLabels = {
    resolveLabel: resolveLabel,
    normalizeKey: normalizeKey,
    load: load,
    getApiLabels: function () { return API_LABELS; }
  };

  load();
})();

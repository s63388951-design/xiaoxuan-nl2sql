# -*- coding: utf-8 -*-
"""小玄问数 v2 底表生成器（仅标准库 + 固定随机种子，结果可复现）。

用法：
    py data/generate_data.py              # 覆盖生成 data/ 下 4 份 CSV
    py data/generate_data.py --out <dir>  # 输出到指定目录（回归测试用它验证可复现）

组织结构（三级）：恒大物业集团（group_name）→ 6 个地区（region）→ 12 个项目（project_name，
每地区 2 个，负责人一人一项目）。

产出（UTF-8 带 BOM，Excel 可直接打开）：
    projects.csv          12 个项目 × 8 列
    monthly_scores.csv    12 × 12 = 144 行
    dimension_scores.csv  12 × 12 × 12 = 1728 行
    inspections.csv       12 × 12 × 12 × 3 = 5184 行会话明细

口径（与 chat_spec/SPEC-v2.md §3 一致，不得在下游改算）：
- 12 个物业维度，前 4 个为服务类维度。
- monthly_scores.total_score = round(12 维度均值, 2)；
  monthly_scores.service_score = round(4 个服务维度均值, 2)。
- projects.total_score / service_score = 该项目 12 个月对应均值的 round(...,2)。
- inspections 每个 (项目, 月份, 维度) 3 条会话：首条必定「已完成」且有非空 quality_score，
  其余状态从 已完成/已作废/待复检 中按权重抽取；quality_score 少量空值。
"""
from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

SEED = 20261216

GROUP_NAME = "恒大物业集团"

DIMENSIONS = [
    "服务态度",
    "响应时效",
    "问题记录规范",
    "费用透明",
    "电梯运行",
    "环境卫生",
    "绿化养护",
    "秩序维护",
    "设施维修",
    "停车管理",
    "消防管理",
    "社区文化活动",
]
SERVICE_DIMENSIONS = DIMENSIONS[:4]

MONTHS = ["2026-%02d" % m for m in range(1, 13)]

# (项目全称, 地区, 项目等级, 管理面积(万㎡), 负责人, 基准分)
# 6 地区 × 2 项目，负责人 12 人一人一项目。
PROJECTS = [
    ("惠州恒大悦龙台", "华南大区", "标杆项目", 45.0, "李娜", 88.0),
    ("佛山恒大滨江华府", "华南大区", "标杆项目", 50.0, "张伟", 85.5),
    ("上海恒大御景湾", "华东大区", "标杆项目", 60.0, "王强", 90.0),
    ("苏州恒大悦澜湾", "华东大区", "标准项目", 38.5, "赵敏", 79.5),
    ("长沙恒大御府", "华中大区", "标杆项目", 47.0, "陈磊", 84.0),
    ("郑州恒大绿洲", "华中大区", "标准项目", 36.0, "周婷", 81.0),
    ("天津恒大绿洲", "华北大区", "标杆项目", 52.0, "刘洋", 83.5),
    ("石家庄恒大御景半岛", "华北大区", "标准项目", 34.0, "孙悦", 78.5),
    ("成都恒大城", "西南大区", "标杆项目", 55.0, "黄磊", 86.5),
    ("重庆恒大御龙天峰", "西南大区", "标准项目", 41.0, "吴敏", 80.5),
    ("西安恒大御龙湾", "西北大区", "标杆项目", 43.0, "马超", 82.5),
    ("兰州恒大帝景", "西北大区", "标准项目", 30.0, "徐静", 77.5),
]

# 每个维度的系统性偏移（让维度之间有稳定的高低差，便于演示「维度对比」）。
DIM_OFFSET = {
    "服务态度": 1.2,
    "响应时效": -0.8,
    "问题记录规范": -1.6,
    "费用透明": -2.4,
    "电梯运行": 0.6,
    "环境卫生": 1.5,
    "绿化养护": 0.2,
    "秩序维护": -0.4,
    "设施维修": -1.1,
    "停车管理": -1.9,
    "消防管理": 1.8,
    "社区文化活动": -2.7,
}

# 会话状态权重：已完成为主，已作废 / 待复检少量。
STATUS_POOL = ["已完成"] * 88 + ["已作废"] * 7 + ["待复检"] * 5

PROJECTS_HEADER = [
    "group_name", "project_name", "region", "project_level",
    "managed_area_wan", "manager", "total_score", "service_score",
]
MONTHLY_HEADER = [
    "group_name", "project_name", "region", "check_month", "total_score", "service_score",
]
DIMENSION_HEADER = [
    "group_name", "project_name", "region", "check_month", "dimension", "score",
]
INSPECTION_HEADER = [
    "session_id", "group_name", "project_name", "region", "check_dimension", "model_hit",
    "human_confirmed", "is_timely", "quality_score", "check_month",
    "check_status", "owner_phone",
]


def _clamp(value: float, low: float = 55.0, high: float = 99.0) -> float:
    return min(high, max(low, value))


def build_rows():
    """生成 4 张表的行数据（顺序固定，保证同种子下逐字节一致）。"""
    rng = random.Random(SEED)

    dim_scores = {}       # (project, month) -> {dimension: score}
    monthly_rows = []     # [group, project, region, month, total, service]
    dimension_rows = []   # [group, project, region, month, dimension, score]
    project_agg = {}      # project -> ([totals], [services])

    for project, region, _level, _area, _manager, base in PROJECTS:
        slope = rng.uniform(-0.35, 0.45)
        totals, services = [], []
        for idx, month in enumerate(MONTHS):
            trend = slope * (idx - 5.5)
            row = {}
            for dim in DIMENSIONS:
                noise = rng.uniform(-1.8, 1.8)
                row[dim] = round(_clamp(base + DIM_OFFSET[dim] + trend + noise), 1)
            dim_scores[(project, month)] = row
            total = round(sum(row.values()) / len(DIMENSIONS), 2)
            service = round(sum(row[d] for d in SERVICE_DIMENSIONS) / len(SERVICE_DIMENSIONS), 2)
            totals.append(total)
            services.append(service)
            monthly_rows.append([GROUP_NAME, project, region, month, total, service])
            for dim in DIMENSIONS:
                dimension_rows.append([GROUP_NAME, project, region, month, dim, row[dim]])
        project_agg[project] = (totals, services)

    projects_rows = []
    for project, region, level, area, manager, _base in PROJECTS:
        totals, services = project_agg[project]
        total_score = round(sum(totals) / len(totals), 2)
        service_score = round(sum(services) / len(services), 2)
        projects_rows.append(
            [GROUP_NAME, project, region, level, "%.1f" % area, manager,
             total_score, service_score]
        )

    inspection_rows = []
    seq = 0
    for project, region, _level, _area, _manager, _base in PROJECTS:
        for month in MONTHS:
            for dim in DIMENSIONS:
                dim_score = dim_scores[(project, month)][dim]
                for k in range(3):
                    seq += 1
                    status = "已完成" if k == 0 else rng.choice(STATUS_POOL)
                    if k > 0 and rng.random() < 0.05:
                        quality = ""
                    else:
                        quality = str(int(_clamp(round(dim_score + rng.gauss(0, 3.5)), 55, 100)))
                    model_hit = 1 if rng.random() < 0.72 else 0
                    if model_hit:
                        human_confirmed = 1 if rng.random() < 0.82 else 0
                    else:
                        human_confirmed = 1 if rng.random() < 0.06 else 0
                    is_timely = 1 if rng.random() < 0.87 else 0
                    phone = "138****%04d" % (8000 + (seq % 800))
                    inspection_rows.append(
                        [
                            "XS%05d" % seq, GROUP_NAME, project, region, dim, model_hit,
                            human_confirmed, is_timely, quality, month, status, phone,
                        ]
                    )

    return projects_rows, monthly_rows, dimension_rows, inspection_rows


def _write_csv(path: Path, header, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def write_all(out_dir: Path) -> dict:
    out_dir = Path(out_dir)
    projects_rows, monthly_rows, dimension_rows, inspection_rows = build_rows()
    _write_csv(out_dir / "projects.csv", PROJECTS_HEADER, projects_rows)
    _write_csv(out_dir / "monthly_scores.csv", MONTHLY_HEADER, monthly_rows)
    _write_csv(out_dir / "dimension_scores.csv", DIMENSION_HEADER, dimension_rows)
    _write_csv(out_dir / "inspections.csv", INSPECTION_HEADER, inspection_rows)
    return {
        "projects": len(projects_rows),
        "monthly_scores": len(monthly_rows),
        "dimension_scores": len(dimension_rows),
        "inspections": len(inspection_rows),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="小玄问数 v2 底表生成器（固定种子可复现）")
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent),
                        help="输出目录，默认脚本所在目录")
    args = parser.parse_args(argv)
    counts = write_all(Path(args.out))
    print("已生成 4 份 CSV（UTF-8 BOM，seed={}）到 {}".format(SEED, args.out))
    for name, n in counts.items():
        print("  {}.csv: {} 行".format(name, n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

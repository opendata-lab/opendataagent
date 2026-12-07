from __future__ import annotations

import argparse
import json
from datetime import datetime
from typing import Any

from _skill_io import error_payload, load_json_input, print_json


def is_time_like(field: str, values: list[Any]) -> bool:
    lower = str(field or "").lower()
    if any(token in lower for token in ("dt", "date", "day", "time", "month", "hour")):
        return True
    if not values:
        return False
    matched = 0
    for value in values[:5]:
        text = str(value or "").strip()
        if not text:
            continue
        try:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
            matched += 1
        except ValueError:
            continue
    return matched >= max(1, min(3, len(values[:5])))


def is_numeric(value: Any) -> bool:
    if isinstance(value, (int, float)):
        return True
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def choose_chart(
    rows: list[dict[str, Any]],
    preferred_chart_type: str = "",
    category_field: str = "",
    value_field: str = "",
    value_fields: list[str] | None = None,
) -> tuple[str | None, str | None, list[str]]:
    if not rows:
        return None, None, []

    first_row = rows[0]
    fields = list(first_row.keys())
    numeric_fields = [field for field in fields if any(is_numeric(row.get(field)) for row in rows)]
    dimension_fields = [field for field in fields if field not in numeric_fields]

    time_field = next((field for field in dimension_fields if is_time_like(field, [row.get(field) for row in rows])), None)
    preferred = str(preferred_chart_type or "").strip().lower()
    preferred_category = str(category_field or "").strip()
    preferred_value = str(value_field or "").strip()

    if preferred_category and preferred_category in dimension_fields:
        dimension_fields = [preferred_category] + [field for field in dimension_fields if field != preferred_category]
    if preferred_value and preferred_value in numeric_fields:
        numeric_fields = [preferred_value] + [field for field in numeric_fields if field != preferred_value]
    if value_fields:
        unknown = [field for field in value_fields if field not in numeric_fields]
        if unknown:
            raise ValueError(f"--value-fields 中的字段不存在或不是数值列：{', '.join(unknown)}；可用数值列：{', '.join(numeric_fields)}")
        if preferred == "scatter":
            # 散点图 x 轴也是数值列，保留在最前。
            x_numeric = next((field for field in numeric_fields if field not in value_fields), None)
            numeric_fields = ([x_numeric] if x_numeric else []) + list(value_fields)
        else:
            numeric_fields = list(value_fields)

    if preferred == "line":
        x_field = time_field or (dimension_fields[0] if dimension_fields else None)
        if x_field and numeric_fields:
            return "line", x_field, numeric_fields
        return None, None, []

    if preferred == "bar":
        if dimension_fields and numeric_fields:
            return "bar", dimension_fields[0], numeric_fields
        return None, None, []

    if preferred == "pie":
        if dimension_fields and numeric_fields and 2 <= len(rows) <= 8:
            return "pie", dimension_fields[0], numeric_fields[:1]
        return None, None, []

    if preferred == "area":
        x_field = time_field or (dimension_fields[0] if dimension_fields else None)
        if x_field and numeric_fields:
            return "area", x_field, numeric_fields
        return None, None, []

    if preferred == "scatter":
        # 散点图需要两个数值轴：x 为数值字段，y 为其余数值字段。
        if len(numeric_fields) >= 2:
            return "scatter", numeric_fields[0], numeric_fields[1:]
        return None, None, []

    if preferred == "combo":
        # 组合双轴：首个数值走柱状/左轴，其余走折线/右轴。
        if dimension_fields and len(numeric_fields) >= 2:
            x_field = time_field or dimension_fields[0]
            return "combo", x_field, numeric_fields
        return None, None, []

    if preferred == "radar":
        # 雷达图：每行作为一个指标轴，至少 3 个指标轴才有意义。
        if dimension_fields and numeric_fields and len(rows) >= 3:
            return "radar", dimension_fields[0], numeric_fields
        return None, None, []

    if preferred == "funnel":
        if dimension_fields and numeric_fields:
            return "funnel", dimension_fields[0], numeric_fields[:1]
        return None, None, []

    if preferred == "gauge":
        # 单 KPI：x_field 可选，仅取首行首个数值。
        if numeric_fields:
            return "gauge", (dimension_fields[0] if dimension_fields else None), numeric_fields[:1]
        return None, None, []

    if preferred == "table":
        return "table", None, []

    if time_field and numeric_fields:
        return "line", time_field, numeric_fields

    if dimension_fields and numeric_fields:
        return "bar", dimension_fields[0], numeric_fields

    return None, None, []


MAX_SERIES = 12
PIVOT_CHART_TYPES = ("line", "bar", "area")


def parse_field_list(raw: str) -> list[str]:
    fields: list[str] = []
    for item in str(raw or "").split(","):
        field = item.strip()
        if field and field not in fields:
            fields.append(field)
    return fields


def pivot_rows(
    rows: list[dict[str, Any]],
    chart_type: str,
    series_field: str,
    category_field: str = "",
    value_field: str = "",
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Turn a long table (x, series, value) into one row per x with a column per series value."""
    if chart_type not in PIVOT_CHART_TYPES:
        raise ValueError(f"--series-field 只支持 {'/'.join(PIVOT_CHART_TYPES)}，当前为 {chart_type or '未指定'}；请显式传 --chart-type")
    fields = list(rows[0].keys())
    if series_field not in fields:
        raise ValueError(f"--series-field 字段不存在：{series_field}；可用字段：{', '.join(fields)}")
    if category_field and (category_field not in fields or category_field == series_field):
        raise ValueError(f"--x-field 必须是除 --series-field 以外的字段：{category_field}")
    others = [f for f in fields if f not in (series_field, category_field)]
    numeric_fields = [f for f in others if any(is_numeric(row.get(f)) for row in rows)]
    dimension_fields = [f for f in others if f not in numeric_fields]
    if category_field:
        x_field = category_field
    else:
        x_field = next((f for f in dimension_fields if is_time_like(f, [row.get(f) for row in rows])), None) or (
            dimension_fields[0] if dimension_fields else None
        )
    if not x_field:
        raise ValueError("--series-field 需要另一个维度列作为 x 轴")
    if value_field:
        if value_field not in numeric_fields:
            raise ValueError(f"--value-field 不存在或不是数值列：{value_field}")
    elif len(numeric_fields) == 1:
        value_field = numeric_fields[0]
    else:
        raise ValueError(f"--series-field 只能透视一个数值列，请用 --value-field 指定：{', '.join(numeric_fields) or '无数值列'}")

    series_names: list[str] = []
    by_x: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get(series_field) if row.get(series_field) is not None else "")
        if name not in series_names:
            series_names.append(name)
        x_value = row.get(x_field)
        key = json.dumps(x_value, ensure_ascii=False, default=str)
        target = by_x.setdefault(key, {x_field: x_value})
        if name in target:
            raise ValueError(f"{x_field}={x_value}、{series_field}={name} 出现多行，请先在查询中按这两列聚合")
        target[name] = row.get(value_field)
    if len(series_names) > MAX_SERIES:
        raise ValueError(
            f"{series_field} 有 {len(series_names)} 个取值，超过 {MAX_SERIES} 个系列上限；请先筛选或合并为“其他”，或改用表格"
        )
    if x_field in series_names:
        raise ValueError(f"{series_field} 的取值与 x 轴字段同名：{x_field}")
    dataset = [{x_field: item[x_field], **{name: item.get(name) for name in series_names}} for item in by_x.values()]
    return x_field, series_names, dataset


def resolve_columns(payload: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    columns = payload.get("columns")
    if isinstance(columns, list) and columns:
        return [str(column) for column in columns if str(column).strip()]
    first_row = rows[0] if rows else {}
    if isinstance(first_row, dict):
        return [str(field) for field in first_row.keys()]
    return []


def input_result_is_incomplete(payload: dict[str, Any]) -> bool:
    if not isinstance(payload, dict):
        return False
    error_code = str(payload.get("error_code") or "").strip()
    return bool(payload.get("has_more")) or bool(payload.get("truncated_by_size")) or error_code == "result_truncated"


def base_chart_payload(chart_type: str, title: str, description: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "kind": "chart_spec",
        "version": 1,
        "chart_type": chart_type,
        "title": title,
        "description": description,
        "dataset": rows,
        "error": None,
    }


def main():
    parser = argparse.ArgumentParser(description="Build a chart spec from SQL execution JSON")
    parser.add_argument("--input", default="")
    parser.add_argument("--input-file", default="")
    parser.add_argument("--chart-type", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--data", default="")
    parser.add_argument("--category-field", "--x-field", dest="category_field", default="")
    parser.add_argument("--value-field", "--y-field", dest="value_field", default="")
    parser.add_argument("--value-fields", dest="value_fields", default="")
    parser.add_argument("--series-field", dest="series_field", default="")
    parser.add_argument("--stack", dest="stack", action="store_true")
    args = parser.parse_args()

    try:
        raw_input = str(args.input or "").strip()
        input_file = str(args.input_file or "").strip() or None
        payload: dict[str, Any] = {}
        if raw_input or input_file:
            loaded_payload = load_json_input(raw=raw_input, file_path=input_file)
            # SKILL.md 约定 --input 可以是行数组，也可以是含 rows 的对象。
            payload = loaded_payload if isinstance(loaded_payload, dict) else {"rows": loaded_payload}
        rows = payload.get("rows") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raw_data = str(args.data or "").strip()
            if raw_data:
                rows = load_json_input(raw=raw_data)
            if not isinstance(rows, list):
                raise ValueError("输入中缺少 rows")

        normalized_rows = [dict(row) for row in rows if isinstance(row, dict)]
        if not normalized_rows:
            raise ValueError("rows 不能为空")

        preferred_chart_type = str(args.chart_type or "").strip().lower()
        title = str(args.title or "").strip() or payload.get("summary") or "查询结果图表"
        if input_result_is_incomplete(payload):
            print_json(
                error_payload(
                    "chart_spec",
                    "SQL 结果已被截断或命中行数上限，不能用不完整数据生成图表。请先缩小查询范围、按时间或类别聚合，或使用导出结果离线处理。",
                    version=1,
                    chart_type="",
                    title=title,
                    description="未生成图表。",
                    dataset=[],
                    series=[],
                )
            )
            return

        series_field = str(args.series_field or "").strip()
        if series_field:
            x_field, series_fields, normalized_rows = pivot_rows(
                normalized_rows,
                preferred_chart_type,
                series_field,
                category_field=str(args.category_field or "").strip(),
                value_field=str(args.value_field or "").strip(),
            )
            chart_type = preferred_chart_type
        else:
            chart_type, x_field, series_fields = choose_chart(
                normalized_rows,
                preferred_chart_type=preferred_chart_type,
                category_field=str(args.category_field or "").strip(),
                value_field=str(args.value_field or "").strip(),
                value_fields=parse_field_list(args.value_fields),
            )
        if len(series_fields) > MAX_SERIES:
            raise ValueError(
                f"共有 {len(series_fields)} 个数值列可作为系列，超过 {MAX_SERIES} 个上限；"
                "请用 --value-fields 选择要画的列、先在查询中聚合，或改用表格"
            )

        if chart_type == "table" or preferred_chart_type == "table":
            columns = resolve_columns(payload, normalized_rows)
            if not columns:
                raise ValueError("table 类型必须提供 columns")
            chart_payload = base_chart_payload(
                "table",
                title,
                str(payload.get("summary") or "结果以表格展示"),
                normalized_rows,
            )
            chart_payload["columns"] = columns
            print_json(chart_payload)
            return

        # gauge 允许空 x_field（单 KPI 取首行），其余轴类图表必须有 x_field。
        if not chart_type or not series_fields or (chart_type != "gauge" and not x_field):
            print_json(
                error_payload(
                    "chart_spec",
                    "结果更适合以表格展示，请直接保留 sql_execution，不要生成 chart_spec。",
                    version=1,
                    chart_type="",
                    title=title,
                    description="未生成图表。",
                    dataset=[],
                    series=[],
                )
            )
            return

        def series_type_for(index: int) -> str:
            if chart_type == "combo":
                return "bar" if index == 0 else "line"
            if chart_type == "area":
                return "line"
            if chart_type == "scatter":
                return "scatter"
            return chart_type

        series = []
        for index, field in enumerate(series_fields):
            item = {"name": field, "field": field, "type": series_type_for(index)}
            if chart_type == "combo":
                item["axis"] = "left" if index == 0 else "right"
            series.append(item)

        chart_payload = base_chart_payload(
            chart_type,
            title,
            f"基于 {x_field} 绘制 {chart_type} 图" if x_field else f"绘制 {chart_type} 图",
            normalized_rows,
        )
        if x_field:
            chart_payload["x_field"] = x_field
        chart_payload["series"] = series
        if bool(args.stack) and chart_type in ("bar", "area", "line"):
            chart_payload["stack"] = True
        if chart_type == "pie":
            chart_payload["donut"] = False
        if chart_type in ("line", "area"):
            chart_payload["area"] = chart_type == "area"
        if chart_type == "bar":
            chart_payload["orientation"] = "vertical"
        print_json(chart_payload)
    except Exception as exc:
        print_json(error_payload("chart_spec", str(exc), version=1, chart_type="", dataset=[], series=[]))


if __name__ == "__main__":
    main()

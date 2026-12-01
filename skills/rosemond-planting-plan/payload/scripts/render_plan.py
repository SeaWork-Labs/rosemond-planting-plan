#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
render_plan.py — 把 build_plan.py 生成的 plan.json 渲染为 Markdown + HTML 两份交付物。

用法：
    python3 render_plan.py --plan plan.json --out-dir ./out [--name 大麦种植方案]
                           [--template ../assets/plan_template.html]

输出：
    <out-dir>/<name>.md
    <out-dir>/<name>.html
"""

import argparse
import html
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATE = os.path.join(HERE, "..", "assets", "plan_template.html")

NU_KEYS = [("N", "氮 N"), ("P2O5", "磷 P₂O₅"), ("K2O", "钾 K₂O")]


# ---------------------------------------------------------------- 小工具

def esc(s):
    return html.escape(str(s if s is not None else ""), quote=False)


def inline(s):
    """转义后把 **加粗** 还原为 <strong>，用于 HTML 输出。"""
    s = esc(s)
    out, flag = [], True
    for part in s.split("**"):
        out.append(f"<strong>{part}</strong>" if not flag else part)
        flag = not flag
    return "".join(out)


def bullets(items, cls=""):
    if not items:
        return ""
    lis = "".join(f"<li>{inline(i)}</li>" for i in items if i)
    return f'<ul class="{cls}">{lis}</ul>' if cls else f"<ul>{lis}</ul>"


def kv(pairs):
    cells = "".join(f'<div><div class="k">{esc(k)}</div><div class="v">{inline(v)}</div></div>'
                    for k, v in pairs if v not in (None, "", []))
    return f'<div class="kv">{cells}</div>' if cells else ""


def rng(v, unit=""):
    if isinstance(v, (list, tuple)):
        if len(v) == 1:
            return f"{v[0]}{unit}"
        return f"{v[0]}–{v[1]}{unit}"
    return f"{v}{unit}" if v not in (None, "") else "—"


# ---------------------------------------------------------------- HTML 分块

def h_input(plan):
    cells = []
    for it in plan.get("input_display", []):
        hint = f'<div class="h">{inline(it.get("hint", ""))}</div>' if it.get("hint") else ""
        cells.append(
            f'<div class="iitem"><div class="k">{esc(it["label"])}</div>'
            f'<div class="v">{esc(it["value"])}</div>{hint}</div>'
        )
    return "".join(cells)


def h_region(plan):
    r = plan.get("region", {})
    pairs = [
        ("农业气候区", r.get("zone_label")),
        ("≥10℃ 有效积温", rng(r.get("gdd10"), " ℃") if r.get("gdd10") else ""),
        ("无霜期", rng(r.get("frost_free_days"), " 天") if r.get("frost_free_days") else ""),
        ("熟制", r.get("cropping")),
        ("雨季 / 降水特点", r.get("rainy_season")),
        ("通用茬口窗口", r.get("window_key")),
    ]
    out = kv(pairs)
    risks = r.get("main_risks") or []
    if risks:
        out += ('<h3 class="sec">本地区主要气象风险</h3>'
                + '<div class="alert a-warn"><div class="t">'
                + "、".join(esc(x) for x in risks)
                + "</div><div>上述风险的具体防御动作已写入下方对应生育阶段的「注意事项」，"
                  "请结合当年天气预报与当地农技推广站预警执行。</div></div>")
    if r.get("window_note"):
        out += f'<h3 class="sec">茬口说明</h3><div class="foot">{inline(r["window_note"])}</div>'
    if r.get("notes"):
        out += ('<h3 class="sec">地区校准提示</h3>' + bullets(r["notes"], "plain"))
    return out


def h_overview(plan):
    c, b, rg = plan.get("crop", {}), plan.get("basis", {}), plan.get("region", {})
    t = c.get("temperature", {}) or {}
    pairs = [
        ("作物", c.get("name")),
        ("科属 / 类别", f"{c.get('family') or '—'} · {c.get('category') or '—'}"),
        ("全生育期", rng([c.get("cycle_days", {}).get("min"), c.get("cycle_days", {}).get("max")], " 天")),
        ("发芽适温", rng(t.get("germination_c"), " ℃")),
        ("生长适温", rng(t.get("optimum_c"), " ℃")),
        (b.get("label", "基准日"), b.get("date_cn")),
        ("预计采收", plan.get("harvest", {}).get("date_range")),
        ("种植密度", rng((c.get("density") or {}).get("value"), f" {(c.get('density') or {}).get('unit', '')}")),
        ("播种/定植深度", rng(c.get("sowing_depth_cm"), " cm") if c.get("sowing_depth_cm") else ""),
    ]
    out = kv(pairs)
    if (c.get("cycle_days") or {}).get("note"):
        out += f'<h3 class="sec">生育期说明</h3><div class="foot">{inline(c["cycle_days"]["note"])}</div>'
    if t.get("note"):
        out += f'<h3 class="sec">温度特性</h3><div class="foot">{inline(t["note"])}</div>'
    if b.get("from"):
        out += (f'<h3 class="sec">基准日来源</h3><div class="foot">{inline(b["from"])}'
                f'；通用窗口：{esc(rg.get("window_key", ""))}</div>')
    if b.get("facility_season"):
        alts = b.get("facility_alternatives") or []
        if alts:
            rows = "".join(
                f"<li><strong>{esc(a['name'])}</strong>：{esc(a.get('start', ''))} 定植 → "
                f"{esc(a.get('harvest', ''))} 采收"
                + (f"　{inline(a['note'])}" if a.get("note") else "") + "</li>"
                for a in alts)
            out += ('<h3 class="sec">同城口其他可选茬口</h3><ul class="plain">' + rows + "</ul>")
    if b.get("long_season_note"):
        out += ('<div class="alert a-info"><div class="t">长季节栽培提示</div>'
                f'<div>{inline(b["long_season_note"])}</div></div>')
    return out


def h_fert(plan):
    f = plan.get("fertilizer", {})
    per, tot = f.get("per_mu_pure", {}), f.get("total_pure", {})
    mu = f.get("mu", 1.0)
    out = ""
    if per:
        cell = 'style="padding:7px 10px;border-bottom:1px solid var(--line)"'
        head = 'style="text-align:left;padding:7px 10px;background:var(--green-50);border-bottom:1px solid var(--line)"'
        body = "".join(
            f"<tr><td {cell}>{label}</td>"
            f"<td {cell}>{rng(per[k])} kg</td>"
            f"<td {cell}>{rng(tot.get(k))} kg</td></tr>"
            for k, label in NU_KEYS if k in per)
        out += (
            f'<div class="foot" style="margin-bottom:8px">按 <strong>{mu} 亩</strong> 估算；'
            f'目标产量 <strong>{rng((f.get("target_yield") or {}).get("value"))} '
            f'{(f.get("target_yield") or {}).get("unit", "")}</strong>'
            f'（「每亩」为折纯量，「全田合计」为该面积下的总量）</div>'
            '<table style="width:100%;border-collapse:collapse;font-size:14px">'
            f"<thead><tr><th {head}>养分</th><th {head}>每亩（折纯）</th>"
            f"<th {head}>全田合计</th></tr></thead><tbody>{body}</tbody></table>"
        )
    if f.get("schedule"):
        out += f'<h3 class="sec">施肥运筹</h3><div class="foot">{inline(f["schedule"])}</div>'
    extra = []
    sr = f.get("seed_rate_per_mu") or {}
    if f.get("seed_total"):
        extra.append(f'用种量：{rng(sr.get("value"))} {sr.get("unit", "kg/亩")} × {mu} 亩 '
                     f'＝ <strong>{rng(f["seed_total"])} kg</strong>')
        if sr.get("note"):
            extra.append(sr["note"])
    if f.get("plants_total"):
        dc = f.get("density_per_mu") or {}
        extra.append(f'用苗/株数：{rng(dc.get("value"))} {dc.get("unit", "株/亩")} × {mu} 亩 '
                     f'＝ <strong>{rng(f["plants_total"])} 株</strong>')
    if extra:
        out += ('<h3 class="sec">用种 / 用苗</h3>' + bullets([e for e in extra if e], "plain"))
    if f.get("note"):
        out += f'<h3 class="sec">施肥要点</h3><div class="foot">{inline(f["note"])}</div>'
    if not out:
        out = '<div class="foot">该作物在内置数据表中暂无可引用的施肥参数，请咨询当地农技推广站。</div>'
    return out


def h_rotation(plan):
    r = plan.get("rotation", {})
    if not r:
        return ""
    lvl = r.get("level", "info")
    cls = {"danger": "a-danger", "warn": "a-warn", "ok": "a-ok"}.get(lvl, "a-info")
    body = f'<div class="t">{inline(r.get("message", ""))}</div>'
    if r.get("suggestions"):
        body += bullets(r["suggestions"])
    return (f'<div class="card"><h2>轮作 / 重茬风险提示</h2>'
            f'<div class="alert {cls}">{body}</div></div>')


def h_stages(plan):
    parts = []
    for s in plan.get("stages", []):
        blocks = ""
        for key, title, cls in (("tasks", "要做的农事", ""),
                                ("water_fert", "水肥管理", ""),
                                ("pests", "重点预防病虫", ""),
                                ("notes", "注意事项", "blkWarn")):
            items = s.get(key) or []
            if not items:
                continue
            blocks += (f'<div class="blk {cls}"><div class="bt">{title}</div>'
                       f'<div class="bc">{bullets(items)}</div></div>')
        parts.append(
            f'<div class="stage"><div class="dot"><span>{s.get("index", "")}</span></div>'
            f'<div class="head"><span class="name">{inline(s.get("name", ""))}</span>'
            f'<span class="date">{esc(s.get("date_range", ""))}</span>'
            f'<span class="dur">共 {s.get("span_days", 0)} 天</span></div>'
            f'<div class="blocks">{blocks}</div></div>'
        )
    return "".join(parts) if parts else '<div class="foot">暂无阶段数据</div>'


def h_adjustments(plan):
    out = []
    for a in plan.get("adjustments", []):
        if not a.get("items"):
            continue
        out.append(f'<div class="adj"><div class="g">{inline(a["group"])}</div>'
                   f'{bullets(a["items"])}</div>')
    return "".join(out) if out else '<div class="foot">无额外调整建议</div>'


def h_uncertainties(plan):
    us = plan.get("uncertainties", [])
    if not us:
        return ""
    return ('<div class="card"><h2>待核实 / 需现场确认的事项</h2>'
            '<div class="alert a-warn"><div class="t">以下条目缺少可靠的地区级数据支撑，'
            '或依赖现场判断</div>' + bullets(us) + '</div></div>')


def h_sources(plan):
    out = ""
    srcs = plan.get("sources", [])
    if srcs:
        out += ('<h3 class="sec">资料来源</h3>'
                + "".join(f'<div class="src">{inline(s)}</div>' for s in srcs))
    wf = plan.get("web_findings") or []
    if wf:
        out += ('<h3 class="sec">联网检索结果（已用于地区校准）</h3>'
                + bullets([f'{w.get("item", "")}：{w.get("value", "")}　—　{w.get("source", "")}'
                           for w in wf]))
    ds = plan.get("disclaimer", [])
    if ds:
        out += ('<h3 class="sec">重要提示</h3>' + bullets(ds, "plain"))
    return out or '<div class="foot">—</div>'


# ---------------------------------------------------------------- Markdown

def m_input(plan):
    lines = ["| 项目 | 您填写的信息 | 说明 |", "| --- | --- | --- |"]
    for it in plan.get("input_display", []):
        lines.append(f'| {it["label"]} | {it["value"]} | {it.get("hint", "")} |')
    return "\n".join(lines)


def m_region(plan):
    r = plan.get("region", {})
    lines = [f'- **农业气候区**：{r.get("zone_label", "—")}',
             f'- **≥10℃ 有效积温**：{rng(r.get("gdd10"), " ℃")}',
             f'- **无霜期**：{rng(r.get("frost_free_days"), " 天")}',
             f'- **熟制**：{r.get("cropping", "—")}',
             f'- **雨季 / 降水特点**：{r.get("rainy_season", "—")}',
             f'- **主要气象风险**：{"、".join(r.get("main_risks") or []) or "—"}']
    if r.get("window_note"):
        lines.append(f'- **茬口说明**：{r["window_note"]}')
    for n in r.get("notes", []):
        lines.append(f'- {n}')
    return "\n".join(lines)


def m_overview(plan):
    c, b = plan.get("crop", {}), plan.get("basis", {})
    t = c.get("temperature", {}) or {}
    lines = [
        f'- **作物**：{c.get("name")}（{c.get("family")} · {c.get("category")}）',
        f'- **全生育期**：{rng([c.get("cycle_days", {}).get("min"), c.get("cycle_days", {}).get("max")], " 天")}',
        f'- **发芽适温 / 生长适温**：{rng(t.get("germination_c"), " ℃")} / {rng(t.get("optimum_c"), " ℃")}',
        f'- **{b.get("label", "基准日")}**：{b.get("date_cn")}（来源：{b.get("from", "—")}）',
        f'- **预计采收**：{plan.get("harvest", {}).get("date_range")}',
    ]
    dc = c.get("density") or {}
    if dc:
        lines.append(f'- **种植密度**：{rng(dc.get("value"))} {dc.get("unit", "")}')
    if c.get("sowing_depth_cm"):
        lines.append(f'- **播种/定植深度**：{rng(c["sowing_depth_cm"])} cm')
    if (c.get("cycle_days") or {}).get("note"):
        lines.append(f'- **生育期说明**：{c["cycle_days"]["note"]}')
    if t.get("note"):
        lines.append(f'- **温度特性**：{t["note"]}')
    if b.get("facility_season"):
        lines.append(f'- **设施茬口**：{b["facility_season"]}')
        for a in b.get("facility_alternatives") or []:
            lines.append(f'  - 其他可选茬口「{a["name"]}」：{a.get("start", "")} 定植 → {a.get("harvest", "")} 采收')
    if b.get("long_season_note"):
        lines.append(f'- ⚠ **长季节栽培提示**：{b["long_season_note"]}')
    return "\n".join(lines)


def m_fert(plan):
    f = plan.get("fertilizer", {})
    per, tot, mu = f.get("per_mu_pure", {}), f.get("total_pure", {}), f.get("mu", 1.0)
    lines = []
    if per:
        lines.append(f'按 **{mu} 亩** 估算，目标产量 **{rng((f.get("target_yield") or {}).get("value"))} '
                     f'{(f.get("target_yield") or {}).get("unit", "")}**\n')
        lines.append("| 养分 | 每亩（折纯） | 全田合计 |")
        lines.append("| --- | --- | --- |")
        for k, label in NU_KEYS:
            if k in per:
                lines.append(f"| {label} | {rng(per[k])} kg | {rng(tot.get(k))} kg |")
    if f.get("schedule"):
        lines.append(f'\n**施肥运筹**：{f["schedule"]}')
    if f.get("seed_total"):
        sr = f.get("seed_rate_per_mu") or {}
        lines.append(f'\n**用种量**：{rng(sr.get("value"))} {sr.get("unit", "kg/亩")} × {mu} 亩 ＝ '
                     f'**{rng(f["seed_total"])} kg**')
        if sr.get("note"):
            lines.append(f'　　{sr["note"]}')
    if f.get("plants_total"):
        dc = f.get("density_per_mu") or {}
        lines.append(f'\n**用苗/株数**：{rng(dc.get("value"))} {dc.get("unit", "株/亩")} × {mu} 亩 ＝ '
                     f'**{rng(f["plants_total"])} 株**')
    if f.get("note"):
        lines.append(f'\n**施肥要点**：{f["note"]}')
    return "\n".join(lines) if lines else "该作物暂无可引用的施肥参数，请咨询当地农技推广站。"


def m_stages(plan):
    out = []
    for s in plan.get("stages", []):
        out.append(f'\n### {s.get("index")}. {s.get("name")}　`{s.get("date_range")}`　（共 {s.get("span_days")} 天）\n')
        for key, title in (("tasks", "**要做的农事**"),
                           ("water_fert", "**水肥管理**"),
                           ("pests", "**重点预防病虫**"),
                           ("notes", "**注意事项**")):
            items = s.get(key) or []
            if not items:
                continue
            out.append(f"{title}\n")
            for i in items:
                out.append(f"- {i}")
            out.append("")
    return "\n".join(out)


def m_adjustments(plan):
    out = []
    for a in plan.get("adjustments", []):
        if not a.get("items"):
            continue
        out.append(f'**{a["group"]}**\n')
        for i in a["items"]:
            out.append(f"- {i}")
        out.append("")
    return "\n".join(out) if out else "无额外调整建议。"


# ---------------------------------------------------------------- 渲染

def render_html(plan, template_path):
    c, b, r = plan.get("crop", {}), plan.get("basis", {}), plan.get("region", {})
    title = f'{c.get("name", "作物")}种植方案 · {r.get("province", "")}{r.get("city", "")}'
    sub = (f'{r.get("zone_label", "")}　|　{b.get("label", "")}基准日 {b.get("date_cn", "")}'
           f'　|　预计采收 {plan.get("harvest", {}).get("date_range", "")}')
    pills = [
        f'生成时间 {plan.get("generated_at", "")}',
        f'数据来源：{plan.get("data_source", "")}',
        f'{r.get("cropping", "")}',
        f'全生育期 {rng([c.get("cycle_days", {}).get("min"), c.get("cycle_days", {}).get("max")], " 天")}',
    ]
    if b.get("facility_season"):
        pills.append(f'设施茬口 {b["facility_season"]}')

    with open(template_path, "r", encoding="utf-8") as f:
        tpl = f.read()

    mapping = {
        "{{TITLE}}": esc(title),
        "{{SUBTITLE}}": esc(sub),
        "{{META_PILLS}}": "".join(f'<span class="pill">{esc(p)}</span>' for p in pills),
        "{{INPUT_CARDS}}": h_input(plan),
        "{{REGION_BLOCK}}": h_region(plan),
        "{{OVERVIEW_BLOCK}}": h_overview(plan),
        "{{FERT_BLOCK}}": h_fert(plan),
        "{{ROTATION_BLOCK}}": h_rotation(plan),
        "{{STAGES_HTML}}": h_stages(plan),
        "{{ADJUSTMENTS_HTML}}": h_adjustments(plan),
        "{{UNCERTAINTIES_BLOCK}}": h_uncertainties(plan),
        "{{SOURCES_HTML}}": h_sources(plan),
    }
    for k, v in mapping.items():
        tpl = tpl.replace(k, v)
    return tpl


def render_md(plan):
    c, r, b = plan.get("crop", {}), plan.get("region", {}), plan.get("basis", {})
    rot = plan.get("rotation", {})
    L = []
    A = L.append

    A(f'# {c.get("name", "作物")}种植方案 · {r.get("province", "")}{r.get("city", "")}\n')
    A(f'> {r.get("zone_label", "")}　|　{b.get("label", "")}基准日 **{b.get("date_cn", "")}**'
      f'　|　预计采收 **{plan.get("harvest", {}).get("date_range", "")}**\n')
    A(f'> 生成时间：{plan.get("generated_at", "")}　|　数据来源：{plan.get("data_source", "")}\n')
    A("---\n")

    A("## 一、您填写的信息\n")
    A(m_input(plan) + "\n")

    A("\n## 二、地区适配与茬口\n")
    A(m_region(plan) + "\n")

    A("\n## 三、作物与生育期概览\n")
    A(m_overview(plan) + "\n")

    A("\n## 四、用肥与用种量估算\n")
    A(m_fert(plan) + "\n")

    if rot:
        A("\n## 五、轮作 / 重茬风险提示\n")
        A(f'**{rot.get("message", "")}**\n')
        for s in rot.get("suggestions", []):
            A(f"- {s}")
        A("")

    A("\n## 六、分阶段种植方案（按时间顺序）\n")
    A(m_stages(plan))

    A("\n## 七、针对您情况的专项建议\n")
    A(m_adjustments(plan) + "\n")

    if plan.get("uncertainties"):
        A("\n## 八、待核实 / 需现场确认的事项\n")
        for u in plan["uncertainties"]:
            A(f"- {u}")
        A("")

    A("\n## 数据来源与免责说明\n")
    if plan.get("sources"):
        A("**资料来源**\n")
        for s in plan["sources"]:
            A(f"- {s}")
        A("")
    for d in plan.get("disclaimer", []):
        A(f"- {d}")
    A("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="把 plan.json 渲染为 Markdown + HTML")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--name", default=None, help="输出文件名（不含扩展名）")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE)
    args = ap.parse_args()

    with open(args.plan, "r", encoding="utf-8") as f:
        plan = json.load(f)
    if not plan.get("ok"):
        raise SystemExit("plan.json 未生成成功（ok=false），请先完成联网检索补正")

    os.makedirs(args.out_dir, exist_ok=True)
    name = args.name or f'{plan["crop"]["name"]}种植方案-{plan["region"]["province"]}{plan["region"]["city"] or ""}'

    md_path = os.path.join(args.out_dir, name + ".md")
    html_path = os.path.join(args.out_dir, name + ".html")

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_md(plan))
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(render_html(plan, args.template))

    print(json.dumps({"markdown": os.path.abspath(md_path),
                      "html": os.path.abspath(html_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

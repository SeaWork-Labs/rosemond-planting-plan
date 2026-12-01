#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_plan.py — 种植方案结构化生成器

用途：把农户填写的 10 项信息（5 必填 + 5 选填）与内置权威作物日历合成一份
      结构化的 plan.json（分阶段、带具体日期区间）。

这是「内置权威数据表」通道。作物不在内置表中，或需要地区校准时，
由 SKILL.md 主流程先走 WebSearch 检索，再把检索结果回写进本脚本的输入。

用法：
    python3 build_plan.py --input answers.json --out plan.json
    python3 build_plan.py --input answers.json --out plan.json --references-dir ../references

输入 answers.json 字段（province/city/site/area/crop/purpose 必填，其余可缺省）：
    {
      "province": "江苏省", "city": "南京市",
      "site":     "露天大田",          # 露天大田|普通大棚|温室大棚|庭院 / 小块菜地|花盆 / 阳台
      "area":     "半亩～2 亩",        # 小于半亩|半亩～2 亩|2 亩～10 亩|10 亩以上
      "crop":     "大麦",
      "purpose":  "自家吃",            # 自家吃|采摘园（游客来摘）|卖市场 / 批发商|育苗卖苗|绿化 / 生态
      "soil":     "土发黑疏松（好地）", # 5 选 1 或 未知
      "water":    "有水井 / 自来水，方便随时浇",
      "prev_crop":"水稻",
      "facility": ["有防虫网"],        # 仅大棚场景
      "labor":    "人工充足，精细管理",
      "start_date": "2026-10-25",      # 可选：强制指定播种/定植日 (YYYY-MM-DD)
      "web_findings": [                # 可选：联网检索到的地区校准结果
          {"item": "播期", "value": "...", "source": "XX 省农业农村厅 《...》", "url": "https://..."}
      ]
    }

输出 plan.json 供 render_plan.py 渲染为 Markdown / HTML。
"""

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REF_DIR = os.path.join(HERE, "..", "references")

# ---------------------------------------------------------------- 常量表

AREA_MU = {
    "小于半亩": 0.3,
    "半亩～2 亩": 1.2,
    "2 亩～10 亩": 6.0,
    "10 亩～50 亩": 30.0,
    "50 亩～200 亩": 100.0,
    "200 亩以上": 300.0,
    # 兼容旧档位「10 亩以上」：仍保留映射，避免历史 answers.json 报错
    "10 亩以上": 30.0,
}


def resolve_area_mu(area_value):
    """把面积字段解析为亩数。

    支持两种形态：
    1. 档位字符串（如「半亩～2 亩」「50 亩～200 亩」）→ 查 AREA_MU；
    2. 数字（如 100、100.5，或字符串 "100"、"100亩"）→ 直接取该亩数，
       让大面积用户拿到准确的「全田合计」，而非档位上限的示意值。
    无法识别时回退 1.0 并返回提示标记。
    """
    if area_value is None:
        return 1.0, False
    s = str(area_value).strip()
    # 数字优先：匹配「100」「100.5」「100 亩」等
    m = re.match(r"^(\d+(?:\.\d+)?)\s*亩?$", s)
    if m:
        try:
            return float(m.group(1)), True
        except ValueError:
            pass
    if s in AREA_MU:
        return AREA_MU[s], False
    return 1.0, False

SITE_ADVANCE_FACTOR = {
    "露天大田": 0.0,
    "普通大棚": 0.6,
    "温室大棚": 1.0,
    "庭院 / 小块菜地": 0.2,
    "花盆 / 阳台": 0.4,
}

UNKNOWN_TOKENS = ("不知道", "记不清", "未知", "不清楚", "")

PURPOSE_PEST_STRATEGY = {
    "自家吃": [
        "优先农业防治 / 物理防治 / 生物防治（防虫网、黄板、性诱剂、Bt、释放天敌）",
        "确需用药时选低毒、短安全间隔期的登记药剂，严格执行安全间隔期",
        "采收前 15 天尽量不使用化学农药",
    ],
    "采摘园（游客来摘）": [
        "游客直接采食，用药必须极严：以物理防虫 + 生物农药为主",
        "在园内设置用药公示牌与安全间隔期提示牌，记录用药台账",
        "采收期严禁喷药，须在采摘日之间安排施药并留足间隔期",
    ],
    "卖市场 / 批发商": [
        "必须建立用药台账（日期、药剂、剂量、安全间隔期），确保农残达标",
        "优先绿色防控，减少用药次数与用药量，降低农残风险与成本",
        "采收前严格按标签间隔期执行，上市前建议自查农残",
    ],
    "育苗卖苗": [
        "苗床 / 基质必须消毒（恶霉灵、高锰酸钾等登记药剂），使用无病基质",
        "种子消毒（温汤浸种或药剂浸种）阻断种传病害",
        "出圃前防治带病带虫，禁止病苗、弱苗出圃",
    ],
    "绿化 / 生态": [
        "以抗性品种 + 生态调控为主，允许一定程度的病虫危害（不追求零病斑）",
        "化学防治仅作应急，优先保护天敌与生态环境",
        "避免选用高毒、广谱、对授粉昆虫有害的药剂",
    ],
}

SOIL_ADVICE = {
    "土发黑疏松（好地）": {
        "fert": "地力好，按常规量施肥即可；注意**控氮防旺长**，避免群体郁闭诱发病害",
        "water": "保水保肥好，常规灌溉，见干见湿",
    },
    "黄土 / 红土，偏硬": {
        "fert": "粘重贫钾：增施有机肥 3000 kg/亩 + 秸秆还田改土；磷肥易被固定，应集中条施/穴施",
        "water": "忌大水漫灌，采用沟灌或滴灌；灌后及时中耕松土破板结",
    },
    "沙土，不保水": {
        "fert": "漏水漏肥：**少量多次**。基肥减半、追肥次数增加 2–3 次，优先选用缓控释肥",
        "water": "小水勤灌：单次灌水量减半、次数加倍；优先滴灌和水肥一体化",
    },
    "容易积水、涝地": {
        "fert": "增施钾肥与磷肥；**严禁施用未腐熟有机肥**（淹水条件下产生甲烷、硫化氢毒害根系）",
        "water": "**起垄栽培**（垄高 20–30 cm）+ 三沟配套（厢沟、腰沟、围沟）；雨停后 24 小时内排干田间积水",
    },
    "盐碱地（发白起碱）": {
        "fert": "**禁用含氯肥料**（氯化铵、氯化钾），改用硫酸钾；增施有机肥，可基施石膏 50–100 kg/亩改良",
        "water": "灌水洗盐（淡水压盐），灌后及时排水防返盐；起垄 + 地膜覆盖抑制返盐",
    },
}

WATER_ADVICE = {
    "有水井 / 自来水，方便随时浇": {
        "level": "灌溉条件好",
        "text": "可按需灌溉，推荐膜下滴灌/水肥一体化，实现「少量多次」精准供给",
    },
    "靠河水 / 塘水，旱季缺水": {
        "level": "灌溉条件一般",
        "text": "旱季存在缺水风险：优先保障**需水临界期**（开花前后、产品器官膨大/灌浆期）用水；"
               "推广覆盖保墒（地膜/秸秆）、蓄水保墒（雨季蓄水），并适当降低种植密度",
    },
    "只能靠下雨，灌溉不方便": {
        "level": "雨养（无灌溉）",
        "text": "⚠ 无灌溉条件：**必须选用耐旱品种、适期抢墒播种、适当降低密度**；"
               "以覆膜/秸秆覆盖保墒、中耕蓄墒为核心；优先安排在与雨季吻合的茬口，"
               "并准备关键期（需水临界期）的应急补水方案",
    },
}

# ---- 水作作物（水稻等长期淹水栽培）的专属措施表 ----
# 上面的 WATER_ADVICE / SOIL_ADVICE / LABOR_ADVICE / site_tips 默认按旱作园艺作物
# 撰写（滴灌、见干见湿、起垄防涝、地膜覆盖等）。这些措施直接套用到水稻会产生
# 「本田滴灌」「本田起垄」这类明显错误，故水作作物走独立分支。
# 判定统一走 is_waterfield()（数据源：WATERFIELD_CROPS）。

WATER_ADVICE_PADDY = {
    "有水井 / 自来水，方便随时浇": {
        "level": "灌溉条件好",
        "text": "灌溉条件好，本田按生育期管理水层：浅水返青（3–5 cm）→ 湿润分蘖 → "
                "够苗搁田控蘖 → 浅水孕穗抽穗 → 干湿交替灌浆 → 收获前 7 天左右断水；"
                "切忌长期深灌（缺氧烂根、加重纹枯病）",
    },
    "靠河水 / 塘水，旱季缺水": {
        "level": "灌溉条件一般",
        "text": "灌溉条件一般，本田水层管理的基础上重点保障**需水临界期**"
                "（孕穗—抽穗扬花期、灌浆期）不断水；其余生育期采用湿润灌溉、"
                "浅水勤灌以节约用水，遇伏旱须提前蓄水保灌",
    },
    "只能靠下雨，灌溉不方便": {
        "level": "雨养（基本无灌溉）",
        "text": "⚠ 无灌溉条件：水稻依赖水层管理，靠雨养种双季稻风险极高。"
                "如必须种植，建议改种旱作作物，或选耐旱旱稻品种并配套覆盖保墒；"
                "双季稻模式下不推荐",
    },
}

# 水作作物下各土地情况的「水分」建议（替换 SOIL_ADVICE 里的旱作水分文案）
SOIL_WATER_PADDY = {
    "土发黑疏松（好地）": "保水保肥好，本田按生育期管水：浅水返青→湿润分蘖→够苗搁田→浅水孕穗→干湿交替灌浆→收前 7 天断水",
    "黄土 / 红土，偏硬": "粘重田耕后须沉实再插秧，本田保持浅水层；搁田期适度重搁以改善土壤通透性",
    "沙土，不保水": "⚠ 漏水漏肥田不宜种水稻（补水次数多、成本高）；如必须种，须先客土或连年秸秆还田改土，并采用「浅水勤灌、少量多次」",
    "容易积水、涝地": "低洼田种稻反而适宜，但须完善排水沟渠，做到雨停田面不长期积水；收前 7 天左右断水",
    "盐碱地（发白起碱）": "盐碱地种稻须「淡水洗盐 + 单灌单排」，**禁用含氯肥料**（氯化铵、氯化钾），灌后及时排水防返盐",
}

# 水作作物的本田除草措施（替换 LABOR_ADVICE 里「地膜/秸秆覆盖除草」）
WEEDING_PADDY = ("本田除草以**化学除草 + 水层管理**为主：插后保持 3–5 cm 水层抑制杂草萌发，"
                 "分蘖盛期前完成化学除草；前茬秸秆还田须充分腐熟并配施适量氮肥，防止微生物与秧苗争氮")

# 水作作物的场地提示（替换 site_tips 里「起垄 + 三沟」的旱作防涝逻辑）
# 键与 site_tips 保持一致，便于用同样的 `site in ...` 方式查找。
PADDY_SITE_TIPS = {
    "露天大田": [
        "水稻本田**平作不起垄**：关键是加固田埂（高出田面 20–30 cm、夯实不漏水）+ 灌排渠系配套，做到能灌能排、避免串灌漫灌",
        "提前规划灌水与排水路线，重点保障**梅雨期与台风季的排涝能力**；分蘖末期够苗搁田，既控无效分蘖又防后期倒伏",
        "无法使用防虫网等物理措施，需以抗病品种 + 种子处理 + 病虫测报为核心",
    ],
}

LABOR_ADVICE = {
    "人工少，想省事（少管理）": [
        "选用抗性品种、包衣种子，减少病虫防治次数",
        "施肥采用缓控释肥一次性基施 + 关键期追 1 次，减少施肥次数",
        "地膜/秸秆覆盖除草；化学除草替代人工中耕",
        "整枝打杈等精细操作可省略或简化（选用自封顶、少整枝品种）",
        "优先选择生育期适中、采收期集中、可一次性采收的品种",
    ],
    "人工充足，精细管理": [
        "可采用嫁接、吊蔓、整枝、疏果、分批采收等精细措施提高产量与品质",
        "推行水肥一体化「少量多次」追肥，按生育阶段精准供给",
        "加强田间巡查，做到病虫害「早发现、早处理发病中心」",
        "可安排错期播种/分批定植，延长采收期、均衡上市",
    ],
}

FACILITY_ADVICE = {
    "有防虫网": "已配防虫网（40–60 目）：这是防病毒病、烟粉虱、蚜虫、菜青虫最经济有效的措施，须全程密闭并修补破损",
    "有遮阳网": "已配遮阳网：高温期（>30℃）11:00–15:00 覆盖，遮光率 45–60%，可降低地温与减少落花落果",
    "有加温设备": "已配加温设备：寒潮与倒春寒期间启用，维持夜间最低温在作物临界温度以上，同时注意加温时的湿度与一氧化碳安全",
    "都没有": "⚠ 无大棚配套：建议至少加装**防虫网 + 黄板**（投入小、回报最高），"
              "高温季节临时加盖遮阳网；无加温条件下不可盲目提早定植，遇寒潮需临时覆盖二膜/草帘",
}

# 水作作物（长期淹水或需水层管理的作物），用于轮作判定的水旱轮作豁免。
# 水作与旱作轮作不视为「同科连作」——病原菌在淹水缺氧条件下难以存活。
# 值为主键（_key）。
WATERFIELD_CROPS = {"rice_single", "rice_early", "rice_late"}


def is_waterfield(crop_key):
    """判断作物是否为水作（需水层/长期淹水）。"""
    return crop_key in WATERFIELD_CROPS


# needs-verification markers
NEEDS_VERIFY = "⚠ 待核实"


# ---------------------------------------------------------------- 工具函数

def die(msg):
    print(json.dumps({"error": msg}, ensure_ascii=False, indent=2))
    sys.exit(1)


def is_unknown(val):
    """判断「不知道 / 记不清 / 未填写」。注意：空串不能用 in 判断（它是任意字符串的子串）。"""
    v = str(val or "").strip()
    if not v:
        return True
    return any(tok in v for tok in UNKNOWN_TOKENS if tok)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_crop_db(ref_dir):
    """合并粮/菜两张内置表。

    返回 (primary, index, sources_by_file)。index 的值统一为**键列表**——因为同一个别名
    （如「大麦」）可能对应多个栽培型（冬大麦 / 春大麦），最终由 resolve_crop 按地区标签消歧。
    sources_by_file 按文件名记录各自的来源，供按作物类别取用（避免粮食作物方案混入蔬菜来源）。
    """
    primary = {}
    index = {}
    sources_by_file = {}

    def add(name, key):
        index.setdefault(name, [])
        if key not in index[name]:
            index[name].append(key)

    for fn in ("crop_calendar_grain.json", "crop_calendar_vegetable.json"):
        path = os.path.join(ref_dir, fn)
        if not os.path.exists(path):
            continue
        data = load_json(path)
        sources_by_file[fn] = list(data.get("global_sources", []))
        for key, entry in data.get("crops", {}).items():
            entry = dict(entry)
            entry["_key"] = key
            entry["_file"] = fn
            primary[key] = entry
            add(key, key)
            add(entry["name"], key)
            for al in entry.get("aliases", []):
                add(al, key)
                # 去掉括号内容再做一次索引，便于「大麦（冬）」这类写法命中
                base = re.split(r"[（(]", al)[0].strip()
                if base:
                    add(base, key)
    if not primary:
        die("未找到内置作物日历数据文件，请检查 references 目录")
    return primary, index, sources_by_file


def resolve_crop(query, primary, index, tags=None):
    """按 主键 → 名称 → 别名 顺序匹配；同别名多候选时按地区标签消歧。"""
    tags = tags or []
    q = str(query or "").strip()
    if not q:
        return None, "未提供作物"

    def pick(cands):
        """多候选时优先选在该地区有专属茬口窗口的那个。"""
        if len(cands) == 1:
            return primary[cands[0]], "精确匹配内置表"
        # 优先：sowing_windows 中存在与地区标签精确匹配的键
        for t in tags:
            for c in cands:
                if t in primary[c].get("sowing_windows", {}):
                    return primary[c], (f"别名「{q}」对应多个栽培型，"
                                        f"按所在地区「{t}」匹配到「{primary[c]['name']}」")
        return primary[cands[0]], (f"别名「{q}」对应多个栽培型，默认取「{primary[cands[0]]['name']}」，"
                                   f"如与当地实际不符请明确指定（如「冬大麦」「春大麦」）")

    if q in primary:
        return primary[q], "精确匹配内置表主键"
    if q in index:
        return pick(index[q])
    q2 = re.split(r"[（(]", q)[0].strip()
    if q2 in index:
        return pick(index[q2])
    for name, cands in index.items():
        if q in name or name in q:
            return pick(cands)
    return None, f"内置表未收录「{q}」"


def resolve_region(province, city, ref_dir):
    """返回 (zone_dict, province_meta, tags, region_note)。"""
    path = os.path.join(ref_dir, "region_zone.json")
    if not os.path.exists(path):
        die("未找到 region_zone.json")
    rz = load_json(path)
    zones = rz["zones"]
    provinces = rz["provinces"]

    p = str(province or "").strip()
    meta = provinces.get(p)
    if not meta:
        # 宽松匹配（去掉「省/市/自治区」后缀）
        short = re.sub(r"(省|市|自治区|特别行政区|壮族|回族|维吾尔|)$", "", p)
        for k, v in provinces.items():
            if short and (k.startswith(short) or short in k):
                meta = v
                p = k
                break
    if not meta:
        return (None, None, ["default"],
                ["⚠ 未在内置省级区划表中找到「%s」，本方案的地区适配部分不可靠，"
                 "请以当地农技推广站意见为准，或补充联网检索" % province])

    zone = zones.get(meta["zone"], {})
    note = []
    if meta.get("note"):
        note.append((f"全省提示（供参考）：{meta['note']}" if city else meta["note"]))
    if city:
        note.append(f"已在「{p} {city}」尺度上套用 {meta['zone']} 参数；"
                    f"省内跨度较大时建议再按市做一次联网校准")
    return zone, meta, meta.get("tags", ["default"]), note


def pick_window(crop, tags):
    """按地区标签优先级挑播种/定植窗口。"""
    wins = crop.get("sowing_windows", {})
    for t in tags:
        if t in wins:
            return t, wins[t]
    return "default", wins.get("default", {})


def parse_md(md, today):
    m, d = (int(x) for x in md.split("-"))
    cand = date(today.year, m, d)
    # 取最近的一个窗口：若已过去 45 天以上则顺延到下一年
    if (today - cand).days > 45:
        cand = date(today.year + 1, m, d)
    return cand


def harvest_cn(stage):
    """采收期文本：一律带年份（跨年栽培时两端都标年份）。"""
    a = datetime.fromisoformat(stage["start"]).date()
    b = datetime.fromisoformat(stage["end"]).date()
    if a.year != b.year:
        return f"{a.year}年{fmt_cn(a)} – {b.year}年{fmt_cn(b)}"
    return f"{a.year}年{fmt_cn(a)} – {fmt_cn(b)}"


def _harvest_range(stages, facility_harvest, base_date):
    """确定采收期文本。

    优先用设施茬口的真实收获窗口（facility_harvest，如「12-20~06-30」），
    因为它标注的是跨月/跨年的长季节采收期，常规阶段模型的 stages[-1] 会失真。
    无设施窗口时回退到常规阶段模型的最后阶段日期。
    """
    if facility_harvest and "~" in str(facility_harvest):
        parts = str(facility_harvest).split("~")
        try:
            a = parse_md(parts[0].strip(), base_date)
            b = parse_md(parts[1].strip(), base_date)
            # parse_md 已处理跨年：结束月早于开始月时自动顺延到次年
            return fmt_range(a, b)
        except Exception:
            pass
    return harvest_cn(stages[-1])


def add_year(d):
    try:
        return d.replace(year=d.year + 1)
    except ValueError:      # 2 月 29 日
        return d.replace(year=d.year + 1, day=28)


def fmt_cn(d):
    return f"{d.month}月{d.day}日"


def fmt_range(a, b):
    if a == b:
        return fmt_cn(a)
    if a.year != b.year:
        return f"{a.year}年{fmt_cn(a)} – {b.year}年{fmt_cn(b)}"
    return f"{fmt_cn(a)} – {fmt_cn(b)}"


def resolve_base_date(crop, win_key, win, basis, site, zone, today, override=None):
    """确定播种/定植基准日。

    返回 (base_date, base_from, win_note, facility_used, facility_alts, advance_days)
    设施（普通大棚 / 温室大棚）优先使用 crop.facility_window 中的茬口，
    并给出其他可选茬口；无设施窗口时退回到露地窗口 ± 设施提前量。
    """
    field = "start" if basis == "sowing" else "start_transplant"
    facility_used, facility_alts, advance = None, [], 0

    if override:
        d = datetime.strptime(str(override)[:10], "%Y-%m-%d").date()
        return d, "用户指定日期", win.get("note", ""), None, [], 0

    # ---- 设施茬口优先
    if site in ("普通大棚", "温室大棚"):
        fw = crop.get("facility_window") or {}
        # 保温能力等级：普通大棚 < 温室大棚。site_min 标注的茬口要求
        # 更高保温条件时，低等级场地不可选用（如越冬一大茬仅日光温室可行）。
        site_rank = {"普通大棚": 1, "温室大棚": 2}
        cands = []
        skipped = []
        for name, w in fw.items():
            if site_rank.get(w.get("site_min", ""), 0) > site_rank.get(site, 0):
                skipped.append({"name": name, "start": w.get("start", ""),
                                "harvest": w.get("harvest", ""),
                                "note": f"需{w.get('site_min')}：{w.get('note', '')}"})
                continue
            rng = str(w.get("start", "")).split("~")
            first = rng[0].strip()
            last = (rng[1].strip() if len(rng) > 1 else first)
            try:
                d, e = parse_md(first, today), parse_md(last, today)
            except Exception:
                continue
            # 本轮窗口已结束 → 顺延到下一年
            if (today - e).days > 0:
                d, e = add_year(d), add_year(e)
            # 当前正处在窗口内 → 立即安排
            if (today - d).days > 0:
                d, delta, in_window = today, 0, True
            else:
                delta, in_window = (d - today).days, False
            cands.append((delta, name, w, d, in_window))
        if cands:
            cands.sort(key=lambda x: x[0])
            _, name, w, d, in_window = cands[0]
            facility_alts = [{"name": c[1], "start": c[2].get("start", ""),
                              "harvest": c[2].get("harvest", ""), "note": c[2].get("note", "")}
                             for c in cands[1:]] + skipped
            tail = "（当前正处于该窗口内，可立即安排）" if in_window else ""
            return (d, f"内置表设施茬口「{name}」窗口（{w.get('start')}）{tail}",
                    w.get("note", ""), name, facility_alts, 0)

        # 无可用设施窗口 → 露地窗口按设施提前量前移
        raw = win.get(field) or win.get("start")
        if not raw:
            return None
        d = parse_md(raw, today)
        if zone:
            advance = int(round(zone.get("facility_advance_days", 20)
                                * SITE_ADVANCE_FACTOR.get(site, 0)))
            d = d - timedelta(days=advance)
        skip_hint = ("；" + "、".join(s["name"] for s in skipped)
                     + "等茬口需保温更好的温室大棚，普通大棚不可选" if skipped else "")
        suffix = f"；{site}较露地可提早约 {advance} 天" if advance else ""
        return d, f"内置表 {win_key} 露地茬口窗口（{raw}）{suffix}{skip_hint}", win.get("note", ""), None, skipped, advance

    # ---- 露地 / 庭院 / 盆栽
    raw = win.get(field) or win.get("start")
    if not raw:
        return None
    d = parse_md(raw, today)
    if site in ("庭院 / 小块菜地", "花盆 / 阳台") and zone:
        advance = int(round(zone.get("facility_advance_days", 20)
                            * SITE_ADVANCE_FACTOR.get(site, 0)))
        if advance:
            d = d - timedelta(days=advance)
            return (d, f"内置表 {win_key} 茬口窗口（{raw}）；"
                       f"{site}受小气候保护可略提早约 {advance} 天",
                    win.get("note", ""), None, [], advance)
    return d, f"内置表 {win_key} 茬口窗口（{raw}）", win.get("note", ""), None, [], 0


def compute_stages(crop, base_date):
    stages = []
    for i, st in enumerate(crop.get("stages", []), start=1):
        off = st.get("offset", [0, 0])
        a = base_date + timedelta(days=int(off[0]))
        b = base_date + timedelta(days=int(off[1]))
        stages.append({
            "index": i,
            "name": st.get("name", f"阶段{i}"),
            "date_range": fmt_range(a, b),
            "start": a.isoformat(),
            "end": b.isoformat(),
            "span_days": (b - a).days + 1,
            "tasks": st.get("tasks", []),
            "water_fert": st.get("water_fert", []),
            "pests": st.get("pests", []),
            "notes": st.get("notes", []),
        })
    return stages


def family_of(crop_name, primary, index):
    q = str(crop_name or "").strip()
    cands = index.get(q) or index.get(re.split(r"[（(]", q)[0].strip())
    if cands:
        return primary[cands[0]].get("family"), cands[0]
    for name, ks in index.items():
        if q and (q in name or name in q):
            return primary[ks[0]].get("family"), ks[0]
    return None, None


def rotation_check(crop, prev_crop, primary, index):
    """轮作 / 重茬风险检查。

    关键规则：水作作物与旱作作物轮作不视为「同科连作」——
    水稻长期淹水，旱作作物（玉米、小麦等）的土传病原菌在缺氧条件下难以存活，
    故「玉米→水稻」「水稻→玉米」等水旱轮作是合理茬口，不应套用旱地连作逻辑。
    """
    out = {"prev_crop": prev_crop, "level": "info", "message": "", "suggestions": []}
    if is_unknown(prev_crop):
        out["message"] = f"未提供上一季作物信息（或选择「记不清了」）。{crop['name']}的轮作禁忌见下："
        out["suggestions"] = [
            f"⚠ 避免与同科（{crop.get('family')}）作物接茬：{'、'.join(crop.get('rotation', {}).get('avoid', []))}",
            f"推荐的前茬/轮作作物：{'、'.join(crop.get('rotation', {}).get('recommend', []))}",
        ]
        return out

    fam_prev, key_prev = family_of(prev_crop, primary, index)
    avoid = crop.get("rotation", {}).get("avoid", [])
    same_family = bool(fam_prev) and fam_prev == crop.get("family")

    # 水旱轮作豁免：当季作物与前茬作物分属水作/旱作时，即使同科也不按重茬处理
    water_prev = is_waterfield(key_prev) if key_prev else False
    water_cur = is_waterfield(crop.get("_key"))
    water_upland_swap = water_prev != water_cur

    if same_family and water_upland_swap:
        # 同科但水旱轮作：不算重茬，转为提示注意杂草稻/病原菌残等水旱转换特有风险
        out["level"] = "ok"
        out["message"] = (f"上一季「{prev_crop}」与{crop['name']}虽同属{crop.get('family')}，"
                          f"但分属{'水作' if water_prev else '旱作'}/"
                          f"{'水作' if water_cur else '旱作'}，属水旱轮作，茬口合理")
        out["suggestions"] = [
            f"{crop.get('rotation', {}).get('note', '')}",
            "水旱转换需注意：水稻茬注意杂草稻（落粒自生）与稻瘟病菌源残留，"
            "旱作茬注意土壤板结与耕层变浅，建议隔年深耕一次",
            f"后续轮作可安排：{'、'.join(crop.get('rotation', {}).get('recommend', []))}",
        ]
        return out

    if same_family:
        out["level"] = "danger"
        out["message"] = (f"⚠⚠ 重茬警告：上一季为「{prev_crop}」，与{crop['name']}同属"
                          f"**{crop.get('family')}**，属重茬（连作）")
        out["suggestions"] = [
            "同科连作会显著加重土传病害（枯萎病、黄萎病、根肿病、青枯病等）、"
            "根结线虫与自毒作用，减产可达 20–50% 甚至绝收",
            f"{crop.get('rotation', {}).get('note', '')}",
            "应急措施：增施腐熟有机肥与生物菌肥、选用抗病品种/嫁接苗、"
            "收获后彻底清园 + 夏季高温闷棚（覆膜灌水 20–30 天，土温 55℃ 以上）",
            "根本措施：与非同科作物轮作，改种以下作物之一："
            + "、".join(crop.get("rotation", {}).get("recommend", [])),
        ]
    else:
        hit = [a for a in avoid if a in str(prev_crop) or str(prev_crop) in a]
        if hit:
            out["level"] = "warn"
            out["message"] = f"⚠ 上一季「{prev_crop}」属于{crop['name']}的应避免前茬"
            out["suggestions"] = [crop.get("rotation", {}).get("note", ""),
                                  "建议加强种苗处理与土壤处理，并密切监测土传病害"]
        else:
            out["level"] = "ok"
            out["message"] = (f"上一季「{prev_crop}」与{crop['name']}不同科"
                              f"（{crop.get('family')}），茬口合理")
            out["suggestions"] = [
                f"{crop.get('rotation', {}).get('note', '')}",
                f"后续轮作可安排：{'、'.join(crop.get('rotation', {}).get('recommend', []))}",
            ]
    return out


def fertilizer_budget(crop, area_key):
    """按面积折算总施肥量（折纯）与用种量。"""
    mu, is_exact = resolve_area_mu(area_key)
    f = crop.get("fertilizer", {})
    per = f.get("per_mu_pure", {})
    total = {}
    for k, v in per.items():
        if isinstance(v, list) and len(v) == 2:
            total[k] = [round(v[0] * mu, 1), round(v[1] * mu, 1)]
    out = {
        "mu": mu,
        "per_mu_pure": per,
        "total_pure": total,
        "schedule": f.get("schedule", ""),
        "note": f.get("note", ""),
        "target_yield": f.get("target_yield", {}),
    }
    # 用种量（直播作物）
    sr = crop.get("seed_rate", {})
    if sr:
        v = sr.get("value")
        if isinstance(v, list) and len(v) == 2:
            out["seed_rate_per_mu"] = sr
            out["seed_total"] = [round(v[0] * mu, 2), round(v[1] * mu, 2)]
    # 用苗量 / 种植密度（育苗移栽或定植作物）
    dn = crop.get("density", {})
    if dn:
        v = dn.get("value")
        if isinstance(v, list) and len(v) == 2:
            out["density_per_mu"] = dn
            out["plants_total"] = [int(round(v[0] * mu)), int(round(v[1] * mu))]
    return out


# ---------------------------------------------------------------- 主流程

def build(answers, ref_dir, today=None):
    today = today or date.today()
    primary, index, sources_by_file = load_crop_db(ref_dir)

    province = answers.get("province", "")
    city = answers.get("city", "")
    zone, pmeta, tags, region_notes = resolve_region(province, city, ref_dir)

    crop, match_note = resolve_crop(answers.get("crop"), primary, index, tags)
    if crop is None:
        return {
            "ok": False,
            "need_web_search": True,
            "reason": match_note,
            "crop_query": answers.get("crop"),
            "region": {"province": province, "city": city, "zone": (zone or {}).get("label")},
            "instruction": (
                "内置数据表未收录该作物。必须先联网检索权威来源（农业农村部、全国农业技术推广服务中心、"
                "省农业农村厅 / 农科院的栽培技术规程），确认播种期窗口、全生育期天数与各生育阶段划分后，"
                "把结果以 web_findings 字段回写，或按 data_sourcing.md 的规则直接由模型生成方案。"
                "检索不到时必须标注「⚠ 待核实」，严禁编造日期与天数。"
            ),
        }

    # ---- 播种/定植基准日
    win_key, win = pick_window(crop, tags)
    basis = crop.get("offset_basis", "sowing")
    basis_label = "播种" if basis == "sowing" else "定植（移栽）"
    site = answers.get("site", "露天大田")

    base = resolve_base_date(crop, win_key, win, basis, site, zone, today,
                             answers.get("start_date"))
    if base is None:
        return {"ok": False,
                "reason": f"内置表中 {crop['name']} 在 {win_key} 缺少播种/定植窗口字段，需联网检索补正"}
    base_date, base_from, win_note, facility_used, facility_alts, advance = base

    stages = compute_stages(crop, base_date)
    harvest_stage = stages[-1]

    # 长季节设施茬口：阶段日期模型不适用，须显式提示
    long_season_note = ""
    facility_harvest = ""  # 设施茬口的真实采收窗口（如越冬一大茬 12-20~06-30）
    if facility_used:
        fw = (crop.get("facility_window") or {}).get(facility_used, {})
        if fw.get("long_season"):
            long_season_note = fw.get("stage_model_note", "")
        facility_harvest = fw.get("harvest", "")

    # ---- 录入信息重点展示
    input_display = [
        {"label": "所在地区", "value": (province + (" " + city if city else "")) or "未填写",
         "hint": (zone or {}).get("label", "地区未识别")},
        {"label": "场地类型", "value": site or "未填写",
         "hint": (f"采用设施茬口「{facility_used}」" if facility_used
                  else (f"可较露地提早约 {advance} 天" if advance else "按当地常年茬口"))},
        {"label": "地块面积", "value": answers.get("area", "未填写"),
         "hint": f"按 {AREA_MU.get(answers.get('area'), 1.0)} 亩估算用种量与用肥量"},
        {"label": "种植作物", "value": crop["name"],
         "hint": f"{crop.get('family')} · 全生育期 {crop['cycle_days']['min']}–{crop['cycle_days']['max']} 天"},
        {"label": "主要目的", "value": answers.get("purpose", "未填写"),
         "hint": "决定用药策略与采收标准"},
        {"label": "土地情况", "value": answers.get("soil") or "未填写（按常规地力）",
         "hint": "影响改土与施肥方式"},
        {"label": "浇水条件", "value": answers.get("water") or "未填写",
         "hint": WATER_ADVICE.get(answers.get("water", ""), {}).get("level", "灌溉条件未评估")},
        {"label": "上一季作物", "value": answers.get("prev_crop") or "记不清了",
         "hint": "用于重茬风险判断"},
    ]
    if site in ("普通大棚", "温室大棚"):
        input_display.append({"label": "大棚配套",
                              "value": "、".join(answers.get("facility", [])) or "都没有",
                              "hint": "影响防虫、降温、保温措施"})
    input_display.append({"label": "预算 / 人工", "value": answers.get("labor") or "未填写",
                          "hint": "决定管理精细度与技术路线"})

    # ---- 地区适配说明
    region_block = {
        "zone_label": (zone or {}).get("label", "未识别"),
        "gdd10": (zone or {}).get("gdd10_range"),
        "frost_free_days": (zone or {}).get("frost_free_days"),
        "cropping": (zone or {}).get("cropping", ""),
        "main_risks": (zone or {}).get("main_risks", []),
        "rainy_season": (zone or {}).get("rainy_season", ""),
        "window_key": win_key,
        "window_note": win_note,
        "notes": region_notes,
    }

    # ---- 专项调整建议
    adjustments = []

    # 水作作物（水稻等）走专属措施分支，避免旱作园艺措施串入稻田
    paddy = is_waterfield(crop.get("_key", ""))

    soil = answers.get("soil", "")
    if is_unknown(soil):
        adjustments.append({"group": "土地情况", "items": [
            "未填写土壤情况，按常规地力推荐。若田间出现长势不齐、发黄、僵苗，再针对性诊断"
        ]})
    elif soil in SOIL_ADVICE:
        a = SOIL_ADVICE[soil]
        # 水作作物本田保持水层，「见干见湿」等旱作水分逻辑不适用
        water_text = SOIL_WATER_PADDY.get(soil, a["water"]) if paddy else a["water"]
        adjustments.append({"group": f"土地情况：{soil}",
                            "items": [f"【施肥】{a['fert']}", f"【水分】{water_text}"]})

    w = answers.get("water", "")
    # 水作作物按本田水层管理，通用旱作灌溉建议（滴灌/水肥一体化）不适用
    water_table = WATER_ADVICE_PADDY if paddy else WATER_ADVICE
    if w in water_table:
        a = water_table[w]
        adjustments.append({"group": f"浇水条件：{w}（{a['level']}）", "items": [a["text"]]})

    purpose = answers.get("purpose", "")
    if purpose in PURPOSE_PEST_STRATEGY:
        adjustments.append({"group": f"生产目的：{purpose}（用药与管理策略）",
                            "items": PURPOSE_PEST_STRATEGY[purpose]})

    labor = answers.get("labor", "")
    if labor in LABOR_ADVICE:
        items = list(LABOR_ADVICE[labor])
        # 粮食作物（禾本科/大田作物）过滤「嫁接、吊蔓、整枝、疏果」等果菜/蔬菜专用精细措施，
        # 以及「地膜覆盖」等旱作/设施园艺措施（稻田不用地膜）
        if crop.get("category") == "粮食作物":
            items = [it for it in items
                     if not any(w in it for w in ("嫁接", "吊蔓", "整枝", "疏果", "地膜"))]
        # 水作作物补上本田除草措施（通用表里的旱作除草措施已被上面的过滤去掉）
        if paddy:
            items.append(WEEDING_PADDY)
        if items:
            adjustments.append({"group": f"人工投入：{labor}", "items": items})

    if site in ("普通大棚", "温室大棚"):
        fac = answers.get("facility") or ["都没有"]
        items = [FACILITY_ADVICE[f] for f in fac if f in FACILITY_ADVICE]
        if items:
            adjustments.append({"group": "大棚配套", "items": items})

    # 场地类型专属提示
    site_tips = {
        "庭院 / 小块菜地": [
            "面积小、管理精细：可适当加密种植并采用间作套种（如高秆+矮生、深根+浅根）",
            "注意防鸡鸭、防鸟、防鼠；四周围网成本不高但很必要",
            "避免年年在同一小块地种同一科作物，建议做 3 年轮作表",
        ],
        "花盆 / 阳台": [
            "容器容积决定产量：叶菜需 ≥5 L/株，果菜（番茄、辣椒）需 ≥15–20 L/株",
            "必须用**疏松透气的无病基质**（泥炭:珍珠岩:蛭石 ≈ 3:1:1），不可直接挖园土",
            "容器缓冲小：夏季 1 天可能需浇水 1–2 次；养分淋洗快，需「薄肥勤施」",
            "底部必须有排水孔，忌积水；果菜需支撑与人工辅助授粉（无风无虫）",
        ],
        "露天大田": [
            "起垄 + 三沟配套是防涝基础；大面积需提前规划灌溉与排水路线",
            "无法使用防虫网等物理措施，需以抗病品种 + 种子处理 + 病虫测报为核心",
        ],
        "普通大棚": [
            "塑料棚夜间保温有限，寒潮期须临时加盖二膜/草帘；不可盲目提早定植",
            "棚内高湿是病害温床：**膜下滴灌 + 地膜覆盖 + 早晨通风排湿**是必须做的基础措施",
        ],
        "温室大棚": [
            "保温好可显著提早定植与延长采收期，但需防范低温高湿型病害（灰霉病、霜霉病）",
            "建议配套防虫网、黄板、水肥一体化；夏季歇茬期做高温闷棚",
        ],
    }
    # 水作 + 露天大田：本田平作淹水，不能用旱作「起垄防涝」那套
    if paddy and site in PADDY_SITE_TIPS:
        adjustments.append({"group": f"场地类型：{site}", "items": PADDY_SITE_TIPS[site]})
    elif site in site_tips:
        adjustments.append({"group": f"场地类型：{site}", "items": site_tips[site]})

    # ---- 地区气象风险提示
    risk_items = []
    if zone:
        for r in zone.get("main_risks", []):
            risk_items.append(r)
    if risk_items:
        adjustments.append({
            "group": f"地区主要气象风险（{'、'.join(risk_items)}）",
            "items": ["以上风险的具体防御动作已写入对应生育阶段的「注意事项」中；"
                      "请结合当年天气预报与当地农技推广站的预警信息执行"]
        })

    # ---- 不确定项
    uncertainties = []
    for k, label in (("soil", "土地情况"), ("water", "浇水条件"),
                     ("prev_crop", "上一季作物"), ("labor", "预算/人工")):
        if is_unknown(answers.get(k)):
            uncertainties.append(f"{label}未填写，已按常规默认值处理")
    if city:
        uncertainties.append(
            f"「{province}{city}」的茬口日期由 {win_key} 通用窗口推算，"
            f"与当地实际最佳播期可能存在 ±5~7 天差异，请以当地农技推广站的播期意见为准"
        )
    if long_season_note:
        uncertainties.append(
            f"⚠ 所选「{facility_used}」为长季节栽培：{long_season_note}"
        )
    uncertainties.append(
        "本方案的日期为常年气候条件下的推算值，实际播期/定植期应结合当年天气预报调整"
    )

    # ---- 联网检索补充
    web_findings = answers.get("web_findings") or []

    # 数据来源按作物类别取用：粮食作物只引用粮作来源，蔬菜只引用蔬菜来源，
    # 避免「水稻方案」里混入《中国蔬菜栽培学》等无关来源。
    crop_file = crop.get("_file", "")
    # 免责说明里的工具书同样按作物类别取用，避免粮食/水稻方案引用《中国蔬菜栽培学》
    ref_book = ("《中国小麦栽培学》《中国水稻栽培学》《中国玉米栽培学》等工具书"
                if crop_file == "crop_calendar_grain.json"
                else "《中国蔬菜栽培学》等工具书")
    global_sources = sources_by_file.get(crop_file, []) or list(sources_by_file.values())[0] if sources_by_file else []
    sources = []
    for i, s in enumerate(global_sources, 1):
        sources.append(f"[{i}] {s}")
    for wf in web_findings:
        if wf.get("source"):
            sources.append(f"[联网] {wf.get('item', '补充')} — {wf['source']}"
                           + (f"（{wf['url']}）" if wf.get("url") else ""))

    return {
        "ok": True,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "data_source": "内置权威数据表" + ("+ 联网检索校准" if web_findings else ""),
        "match_note": match_note,
        "crop": {
            "key": crop["_key"],
            "name": crop["name"],
            "family": crop.get("family"),
            "category": crop.get("category"),
            "cycle_days": crop.get("cycle_days"),
            "temperature": crop.get("temperature"),
            "density": crop.get("density"),
            "sowing_depth_cm": crop.get("sowing_depth_cm"),
        },
        "region": {"province": province, "city": city, **region_block},
        "basis": {
            "label": basis_label,
            "date": base_date.isoformat(),
            "date_cn": f"{base_date.year}年{fmt_cn(base_date)}",
            "from": base_from,
            "facility_season": facility_used,
            "facility_alternatives": facility_alts,
            "window_note": win_note,
            "long_season_note": long_season_note,
        },
        "harvest": {
            # 采收期一律带年份，避免跨年栽培时产生歧义。
            # 长季节/设施茬口（如越冬一大茬）采收期跨月甚至跨年，常规阶段模型的
            # stages[-1] 日期会严重失真，此时直接用 facility_window 里标注的收获窗口。
            "date_range": _harvest_range(stages, facility_harvest, base_date),
            "date_cn": _harvest_range(stages, facility_harvest, base_date),
        },
        "input": answers,
        "input_display": input_display,
        "rotation": rotation_check(crop, answers.get("prev_crop"), primary, index),
        "fertilizer": fertilizer_budget(crop, answers.get("area", "")),
        "stages": stages,
        "adjustments": adjustments,
        "uncertainties": uncertainties,
        "web_findings": web_findings,
        "sources": sources,
        "disclaimer": [
            "本方案的生育期、播期窗口、施肥量与病虫害防治要点，均来自内置权威数据表"
            f"（依据{ref_book}、全国农业技术推广服务中心技术方案、各省农业农村厅栽培规程整理）"
            "及联网检索到的官方资料，未作主观发挥。",
            "所有数值为典型年份、中熟品种的通用区间，实际须结合当地品种熟期、当年天气、"
            "土壤肥力与农技推广站意见调整。",
            "⚠ 农药使用：本方案仅给出有效成分方向与防治时机。施药前必须通过"
            "中国农药信息网（http://www.chinapesticide.org.cn）核验该成分在本作物上已登记，"
            "并严格按标签标注的剂量、安全间隔期与每季最多使用次数执行。",
            "⚠ 标注「⚠ 待核实」的条目缺少可靠的地区级数据支撑，请向当地县/区农业技术推广站确认后执行。",
        ],
    }


def main():
    ap = argparse.ArgumentParser(description="生成结构化种植方案 plan.json")
    ap.add_argument("--input", required=True, help="answers.json 路径（或用 - 读 stdin）")
    ap.add_argument("--out", required=True, help="输出 plan.json 路径")
    ap.add_argument("--references-dir", default=DEFAULT_REF_DIR, help="references 目录")
    ap.add_argument("--today", default=None, help="基准日期 YYYY-MM-DD（调试用）")
    args = ap.parse_args()

    if args.input == "-":
        answers = json.load(sys.stdin)
    else:
        answers = load_json(args.input)

    today = None
    if args.today:
        today = datetime.strptime(args.today, "%Y-%m-%d").date()

    plan = build(answers, args.references_dir, today=today)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)

    if not plan.get("ok"):
        print(json.dumps({"status": "need_web_search", "reason": plan.get("reason"),
                          "instruction": plan.get("instruction")},
                         ensure_ascii=False, indent=2))
        sys.exit(2)

    print(json.dumps({
        "status": "ok",
        "crop": plan["crop"]["name"],
        "region": plan["region"]["province"] + (plan["region"]["city"] or ""),
        "zone": plan["region"]["zone_label"],
        "basis": plan["basis"]["label"] + " " + plan["basis"]["date_cn"],
        "harvest": plan["harvest"]["date_range"],
        "stages": len(plan["stages"]),
        "out": os.path.abspath(args.out),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

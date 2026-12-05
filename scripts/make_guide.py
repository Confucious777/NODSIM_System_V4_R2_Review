"""Write the illustrated operations guide and cross-reference evidence for the 30 handoff items."""

import csv, html, json, shutil
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs"
E = ROOT / "evidence"
SHOTS = DOC / "实机截图"


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


PAGES = [
    (
        "overview",
        "项目概览",
        "从顶部选择项目、研究域和模型。初始英买基线引用原生索引域。新建空项目用于登记自己的资料；导入项目 ZIP 会创建独立项目和新业务 ID。",
        "先观察总节点数、边数及缺项，再沿模型版本进入三维视窗。配置版本和结果文件分别保留父模型、原始来源与引擎。",
    ),
    (
        "seismic",
        "数据与地震属性",
        "从八个属性中选择一个。在同一属性下调节 IL、XL、k，点击二维切片读取原始样点，并与三维正交剖面和直方图联动。",
        "断裂 D 的固定切片为 IL 901、XL 1096、k 208，其余七体为 IL 900、XL 1095、k 204。完整地震体或受核验的原生缓存支持任意有界位置；便携副本按实际挂载情况开放。",
    ),
    (
        "units",
        "基本单元提取",
        "选择 ROI、分块版本及单元类型。可从 cave_peak__block16 中的 C 节点 3 开始，查看原始样点、候选、标签和节点，并查询实际归属。",
        "该节点有 78 个已归属体素。对象 ID 仅在所属模型中有效。W、有效基质 M_matrix 和完井需要独立的现场资料。",
    ),
    (
        "contacts",
        "连接关系查询",
        "选择 fault_track__block16 的 flow:278 或 exchange:188。分别开关两端单元与共享面，调整透明度，点选共享面查询相邻体素。",
        "flow 和 exchange 使用独立的 1 起边号。面数分别按三个原生轴统计，属性均值取各侧原始和除以有效计数；有效计数为零时显示缺失。",
    ),
    (
        "model",
        "三维模型工作台",
        "拖动旋转，平移、滚轮缩放、复位或切换顶/侧/斜视。打开“图层/剖切”，设置三轴裁剪与透明度；点击或框选图元，右侧查看模型键、对象 ID 与来源。",
        "显示预算只决定绘制量。全区 block16 完整源图有 355,572 个节点和 293,491 条边，可按 ID 查询和下载原始 VTP。原生 k 向下。",
    ),
    (
        "reduction",
        "网络分块与降阶",
        "在同一 ROI 比较 8³ 与 16³ 几何模型。同步相机和剖切后查看对象数、界面数和单相参考试验。",
        "实际 Schur 实验提供精度和耗时。本轮后台试验中，参考求解约 0.37 秒，Schur 约 1.03 秒。物理快速降阶仍保留参数与适配契约。",
    ),
    (
        "simulation",
        "物理参数与正演",
        "检查现场模型的资料门禁，再切换独立合成模型，查看井控切换、井底压力和地面油水气量。通过计算任务可重算合成井控。",
        "包内合成算例为 8 个步段、16 行井级数据。关井无记录的 BHP 保持缺测。现场 PV、Tflow、Tex、WI 均须由独立标定提供。",
    ),
    (
        "history",
        "历史拟合",
        "进入合成结果，选择拟合段或留出段，读合成参考压力降、先验和后验线。参数区可以设置集合规模、随机种子及同化轮数。",
        "默认 24 成员、4 轮更新，对前三步同化、后两步留出。留出 RMSE 由 0.012402 降至 0.003118 MPa；结论限该合成算例。",
    ),
    (
        "dynamic",
        "动态分析与优化",
        "选择实际 ROI、稳态/瞬态和时步；点选节点查看 p*，按边键查询 q*。选择瞬态数据时，逐步切换以同时更新三维场与属性。",
        "三处真实 ROI 已有六个稳态/瞬态文件，共 21 帧。p*、q*、t* 都无量纲。现场三相动态、注采分配和优化方案计算仍受资料与能力门禁控制。",
    ),
    (
        "jobs",
        "计算任务与成果",
        "打开“提交计算任务”，选引擎、模型和参数。日志按序号更新，成功后可打开计算结果、下载输入/输出清单或导出项目 ZIP。",
        "引擎使用独立进程。取消时没有完整成果登记；失败记录会保留，新一次重试具有独立 ID。成果包包含来源、字节数、SHA-256、数据域和单位。",
    ),
]


def browser_runs():
    result = []
    for f in sorted((E / "browser").glob("*/summary.json")):
        try:
            j = read(f)
        except (OSError, ValueError):
            continue
        if j.get("status") == "PASS":
            result.append((f.parent, j))
    return result


def main():
    DOC.mkdir(exist_ok=True)
    SHOTS.mkdir(exist_ok=True)
    runs = browser_runs()
    layouts = [
        (p, j)
        for p, j in runs
        if all((p / w / "10-jobs.png").is_file() for w in ["1920x1080", "1366x768"])
    ]
    assert layouts, "缺少两分辨率实机截图"
    src, j = layouts[-1]
    mb = []
    body = []
    for wh in ["1920x1080", "1366x768"]:
        (SHOTS / wh).mkdir(exist_ok=True)
        for n, (pid, title, txt, detail) in enumerate(PAGES, 1):
            shutil.copyfile(
                src / wh / f"{n:02d}-{pid}.png", SHOTS / wh / f"{n:02d}-{pid}.png"
            )
    for n, (pid, title, txt, detail) in enumerate(PAGES, 1):
        rel = f"实机截图/1920x1080/{n:02d}-{pid}.png"
        small = rel.replace("1920x1080", "1366x768")
        mb.append(f"## {n:02d}　{title}\n\n{txt}\n\n![{title}]({rel})\n\n{detail}\n")
        body.append(
            f'<section id="{pid}"><div class="tag">工作区 {n:02d} / 10</div><h2>{title}</h2><p>{txt}</p><a href="{rel}"><img loading="lazy" src="{rel}" alt="{title}实机截图"></a><p>{detail}</p><a href="{small}">查看 1366 × 768 实机截图</a></section>'
        )
    intro = "解压完整交付包，双击“启动平台.cmd”。从默认项目开始，也可以导入 examples/英买_验证工程.zip 查看已经执行的计算和结果摘要。Windows 集成测试使用打包运行时，在新的中文目录启动。"
    css = '*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:#eef3f7;color:#20394e;font:16px/1.7 "Microsoft YaHei",sans-serif}main{max-width:1180px;margin:auto;padding:20px}header{background:#20364a;color:white;padding:28px 5vw}header h1{font-size:30px;margin:0}section,nav{padding:24px 28px;background:white;margin:15px 0;border:1px solid #d7e2eb;border-radius:6px}h2{font-size:24px;margin:2px 0}img{width:100%;border:1px solid #d7e2eb}a{color:#24668e}nav a{display:inline-block;margin:4px 14px 4px 0}.tag{color:#617689;font-size:13px}@media print{body{background:white}main{max-width:none;padding:0}section{page-break-inside:avoid}nav{display:none}}'
    nav = "".join(
        f'<a href="#{p}">{n:02d} {t}</a>' for n, (p, t, _, _) in enumerate(PAGES, 1)
    )
    (DOC / "操作手册.html").write_text(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NODSIM V1.0 操作手册</title><style>'
        + css
        + "</style><header><h1>NODSIM 油藏智能建模与数值模拟系统 V1.0</h1><span>基础工作平台 · 操作手册与实机图册</span></header><main><nav><p>"
        + intro
        + "</p>"
        + nav
        + "</nav>"
        + "".join(body)
        + "</main></html>",
        encoding="utf8",
    )
    (DOC / "操作手册.md").write_text(
        "# NODSIM V1.0 操作手册\n\n" + intro + "\n\n" + "\n".join(mb),
        encoding="utf-8-sig",
    )
    canvas = Image.new("RGB", (1400, ((len(PAGES) + 1) // 2) * 234), (237, 243, 247))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 17)
    for i, (pid, title, _, _) in enumerate(PAGES):
        im = Image.open(SHOTS / "1920x1080" / f"{i+1:02d}-{pid}.png").convert("RGB")
        im.thumbnail((678, 198))
        x = (i % 2) * 700 + 10
        y = (i // 2) * 234 + 5
        canvas.paste(im, (x, y))
        draw.text((x, y + 200), f"{i+1:02d}　{title}", font=font, fill="#20394e")
    canvas.save(DOC / "十页实机总览.jpg", quality=90)
    # Keep successful test records and actual interaction screenshots, not abandoned developer profiles.
    proof = E / "浏览器验收"
    proof.mkdir(exist_ok=True)
    for name, pred in [
        ("布局", lambda x: "layout-only" in " ".join(x["args"])),
        ("交互", lambda x: "interactions-only" in " ".join(x["args"])),
        ("任务", lambda x: "--jobs" in x["args"]),
        ("完整", lambda x: x["args"] == ["--jobs"] and len(x["results"]) == 2),
    ]:
        candidates = [(p, j) for p, j in runs if pred(j)]
        if not candidates:
            continue
        selected, summary = candidates[-1]
        dest = proof / name
        dest.mkdir(exist_ok=True)
        shutil.copyfile(selected / "summary.json", dest / "summary.json")
        for wh in ("1920x1080", "1366x768"):
            for file in ("checks.json", "events.json", "pages.json"):
                source = selected / wh / file
                if source.is_file():
                    (dest / wh).mkdir(exist_ok=True)
                    shutil.copyfile(source, dest / wh / file)
        for file in (
            "model-picked.png",
            "model-box.png",
            "contact-faces-only.png",
            "dynamic-after.png",
            "job-static24-manifest.png",
        ):
            source = next(selected.rglob(file), None)
            if source:
                shutil.copyfile(source, dest / file)
    from server.app import openapi
    from core.registry import ENGINES

    (DOC / "openapi.json").write_text(
        json.dumps(openapi(), ensure_ascii=False, indent=2), encoding="utf8"
    )
    with (DOC / "算法能力表.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["引擎", "版本", "操作", "数据域", "运行状态", "输入角色", "原始支持或缺项"]
        )
        for e in ENGINES:
            c = e.record()
            w.writerow(
                [
                    c["engine_id"],
                    c["version"],
                    c["operation"],
                    ",".join(c["supported_data_kinds"]),
                    c["availability"],
                    ",".join(c["required_roles"]),
                    c.get("reason") or c["description"],
                ]
            )
    print("十页双尺度截图及手册生成", src.name)


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(ROOT))
    main()

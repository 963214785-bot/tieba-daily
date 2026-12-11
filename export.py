# -*- coding: utf-8 -*-
"""导出 Excel —— 把日报变成"能交付的东西"

为什么要有这一层：
  客户不会为一段 txt 付钱，但会为"能筛选、能排序、能画的表"付钱。
  同一个数据，换个壳，价格差好几倍。

这个模块只做一件事：把抓到的 Item 写成 .xlsx。
排版逻辑（openpyxl 的样式）都写在这里，主流程不用管。
"""

import os

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# 表头样式：深底白字 + 居中，这是"看起来专业"的最低成本做法
HEAD_FILL = PatternFill("solid", fgColor="2F5597")
HEAD_FONT = Font(color="FFFFFF", bold=True, size=11)
CENTER = Alignment(horizontal="center", vertical="center")

# 边框：细线，四边
THIN = Side(style="thin", color="D0D0D0")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _style_header(ws, ncols):
    """表头：上色、居中、加边框、冻结首行、加自动筛选。"""
    for c in range(1, ncols + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = HEAD_FILL
        cell.font = HEAD_FONT
        cell.alignment = CENTER
        cell.border = BOX
    ws.freeze_panes = "A2"                      # 滚动时表头不动
    ws.auto_filter.ref = ws.dimensions          # 每列都能点筛选


def _fit_width(ws, widths):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def write_xlsx(path, day, blocks, summary=""):
    """写一个 xlsx。

    blocks: [(源名, 是否成功, [Item...], 错误信息)]
    summary: AI 摘要（可空）。有的话单独放一张表，不混进数据表里。
    产出：
      汇总 —— 每个源一行，带条形图
      明细 —— 每条一行，带链接，能筛选排序
      今读 —— AI 摘要（有才建）
    """
    wb = Workbook()

    # ---------------------------------------------------------- 汇总
    ws = wb.active
    ws.title = "汇总"
    ws.append(["数据源", "条数", "状态", "备注"])

    for name, ok, items, err in blocks:
        ws.append([
            name,
            len(items),
            "正常" if ok else "失败",
            "" if ok else (err or "")[:120],
        ])

    _style_header(ws, 4)
    _fit_width(ws, [22, 10, 10, 60])
    for row in ws.iter_rows(min_row=2, max_col=4):
        for cell in row:
            cell.border = BOX
        row[1].alignment = CENTER       # 条数居中
        row[2].alignment = CENTER

    # 条形图：一眼看出哪个源产出多
    if len(blocks) >= 2:
        chart = BarChart()
        chart.title = "各数据源条数"
        chart.y_axis.title = "条数"
        chart.height = 7
        chart.width = 14
        data = Reference(ws, min_col=2, min_row=1, max_row=len(blocks) + 1)
        cats = Reference(ws, min_col=1, min_row=2, max_row=len(blocks) + 1)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.legend = None
        ws.add_chart(chart, "F2")

    # ---------------------------------------------------------- 明细
    wd = wb.create_sheet("明细")
    wd.append(["日期", "数据源", "排名", "标题", "作者", "热度", "浏览", "链接"])

    for name, ok, items, err in blocks:
        if not ok:
            continue
        for i, it in enumerate(items, 1):
            wd.append([
                day,
                name,
                i,
                it.title,
                it.author or "",
                it.hot or 0,
                it.extra.get("views", 0),
                it.url or "",
            ])

    _style_header(wd, 8)
    _fit_width(wd, [12, 14, 6, 60, 18, 8, 8, 46])

    # 明细行的处理：链接变超链接、正文左对齐、数字居中
    n_rows = wd.max_row
    for r in range(2, n_rows + 1):
        for c in range(1, 9):
            wd.cell(row=r, column=c).border = BOX
        wd.cell(row=r, column=1).alignment = CENTER          # 日期
        wd.cell(row=r, column=3).alignment = CENTER          # 排名
        wd.cell(row=r, column=6).alignment = CENTER          # 热度
        wd.cell(row=r, column=7).alignment = CENTER          # 浏览
        wd.cell(row=r, column=6).number_format = "0"         # 热度是数字，能排序
        wd.cell(row=r, column=7).number_format = "0"

        link = wd.cell(row=r, column=8)
        if link.value:
            link.hyperlink = link.value
            link.font = Font(color="0563C1", underline="single")

    # 按热度降序，让打开就是最有用的视图
    if n_rows > 2:
        wd.auto_filter.ref = f"A1:H{n_rows}"

    # ---------------------------------------------------------- 今读
    if summary:
        ws2 = wb.create_sheet("今读")       # 放最前面不好，Excel 里手动拖
        ws2["A1"] = f"{day} 今天怎么样"
        ws2["A1"].font = Font(bold=True, size=13)
        ws2["A2"] = summary
        ws2["A2"].alignment = Alignment(wrap_text=True, vertical="top")
        ws2.column_dimensions["A"].width = 90
        ws2.row_dimensions[2].height = 120
        # 补一下数据来源，避免脱离上下文看不懂
        ws2["A4"] = "（本段由 AI 根据当天标题生成，仅供速览；具体条目见「明细」）"
        ws2["A4"].font = Font(size=9, color="888888")

    tmp = path + ".tmp"
    wb.save(tmp)
    os.replace(tmp, path)
    return path

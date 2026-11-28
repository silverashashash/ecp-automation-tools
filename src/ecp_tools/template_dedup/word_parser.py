# coding=utf-8
"""Parse the three-column review-detail Word format used by ETP tools.

Migrated from Mac legacy commit 558aaa00 on 2026-09-02.  Only the parser and
tree conversion are retained; the legacy CLI and standalone workbook writer are
intentionally omitted.

Word 里是一张 3 列表：项目 | 评审要素 | 评审内容。
- 「项目」= 一级标题（不打分）。合并单元格留空时归属上一项目。
- 「评审要素」= 二级评分细则（打分）。名字尾部的（低-高）解析成 最高分/最低分。
- 「评审内容」= 评分说明（ETP 当前抓到的加要素接口里暂无对应字段，先留在 Excel 里备查）。

"""
import re
import zipfile
from xml.etree import ElementTree as ET

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
NS = {'w': W}

# 生成的 Excel 表头（顺序即列序），与建模板工具读取的字段一一对应。
# 树形：只有叶子（最后一级）是评分细则=是，其余上级都是标题。任意深度靠「层级」列表达。
COLS = ['层级', '要素名称', '评分细则', '扣分项', '可改默认分',
        '默认分', '要素分类', '分数类型', '最高分', '最低分', '级差', '分数序列', 'AI分数类型']

# 尾部范围：（7-12）/（0-3）/（-4-0）/(2~5)，全角半角都认。第一个数可为负。
RANGE_RE = re.compile(r'[（(]\s*(-?\d+(?:\.\d+)?)\s*[-~至]\s*(-?\d+(?:\.\d+)?)\s*[）)]\s*$')


def cell_text(tc):
    """取单元格文本，多段落用换行拼。"""
    lines = []
    for p in tc.findall('.//w:p', NS):
        t = ''.join(n.text or '' for n in p.findall('.//w:t', NS))
        lines.append(t)
    return '\n'.join(x for x in lines if x).strip()


def norm(s):
    """折叠换行/多空白为单空格（Word 单元格里的软换行会混进要素名）。"""
    return re.sub(r'\s+', ' ', s or '').strip()


def split_range(name):
    """从名字尾部剥出（低-高），返回 (清洗后的名字, 最低分, 最高分)。没有范围则原样返回。"""
    m = RANGE_RE.search(name)
    if not m:
        return name.strip(), '', ''
    low, high = m.group(1), m.group(2)
    clean = name[:m.start()].strip()
    return clean, low, high


def parse_docx(path):
    """读 docx 第一张表，返回行列表 [[项目, 评审要素, 评审内容], ...]（不含表头行）。"""
    xml = zipfile.ZipFile(path).read('word/document.xml').decode('utf-8')
    tbl = ET.fromstring(xml).find('.//w:tbl', NS)
    if tbl is None:
        raise ValueError('Word 里没找到表格')
    rows = []
    for tr in tbl.findall('w:tr', NS):
        cells = [cell_text(tc) for tc in tr.findall('w:tc', NS)]
        # 补齐到 3 列
        cells = (cells + ['', '', ''])[:3]
        rows.append(cells)
    # 去掉表头行（首行含"项目"/"评审"）
    if rows and ('项目' in rows[0][0] or '评审' in rows[0][1]):
        rows = rows[1:]
    return rows


def score_fields(low, high):
    """由区间生成打分字段：扣分项(负区间)→最高分取负端绝对值、最低分0；默认分=最高分。"""
    is_minus = (low != '' and float(low) < 0) or (high != '' and float(high) < 0)
    if is_minus:                                       # 如 (-4,0) → 扣分项，最高分 4、最低分 0
        hi = abs(min(float(low or 0), float(high or 0)))
        hi = int(hi) if float(hi).is_integer() else hi
        highest, lowest, minus = str(hi), '0', '是'
    else:
        highest, lowest, minus = high, low, '否'
    return {
        '评分细则': '是', '扣分项': minus, '可改默认分': '是',
        '默认分': highest, '要素分类': '其他', '分数类型': '级差',
        '最高分': highest, '最低分': lowest, '级差': '0.1', '分数序列': '',
        'AI分数类型': '主观分',
    }


def build_tree_rows(table_rows):
    """把 3 列表格摊平成 Excel 行：L1 项目(标题) / L2 评审要素(标题) / L3 评审内容(评分细则)。

    通用规则：只有最后一级是打分项。这里评审内容(L3)是叶子→打分；分值来自评审要素(L2)名字尾部的区间。
    若某行评审内容为空，则退化为 L2 评审要素当叶子打分。
    """
    out = []
    last_proj = None
    for proj, elem, content in table_rows:
        proj, elem, content = norm(proj), norm(elem), norm(content)
        if not (proj or elem or content):              # 整行空白：跳过
            continue
        if proj and proj != last_proj:                 # 新项目 → L1 标题（名字保留原样含区间）
            out.append({'层级': 1, '要素名称': proj, '评分细则': '否'})
            last_proj = proj
        _, low, high = split_range(elem)               # 只取区间喂给打分行，名字保留原样
        if content and elem:                           # L2 评审要素=标题，L3 评审内容=打分项
            out.append({'层级': 2, '要素名称': elem, '评分细则': '否'})
            row = {'层级': 3, '要素名称': content}
            row.update(score_fields(low, high))
            out.append(row)
        elif elem or content:                          # 只有一个非空 → 它当叶子打分挂 L1
            row = {'层级': 2, '要素名称': elem or content}
            row.update(score_fields(low, high))
            out.append(row)
    return out


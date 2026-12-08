import argparse
import collections
import fcntl
import json
import os
import re
import sqlite3
import time
from pathlib import Path
import pymupdf

_SERVER_ROOT = Path('/home/ubuntu/knowledge/pingan/知识库')
ROOT = _SERVER_ROOT if _SERVER_ROOT.exists() else Path(__file__).resolve().parent / '知识库'
BASE = ROOT.parent
DB = BASE / 'knowledge.sqlite'
CATALOG_PATH = BASE / 'product_catalog.json'
LOG_PATH = BASE / 'auto_ingest.log'
LOCK_PATH = Path('/tmp/pingan-kb-ingest.lock')


def log_event(event):
    event['ts'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    with LOG_PATH.open('a', encoding='utf-8') as f:
        f.write(json.dumps(event, ensure_ascii=False) + '\n')


def clean_clause_pages(doc):
    blocks = []
    for pg in doc:
        lines = []
        for raw in pg.get_text().splitlines():
            s = raw.strip()
            if not s:
                if lines and lines[-1] != '':
                    lines.append('')
                continue
            if s in ('请扫描以查询验证条款', '阅读指引') or re.fullmatch(r'第\s*\d+\s*页\s*(?:[/共]\s*\d+\s*页)?', s):
                continue
            if re.fullmatch(r'平安人寿〔\d{4}〕[\u4e00-\u9fff]+\d+号', s):
                continue
            lines.append(s)
        # 合并明显被 PDF 换行打断的非标题短行
        merged = []
        for l in lines:
            if not l:
                merged.append('')
            elif re.match(r'^(\d+\.\d+\s|\d+\.\s|（[一二三四五六七八九十]+）|[①②③④⑤]|注[:：])', l):
                merged.append(l)
            elif merged and merged[-1] and not re.search(r'[。！？：；:;.]$', merged[-1]) and len(merged[-1]) > 14:
                merged[-1] += l
            else:
                merged.append(l)
        blocks.append('\n'.join(merged))
    text = '\n\n'.join(blocks).strip()
    # 将一级/二级条文编号提升为 Markdown 标题，便于检索切段
    out_lines = []
    for line in text.splitlines():
        m2 = re.match(r'^(\d+\.\d+)\s+(.+)$', line)
        m1 = re.match(r'^(\d+\.)\s+(.+)$', line)
        if m2 and len(line) < 40 and not re.search(r'[。，；]$', line):
            out_lines.append(f'### {m2.group(1)} {m2.group(2)}')
        elif m1 and len(line) < 35 and not re.search(r'[。，；]$', line):
            out_lines.append(f'## {m1.group(1)} {m1.group(2)}')
        else:
            out_lines.append(line)
    return '\n'.join(out_lines)


def clean_rate_pages(doc):
    out = []
    for idx, pg in enumerate(doc, 1):
        lines = [l.strip() for l in pg.get_text().splitlines() if l.strip()]
        out.append(f'### 第 {idx} 页\n\n```\n' + '\n'.join(lines) + '\n```')
    return '\n\n'.join(out)


def upsert_sqlite(md_path):
    con = sqlite3.connect(DB)
    pstr = str(md_path)
    con.execute('DELETE FROM files WHERE path=?', (pstr,))
    con.execute('DELETE FROM sections WHERE path=?', (pstr,))
    con.execute('DELETE FROM search WHERE path=?', (pstr,))
    con.execute('INSERT INTO files VALUES(?,?,?)', (pstr, md_path.name, '.md'))

    heading = md_path.stem
    lines = []
    chunks = 0

    def save():
        nonlocal chunks
        content = '\n'.join(lines).strip()
        if not content:
            return
        con.execute('INSERT INTO sections(path,heading,content) VALUES(?,?,?)', (pstr, heading, content))
        con.execute('INSERT INTO search VALUES(?,?,?)', (pstr, heading, content))
        chunks += 1

    for line in md_path.read_text(encoding='utf-8-sig').splitlines():
        m = re.match(r'^(#{1,6})\s+(.+)', line)
        if m:
            save()
            lines = []
            heading = m.group(2)
        if sum(map(len, lines)) > 3000:
            save()
            lines = []
        lines.append(line)
    save()
    con.commit()
    con.close()
    return chunks


def update_catalog(product, plan_code, actual_code, version_no, clause_flag, rate_flag):
    cat = json.loads(CATALOG_PATH.read_text(encoding='utf-8')) if CATALOG_PATH.exists() else {}
    if product not in cat:
        cat[product] = {
            'planCode': plan_code or actual_code,
            'actualPlanCode': actual_code or plan_code,
            'versionNo': version_no,
            'officialName': product,
            'clauseContent': clause_flag or '1',
            'premAttachment': rate_flag or '1',
        }
        CATALOG_PATH.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--pdf', required=True)
    p.add_argument('--product', required=True)
    p.add_argument('--kind', choices=['保险条款', '费率表'], required=True)
    p.add_argument('--plan-code', default='')
    p.add_argument('--actual-code', default='')
    p.add_argument('--version', default='')
    p.add_argument('--sccode', default='')
    p.add_argument('--clause-flag', default='1')
    p.add_argument('--rate-flag', default='1')
    args = p.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        log_event({'status': 'ERR_NO_PDF', 'product': args.product, 'pdf': str(pdf_path)})
        return

    doc = pymupdf.open(pdf_path)
    raw_text = ''.join(pg.get_text() for pg in doc)
    non_ws = len(re.sub(r'\s+', '', raw_text))
    if non_ws < 200:
        log_event({'status': 'SKIP_SCANNED', 'product': args.product, 'kind': args.kind, 'chars': non_ws, 'pdf': str(pdf_path)})
        return

    safe_prod = re.sub(r'[\\/:*?"<>|]+', '_', args.product)
    target_name = f'{safe_prod}-{args.kind}.md'

    with LOCK_PATH.open('w') as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        prod_root = ROOT / '产品'
        if any(prod_root.rglob(target_name)):
            log_event({'status': 'SKIP_EXISTS', 'product': args.product, 'kind': args.kind})
            return

        auto_dir = prod_root / '自动收录'
        auto_dir.mkdir(parents=True, exist_ok=True)
        dest_md = auto_dir / target_name

        body = clean_clause_pages(doc) if args.kind == '保险条款' else clean_rate_pages(doc)
        kw = f'{args.product}、{args.kind}'
        info = [
            f'# {args.product}{args.kind}',
            '',
            '## 文档信息',
            '',
            '- 保险公司：中国平安人寿保险股份有限公司',
            f'- 对应产品：{args.product}',
            f'- 险种代码：{args.plan_code or args.actual_code}',
            f'- 版本号：{args.version}',
        ]
        if args.sccode:
            info.append(f'- 条款编号：{args.sccode}')
        info += [
            '- 来源状态：官网自动转制（待人工复核）',
            '- 官方来源：life.pingan.com/ilife-home/product/getPlanClausePdf',
            '',
            f'**检索关键词：** {kw}。',
            '',
            body,
            '',
        ]
        dest_md.write_text('\n'.join(info), encoding='utf-8')
        update_catalog(args.product, args.plan_code, args.actual_code, args.version, args.clause_flag, args.rate_flag)
        chunks = upsert_sqlite(dest_md) if DB.exists() else 0
        log_event({'status': 'INGESTED', 'product': args.product, 'kind': args.kind, 'md': str(dest_md), 'chunks': chunks, 'chars': non_ws})


if __name__ == '__main__':
    main()

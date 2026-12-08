import argparse
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

_SERVER_ROOT = Path('/home/ubuntu/knowledge/pingan/知识库')
ROOT = _SERVER_ROOT if _SERVER_ROOT.exists() else Path(__file__).resolve().parent / '知识库'
DB = ROOT.parent / 'knowledge.sqlite'

DECISIONS_URL = 'https://generativelanguage.googleapis.com/v1beta/decisions'
DECISIONS_MODEL = 'gemini-decision-1'
HTTP_TIMEOUT = 12
OFFICIAL_TIMEOUT = 20
ARCHIVE_DIR = '已停售归档'
ARCHIVE_PENALTY = 1.2
MAX_RERANK = 16
NO_RERANK = False
NO_OFFICIAL = False

OFFICIAL_LIST_URL = 'https://life.pingan.com/ilife-home/product/getProductList'
OFFICIAL_PDF_URL = 'https://life.pingan.com/ilife-home/product/getPlanClausePdf'
OFFICIAL_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Referer': 'https://life.pingan.com/gongkaixinxipilu/baoxianchanpinmulujitiaokuan.jsp',
}
OFFICIAL_TMP_DIR = Path(os.environ.get('PINGAN_OFFICIAL_PDF_DIR', '/tmp/pingan-official-pdf'))
GENERIC_TOKENS = {'平安', '保险', '人寿', '条款', '保险条款', '费率', '费率表', '原文件', '原件', '分红', '分红型', '终身', '终身寿险', '医疗', '医疗保险', '年金', '年金保险', '附加', '两全', '重疾'}

# 别名/简称 -> 文件路径中的产品片段。命中别名时，这些产品一定进入候选池。
PRODUCT_ALIASES = {
    '御享禧越分红': ['御享禧越终身寿险'],
    '御享禧越终身': ['御享禧越终身寿险'],
    '御享禧越终生': ['御享禧越终身寿险'],
    '御享禧越养老': ['御享禧越养老年金'],
    '御享禧越年金': ['御享禧越养老年金'],
    '御享禧越': ['御享禧越终身寿险', '御享禧越养老年金'],
    '御享分红26': ['御享金越（2026）'],
    '御享金越终身': ['御享金越（2026）'],
    '御享金越年金': ['御享金越年金'],
    '御享金越': ['御享金越（2026）', '御享金越年金'],
    '安医保颐享': ['安医保（颐享版'],
    'e生保颐享': ['安医保（颐享版'],
    '安医保悦享': ['安医保（悦享版'],
    'e生保悦享': ['安医保（悦享版'],
    '安医保尊享易核': ['安医保（尊享易核版'],
    '安医保尊享': ['安医保（尊享版', '安医保（尊享易核版'],
    '安医保易核': ['安医保（易核26'],
    '易核26': ['安医保（易核26'],
    'e生保惠享': ['e生保（惠享版'],
    'e生保加享': ['e生保（加享版'],
}
ARCHIVE_HINT = re.compile(r'金越|御享分红26|停售|下架|归档|历史版|旧版|老保单')
FILLERS = ['发给我', '发我', '给我', '发一下', '发一份', '一份', '发送', '帮我', '麻烦', '请问', '谢谢', '请', '把', '的', '吧', '呢', '呀', '啊', '吗', '一下', '我要', '我想', '想要', '需要']
DOC_KINDS = ('保险条款', '费率表', '保障成本表')


def rebuild():
    if DB.exists():
        DB.unlink()
    con = sqlite3.connect(DB)
    con.execute('CREATE TABLE files(path TEXT PRIMARY KEY, name TEXT, extension TEXT)')
    con.execute('CREATE TABLE sections(id INTEGER PRIMARY KEY,path TEXT,heading TEXT,content TEXT)')
    con.execute("CREATE VIRTUAL TABLE search USING fts5(path UNINDEXED,heading,content,tokenize='trigram')")
    count = 0
    chunks = 0
    for file in sorted(ROOT.rglob('*')):
        if not file.is_file():
            continue
        con.execute('INSERT INTO files VALUES(?,?,?)', (str(file), file.name, file.suffix.lower()))
        count += 1
        if file.suffix.lower() != '.md':
            continue
        heading = file.stem
        lines = []

        def save():
            nonlocal chunks
            content = '\n'.join(lines).strip()
            if not content:
                return
            con.execute('INSERT INTO sections(path,heading,content) VALUES(?,?,?)', (str(file), heading, content))
            con.execute('INSERT INTO search VALUES(?,?,?)', (str(file), heading, content))
            chunks += 1

        for line in file.read_text(encoding='utf-8-sig').splitlines():
            match = re.match(r'^(#{1,6})\s+(.+)', line)
            if match:
                save()
                lines = []
                heading = match.group(2)
            if sum(map(len, lines)) > 3000:
                save()
                lines = []
            lines.append(line)
        save()
    con.commit()
    con.close()
    print(json.dumps({'files': count, 'markdown': len(list(ROOT.rglob('*.md'))), 'pdf_content_indexed': 0, 'chunks': chunks}, ensure_ascii=False))


# ---------------------------------------------------------------- Gemini Decisions

def _api_key():
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if key:
        return key
    for env in (Path.home() / '.hermes' / '.env', Path('/home/ubuntu/.hermes/.env')):
        try:
            for line in env.read_text(encoding='utf-8', errors='ignore').splitlines():
                if line.startswith('GEMINI_API_KEY='):
                    return line.split('=', 1)[1].strip().strip('"').strip("'")
        except OSError:
            continue
    return ''


def decide(text, questions):
    """调用 gemini-decision-1。任何失败返回 None，调用方必须有本地兜底。"""
    key = _api_key()
    if not key or NO_RERANK:
        return None
    body = json.dumps({'model': DECISIONS_MODEL, 'input': text, 'questions': questions}, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(DECISIONS_URL, data=body, method='POST',
                                 headers={'x-goog-api-key': key, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode('utf-8')).get('answers')
    except (urllib.error.URLError, OSError, ValueError):
        return None


REL_CRITERIA = {
    '0': '完全无关，或明显是另一款产品/另一类资料',
    '1': '同系列但不是用户要的产品，或已停售归档的旧产品',
    '2': '相关，但不是最能回答问题/满足需求的内容',
    '3': '精准命中用户指向的产品和核心问点',
}


def rerank(query, items):
    """items: 候选文本列表。返回 [(score 0-3, confidence)]；失败返回 None。"""
    items = items[:MAX_RERANK]
    if not items:
        return []
    lines = [f'[c{i}] {t}' for i, t in enumerate(items)]
    questions = {
        f'c{i}': {'type': 'choice', 'instructions': f'候选[c{i}]对回答用户问题、满足用户需求的相关度', 'criteria': REL_CRITERIA}
        for i in range(len(items))
    }
    answers = decide('用户消息：' + query + '\n\n候选列表：\n' + '\n'.join(lines), questions)
    if not answers:
        return None
    out = []
    for i in range(len(items)):
        a = answers.get(f'c{i}')
        if not a or 'probabilities' not in a:
            return None
        score = sum(int(k) * float(p) for k, p in a['probabilities'].items())
        out.append((score, float(a.get('confidence', 0))))
    return out


EXACT_CRITERIA = {
    '0': '完全无关，或明显是名字部分相似的另一款产品（例如 平安福 vs 平安福满分、守护星 vs 守护百分百、御享财富 vs 御享禧越）',
    '1': '同系列但年份或形态不同，或大概率不是用户点名的同一款产品',
    '2': '极可能是目标产品，但名称、简称或版本号略有省略',
    '3': '明确就是用户点名的同一款产品（含已知险种简称、别名或已更名对应产品）',
}


def alias_hint_for(product_name):
    aliases = []
    for alias, stems in PRODUCT_ALIASES.items():
        if any(st in product_name for st in stems) and alias not in product_name:
            aliases.append(alias)
    return (' [已知别名/原名: ' + ', '.join(aliases[:4]) + ']') if aliases else ''


def verify_and_rank_products(query, candidate_labels):
    """一次 Decisions 调用完成打分 + 是否存在同一款产品 + 是否存在多版本歧义。"""
    labels = candidate_labels[:14]
    if not labels:
        return None, 0.0, 0.0
    lines = [f'[c{i}] {t}' for i, t in enumerate(labels)]
    questions = {
        f'c{i}': {'type': 'choice', 'instructions': f'候选[c{i}]与用户点名产品的匹配程度', 'criteria': EXACT_CRITERIA}
        for i in range(len(labels))
    }
    questions['has_exact_match'] = {
        'type': 'noul',
        'instructions': '候选中是否存在与用户明确指定的同一款产品（含已知简称/原名/更名产品；注意：不同年份如2024 vs 2025，或不同词根如平安福 vs 福满分、守护星 vs 守护百分百，不算同一款产品）？',
    }
    questions['is_ambiguous'] = {
        'type': 'noul',
        'instructions': '用户只说了宽泛系列名（未定具体年份或具体版本），且候选中存在多个年份/形态都可能符合、必须请用户先确认版本？',
    }
    answers = decide('用户消息：' + query + '\n\n候选产品：\n' + '\n'.join(lines), questions)
    if not answers or 'has_exact_match' not in answers or 'is_ambiguous' not in answers:
        return None, 0.0, 0.0
    scores = []
    for i in range(len(labels)):
        a = answers.get(f'c{i}')
        if not a or 'probabilities' not in a:
            return None, 0.0, 0.0
        scores.append(sum(int(k) * float(p) for k, p in a['probabilities'].items()))
    return scores, float(answers['has_exact_match']['noul']), float(answers['is_ambiguous']['noul'])


# ---------------------------------------------------------------- intent

INTENT_QUESTIONS = {
    'is_file_request': {
        'type': 'noul',
        'instructions': '这条用户消息是否在索要或要求发送保险条款、费率表、原文件、PDF、基本法、服务手册、全景图等文件附件？'},
    'intent_mode': {
        'type': 'choice',
        'instructions': '判断这条用户消息的核心意图',
        'criteria': {
            'send_files_only': '仅索要条款/费率表/原文件/PDF/基本法/服务手册/全景图等文件，没有要求解释、计算、比较、总结、摘录或具体数值',
            'qa_and_files': '既要求解释、计算、比较、总结或回答具体规则问题，又明确要求发送原文件或附件',
            'qa_only': '询问产品责任、等待期、红利、领取、核保、费率试算、产品对比、权益细则或基本法规则，没有索要文件附件',
            'non_kb': '日常问候、闲聊、确认回复，或与平安保险产品、权益、基本法资料无关',
        }},
    'file_kind': {
        'type': 'choice',
        'instructions': '用户索要的是哪类文件；没有索要文件则选 other',
        'criteria': {
            'clause': '保险条款/原文件',
            'rate': '费率表/保障成本表/费率信息',
            'clause_and_rate': '同时索要条款和费率表',
            'basic_law': '基本法或新人津贴管理办法',
            'service_map': '客户权益/服务全景图/权益地图',
            'product_map': '产品全景图/产品目录/产品分类图',
            'handbook': '健康服务手册（安有医、御享国医等）',
            'other': '没有索要文件，或其他资料',
        }},
    'wants_archived': {
        'type': 'noul',
        'instructions': '用户是否明确点名已停售/下架产品或历史旧版本（如御享金越、旧版基本法、老保单）？'},
}


def heuristic_intent(text):
    file_word = re.search(r'条款|费率|原文件|pdf|PDF|基本法|全景图|手册|文件|附件|资料', text)
    ask = re.search(r'发|给我|要|来一份|下载|传|看看', text)
    explain = re.search(r'多少|怎么|如何|为什么|计算|比较|对比|区别|总结|解释|[?？]|几天|几年|算|是否|能不能|会不会', text)
    known = any(a in text.lower() for a in PRODUCT_ALIASES) or re.search(r'平安|保险|条款|基本法|安医保|e生保|权益|分红|年金', text, re.I)
    if file_word and ask and not explain:
        mode = 'send_files_only'
    elif file_word and ask and explain:
        mode = 'qa_and_files'
    elif known:
        mode = 'qa_only'
    else:
        mode = 'non_kb'
    if re.search(r'基本法|津贴', text):
        kind = 'basic_law'
    elif re.search(r'产品全景|产品目录|产品分类|产品地图', text):
        kind = 'product_map'
    elif re.search(r'服务全景|权益地图|客户权益', text):
        kind = 'service_map'
    elif re.search(r'手册', text):
        kind = 'handbook'
    elif re.search(r'条款', text) and re.search(r'费率', text):
        kind = 'clause_and_rate'
    elif re.search(r'费率|保障成本', text):
        kind = 'rate'
    elif re.search(r'条款|原文件|pdf|PDF', text):
        kind = 'clause'
    else:
        kind = 'other'
    return mode, kind


def classify_intent(text):
    archived_re = bool(ARCHIVE_HINT.search(text))
    answers = decide(text, INTENT_QUESTIONS)
    if answers and all(k in answers for k in INTENT_QUESTIONS):
        mode = answers['intent_mode']['choice']
        kind = answers['file_kind']['choice']
        if mode in ('send_files_only', 'qa_and_files') and kind == 'other':
            kind = heuristic_intent(text)[1]
        return {
            'source': DECISIONS_MODEL,
            'is_file_request': round(float(answers['is_file_request']['noul']), 3),
            'intent_mode': mode,
            'intent_confidence': round(float(answers['intent_mode']['confidence']), 3),
            'file_kind': kind,
            'wants_archived': archived_re or float(answers['wants_archived']['noul']) > 0.5,
        }
    mode, kind = heuristic_intent(text)
    return {'source': 'heuristic', 'is_file_request': 1.0 if mode in ('send_files_only', 'qa_and_files') else 0.0,
            'intent_mode': mode, 'intent_confidence': None, 'file_kind': kind, 'wants_archived': archived_re}


# ---------------------------------------------------------------- recall helpers

def alias_stems(text):
    low = text.lower()
    stems, hit = [], []
    for key in sorted(PRODUCT_ALIASES, key=len, reverse=True):
        if key.lower() in low:
            if any(key.lower() in h.lower() for h in hit):
                continue
            hit.append(key)
            for s in PRODUCT_ALIASES[key]:
                if s not in stems:
                    stems.append(s)
    return stems, hit


def topic_of(text, hits):
    t = text
    for h in hits:
        t = re.sub(re.escape(h), ' ', t, flags=re.I)
    for f in sorted(FILLERS, key=len, reverse=True):
        t = t.replace(f, ' ')
    return t


def shingles(text, n=3, cap=40):
    out = []
    for part in re.split(r'[^\w]+', text):
        for i in range(max(0, len(part) - n + 1)):
            s = part[i:i + n]
            if s not in out:
                out.append(s)
    return out[:cap]


def fts_or(shs):
    return ' OR '.join('"' + s.replace('"', '""') + '"' for s in shs)


def is_archived(path):
    return ARCHIVE_DIR in str(path)


def connect():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def coarse_sections(con, query, limit):
    pool = {}

    def add(rows):
        for r in rows:
            key = (r['path'], r['heading'])
            if key not in pool:
                pool[key] = dict(r)

    stems, hits = alias_stems(query)
    topic = topic_of(query, hits)
    sh2 = shingles(topic, n=2, cap=30)
    shs = shingles(topic, n=3, cap=40)
    # 命中别名时，直接对该产品所有章节做 2/3-gram 粗排，绕开 FTS5 LIMIT+LIKE 截断陷阱
    tokens = list(dict.fromkeys([t for t in re.split(r'\s+', topic) if len(t) >= 2] + shs + sh2))
    for stem in stems:
        prod_rows = con.execute(
            "SELECT path,heading,content FROM sections WHERE path LIKE ? AND path LIKE '%.md'",
            (f'%{stem}%',),
        ).fetchall()
        scored = []
        for idx, r in enumerate(prod_rows):
            hay = f"{Path(r['path']).name}\n{r['heading']}\n{r['content']}"
            s = sum(len(t) * (3 if t in r['path'] or t in r['heading'] else 1) for t in tokens if t in hay)
            scored.append((s, -idx, r))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        add([r for _, _, r in scored[:8]])
    terms = [t for t in re.split(r'\s+', query.strip()) if t]
    fts_terms = [t for t in terms if len(t) >= 3]
    if fts_terms:
        expr = ' AND '.join('"' + t.replace('"', '""') + '"' for t in fts_terms)
        try:
            add(con.execute('SELECT path,heading,content FROM search WHERE search MATCH ? ORDER BY bm25(search) LIMIT ?', (expr, limit)).fetchall())
        except sqlite3.OperationalError:
            pass
    if len(pool) < limit and shs:
        add(con.execute('SELECT path,heading,content FROM search WHERE search MATCH ? ORDER BY bm25(search) LIMIT ?', (fts_or(shs), limit)).fetchall())
    if not pool and terms:
        clauses = ' AND '.join('(content LIKE ? OR heading LIKE ? OR path LIKE ?)' for _ in terms)
        add(con.execute('SELECT path,heading,content FROM sections WHERE ' + clauses + ' LIMIT ?',
                        [*[f'%{t}%' for t in terms for _ in range(3)], limit]).fetchall())
    return list(pool.values())


def search_sections(query, limit, wants_archived=None):
    con = connect()
    if wants_archived is None:
        wants_archived = bool(ARCHIVE_HINT.search(query))
    cands = coarse_sections(con, query, max(limit * 3, 18))
    con.close()
    if not wants_archived:
        cands.sort(key=lambda c: is_archived(c['path']))
    cands = cands[:MAX_RERANK]
    texts = [f"{'【已停售归档】' if is_archived(c['path']) else ''}{Path(c['path']).stem} | {c['heading']} | {c['content'][:220].replace(chr(10), ' ')}" for c in cands]
    scores = rerank(query, texts)
    out = []
    for i, c in enumerate(cands):
        item = {'path': c['path'], 'heading': c['heading'], 'excerpt': c['content'][:500], 'archived': is_archived(c['path'])}
        if scores:
            s, conf = scores[i]
            item['decision_score'] = round(s, 3)
            item['decision_confidence'] = round(conf, 3)
            item['_rank'] = s - (0 if wants_archived or not item['archived'] else ARCHIVE_PENALTY)
        else:
            item['_rank'] = -i
        out.append(item)
    out.sort(key=lambda x: x['_rank'], reverse=True)
    for o in out:
        o.pop('_rank')
    return out[:limit]


# ---------------------------------------------------------------- files

def doc_kind(name):
    stem = Path(name).stem
    for k in DOC_KINDS:
        if stem.endswith('-' + k):
            return k
    if '服务手册' in stem:
        return '服务手册'
    return 'other'


def product_base(name):
    stem = Path(name).stem
    for k in DOC_KINDS:
        if stem.endswith('-' + k):
            return stem[:-(len(k) + 1)]
    return stem


def all_files(con):
    return [dict(r) for r in con.execute('SELECT path,name,extension FROM files').fetchall()]


def file_candidates(rows, query):
    stems, hits = alias_stems(query)
    shs = shingles(topic_of(query, hits))
    terms = [t for t in re.split(r'\s+', query.strip()) if t]
    scored = []
    for r in rows:
        s = 0.0
        if terms and all(t in r['name'] for t in terms):
            s += 100
        if any(st in r['path'] for st in stems):
            s += 50
        s += sum(1 for sh in shs if sh in r['name'])
        if s > 0:
            scored.append((s, r))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored]


def media(path):
    return 'MEDIA:' + str(path)


def find_one(rows, *needles, ext=None):
    for r in rows:
        if all(n in r['name'] for n in needles) and (ext is None or r['extension'] == ext) and not is_archived(r['path']):
            return r
    return None


def select_files(query, file_kind, wants_archived):
    con = connect()
    rows = all_files(con)
    con.close()
    # 固定规则，和 AGENTS.md 一致
    if file_kind == 'basic_law' and not wants_archived:
        a = find_one(rows, '基本管理办法', '（2027', ext='.pdf')
        b = find_one(rows, '新人津贴管理办法', '（2027', ext='.pdf')
        found = [r['path'] for r in (a, b) if r]
        return {'files': found, 'missing_files': [] if len(found) == 2 else ['基本法 2027 PDF 不完整'], 'product': '基本法（2027版）'}
    if file_kind == 'service_map':
        r = find_one(rows, '服务全景图', ext='.pdf')
        return {'files': [r['path']] if r else [], 'missing_files': [] if r else ['服务全景图.pdf'], 'product': '服务全景图'}
    if file_kind == 'product_map':
        r = find_one(rows, '产品全景图', ext='.png')
        return {'files': [r['path']] if r else [], 'missing_files': [] if r else ['产品全景图.png'], 'product': '产品全景图'}

    wanted = {'clause': ['保险条款'], 'rate': ['费率表', '保障成本表'], 'clause_and_rate': ['保险条款', '费率表', '保障成本表'],
              'handbook': ['服务手册']}.get(file_kind, ['保险条款', '费率表', '保障成本表', '服务手册'])
    bases = {}
    for r in file_candidates(rows, query):
        if r['extension'] not in ('.pdf', '.md') or doc_kind(r['name']) == 'other':
            continue
        if is_archived(r['path']) and not wants_archived:
            continue
        bases.setdefault(product_base(r['name']), []).append(r)
    if not bases:
        return {'files': [], 'missing_files': [], 'product': None, 'near_matches': [], 'note': '本地知识库未找到匹配产品文件'}
    names = list(bases)[:14]
    labels = [
        ('【已停售归档】' if any(is_archived(r['path']) for r in bases[n]) else '') + n + alias_hint_for(n)
        for n in names
    ]
    scores, has_exact, is_ambig = verify_and_rank_products(query, labels)
    if scores is not None:
        order = sorted(range(len(names)), key=lambda i: -scores[i])
        best_idx = order[0]
        best_score = scores[best_idx]
        second_score = scores[order[1]] if len(order) > 1 else 0.0
        best = names[best_idx]
        near = [names[i] for i in order[:3]]
        ambig_tie = (is_ambig >= 0.65 and second_score >= 2.0 and (best_score - second_score) <= 0.3)
        if best_score < 2.2 or has_exact < 0.65 or ambig_tie:
            return {
                'files': [],
                'missing_files': [],
                'product': None,
                'near_matches': near,
                'match_score': round(best_score, 3),
                'has_exact_match': round(has_exact, 3),
                'is_ambiguous': round(is_ambig, 3),
                'note': '本地知识库未精确匹配到该产品，已拒识防误发',
            }
    else:
        # 无 Gemini Decisions 时的离线兜底：必须命中已知别名或含有区分度的 3+ 字特征词
        stems, _ = alias_stems(query)
        cleaned = re.sub(r'[（()）\s，。！？?]', '', topic_of(query, []))
        for w in ('保险条款', '费率表', '保障成本表', '条款', '费率', '原文件', '原件', 'pdf', 'PDF', '文档', '文件', '附件', '资料'):
            cleaned = cleaned.replace(w, '')
        distinctive = [s for s in shingles(cleaned, n=3, cap=20) if s not in GENERIC_TOKENS]
        best = names[0]
        if not any(st in best for st in stems) and not any(d in best for d in distinctive):
            return {'files': [], 'missing_files': [], 'product': None, 'near_matches': names[:3], 'note': '离线模式下未精确匹配该产品'}

    folder = Path(bases[best][0]['path']).parent
    same = [r for r in rows if product_base(r['name']) == best and Path(r['path']).parent == folder]
    files, missing = [], []
    rate_found = False
    for kind in wanted:
        for ext in ('.pdf', '.md'):
            m = [r for r in same if doc_kind(r['name']) == kind and r['extension'] == ext]
            if m:
                files.append(m[0]['path'])
                if kind in ('费率表', '保障成本表'):
                    rate_found = True
            elif kind == '保险条款' or (kind == '费率表' and not any(doc_kind(r['name']) == '保障成本表' for r in same)):
                missing.append(f'{best}-{kind}{ext}')
    if rate_found:
        missing = [m for m in missing if '-费率表.' not in m]
    return {'files': files, 'missing_files': missing, 'product': best, 'archived': any(is_archived(f) for f in files)}


# ---------------------------------------------------------------- official Ping An API fallback

def extract_official_keywords(query):
    t = query
    for w in sorted(FILLERS + ['保险条款', '费率表', '保障成本表', '费率信息', '原文件', '原件', '条款', '费率', 'pdf', 'PDF', '文档', '文件', '附件', '资料', '版本', '官网', '公开信息', '下载', '查一下'], key=len, reverse=True):
        t = t.replace(w, ' ')
    t = re.sub(r'[（()）\[\]【】《》“”"\'，。！？?、\s]+', '', t).strip()
    if not t:
        return []
    out = [t]
    no_pa = t[2:] if t.startswith('平安') and len(t) > 2 else t
    if no_pa not in out:
        out.append(no_pa)
    # 官网年份多带全角括号如 平安御享财富（2025），去掉尾部年份数字才能查出全系
    base = re.sub(r'(?:19|20)\d{2}[版ⅡⅢ]*$', '', no_pa).strip()
    if base and base not in out and len(base) >= 2:
        out.append(base)
        if not base.startswith('平安'):
            out.append('平安' + base)
    return out


def query_official_products(keyword, sale_flag):
    payload = json.dumps({
        'isOrNotSale': sale_flag,
        'planSalesStatus': sale_flag,
        'sourceCode': 'ilife-core',
        'planCode': '',
        'planDesc': keyword,
        'isOnlyNew': 'N',
    }, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(
        OFFICIAL_LIST_URL,
        data=payload,
        method='POST',
        headers={**OFFICIAL_HEADERS, 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=OFFICIAL_TIMEOUT) as r:
            obj = json.loads(r.read().decode('utf-8', errors='replace'))
        return obj.get('DATA') or []
    except (urllib.error.URLError, OSError, ValueError):
        return []


def _official_pre_rank(items, query, kws, prefer_off_sale):
    q_years = set(re.findall(r'(?:19|20)\d{2}', query))
    clean_kw = kws[0] if kws else ''
    shs = shingles(re.sub(r'[（()）\s]', '', clean_kw), n=2, cap=30)

    def key(it):
        cn = it.get('clauseName') or ''
        s = 0.0
        for y in q_years:
            if y in cn:
                s += 50.0
        if clean_kw and clean_kw in cn.replace('（', '').replace('）', ''):
            s += 30.0
        s += sum(2.0 for sh in shs if sh in cn)
        is_off = (it.get('planSalesStatus') == '停售')
        if prefer_off_sale and is_off:
            s += 3.0
        elif not prefer_off_sale and not is_off:
            s += 3.0
        # 短名称通常更贴近主产品本身，避免长前缀干扰挤占前14名
        s -= 0.1 * len(cn)
        dt = it.get('endDate') or it.get('startDate') or ''
        return (-s, dt == '', dt)

    return sorted(items, key=key)[:14]


def _search_official_pool(query, kws, sale_flag):
    pool = {}
    for kw in kws:
        hits = query_official_products(kw, sale_flag)
        for it in hits:
            k = (it.get('actualPlanCode') or it.get('planCode', '').split('/')[0], it.get('versionNo', ''))
            if k not in pool:
                pool[k] = it
        if len(pool) >= 4:
            break
    return list(pool.values())


def _official_label(it):
    status = it.get('planSalesStatus') or '未知'
    dt = it.get('endDate') if status == '停售' else it.get('startDate')
    tag = f'已停售 {dt}' if status == '停售' and dt else status
    code = it.get('actualPlanCode') or it.get('planCode', '')
    return f"[{tag} | 代码:{code}] {it.get('clauseName', '')}"


def download_official_pdfs(item, file_kind):
    OFFICIAL_TMP_DIR.mkdir(parents=True, exist_ok=True)
    code = item.get('actualPlanCode') or item['planCode'].split('/')[0]
    ver = item['versionNo']
    cname = re.sub(r'[\\/:*?"<>|]+', '_', item['clauseName'])
    want = [('1', '保险条款', 'clauseContent')] if file_kind == 'clause' else (
        [('2', '费率表', 'premAttachment')] if file_kind == 'rate' else [('1', '保险条款', 'clauseContent'), ('2', '费率表', 'premAttachment')]
    )
    files, missing = [], []
    for atype, label, flag in want:
        if item.get(flag) != '1':
            missing.append(f'{cname}-{label}.pdf（官网未提供该附件）')
            continue
        url = f'{OFFICIAL_PDF_URL}?planCode={code}&versionNo={ver}&attachmentType={atype}'
        dest = OFFICIAL_TMP_DIR / f'{cname}-{label}.pdf'
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=OFFICIAL_HEADERS), timeout=60) as r:
                data = r.read()
            if data[:5] == b'%PDF-' and len(data) > 500:
                dest.write_bytes(data)
                files.append(str(dest))
            else:
                missing.append(f'{cname}-{label}.pdf（官网返回非 PDF 内容）')
        except (urllib.error.URLError, OSError):
            missing.append(f'{cname}-{label}.pdf（下载失败）')
    return files, missing


def official_fallback(query, file_kind, wants_archived):
    kws = extract_official_keywords(query)
    if not kws:
        return {'status': 'not_found', 'official_candidates': []}
    q_years = set(re.findall(r'(?:19|20)\d{2}', query))
    prefer_off = bool(wants_archived or any(int(y) <= 2025 for y in q_years))

    pool_y = _search_official_pool(query, kws, 'Y')
    ranked_y = _official_pre_rank(pool_y, query, kws, prefer_off)
    # 若在售无精确命中（或明确询问历史年份），补查停售库 N
    pool_n = []
    if not ranked_y or prefer_off:
        pool_n = _search_official_pool(query, kws, 'N')

    def evaluate(items):
        if not items:
            return None
        labels = [_official_label(it) for it in items]
        scores, has_exact, is_ambig = verify_and_rank_products(query, labels)
        if scores is None:
            return None
        order = sorted(range(len(items)), key=lambda i: -scores[i])
        return scores, has_exact, is_ambig, order

    # 第一轮：优先看在售（除非明确偏向历史停售）
    combined = (ranked_y + [it for it in pool_n if it not in ranked_y]) if not prefer_off else (pool_n + ranked_y)
    combined = _official_pre_rank(combined, query, kws, prefer_off)
    if not combined and not pool_n:
        pool_n = _search_official_pool(query, kws, 'N')
        combined = _official_pre_rank(pool_n, query, kws, True)
    if not combined:
        return {'status': 'not_found', 'official_candidates': []}

    ev = evaluate(combined)
    if ev is None:
        return {'status': 'ambiguous', 'official_candidates': [_official_label(it) for it in combined[:6]]}
    scores, has_exact, is_ambig, order = ev
    # 若仅查了 Y 没精确命中且还没查 N，再补查 N 重评一次
    if (scores[order[0]] < 2.2 or has_exact < 0.65) and not pool_n:
        pool_n = _search_official_pool(query, kws, 'N')
        if pool_n:
            combined = _official_pre_rank(pool_y + pool_n, query, kws, prefer_off)
            ev2 = evaluate(combined)
            if ev2 is not None:
                scores, has_exact, is_ambig, order = ev2

    top_items = [combined[i] for i in order[:6]]
    top_labels = [_official_label(it) for it in top_items]
    best = combined[order[0]]
    best_score = scores[order[0]]
    second_score = scores[order[1]] if len(order) > 1 else 0.0

    # 年份硬校验：用户指定了年份但最佳候选名称不含该年份，绝不强发错年份版本
    year_mismatch = bool(q_years and not any(y in (best.get('clauseName') or '') for y in q_years))
    ambig_tie = (len(order) > 1 and second_score >= 2.0 and (best_score - second_score) <= 0.3)

    if year_mismatch or is_ambig >= 0.65 or ambig_tie:
        if any(s >= 1.2 for s in scores):
            return {'status': 'ambiguous', 'official_candidates': top_labels}
        return {'status': 'not_found', 'official_candidates': top_labels[:4]}

    if best_score < 2.2 or has_exact < 0.65:
        return {'status': 'not_found', 'official_candidates': top_labels[:4]}

    files, missing = download_official_pdfs(best, file_kind)
    return {
        'status': 'found' if files else 'not_found',
        'product': best.get('clauseName'),
        'plan_code': best.get('planCode'),
        'version_no': best.get('versionNo'),
        'sccode': best.get('sccode'),
        'sale_status': best.get('planSalesStatus'),
        'start_date': best.get('startDate'),
        'end_date': best.get('endDate'),
        'files': files,
        'missing_files': missing,
        'official_candidates': top_labels[:4],
    }


def search_files(query, limit):
    con = connect()
    rows = all_files(con)
    con.close()
    wants_archived = bool(ARCHIVE_HINT.search(query))
    cands = file_candidates(rows, query)
    if not wants_archived:
        cands.sort(key=lambda r: is_archived(r['path']))
    cands = cands[:MAX_RERANK]
    scores = rerank(query, [('【已停售归档】' if is_archived(r['path']) else '') + r['name'] for r in cands])
    out = []
    for i, r in enumerate(cands):
        item = {**r, 'archived': is_archived(r['path']), 'media_line': media(r['path'])}
        if scores:
            item['decision_score'] = round(scores[i][0], 3)
            item['_rank'] = scores[i][0] - (0 if wants_archived or not item['archived'] else ARCHIVE_PENALTY)
        else:
            item['_rank'] = -i
        out.append(item)
    out.sort(key=lambda x: x['_rank'], reverse=True)
    for o in out:
        o.pop('_rank')
    return out[:limit]


# ---------------------------------------------------------------- route

def route(text, limit):
    t0 = time.time()
    intent = classify_intent(text)
    mode = intent['intent_mode']
    res = {'intent': intent}
    if mode == 'non_kb':
        res.update(action='NO_KB_SEARCH', recommended_media=[], missing_files=[])
    elif mode in ('send_files_only', 'qa_and_files'):
        sel = select_files(text, intent['file_kind'], intent['wants_archived'])
        res.update(product=sel.get('product'), files=sel['files'], missing_files=sel['missing_files'],
                   recommended_media=[media(p) for p in sel['files']])
        if sel['files']:
            res['action'] = 'ANSWER_AND_SEND_MEDIA' if mode == 'qa_and_files' else 'SEND_MEDIA_ONLY'
            if mode == 'qa_and_files':
                res['results'] = search_sections(text, limit, intent['wants_archived'])
        elif not NO_OFFICIAL and intent['file_kind'] in ('clause', 'rate', 'clause_and_rate'):
            off = official_fallback(text, intent['file_kind'], intent['wants_archived'])
            if off['status'] == 'found' and off.get('files'):
                res.update(
                    action='ANSWER_AND_SEND_MEDIA' if mode == 'qa_and_files' else 'SEND_OFFICIAL_MEDIA',
                    source='pingan_official_api',
                    product=off['product'],
                    plan_code=off.get('plan_code'),
                    version_no=off.get('version_no'),
                    sccode=off.get('sccode'),
                    sale_status=off.get('sale_status'),
                    start_date=off.get('start_date'),
                    end_date=off.get('end_date'),
                    files=off['files'],
                    missing_files=off.get('missing_files', []),
                    recommended_media=[media(p) for p in off['files']],
                )
            elif off['status'] == 'ambiguous':
                res.update(
                    action='NEED_CLARIFICATION',
                    recommended_media=[],
                    official_candidates=off.get('official_candidates', []),
                    near_matches=sel.get('near_matches', []),
                    note='存在多个相近版本/年份或指定年份未收录，请先列出候选版本让用户确认，不得盲猜发送文件',
                )
            else:
                res.update(
                    action='NO_FILE_FOUND',
                    recommended_media=[],
                    official_candidates=off.get('official_candidates', []),
                    near_matches=sel.get('near_matches', []),
                    note='本地知识库及平安人寿官网在售/停售目录均未精确匹配该产品，不得编造路径或硬发其他产品',
                )
            if mode == 'qa_and_files':
                res['results'] = search_sections(text, limit, intent['wants_archived'])
        else:
            res['action'] = 'NO_FILE_FOUND'
            res['near_matches'] = sel.get('near_matches', [])
            res['note'] = sel.get('note') or '本地没有对应文件，不得编造路径'
            res['results'] = search_sections(text, limit, intent['wants_archived'])
    else:
        res.update(action='ANSWER_FROM_MD_ONLY', recommended_media=[], missing_files=[],
                   results=search_sections(text, limit, intent['wants_archived']))
    res['latency_ms'] = int((time.time() - t0) * 1000)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument('query', nargs='?', default='')
    parser.add_argument('--rebuild', action='store_true')
    parser.add_argument('--files', action='store_true')
    parser.add_argument('--intent', action='store_true', help='只做意图判断')
    parser.add_argument('--route', action='store_true', help='意图判断 + 自动选文件/检索')
    parser.add_argument('--official', action='store_true', help='直接查询官网在售/停售公开目录并下载 PDF')
    parser.add_argument('--kind', choices=['clause', 'rate', 'clause_and_rate'], default='clause')
    parser.add_argument('--no-rerank', action='store_true')
    parser.add_argument('--no-official', action='store_true')
    parser.add_argument('--limit', type=int, default=8)
    args = parser.parse_args()
    NO_RERANK = args.no_rerank
    NO_OFFICIAL = args.no_official
    if args.rebuild:
        rebuild()
    elif args.intent:
        print(json.dumps(classify_intent(args.query), ensure_ascii=False, indent=2))
    elif args.official:
        print(json.dumps(official_fallback(args.query, args.kind, True), ensure_ascii=False, indent=2))
    elif args.route:
        route(args.query, args.limit)
    elif args.files:
        print(json.dumps(search_files(args.query, args.limit), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(search_sections(args.query, args.limit), ensure_ascii=False, indent=2))

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

_SERVER_ROOT = Path('/home/ubuntu/knowledge/pingan/知识库')
ROOT = _SERVER_ROOT if _SERVER_ROOT.exists() else Path(__file__).resolve().parent / '知识库'
DB = ROOT.parent / 'knowledge.sqlite'
CATALOG_PATH = ROOT.parent / 'product_catalog.json'

DECISIONS_URL = 'https://generativelanguage.googleapis.com/v1beta/decisions'
DECISIONS_MODEL = 'gemini-decision-2'
DEEPSEEK_BASE_URL_DEFAULT = 'https://api.deepseek.com/v1'
DEEPSEEK_DECISIONS_MODEL = os.environ.get('PINGAN_DEEPSEEK_MODEL', 'deepseek-chat').strip() or 'deepseek-chat'
DEEPSEEK_TIMEOUT = 15
GEMINI_COOLDOWN_PATH = Path('/tmp/pingan-gemini-decisions-cooldown.json')
GEMINI_COOLDOWN_TTL = 300
HTTP_TIMEOUT = 10
OFFICIAL_TIMEOUT = 15
ARCHIVE_PENALTY = 1.2
MAX_RERANK = 16
NO_RERANK = False
NO_OFFICIAL = False
NO_INGEST = False
_LAST_DECIDE_SOURCE = DECISIONS_MODEL
_GEMINI_SKIP = False

OFFICIAL_LIST_URL = 'https://life.pingan.com/ilife-home/product/getProductList'
OFFICIAL_PDF_URL = 'https://life.pingan.com/ilife-home/product/getPlanClausePdf'
OFFICIAL_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Referer': 'https://life.pingan.com/gongkaixinxipilu/baoxianchanpinmulujitiaokuan.jsp',
}
OFFICIAL_TMP_DIR = Path(os.environ.get('PINGAN_OFFICIAL_PDF_DIR', '/tmp/pingan-official-pdf'))
PDF_CACHE_TTL = 7 * 86400
INSALE_CACHE_PATH = Path('/tmp/pingan-official-insale-cache.json')
INSALE_CACHE_TTL = 6 * 3600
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
    'vip权益手册': ['VIP会员权益手册'],
    'vip手册': ['VIP会员权益手册'],
    'vip会员权益': ['VIP会员权益手册'],
    '康养权益手册': ['康养服务说明书'],
    '康养手册': ['康养服务说明书'],
    '康养说明书': ['康养服务说明书'],
    '臻颐年手册': ['康养服务说明书'],
    '家办权益手册': ['平安家族办公室服务手册'],
    '家办手册': ['平安家族办公室服务手册'],
    '居家手册': ['平安居家服务手册'],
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


# ---------------------------------------------------------------- Gemini Decisions (+ DeepSeek fallback)

def _read_env_var(name, default=''):
    val = os.environ.get(name, '').strip()
    if val:
        return val
    prefix = name + '='
    for env in (Path.home() / '.hermes' / '.env', Path('/home/ubuntu/.hermes/.env')):
        try:
            for line in env.read_text(encoding='utf-8', errors='ignore').splitlines():
                if line.startswith(prefix):
                    return line.split('=', 1)[1].strip().strip('"').strip("'")
        except OSError:
            continue
    return default


def _api_key():
    return _read_env_var('GEMINI_API_KEY')


def _gemini_in_cooldown():
    if _GEMINI_SKIP:
        return True
    if not GEMINI_COOLDOWN_PATH.exists():
        return False
    try:
        data = json.loads(GEMINI_COOLDOWN_PATH.read_text(encoding='utf-8'))
        return float(data.get('until') or 0) > time.time()
    except (OSError, ValueError, TypeError):
        return False


def _mark_gemini_cooldown(http_code=None):
    global _GEMINI_SKIP
    _GEMINI_SKIP = True
    if http_code in (401, 403, 429):
        try:
            GEMINI_COOLDOWN_PATH.write_text(
                json.dumps({'until': time.time() + GEMINI_COOLDOWN_TTL, 'code': http_code}),
                encoding='utf-8',
            )
        except OSError:
            pass


def _decide_gemini(text, questions):
    global _LAST_DECIDE_SOURCE
    key = _api_key()
    if not key or _gemini_in_cooldown():
        return None
    body = json.dumps({'model': DECISIONS_MODEL, 'input': text, 'questions': questions}, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(DECISIONS_URL, data=body, method='POST',
                                 headers={'x-goog-api-key': key, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            answers = json.loads(resp.read().decode('utf-8')).get('answers')
        if answers:
            _LAST_DECIDE_SOURCE = DECISIONS_MODEL
            return answers
        return None
    except urllib.error.HTTPError as exc:
        _mark_gemini_cooldown(exc.code)
        return None
    except (urllib.error.URLError, OSError, ValueError):
        _mark_gemini_cooldown(None)
        return None


_DEEPSEEK_DECIDE_SYSTEM = (
    'You are a strict structured classifier for Ping An Life Insurance queries. '
    'Return ONLY a valid JSON object whose top-level keys match the exact question IDs provided.\n'
    'Rules:\n'
    '- For "type": "noul" questions, the value MUST be a float in [0.0, 1.0] representing the probability of "yes" '
    '(e.g., 0.95 for clearly yes, 0.05 for clearly no).\n'
    '- For "type": "choice" questions with numeric ordinal criteria keys {"0","1","2","3"}, the value MUST be '
    '{"choice": "<0|1|2|3>", "confidence": <0.0-1.0>, "score": <0.0-3.0>} where "score" is a calibrated continuous '
    'relevance/match score matching the criteria (use >=2.2 ONLY when clearly matching / same product).\n'
    '- For all other "type": "choice" questions, the value MUST be {"choice": "<exact criteria key>", "confidence": <0.0-1.0>}.'
)


def _strip_json_fences(raw):
    s = (raw or '').strip()
    if s.startswith('```'):
        s = re.sub(r'^```(?:json)?\s*', '', s, flags=re.I)
        s = re.sub(r'\s*```$', '', s)
    return s.strip()


def _clamp01(val):
    return max(0.0, min(1.0, float(val)))


def _decide_deepseek(text, questions):
    global _LAST_DECIDE_SOURCE
    key = _read_env_var('DEEPSEEK_API_KEY')
    if not key:
        return None
    base_url = _read_env_var('DEEPSEEK_BASE_URL', DEEPSEEK_BASE_URL_DEFAULT).rstrip('/')
    url = f'{base_url}/chat/completions'
    user_payload = json.dumps({'input': text, 'questions': questions}, ensure_ascii=False)
    body = json.dumps({
        'model': DEEPSEEK_DECISIONS_MODEL,
        'messages': [
            {'role': 'system', 'content': _DEEPSEEK_DECIDE_SYSTEM},
            {'role': 'user', 'content': user_payload},
        ],
        'response_format': {'type': 'json_object'},
        'temperature': 0,
        'max_tokens': 1200,
    }, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(
        url,
        data=body,
        method='POST',
        headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=DEEPSEEK_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
        content = payload['choices'][0]['message']['content']
        parsed = json.loads(_strip_json_fences(content))
        if not isinstance(parsed, dict):
            return None
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError):
        return None

    out = {}
    for qid, qspec in questions.items():
        if qid not in parsed:
            return None
        raw = parsed[qid]
        qtype = qspec.get('type')
        if qtype == 'noul':
            try:
                if isinstance(raw, bool):
                    p = 1.0 if raw else 0.0
                elif isinstance(raw, (int, float)):
                    p = _clamp01(raw)
                elif isinstance(raw, dict):
                    nv = raw.get('noul') if 'noul' in raw else raw.get('probability')
                    if nv is None:
                        return None
                    p = 1.0 if isinstance(nv, bool) and nv else (0.0 if isinstance(nv, bool) else _clamp01(nv))
                else:
                    return None
            except (ValueError, TypeError):
                return None
            out[qid] = {'noul': p}
        elif qtype == 'choice':
            criteria = qspec.get('criteria') or {}
            keys = list(criteria.keys())
            if not keys:
                return None
            if isinstance(raw, str):
                raw = {'choice': raw}
            elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
                raw = {'choice': str(int(round(raw))), 'score': float(raw)}
            if not isinstance(raw, dict):
                return None
            raw_choice = raw.get('choice')
            choice = str(raw_choice) if raw_choice is not None else ''
            try:
                conf = _clamp01(raw.get('confidence', 0.85))
            except (ValueError, TypeError):
                conf = 0.85

            if set(keys) == {'0', '1', '2', '3'}:
                raw_probs = raw.get('probabilities')
                probs = None
                if isinstance(raw_probs, dict) and all(k in raw_probs for k in ('0', '1', '2', '3')):
                    try:
                        vals = {k: max(0.0, float(raw_probs[k])) for k in ('0', '1', '2', '3')}
                        total = sum(vals.values())
                        if total > 0:
                            probs = {k: round(v / total, 6) for k, v in vals.items()}
                    except (ValueError, TypeError):
                        probs = None
                if probs is None:
                    s = None
                    if 'score' in raw and raw['score'] is not None:
                        try:
                            s = max(0.0, min(3.0, float(raw['score'])))
                        except (ValueError, TypeError):
                            s = None
                    if s is None:
                        if choice not in ('0', '1', '2', '3'):
                            return None
                        s = max(0.0, min(3.0, float(choice)))
                    lo = min(2, int(s))
                    hi = lo + 1
                    frac = s - lo
                    probs = {'0': 0.0, '1': 0.0, '2': 0.0, '3': 0.0}
                    probs[str(hi)] = round(frac, 6)
                    probs[str(lo)] = round(1.0 - frac, 6)
                    if choice not in ('0', '1', '2', '3'):
                        choice = str(round(s))
                elif choice not in ('0', '1', '2', '3'):
                    choice = max(probs, key=lambda k: probs[k])
            else:
                if choice not in criteria:
                    return None
                others = [k for k in keys if k != choice]
                if others:
                    rem = round((1.0 - conf) / len(others), 6)
                    probs = {k: (conf if k == choice else rem) for k in keys}
                else:
                    probs = {choice: 1.0}
            out[qid] = {'choice': choice, 'confidence': conf, 'probabilities': probs}
        else:
            return None

    _LAST_DECIDE_SOURCE = f'deepseek:{DEEPSEEK_DECISIONS_MODEL}'
    return out


def decide(text, questions):
    """优先调用 gemini-decision-2；失败或限流时兜底 DeepSeek；均失败返回 None 由调用方降级本地规则。"""
    if NO_RERANK:
        return None
    provider = os.environ.get('PINGAN_DECIDE_PROVIDER', 'auto').strip().lower()
    if provider == 'deepseek':
        return _decide_deepseek(text, questions)
    if provider == 'gemini':
        return _decide_gemini(text, questions)
    answers = _decide_gemini(text, questions)
    if answers is not None:
        return answers
    return _decide_deepseek(text, questions)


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
            'check_sale_status': '专门询问某款保险产品目前是否在售、是否停售/下架、何时停售，或询问平安目前有哪些在售产品（如在售的医疗险、增额寿、年金险、分红险有哪些）',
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
            'service_map': '仅指总览性的服务全景图/权益全景图/权益地图（不含具体某项权益手册或说明书，如VIP权益手册、康养说明书、家办手册、安有医手册等）',
            'product_map': '产品全景图/产品目录/产品分类图',
            'handbook': '各类客户权益手册、服务手册或服务说明书（如VIP会员权益手册、康养服务说明书、家族办公室/居家/就医通/安有医/安有护/生命尊严/私董保健医/御享国医/臻享家医等）',
            'other': '没有索要文件，或其他资料',
        }},
    'wants_archived': {
        'type': 'noul',
        'instructions': '用户是否明确点名已停售/下架产品或历史旧版本（如御享金越、旧版基本法、老保单）？'},
}


def heuristic_intent(text):
    file_word = re.search(r'条款|费率|原文件|pdf|PDF|基本法|全景图|手册|文件|附件|资料', text)
    ask = re.search(r'发|给我|要|来一份|下载|传|看看', text)
    sale_q = re.search(r'在售吗|停售了吗|停售了没|下架了吗|下架了没|还在卖|还能买|在售的.*(有哪些|有什么|清单|产品)|有哪些在售', text)
    explain = re.search(r'多少|怎么|如何|为什么|计算|比较|对比|区别|总结|解释|[?？]|几天|几年|算|是否|能不能|会不会', text)
    known = any(a in text.lower() for a in PRODUCT_ALIASES) or re.search(r'平安|保险|条款|基本法|安医保|e生保|权益|分红|年金', text, re.I)
    if sale_q:
        mode = 'check_sale_status'
    elif file_word and ask and not explain:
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
    elif re.search(r'手册|说明书', text):
        kind = 'handbook'
    elif re.search(r'服务全景|权益全景|权益地图|服务地图', text):
        kind = 'service_map'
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
            'source': _LAST_DECIDE_SOURCE,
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
    low_nospace = re.sub(r'\s+', '', low)
    stems, hit = [], []
    for key in sorted(PRODUCT_ALIASES, key=len, reverse=True):
        key_low = key.lower()
        if key_low in low or key_low in low_nospace:
            if any(key_low in h.lower() for h in hit):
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


_CATALOG_CACHE = None


def load_product_catalog():
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        try:
            _CATALOG_CACHE = json.loads(CATALOG_PATH.read_text(encoding='utf-8')) if CATALOG_PATH.exists() else {}
        except (OSError, ValueError):
            _CATALOG_CACHE = {}
    return _CATALOG_CACHE


def is_product_path(path):
    p = str(path).replace('\\', '/')
    return '/产品/' in p


def get_live_insale_list(force_refresh=False):
    if not force_refresh and INSALE_CACHE_PATH.exists():
        try:
            age = time.time() - INSALE_CACHE_PATH.stat().st_mtime
            obj = json.loads(INSALE_CACHE_PATH.read_text(encoding='utf-8'))
            if age < INSALE_CACHE_TTL and obj.get('items'):
                return obj['items'], obj.get('fetched_at')
        except (OSError, ValueError):
            pass
    if not NO_OFFICIAL:
        items = query_official_products('', 'Y', is_only_new='Y')
        if items:
            fetched_at = time.strftime('%Y-%m-%d %H:%M:%S')
            try:
                INSALE_CACHE_PATH.write_text(json.dumps({'fetched_at': fetched_at, 'items': items}, ensure_ascii=False), encoding='utf-8')
            except OSError:
                pass
            return items, fetched_at
    if INSALE_CACHE_PATH.exists():
        try:
            obj = json.loads(INSALE_CACHE_PATH.read_text(encoding='utf-8'))
            return obj.get('items', []), obj.get('fetched_at')
        except (OSError, ValueError):
            pass
    return [], None


def _insale_sets():
    items, _ = get_live_insale_list()
    if not items:
        return set(), set()
    codes = {str(it.get('actualPlanCode') or it.get('planCode', '').split('/')[0]) for it in items}
    names = {it.get('clauseName', '') for it in items}
    return codes, names


def live_sale_status_for_local(pbase):
    codes, names = _insale_sets()
    if not codes and not names:
        return '未知'
    cat = load_product_catalog().get(pbase)
    if cat:
        if str(cat.get('actualPlanCode', '')) in codes or cat.get('officialName', '') in names:
            return '在售'
        return '停售'
    return '在售' if pbase in names else '停售'


def is_archived(path):
    return False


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

    def _c_status(c):
        if not is_product_path(c['path']):
            return None
        return live_sale_status_for_local(product_base(Path(c['path']).name))

    if not wants_archived:
        cands.sort(key=lambda c: _c_status(c) == '停售')
    cands = cands[:MAX_RERANK]
    texts = [f"{'【已停售】' if _c_status(c) == '停售' else ''}{Path(c['path']).stem} | {c['heading']} | {c['content'][:220].replace(chr(10), ' ')}" for c in cands]
    scores = rerank(query, texts)
    out = []
    for i, c in enumerate(cands):
        st = _c_status(c)
        item = {'path': c['path'], 'heading': c['heading'], 'excerpt': c['content'][:500]}
        if st is not None:
            item['live_sale_status'] = st
        if scores:
            s, conf = scores[i]
            item['decision_score'] = round(s, 3)
            item['decision_confidence'] = round(conf, 3)
            item['_rank'] = s - (ARCHIVE_PENALTY if (not wants_archived and st == '停售') else 0)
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
    if any(k in stem for k in ('服务手册', '权益手册', '服务说明书', '说明书')):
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
    topic = topic_of(query, hits)
    shs3 = [s.lower() for s in shingles(topic, n=3, cap=40)]
    shs2 = [s.lower() for s in shingles(topic, n=2, cap=30)]
    terms = [t.lower() for t in re.split(r'\s+', topic.strip()) if t]
    stems_low = [st.lower() for st in stems]
    scored = []
    for r in rows:
        name_low = r['name'].lower()
        path_low = r['path'].lower()
        s = 0.0
        if terms and all(t in name_low for t in terms):
            s += 100
        if any(st in path_low for st in stems_low):
            s += 50
        s += sum(1.5 for sh in shs3 if sh in name_low)
        s += sum(0.5 for sh in shs2 if sh in name_low)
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
        if not re.search(r'手册|说明书|vip|康养|家办|居家|安有医|安有护|就医通|生命尊严|保健医|国医|家医', query, re.I):
            r = find_one(rows, '服务全景图', ext='.pdf')
            return {'files': [r['path']] if r else [], 'missing_files': [] if r else ['服务全景图.pdf'], 'product': '服务全景图'}
        file_kind = 'handbook'
    if file_kind == 'product_map':
        r = find_one(rows, '产品全景图', ext='.png')
        return {'files': [r['path']] if r else [], 'missing_files': [] if r else ['产品全景图.png'], 'product': '产品全景图'}

    wanted = {'clause': ['保险条款'], 'rate': ['费率表', '保障成本表'], 'clause_and_rate': ['保险条款', '费率表', '保障成本表'],
              'handbook': ['服务手册']}.get(file_kind, ['保险条款', '费率表', '保障成本表', '服务手册'])
    bases = {}
    for r in file_candidates(rows, query):
        if r['extension'] not in ('.pdf', '.md') or doc_kind(r['name']) == 'other':
            continue
        bases.setdefault(product_base(r['name']), []).append(r)
    if not bases:
        return {'files': [], 'missing_files': [], 'product': None, 'near_matches': [], 'note': '本地知识库未找到匹配产品文件'}
    names = list(bases)
    if not wants_archived:
        names.sort(key=lambda n: live_sale_status_for_local(n) == '停售')
    names = names[:14]
    labels = [
        ('【已停售】' if live_sale_status_for_local(n) == '停售' else '') + n + alias_hint_for(n)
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
    is_prod = any(is_product_path(r['path']) for r in same)
    files, missing = [], []
    rate_kind = '保障成本表' if any(doc_kind(r['name']) == '保障成本表' for r in same) else '费率表'

    if is_prod and file_kind in ('clause', 'rate', 'clause_and_rate'):
        # 产品目录只存 MD；PDF 走官网映射按需下载并缓存
        cat = load_product_catalog().get(best)
        if not cat and not NO_OFFICIAL:
            # 兜底用官方名称查一次
            for flag in ('Y', 'N'):
                hits = query_official_products(best, flag)
                if hits:
                    it0 = hits[0]
                    cat = {
                        'planCode': it0.get('planCode', ''),
                        'actualPlanCode': it0.get('actualPlanCode') or it0.get('planCode', '').split('/')[0],
                        'versionNo': it0.get('versionNo', ''),
                        'officialName': it0.get('clauseName', best),
                        'clauseContent': it0.get('clauseContent', '1'),
                        'premAttachment': it0.get('premAttachment', '1'),
                    }
                    break
        if cat and not NO_OFFICIAL:
            pdf_paths, pdf_miss = download_official_pdfs(cat, file_kind, save_stem=best, rate_label=rate_kind)
            files.extend(pdf_paths)
            missing.extend(pdf_miss)
        elif not NO_OFFICIAL:
            for k in wanted:
                if k != '保障成本表' or rate_kind == '保障成本表':
                    missing.append(f'{best}-{k}.pdf（未找到官方产品代码映射）')
        for kind in wanted:
            if kind == '保障成本表' and rate_kind != '保障成本表':
                continue
            if kind == '费率表' and rate_kind != '费率表':
                continue
            m = [r for r in same if doc_kind(r['name']) == kind and r['extension'] == '.md']
            if m:
                files.append(m[0]['path'])
            else:
                missing.append(f'{best}-{kind}.md')
        st = live_sale_status_for_local(best)
        return {'files': files, 'missing_files': missing, 'product': best, 'sale_status': st, 'official_pdf': True}

    for kind in wanted:
        for ext in ('.pdf', '.md'):
            m = [r for r in same if doc_kind(r['name']) == kind and r['extension'] == ext]
            if m:
                files.append(m[0]['path'])
    return {'files': files, 'missing_files': missing, 'product': best}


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


def query_official_products(keyword, sale_flag, is_only_new=None, plan_code=''):
    payload = json.dumps({
        'isOrNotSale': sale_flag,
        'planSalesStatus': sale_flag,
        'sourceCode': 'ilife-core',
        'planCode': plan_code,
        'planDesc': keyword,
        'isOnlyNew': is_only_new if is_only_new is not None else ('N' if (keyword or plan_code) else 'Y'),
    }, ensure_ascii=False).encode('utf-8')
    for attempt in range(2):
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
            if attempt == 0:
                time.sleep(0.5)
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


def download_official_pdfs(item, file_kind, save_stem=None, rate_label='费率表'):
    OFFICIAL_TMP_DIR.mkdir(parents=True, exist_ok=True)
    code = item.get('actualPlanCode') or item['planCode'].split('/')[0]
    ver = item['versionNo']
    raw_name = save_stem or item.get('officialName') or item['clauseName']
    cname = re.sub(r'[\\/:*?"<>|]+', '_', raw_name)
    want = [('1', '保险条款', 'clauseContent')] if file_kind == 'clause' else (
        [('2', rate_label, 'premAttachment')] if file_kind == 'rate' else [('1', '保险条款', 'clauseContent'), ('2', rate_label, 'premAttachment')]
    )
    files, missing = [], []
    now = time.time()
    for atype, label, flag in want:
        if item.get(flag) != '1':
            missing.append(f'{cname}-{label}.pdf（官网未提供该附件）')
            continue
        dest = OFFICIAL_TMP_DIR / f'{cname}-{label}.pdf'
        if dest.exists() and (now - dest.stat().st_mtime) < PDF_CACHE_TTL and dest.stat().st_size > 500:
            try:
                if dest.read_bytes()[:5] == b'%PDF-':
                    files.append(str(dest))
                    continue
            except OSError:
                pass
        url = f'{OFFICIAL_PDF_URL}?planCode={code}&versionNo={ver}&attachmentType={atype}'
        ok = False
        for attempt in range(2):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=OFFICIAL_HEADERS), timeout=60) as r:
                    data = r.read()
                if data[:5] == b'%PDF-' and len(data) > 500:
                    dest.write_bytes(data)
                    files.append(str(dest))
                    ok = True
                    break
            except (urllib.error.URLError, OSError):
                if attempt == 0:
                    time.sleep(0.5)
        if not ok:
            missing.append(f'{cname}-{label}.pdf（下载失败或官网返回非 PDF 内容）')
    return files, missing


def spawn_auto_ingest(files, item):
    if NO_INGEST:
        return False
    script = ROOT.parent / 'auto_ingest_pdf.py'
    uv_bin = Path('/home/ubuntu/.hermes/bin/uv')
    if not script.exists() or not uv_bin.exists():
        return False
    started = False
    code = item.get('actualPlanCode') or item.get('planCode', '').split('/')[0]
    for f in files:
        kind = '保险条款' if f.endswith('-保险条款.pdf') else ('费率表' if f.endswith('-费率表.pdf') else None)
        if not kind:
            continue
        cmd = [
            str(uv_bin), 'run', '--no-project', '--with', 'pymupdf', 'python', str(script),
            '--pdf', f,
            '--product', item.get('clauseName', ''),
            '--kind', kind,
            '--plan-code', str(item.get('planCode', code)),
            '--actual-code', str(code),
            '--version', str(item.get('versionNo', '')),
            '--sccode', str(item.get('sccode', '') or ''),
            '--clause-flag', str(item.get('clauseContent', '1') or '1'),
            '--rate-flag', str(item.get('premAttachment', '1') or '1'),
        ]
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            started = True
        except OSError:
            pass
    return started


def handle_sale_status(query):
    insale_items, checked_at = get_live_insale_list()
    if not insale_items:
        return {'action': 'ANSWER_SALE_STATUS', 'error': '无法连接平安人寿官网获取实时在售目录', 'recommended_media': [], 'missing_files': []}

    ans = decide(query, {'is_category': {'type': 'noul', 'instructions': '用户是否是在询问某一险种大类目前在售的产品列表（如“在售的医疗险有哪些”“现在有哪些分红险/增额寿”），而不是点名查某一款具体产品的在售状态？'}})
    is_cat = float(ans['is_category']['noul']) > 0.5 if (ans and 'is_category' in ans) else bool(re.search(r'有哪些|有什么|清单|列表|目录', query))

    if is_cat:
        cat_map = {
            '医疗': ['医疗'], '增额寿': ['终身寿'], '终身寿': ['终身寿'], '寿险': ['寿险'],
            '年金': ['年金'], '养老': ['养老'], '重疾': ['重疾', '重大疾病'],
            '意外': ['意外'], '护理': ['护理'], '万能': ['万能'], '分红': ['分红'], '两全': ['两全'],
        }
        matched_terms = []
        for k, vs in cat_map.items():
            if k in query:
                matched_terms.extend(vs)
        matched_terms = list(dict.fromkeys(matched_terms))
        filtered = [
            it for it in insale_items
            if not matched_terms or any(t in (it.get('clauseName', '') + (it.get('planPlanType') or '')) for t in matched_terms)
        ]
        if '附加' not in query:
            filtered.sort(key=lambda it: ('附加' in it.get('clauseName', ''), '个人代理' not in (it.get('planSalesChannel') or ''), -(len(it.get('startDate') or '')), it.get('clauseName', '')))
        return {
            'action': 'ANSWER_SALE_STATUS',
            'query_type': 'category_list',
            'checked_at': checked_at,
            'total_insale_catalog': len(insale_items),
            'matched_count': len(filtered),
            'products': [
                {
                    'clauseName': it.get('clauseName'),
                    'planCode': it.get('planCode'),
                    'planPlanType': it.get('planPlanType'),
                    'startDate': it.get('startDate'),
                    'planSalesChannel': it.get('planSalesChannel'),
                }
                for it in filtered[:40]
            ],
            'recommended_media': [],
            'missing_files': [],
        }

    # 具体产品在售状态查询：展开别名 + 关键词搜索在售全表 + 停售接口
    stems, _ = alias_stems(query)
    kws = list(dict.fromkeys(extract_official_keywords(query) + stems))
    # 别名如果指向“安医保（颐享版”，官网原名叫 e生保（颐享版）
    expanded_kws = list(kws)
    for k in kws:
        if '安医保' in k:
            expanded_kws.append(k.replace('安医保', 'e生保'))
    pool = {}
    for it in insale_items:
        cn = it.get('clauseName', '')
        if any(k in cn for k in expanded_kws if len(k) >= 2):
            key = (it.get('actualPlanCode') or it.get('planCode', ''), it.get('versionNo', ''))
            pool[key] = it
    # 若在售未完全命中，或查到可能是历史产品，同时查停售接口
    if not pool or ARCHIVE_HINT.search(query) or re.search(r'(?:19|20)\d{2}', query):
        for it in _search_official_pool(query, expanded_kws, 'N'):
            key = (it.get('actualPlanCode') or it.get('planCode', ''), it.get('versionNo', ''))
            pool.setdefault(key, it)
    cands = _official_pre_rank(list(pool.values()), query, expanded_kws, prefer_off_sale=bool(ARCHIVE_HINT.search(query)))
    if not cands:
        # 再做一次在售 2-gram 模糊兜底
        for it in _official_pre_rank(insale_items, query, expanded_kws, prefer_off_sale=False)[:6]:
            cands.append(it)
    labels = [_official_label(it) for it in cands]
    scores, _, _ = verify_and_rank_products(query, labels)
    if scores:
        cands = [cands[i] for i in sorted(range(len(cands)), key=lambda i: -scores[i]) if scores[i] >= 1.2]
    return {
        'action': 'ANSWER_SALE_STATUS',
        'query_type': 'single_product',
        'checked_at': checked_at,
        'matches': [
            {
                'clauseName': it.get('clauseName'),
                'planCode': it.get('planCode'),
                'sale_status': it.get('planSalesStatus'),
                'startDate': it.get('startDate'),
                'endDate': it.get('endDate'),
                'sccode': it.get('sccode'),
                'planSalesChannel': it.get('planSalesChannel'),
            }
            for it in cands[:6]
        ],
        'recommended_media': [],
        'missing_files': [],
        'note': '以上为平安人寿官网公开信息披露实时状态，需提醒区分官网全国披露与当地分公司/具体渠道投保权限。',
    }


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
        'item': best,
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
    elif mode == 'check_sale_status':
        res.update(handle_sale_status(text))
    elif mode in ('send_files_only', 'qa_and_files'):
        sel = select_files(text, intent['file_kind'], intent['wants_archived'])
        res.update(product=sel.get('product'), files=sel['files'], missing_files=sel['missing_files'],
                   sale_status=sel.get('sale_status'),
                   recommended_media=[media(p) for p in sel['files']])
        if sel['files']:
            res['action'] = 'ANSWER_AND_SEND_MEDIA' if mode == 'qa_and_files' else 'SEND_MEDIA_ONLY'
            if mode == 'qa_and_files':
                res['results'] = search_sections(text, limit, intent['wants_archived'])
        elif not NO_OFFICIAL and intent['file_kind'] in ('clause', 'rate', 'clause_and_rate'):
            off = official_fallback(text, intent['file_kind'], intent['wants_archived'])
            if off['status'] == 'found' and off.get('files'):
                ingested = spawn_auto_ingest(off['files'], off['item'])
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
                    auto_ingest_started=ingested,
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
    parser.add_argument('--sale-status', action='store_true', help='实时查询官网在售/停售状态')
    parser.add_argument('--official', action='store_true', help='直接查询官网在售/停售公开目录并下载 PDF')
    parser.add_argument('--kind', choices=['clause', 'rate', 'clause_and_rate'], default='clause')
    parser.add_argument('--no-rerank', action='store_true')
    parser.add_argument('--no-official', action='store_true')
    parser.add_argument('--no-ingest', action='store_true')
    parser.add_argument('--limit', type=int, default=8)
    args = parser.parse_args()
    NO_RERANK = args.no_rerank
    NO_OFFICIAL = args.no_official
    NO_INGEST = args.no_ingest
    if args.rebuild:
        rebuild()
    elif args.intent:
        print(json.dumps(classify_intent(args.query), ensure_ascii=False, indent=2))
    elif args.sale_status:
        print(json.dumps(handle_sale_status(args.query), ensure_ascii=False, indent=2))
    elif args.official:
        out = official_fallback(args.query, args.kind, True)
        out.pop('item', None)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.route:
        route(args.query, args.limit)
    elif args.files:
        print(json.dumps(search_files(args.query, args.limit), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(search_sections(args.query, args.limit), ensure_ascii=False, indent=2))

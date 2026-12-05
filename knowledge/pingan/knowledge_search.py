import argparse
import json
from pathlib import Path
import re
import sqlite3

ROOT = Path('/home/ubuntu/knowledge/pingan/知识库')
DB = ROOT.parent/'knowledge.sqlite'


def rebuild():
    if DB.exists(): DB.unlink()
    con=sqlite3.connect(DB)
    con.execute('CREATE TABLE files(path TEXT PRIMARY KEY, name TEXT, extension TEXT)')
    con.execute('CREATE TABLE sections(id INTEGER PRIMARY KEY,path TEXT,heading TEXT,content TEXT)')
    con.execute("CREATE VIRTUAL TABLE search USING fts5(path UNINDEXED,heading,content,tokenize='trigram')")
    count=0; chunks=0
    for file in sorted(ROOT.rglob('*')):
        if not file.is_file():continue
        con.execute('INSERT INTO files VALUES(?,?,?)',(str(file),file.name,file.suffix.lower()))
        count+=1
        if file.suffix.lower()!='.md':continue
        heading=file.stem
        lines=[]
        def save():
            nonlocal chunks
            content='\n'.join(lines).strip()
            if not content:return
            con.execute('INSERT INTO sections(path,heading,content) VALUES(?,?,?)',(str(file),heading,content))
            con.execute('INSERT INTO search VALUES(?,?,?)',(str(file),heading,content))
            chunks+=1
        for line in file.read_text(encoding='utf-8-sig').splitlines():
            match=re.match(r'^(#{1,6})\s+(.+)',line)
            if match:
                save();lines=[];heading=match.group(2)
            if sum(map(len,lines))>3000:
                save();lines=[]
            lines.append(line)
        save()
    con.commit();con.close()
    print(json.dumps({'files':count,'markdown':len(list(ROOT.rglob('*.md'))),'pdf_content_indexed':0,'chunks':chunks},ensure_ascii=False))


def search(query,files_only,limit):
    con=sqlite3.connect(DB);con.row_factory=sqlite3.Row
    terms=[term for term in re.split(r'\s+',query.strip()) if term]
    if files_only:
        clauses=' AND '.join('name LIKE ?' for term in terms) or '1'
        rows=con.execute('SELECT * FROM files WHERE '+clauses+' ORDER BY name LIMIT ?',[*[f'%{term}%' for term in terms],limit]).fetchall()
    else:
        rows=[]
        fts_terms=[t for t in terms if len(t)>=3]
        if fts_terms:
            expression=' AND '.join('"'+t.replace('"','""')+'"' for t in fts_terms)
            rows=con.execute('SELECT path,heading,snippet(search,2,"[", "]","...",60) AS excerpt FROM search WHERE search MATCH ? ORDER BY bm25(search) LIMIT ?',(expression,limit)).fetchall()
        if not rows:
            clauses=' AND '.join('(content LIKE ? OR heading LIKE ? OR path LIKE ?)' for term in terms) or '1'
            rows=con.execute('SELECT path,heading,substr(content,1,3000) AS excerpt FROM sections WHERE '+clauses+' LIMIT ?',[*[f'%{t}%' for t in terms for _ in range(3)],limit]).fetchall()
    print(json.dumps([dict(row) for row in rows],ensure_ascii=False,indent=2))
    con.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('query',nargs='?',default='')
    parser.add_argument('--rebuild',action='store_true')
    parser.add_argument('--files',action='store_true')
    parser.add_argument('--limit',type=int,default=8)
    args=parser.parse_args()
    rebuild() if args.rebuild else search(args.query,args.files,args.limit)

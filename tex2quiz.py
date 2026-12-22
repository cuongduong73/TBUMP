#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tex2quiz.py - Chuyển câu hỏi LaTeX (gói extest: ex / \\choice / loigiai) thành các file HTML làm trắc nghiệm.

Cách dùng:
    python tex2quiz.py Module1-AIgen.tex                 # mỗi \\section -> 1 file html + index.html
    python tex2quiz.py Module1-AIgen.tex -o out --root . # chỉ định thư mục xuất / thư mục gốc để tìm file \\input
    python tex2quiz.py 1.1-Lipid.tex                     # 1 file câu hỏi đơn lẻ -> 1 file html

Không cần cài thêm thư viện (chỉ dùng thư viện chuẩn). File html cần Internet lần đầu để tải MathJax (CDN).
"""
import argparse
import base64
import html
import mimetypes
import os
import shutil
import subprocess
import urllib.parse
import json
import re
import sys
import unicodedata
from pathlib import Path

# ----------------------------------------------------------------------------
# Tiện ích LaTeX
# ----------------------------------------------------------------------------

def match_brace(s, i):
    """s[i] == '{'. Trả về chỉ số ngay sau dấu '}' tương ứng."""
    depth = 0
    n = len(s)
    j = i
    while j < n:
        c = s[j]
        if c == '\\':
            j += 2
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def strip_comments(s):
    return re.sub(r'(?<!\\)%.*$', '', s, flags=re.M)


def slugify(text):
    text = text.replace('đ', 'd').replace('Đ', 'D')
    text = unicodedata.normalize('NFD', text)
    text = ''.join(c for c in text if unicodedata.category(c) != 'Mn')
    text = re.sub(r'[^A-Za-z0-9]+', '-', text).strip('-')
    return text or 'section'


BRACE_CMDS = {
    'textbf': ('<b>', '</b>'),
    'textit': ('<i>', '</i>'),
    'emph': ('<i>', '</i>'),
    'underline': ('<u>', '</u>'),
    'texttt': ('<code>', '</code>'),
    'textsubscript': ('<sub>', '</sub>'),
    'textsuperscript': ('<sup>', '</sup>'),
    'textrm': ('', ''),
    'textnormal': ('', ''),
}

# ----------------------------------------------------------------------------
# Hình ảnh (\includegraphics), \immini, các môi trường bố cục
# ----------------------------------------------------------------------------

CTX = {'dirs': [], 'root': None, 'main_dir': None, 'gpaths': [], 'embed': True,
       'outdir': Path('.'), 'missing': set(), 'index': None, 'cache': {}}
IMG_EXTS = ['', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.PNG', '.JPG', '.JPEG', '.pdf']
IMG_SUFFIX = {'.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.pdf'}


def set_dirs(file_dir):
    bases = []
    for b in (file_dir, CTX['root'], CTX['main_dir']):
        if b and b not in bases:
            bases.append(b)
    dirs = list(bases)
    for b in bases:
        for gp in CTX['gpaths']:
            dirs.append(b / gp)
    CTX['dirs'] = dirs


def image_index():
    if CTX['index'] is None:
        idx = {}
        roots = [r for r in {CTX['root'], CTX['main_dir']} if r]
        for r in roots:
            for p in r.rglob('*'):
                if p.suffix.lower() in IMG_SUFFIX and p.is_file():
                    idx.setdefault(p.name.lower(), p)
                    idx.setdefault(p.stem.lower() + '|stem', p)
        CTX['index'] = idx
    return CTX['index']


def find_image(path):
    path = path.strip().replace('\\', '/')
    for d in CTX['dirs']:
        for e in IMG_EXTS:
            c = d / (path + e)
            if c.is_file():
                return c
    idx = image_index()
    p = Path(path)
    return idx.get(p.name.lower()) or idx.get(p.stem.lower() + '|stem')


def image_src(fp):
    """Trả về URL dùng cho <img> (data URI hoặc đường dẫn tương đối)."""
    key = (str(fp), CTX['embed'])
    if key in CTX['cache']:
        return CTX['cache'][key]
    src = None
    suf = fp.suffix.lower()
    if suf == '.pdf':
        exe = shutil.which('pdftoppm')
        if exe:
            try:
                png = subprocess.run([exe, '-png', '-singlefile', '-r', '150', str(fp)],
                                     capture_output=True, check=True, timeout=60).stdout
                src = 'data:image/png;base64,' + base64.b64encode(png).decode()
            except Exception:
                src = None
    elif CTX['embed']:
        mime = mimetypes.guess_type(str(fp))[0] or 'image/png'
        src = f'data:{mime};base64,' + base64.b64encode(fp.read_bytes()).decode()
    else:
        rel = os.path.relpath(fp, CTX['outdir']).replace(os.sep, '/')
        src = urllib.parse.quote(rel)
    CTX['cache'][key] = src
    return src


def width_style(opts):
    m = re.search(r'(?<![a-z])width\s*=\s*([0-9.]*)\s*(\\[a-zA-Z]+|cm|mm|pt|in|px|em)', opts)
    if not m:
        return ''
    try:
        val = float(m.group(1) or 1)
    except ValueError:
        return ''
    u = m.group(2)
    if u.startswith('\\'):
        return f'width:{min(100, val * 100):g}%;'
    css = {'cm': 'cm', 'mm': 'mm', 'in': 'in', 'px': 'px', 'em': 'em'}.get(u)
    if css:
        return f'width:{val:g}{css};'
    if u == 'pt':
        return f'width:{val * 1.333:g}px;'
    return ''


def image_html(path, opts):
    fp = find_image(path)
    src = image_src(fp) if fp else None
    if not src:
        CTX['missing'].add(path)
        return f'<span class="imgmiss">[Không tìm thấy hình: {html.escape(path)}]</span>'
    return f'<img class="tex-img" src="{src}" alt="" style="{width_style(opts)}">'


def preprocess(s):
    # \immini[opt]{A}{B} -> A B
    while True:
        m = re.search(r'\\immini\*?(?:\s*\[[^\]]*\])?\s*\{', s)
        if not m:
            break
        b = m.end() - 1
        e1 = match_brace(s, b)
        m2 = re.match(r'\s*\{', s[e1:])
        if not m2:
            s = s[:m.start()] + s[b + 1:e1 - 1] + s[e1:]
            continue
        b2 = e1 + m2.end() - 1
        e2 = match_brace(s, b2)
        s = s[:m.start()] + s[b + 1:e1 - 1] + ' ' + s[b2 + 1:e2 - 1] + s[e2:]
    if '\\begin{tikzpicture}' in s:
        CTX['missing'].add('(tikzpicture - chưa hỗ trợ)')
        s = re.sub(r'\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}',
                   r'\\textit{[Hình TikZ chưa hỗ trợ hiển thị]}', s, flags=re.S)
    s = re.sub(r'\\(?:begin|end)\{(?:center|figure\*?|minipage)\}(?:\[[^\]]*\])?(?:\{[^{}]*\})?', ' ', s)
    s = re.sub(r'\\begin\{wrapfigure\}(?:\[[^\]]*\])?\{[^{}]*\}\{[^{}]*\}|\\end\{wrapfigure\}', ' ', s)
    s = re.sub(r'\\caption(?:of)?\s*(?:\{[a-z]+\})?\{([^{}]*)\}', r'\\textit{\1}', s)
    s = re.sub(r'\\(?:centering|noindent|par)\b', ' ', s)
    s = re.sub(r'\\[vh]space\*?\{[^{}]*\}', ' ', s)
    return s


BRACE_RE = re.compile(r'\\(' + '|'.join(BRACE_CMDS) + r')\s*\{')

M_OPEN, M_CLOSE = '\ue000', '\ue001'

# \blank , \blank{} , "\blank\ " -> chỗ trống (dấu "\ " theo sau chỉ là khoảng trắng của LaTeX)
BLANK_RE = re.compile(r'\\blank(?![a-zA-Z])(?:\{\})?(?:\\(?=\s|$))?')
BLANK_HTML = '<span class="blank"></span>'


def tex_inline(s):
    """Đổi một đoạn văn bản LaTeX thành HTML (công thức để MathJax xử lý)."""
    s = preprocess(s.strip()).strip()
    maths = []

    def add_math(code):
        # \blank nằm trong công thức $...$ -> MathJax vẽ đường gạch
        code = BLANK_RE.sub(lambda _: r'\underline{\hspace{3em}}', code)
        maths.append(code)
        return f'{M_OPEN}{len(maths) - 1}{M_CLOSE}'

    # 1. tách công thức ra khỏi văn bản
    out = []
    i, n = 0, len(s)
    while i < n:
        if s.startswith('\\\\', i):
            out.append('\\\\')
            i += 2
        elif BLANK_RE.match(s, i):
            out.append(add_math(BLANK_HTML))
            i = BLANK_RE.match(s, i).end()
        elif s.startswith('\\$', i):
            out.append('$')
            i += 2
        elif s.startswith('$$', i):
            j = s.find('$$', i + 2)
            if j < 0:
                out.append(s[i]); i += 1; continue
            out.append(add_math('\\[' + html.escape(s[i + 2:j], quote=False) + '\\]'))
            i = j + 2
        elif s[i] == '$':
            j = i + 1
            while j < n and not (s[j] == '$' and s[j - 1] != '\\'):
                j += 1
            if j >= n:
                out.append(s[i]); i += 1; continue
            out.append(add_math('\\(' + html.escape(s[i + 1:j], quote=False) + '\\)'))
            i = j + 1
        elif s.startswith('\\(', i):
            j = s.find('\\)', i + 2)
            if j < 0:
                out.append(s[i]); i += 1; continue
            out.append(add_math('\\(' + html.escape(s[i + 2:j], quote=False) + '\\)'))
            i = j + 2
        elif s.startswith('\\[', i):
            j = s.find('\\]', i + 2)
            if j < 0:
                out.append(s[i]); i += 1; continue
            out.append(add_math('\\[' + html.escape(s[i + 2:j], quote=False) + '\\]'))
            i = j + 2
        elif s.startswith('\\includegraphics', i):
            j = i + len('\\includegraphics')
            while j < n and s[j] == ' ':
                j += 1
            opts = ''
            if j < n and s[j] == '[':
                k = s.find(']', j)
                if k < 0:
                    k = n - 1
                opts = s[j + 1:k]
                j = k + 1
            while j < n and s[j] == ' ':
                j += 1
            if j < n and s[j] == '{':
                e = match_brace(s, j)
                out.append(add_math(image_html(s[j + 1:e - 1], opts)))
                i = e
            else:
                out.append(s[i])
                i += 1
        elif s.startswith('\\ce{', i) or s.startswith('\\ce {', i):
            b = s.index('{', i)
            e = match_brace(s, b)
            out.append(add_math('\\(' + html.escape(s[i:e], quote=False) + '\\)'))
            i = e
        else:
            out.append(s[i])
            i += 1
    s = ''.join(out)

    # 2. văn bản thường
    s = html.escape(s, quote=False)
    while True:
        m = BRACE_RE.search(s)
        if not m:
            break
        b = m.end() - 1
        e = match_brace(s, b)
        inner = s[b + 1:e - 1]
        o, c = BRACE_CMDS[m.group(1)]
        s = s[:m.start()] + o + inner + c + s[e:]
    s = s.replace('\\\\', '<br>').replace('\\newline', '<br>')
    for a, b in (('\\%', '%'), ('\\&', '&amp;'), ('\\_', '_'), ('\\#', '#'),
                 ('\\{', '{'), ('\\}', '}'), ('\\ldots', '…'), ('\\dots', '…'),
                 ('\\,', '&thinsp;'), ('\\ ', ' '), ('\\True', '')):
        s = s.replace(a, b)
    s = s.replace('---', '—').replace('--', '–').replace('``', '“').replace("''", '”')
    s = s.replace('~', '&nbsp;')
    s = re.sub(r'[ \t]*\n[ \t]*', ' ', s)

    # 3. trả công thức về
    s = re.sub(M_OPEN + r'(\d+)' + M_CLOSE, lambda m: maths[int(m.group(1))], s)
    return s.strip()


def render_solution(body):
    body = re.sub(r'\\begin\{(itemize|enumerate)\}(\[[^\]]*\])?', '\x00B', body)
    body = re.sub(r'\\end\{(itemize|enumerate)\}', '\x00E', body)
    parts = re.split(r'\\item(?:\[[^\]]*\])?', body)
    pre = parts[0].replace('\x00B', '').replace('\x00E', '').strip()
    items = [p.replace('\x00B', '').replace('\x00E', '').strip() for p in parts[1:]]
    htm = ''
    if pre:
        htm += '<p>' + tex_inline(pre) + '</p>'
    if items:
        htm += '<ul class="sol">' + ''.join(f'<li>{tex_inline(it)}</li>' for it in items if it) + '</ul>'
    return htm


# ----------------------------------------------------------------------------
# Đọc câu hỏi
# ----------------------------------------------------------------------------

EX_RE = re.compile(r'\\begin\{ex\}(.*?)\\end\{ex\}', re.S)


def parse_ex_text(text, src_name=''):
    questions = []
    for m in EX_RE.finditer(text):
        raw = m.group(1)
        # mã câu hỏi trong comment ngay sau \begin{ex}[...] %[123]
        first_line = raw.split('\n', 1)[0]
        idm = re.search(r'%\s*\[(\w+)\]', first_line)
        qid = idm.group(1) if idm else None
        srcm = re.match(r'\s*\[([^\]]*)\]', raw)
        src = srcm.group(1) if srcm else ''
        body = strip_comments(raw)
        body = re.sub(r'^\s*\[[^\]]*\]', '', body, count=1)

        body = preprocess(body)
        ci = body.find('\\choice')
        if ci < 0:
            print(f'  ! Bỏ qua câu không có \\choice ({src_name}, id={qid})', file=sys.stderr)
            continue
        stem = body[:ci]
        rest = body[ci + len('\\choice'):]
        rest = re.sub(r'^\s*(\[[^\]]*\])?', '', rest)
        opts, correct = [], []
        k = 0
        while True:
            while k < len(rest) and rest[k].isspace():
                k += 1
            if k < len(rest) and rest[k] == '{':
                e = match_brace(rest, k)
                opts.append(rest[k + 1:e - 1])
                k = e
            else:
                break
        tail = rest[k:]
        # lời giải dạng lệnh \loigiai{...} -> đổi về dạng môi trường để xử lý chung
        lm = re.search(r'\\loigiai\s*\{', tail)
        if lm:
            b0 = lm.end() - 1
            e0 = match_brace(tail, b0)
            tail = (tail[:lm.start()] + '\\begin{loigiai}' + tail[b0 + 1:e0 - 1]
                    + '\\end{loigiai}' + tail[e0:])
        tail_pre = tail.split('\\begin{loigiai}')[0]
        if '\\includegraphics' in tail_pre:
            stem = stem + ' ' + tail_pre
        sol = ''
        sm = re.search(r'\\begin\{loigiai\}(.*?)\\end\{loigiai\}', tail, re.S)
        if sm:
            sol = render_solution(sm.group(1))
        opts_html = []
        for o in opts:
            o = o.strip()
            is_true = False
            if o.startswith('\\True'):
                is_true = True
                o = o[len('\\True'):]
            correct.append(is_true)
            opts_html.append(tex_inline(o))
        if not opts_html or sum(correct) < 1:
            print(f'  ! Câu không xác định được đáp án đúng ({src_name}, id={qid})', file=sys.stderr)
            if not opts_html:
                continue
        ans = correct.index(True) if True in correct else 0
        questions.append({
            'id': qid, 'src': src, 'q': tex_inline(stem),
            'opts': opts_html, 'ans': ans, 'sol': sol,
            'multi': sum(correct) > 1,
        })
    return questions


# ----------------------------------------------------------------------------
# Đọc file chính (section / subsection / input)
# ----------------------------------------------------------------------------

def resolve_input(path_str, tex_dir, root):
    p = path_str.strip()
    cands = []
    for base in (root, tex_dir):
        cands.append(base / p)
        cands.append(base / (p + '.tex'))
    for c in cands:
        if c.is_file():
            return c
    name = Path(p).name
    name = name if name.endswith('.tex') else name + '.tex'
    for base in (root, tex_dir):
        hits = sorted(base.rglob(name))
        if hits:
            return hits[0]
    return None


def parse_main(main_path, root):
    text = strip_comments(main_path.read_text(encoding='utf-8'))
    tex_dir = main_path.parent
    sections = []   # [{title, questions:[...]}]
    cur_sec, cur_sub = None, ''
    tok = re.compile(r'\\(section|subsection)\*?\{((?:[^{}]|\{[^{}]*\})*)\}|\\input\{([^}]*)\}')
    for m in tok.finditer(text):
        if m.group(1) == 'section':
            cur_sec = {'title': tex_plain(m.group(2)), 'questions': []}
            sections.append(cur_sec)
            cur_sub = ''
        elif m.group(1) == 'subsection':
            cur_sub = tex_plain(m.group(2))
        else:
            if cur_sec is None:
                cur_sec = {'title': main_path.stem, 'questions': []}
                sections.append(cur_sec)
            f = resolve_input(m.group(3), tex_dir, root)
            if not f:
                print(f'  ! Không tìm thấy file: {m.group(3)}', file=sys.stderr)
                continue
            set_dirs(f.parent)
            qs = parse_ex_text(f.read_text(encoding='utf-8'), f.name)
            for q in qs:
                q['sub'] = cur_sub
                q['sec'] = cur_sec['title']
            print(f'  {f.name}: {len(qs)} câu')
            cur_sec['questions'].extend(qs)
    return sections


def tex_plain(s):
    s = re.sub(r'\\[a-zA-Z]+\{([^{}]*)\}', r'\1', s)
    return s.replace('\\&', '&').replace('~', ' ').strip()


# ----------------------------------------------------------------------------
# Sinh HTML
# ----------------------------------------------------------------------------

def finalize(questions, key):
    seen = set()
    for i, q in enumerate(questions):
        qid = q['id'] or f'q{i + 1}'
        if qid in seen:
            qid = f'{qid}_{i + 1}'
        seen.add(qid)
        q['id'] = qid
        q.setdefault('sub', '')
        q.setdefault('sec', '')
    topics = []
    for q in questions:
        if q['sec'] not in topics:
            topics.append(q['sec'])
    return {'key': key, 'topics': topics, 'questions': questions}


def make_html(title, data):
    js = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
    out = HTML_TEMPLATE
    out = out.replace('__TITLE__', html.escape(title))
    out = out.replace('__DATA__', js)
    return out


def main():
    ap = argparse.ArgumentParser(description='Chuyển LaTeX extest -> 1 file HTML trắc nghiệm')
    ap.add_argument('input', help='File .tex chính (có \\section, \\input) hoặc 1 file câu hỏi')
    ap.add_argument('-o', '--out', default='quiz.html', help='File html xuất ra (mặc định quiz.html)')
    ap.add_argument('--no-embed', action='store_true', help='Không nhúng hình vào html, chỉ dùng đường dẫn tương đối (phải giữ nguyên vị trí file hình so với file html)')
    ap.add_argument('--root', default=None, help='Thư mục gốc để tìm các file \\input (mặc định: thư mục của file chính)')
    a = ap.parse_args()

    main_path = Path(a.input).resolve()
    root = Path(a.root).resolve() if a.root else main_path.parent
    out_path = Path(a.out)
    if out_path.suffix.lower() != '.html':
        out_path = out_path / 'quiz.html'
    out_path.parent.mkdir(parents=True, exist_ok=True)

    raw = main_path.read_text(encoding='utf-8')
    CTX['root'], CTX['main_dir'] = root, main_path.parent
    CTX['embed'] = not a.no_embed
    CTX['outdir'] = out_path.parent.resolve()
    gm = re.search(r'\\graphicspath\{((?:\{[^}]*\})+)\}', raw)
    CTX['gpaths'] = re.findall(r'\{([^}]*)\}', gm.group(1)) if gm else []
    set_dirs(main_path.parent)
    tm = re.search(r'"title"\s*:\s*"([^"]+)"', raw)
    title = tm.group(1) if tm else main_path.stem
    print(f'Đọc {main_path.name} ...')
    if re.search(r'\\section|\\input\{', raw):
        sections = parse_main(main_path, root)
    else:
        qs = parse_ex_text(raw, main_path.name)
        for q in qs:
            q['sub'] = ''
            q['sec'] = main_path.stem
        sections = [{'title': main_path.stem, 'questions': qs}]

    allq = []
    for sec in sections:
        if not sec['questions']:
            print(f'  (bỏ qua mục "{sec["title"]}" vì chưa có câu hỏi)')
            continue
        print(f'-> {sec["title"]}: {len(sec["questions"])} câu')
        allq.extend(sec['questions'])
    if not allq:
        sys.exit('Không có câu hỏi nào.')
    data = finalize(allq, slugify(title))
    out_path.write_text(make_html(title, data), encoding='utf-8')
    if CTX['missing']:
        print('  ! Hình không tìm thấy / chưa hỗ trợ:', *sorted(CTX['missing']), sep='\n    - ')
    print(f'Xong: {out_path.resolve()} ({len(allq)} câu, {len(data["topics"])} chủ đề)')


# ----------------------------------------------------------------------------
# Mẫu HTML
# ----------------------------------------------------------------------------

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>__TITLE__</title>
<script id="mjcfg">
window.MathJax={
  loader:{load:['[tex]/mhchem']},
  tex:{inlineMath:[['\\(','\\)']],displayMath:[['\\[','\\]']],packages:{'[+]':['mhchem']}},
  options:{skipHtmlTags:['script','noscript','style','textarea','pre','code']}
};
</script>
<script id="mjsrc" async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml.js"></script>
<style id="css">
:root{--bg:#f5f6f8;--fg:#1d2330;--card:#fff;--bd:#dde1e8;--ac:#2563eb;--ok:#15803d;--okbg:#e6f6ea;--bad:#b91c1c;--badbg:#fdecec;--mut:#6b7280;--star:#f59e0b}
@media(prefers-color-scheme:dark){:root{--bg:#12151c;--fg:#e6e9ef;--card:#1c212b;--bd:#2f3744;--ac:#6b9bff;--ok:#5fd18a;--okbg:#14301f;--bad:#ff8a8a;--badbg:#3a1a1a;--mut:#9aa3b2}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-text-size-adjust:100%}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--bd);padding:8px 14px;padding-top:max(8px,env(safe-area-inset-top))}
.hrow{max-width:860px;margin:0 auto;display:flex;align-items:center;gap:10px;justify-content:space-between}
.hrow h1{font-size:1rem;margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
.back{text-decoration:none;color:var(--ac);font-size:.95rem;white-space:nowrap}
.tot{font-variant-numeric:tabular-nums;color:var(--mut);font-size:.9rem;white-space:nowrap}
main{max-width:860px;margin:0 auto;padding:14px 14px 90px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:16px;margin-bottom:14px}
.meta{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:.88rem;color:var(--mut);margin-bottom:10px}
.meta .grow{flex:1}
.tag{background:var(--bg);border:1px solid var(--bd);border-radius:99px;padding:2px 10px;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.timer{font-variant-numeric:tabular-nums;font-weight:600;color:var(--fg)}
button{font:inherit;color:inherit;cursor:pointer}
.star{background:none;border:1px solid var(--bd);border-radius:10px;min-width:44px;min-height:40px;font-size:1.25rem;line-height:1;color:var(--mut)}
.star.on{color:var(--star);border-color:var(--star)}
.qtext{font-size:1.08rem;margin:4px 0 14px}
.opt{display:flex;gap:12px;width:100%;text-align:left;background:var(--card);border:1.5px solid var(--bd);border-radius:12px;padding:12px 14px;margin:9px 0;min-height:48px;align-items:flex-start}
.opt:hover:not(:disabled){border-color:var(--ac)}
.opt .l{flex:none;width:28px;height:28px;border-radius:50%;border:1.5px solid var(--bd);display:grid;place-items:center;font-weight:700;font-size:.9rem}
.opt .t{flex:1;min-width:0;overflow-wrap:anywhere}
.opt:disabled{cursor:default;color:inherit}
.opt.correct{border-color:var(--ok);background:var(--okbg)} .opt.correct .l{background:var(--ok);border-color:var(--ok);color:#fff}
.opt.wrong{border-color:var(--bad);background:var(--badbg)} .opt.wrong .l{background:var(--bad);border-color:var(--bad);color:#fff}
.fb{margin-top:14px;padding:12px 14px;border-radius:12px;border:1px solid var(--bd)}
.fb.ok{background:var(--okbg);border-color:var(--ok)} .fb.bad{background:var(--badbg);border-color:var(--bad)}
.fb h3{margin:0 0 6px;font-size:1rem}
.sol{margin:6px 0 0;padding-left:20px} .sol li{margin:6px 0}
.nav{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--bd);padding:10px 14px;padding-bottom:max(10px,env(safe-area-inset-bottom));z-index:5}
.nav .in{max-width:860px;margin:0 auto;display:flex;gap:10px}
.btn{background:var(--card);border:1.5px solid var(--bd);border-radius:12px;padding:10px 16px;min-height:46px;font-weight:600}
.btn.pri{background:var(--ac);border-color:var(--ac);color:#fff}
.btn.sm{min-height:36px;padding:4px 10px;font-size:.85rem}
.btn:disabled{opacity:.4;cursor:default}
.nav .btn{flex:1}
details.pal{margin-bottom:14px} details.pal summary{cursor:pointer;padding:8px 0;color:var(--mut)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(42px,1fr));gap:6px}
.grid button{min-height:40px;border:1.5px solid var(--bd);border-radius:8px;background:var(--card);position:relative;font-size:.9rem}
.grid .ok{background:var(--okbg);border-color:var(--ok)} .grid .bad{background:var(--badbg);border-color:var(--bad)}
.grid .cur{outline:2.5px solid var(--ac)} .grid .bm::after{content:"★";position:absolute;top:-6px;right:-3px;font-size:.8rem;color:var(--star)}
label.row{display:flex;gap:10px;align-items:center;margin:10px 0}
select{font:inherit;padding:10px;border-radius:10px;border:1.5px solid var(--bd);background:var(--card);color:inherit;width:100%;min-height:46px}
input[type=checkbox]{width:20px;height:20px}
.big{font-size:2.2rem;font-weight:800}
table{width:100%;border-collapse:collapse;font-size:.95rem}
td,th{padding:8px 6px;border-bottom:1px solid var(--bd);text-align:left}
tr.clk{cursor:pointer} tr.clk:hover{background:var(--bg)}
.mut{color:var(--mut)} .good{color:var(--ok)} .badc{color:var(--bad)}
.btnrow{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px} .btnrow .btn{flex:1;min-width:140px}
.tex-img{display:block;margin:10px auto;max-width:100%;height:auto;border-radius:6px;background:#fff}
.imgmiss{color:var(--bad);font-style:italic}
.blank{display:inline-block;min-width:5em;margin:0 2px;border-bottom:2px solid currentColor;text-align:center}
.blank.filled{padding:0 6px;color:var(--ok);border-color:var(--ok);font-weight:700}
#zoom{position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:50;display:grid;place-items:center;padding:12px}
#zoom img{max-width:100%;max-height:100%;background:#fff;border-radius:6px}
.trow{display:flex;gap:10px;align-items:center;justify-content:space-between}
.trow label.row{flex:1;margin:6px 0}
.fld{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:12px 0}
input[type=number]{font:inherit;width:90px;padding:8px;border-radius:10px;border:1.5px solid var(--bd);background:var(--card);color:inherit;min-height:42px;text-align:center}
input[type=number]:disabled{opacity:.45}
.tot.warn{color:var(--bad);font-weight:700}
.tot{font-size:1rem}
mjx-container{max-width:100%;overflow-x:auto;overflow-y:hidden}
</style></head><body>
<header><div class="hrow">
  <h1>__TITLE__</h1>
  <span class="tot" id="tot"></span>
</div></header>
<main id="app"></main>
<div class="nav" id="nav" hidden><div class="in">
  <button class="btn" id="prev">‹ Trước</button>
  <button class="btn" id="fin">Tổng kết</button>
  <button class="btn pri" id="next">Sau ›</button>
</div></div>

<script type="application/json" id="quizdata">__DATA__</script>
<script type="application/json" id="saved">null</script>
<script id="appjs">
const DATA = JSON.parse(document.getElementById('quizdata').textContent);
const SAVED = JSON.parse(document.getElementById('saved').textContent); // khác null: đây là file kết quả đã lưu
// khung trang lúc chưa vẽ gì, dùng để tạo file kết quả
const SKELETON = ['header','#app','#nav'].map(s=>document.querySelector(s).outerHTML).join('\n');
const Q = DATA.questions;
const KEY = 'tex2quiz:' + location.pathname.split('/').pop() + ':' + DATA.key + ':' + Q.length;
const $ = s => document.querySelector(s);
const app = $('#app'), nav = $('#nav');

function loadStore(){
  if(SAVED) return {bm:Object.assign({},SAVED.bm), res:{}};
  try{ const s = JSON.parse(localStorage.getItem(KEY)); if(s && s.bm && s.res) return s; }catch(e){}
  return {bm:{}, res:{}};
}
let store = loadStore();
function save(){ if(SAVED) return; try{ localStorage.setItem(KEY, JSON.stringify(store)); }catch(e){} }

function shuffle(a){ for(let i=a.length-1;i>0;i--){ const j=Math.floor(Math.random()*(i+1)); [a[i],a[j]]=[a[j],a[i]]; } return a; }
function fmt(t){ t=Math.round(t||0); const m=Math.floor(t/60), s=t%60; return String(m).padStart(2,'0')+':'+String(s).padStart(2,'0'); }
function typeset(el){ if(window.MathJax && MathJax.typesetPromise){ MathJax.typesetPromise([el]).catch(()=>{}); } }
function esc(s){ return String(s).replace(/[&<>]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
const LET = 'ABCDEFGH';

let S = null;       // phiên làm bài
let view = 'start'; // start | quiz | summary | bmlist

/* ---------------- Màn hình bắt đầu ---------------- */
function poolOf(topic, only){ return Q.map((q,k)=>k).filter(k=>Q[k].sec===topic && (!only||store.bm[Q[k].id])); }

function showStart(){
  view='start'; S=null; nav.hidden=true;
  const te=$('#tot'); te.textContent=''; te.classList.remove('warn');
  const cfg=store.cfg||{};
  const nBm=Q.filter(q=>store.bm[q.id]).length;
  const done=Object.keys(store.res).length, ok=Object.values(store.res).filter(r=>r.ok).length;
  const rows=DATA.topics.map((t,i)=>{
    const c=(cfg.t&&cfg.t[i])||{on:true,n:10};
    return `<div class="trow"><label class="row"><input type="checkbox" class="ton" data-i="${i}" ${c.on?'checked':''}>
      <span>${esc(t)} <span class="mut">(<span class="av" data-i="${i}"></span> câu)</span></span></label>
      <input type="number" class="tn" data-i="${i}" min="0" value="${c.n}" inputmode="numeric"></div>`;
  }).join('');
  const man = cfg.mode==='man';
  app.innerHTML=`<div class="card">
    <h2 style="margin-top:0">Tạo bài làm</h2>
    <p class="mut">${Q.length} câu hỏi · ${DATA.topics.length} chủ đề. Câu hỏi của các chủ đề được trộn lẫn; thứ tự câu và phương án thay đổi mỗi lần.${done?`<br>Đã lưu kết quả ${done} câu (đúng ${ok}).`:''}</p>
    <label class="row"><input type="radio" name="mode" value="rand" ${man?'':'checked'}> Số câu ngẫu nhiên giữa các chủ đề đã chọn</label>
    <label class="row"><input type="radio" name="mode" value="man" ${man?'checked':''}> Tự chỉ định số câu cho từng chủ đề</label>
    <div class="fld" style="margin:10px 0 2px"><b>Chủ đề</b>
      <span><button class="btn sm" id="selall" type="button">Chọn tất cả</button> <button class="btn sm" id="selnone" type="button">Bỏ chọn tất cả</button></span></div>
    ${rows}
    <div class="fld"><label for="total"><b>Tổng số câu</b><br><span class="mut" style="font-size:.85rem">0 = lấy tất cả câu của các chủ đề đã chọn</span></label><input type="number" id="total" min="0" value="${cfg.total||60}" inputmode="numeric"></div>
    <div class="fld"><label for="mins"><b>Thời gian (phút)</b><br><span class="mut" style="font-size:.85rem">đếm ngược · 0 = không giới hạn</span></label><input type="number" id="mins" min="0" value="${cfg.mins===undefined?60:cfg.mins}" inputmode="numeric"></div>
    <label class="row"><input type="checkbox" id="onlybm" ${cfg.only&&nBm?'checked':''} ${nBm?'':'disabled'}> Chỉ lấy từ các câu đã đánh dấu ★ (${nBm})</label>
    <div class="btnrow">
      <button class="btn pri" id="go">Bắt đầu</button>
      <button class="btn" id="bml" ${nBm?'':'disabled'}>Xem lại câu đã đánh dấu ★</button>
    </div>
    ${done?'<div class="btnrow"><button class="btn" id="clr">Xóa kết quả đã lưu (giữ dấu ★)</button></div>':''}
  </div>`;
  const only=()=>$('#onlybm').checked;
  const mode=()=>app.querySelector('input[name=mode]:checked').value;
  const pools=()=>DATA.topics.map(t=>poolOf(t,only()));
  const tn=i=>app.querySelector('.tn[data-i="'+i+'"]'), ton=i=>app.querySelector('.ton[data-i="'+i+'"]').checked;
  function refresh(){
    const P=pools(), man=mode()==='man'; let sum=0, union=0;
    DATA.topics.forEach((t,i)=>{
      const inp=tn(i), on=ton(i);
      app.querySelector('.av[data-i="'+i+'"]').textContent=P[i].length;
      inp.max=P[i].length; inp.disabled=!(man&&on);
      if(man&&on){ const v=Math.max(0,Math.min(P[i].length,parseInt(inp.value)||0)); inp.value=v; sum+=v; }
      if(on) union+=P[i].length;
    });
    const tot=$('#total'); tot.disabled=man;
    if(man) tot.value=sum;
    else { tot.max=union; const v=Math.max(0,parseInt(tot.value)||0); tot.value=(union>0&&v>union)?union:v; }
  }
  app.addEventListener('change', refresh); refresh();
  const setAll=v=>{ app.querySelectorAll('.ton').forEach(c=>c.checked=v); refresh(); };
  $('#selall').onclick=()=>setAll(true);
  $('#selnone').onclick=()=>setAll(false);
  $('#go').onclick=()=>{
    refresh();
    const P=pools(), man=mode()==='man'; let idx=[];
    const total=+$('#total').value||0;
    if(man && total>0){ DATA.topics.forEach((t,i)=>{ if(ton(i)) idx=idx.concat(shuffle(P[i].slice()).slice(0,+tn(i).value||0)); }); }
    else {
      let u=[]; DATA.topics.forEach((t,i)=>{ if(ton(i)) u=u.concat(P[i]); });
      idx = total>0 ? shuffle(u).slice(0,total) : u;   // 0 = lấy tất cả
    }
    if(!idx.length){ alert('Chưa có câu hỏi nào được chọn. Hãy chọn chủ đề và số câu.'); return; }
    const mins=Math.max(0,parseInt($('#mins').value)||0);
    store.cfg={mode:mode(), total:+$('#total').value, mins, only:only(),
      t:DATA.topics.map((t,i)=>({on:ton(i), n:+tn(i).value||0}))};
    save(); startSession(idx,false,mins);
  };
  $('#bml').onclick = showBookmarks;
  const c=$('#clr'); if(c) c.onclick=()=>{ if(confirm('Xóa toàn bộ kết quả & thời gian đã lưu?')){ store.res={}; save(); showStart(); } };
}

function startSession(idx, review, mins){
  mins = review ? 0 : (mins||0);
  S = {order: review? idx : shuffle(idx.slice()), cur:0, perm:{}, pick:{}, time:{}, review:!!review,
       t0:Date.now(), limit:mins*60, limitMin:mins, done:false, timeUp:false};
  last=Date.now(); view='quiz'; renderQ();
}

/* ---------------- Danh sách câu đánh dấu ---------------- */
function showBookmarks(){
  view='bmlist'; nav.hidden=true;
  const idx = Q.map((q,i)=>i).filter(i=>store.bm[Q[i].id]);
  app.innerHTML = `<div class="card"><h2 style="margin-top:0">Câu đã đánh dấu ★ (${idx.length})</h2>
  <table><tr><th>#</th><th>Câu hỏi</th><th>Kết quả</th><th>Thời gian</th></tr>
  ${idx.map((qi,n)=>{ const r=store.res[Q[qi].id]; return `<tr class="clk" data-n="${n}">
    <td>${n+1}</td><td>${esc(stripTags(Q[qi].q)).slice(0,70)}…</td>
    <td>${r?(r.ok?'<span class="good">Đúng</span>':'<span class="badc">Sai</span>'):'<span class="mut">—</span>'}</td>
    <td>${r?fmt(r.t):'—'}</td></tr>`; }).join('')}</table>
  <div class="btnrow"><button class="btn" id="home">‹ Quay lại</button></div></div>`;
  app.querySelectorAll('tr.clk').forEach(tr=>tr.onclick=()=>{ startSession(idx,true,0); S.cur=+tr.dataset.n; renderQ(); });
  $('#home').onclick=showStart;
}
function stripTags(h){ return h.replace(/<span class="blank"><\/span>/g,'_____').replace(/\\\(.*?\\\)|\\\[.*?\\\]/g,' … ').replace(/<[^>]+>/g,'').replace(/&nbsp;/g,' ').replace(/&amp;/g,'&').replace(/&lt;/g,'<').replace(/&gt;/g,'>'); }

/* ---------------- Hiển thị câu hỏi ---------------- */
function permOf(qi){
  if(S.review){ return Q[qi].opts.map((_,i)=>i); }
  if(!S.perm[qi]) S.perm[qi] = shuffle(Q[qi].opts.map((_,i)=>i));
  return S.perm[qi];
}
function stateOf(qi){
  // trả về {answered, pick, t}
  const q=Q[qi];
  if(S.review){ const r=store.res[q.id]; return {answered:true, pick:r?r.pick:undefined, t:r?r.t:null, has:!!r}; }
  const p=S.pick[qi]; return {answered:p!==undefined||S.done, pick:p, t:S.time[qi]||0, has:true};
}

function renderQ(){
  view='quiz'; nav.hidden=false;
  const qi=S.order[S.cur], q=Q[qi], st=stateOf(qi), perm=permOf(qi);
  const bm=!!store.bm[q.id];
  let ofs = perm.map((orig,pos)=>{
    let cls='';
    if(st.answered){ if(orig===q.ans) cls='correct'; else if(orig===st.pick) cls='wrong'; }
    return `<button class="opt ${cls}" data-pos="${pos}" ${st.answered?'disabled':''}>
      <span class="l">${LET[pos]}</span><span class="t">${q.opts[orig]}</span></button>`;
  }).join('');
  let fb='';
  if(st.answered){
    const ok = st.pick===q.ans;
    const head = st.pick===undefined ? 'Đáp án đúng đã được hiển thị' : (ok?'✔ Chính xác':'✘ Chưa đúng');
    const cls = st.pick===undefined ? '' : (ok?'ok':'bad');
    const right = LET[perm.indexOf(q.ans)];
    fb = `<div class="fb ${cls}"><h3>${head} — đáp án: ${right}</h3>${q.sol||'<span class="mut">(Chưa có lời giải)</span>'}</div>`;
  }
  app.innerHTML = `
  <div class="card">
    <div class="meta">
      <span>Câu <b>${S.cur+1}</b>/${S.order.length}</span>
      ${q.sub?`<span class="tag" title="${esc(q.sub)}">${esc(q.sub)}</span>`:''}
      <span class="grow"></span>
      <span>⏱ <span class="timer" id="qt">${st.t==null?'—':fmt(st.t)}</span></span>
      <button class="star ${bm?'on':''}" id="bm" title="Đánh dấu (phím B)">${bm?'★':'☆'}</button>
    </div>
    <div class="qtext">${q.q}</div>
    <div id="opts">${ofs}</div>
    ${fb}
  </div>
  <details class="pal"><summary>Danh sách câu hỏi</summary><div class="grid" id="grid"></div></details>`;
  // đã trả lời: điền đáp án đúng vào chỗ trống (chỉ khi câu dẫn có đúng 1 chỗ trống)
  const blanks = app.querySelectorAll('.qtext .blank');
  if(st.answered && blanks.length===1){ blanks[0].innerHTML=q.opts[q.ans]; blanks[0].classList.add('filled'); }
  app.querySelectorAll('.opt').forEach(b=>b.onclick=()=>choose(+b.dataset.pos));
  $('#bm').onclick=toggleBm;
  buildGrid();
  $('#prev').disabled = S.cur===0;
  $('#next').textContent = S.cur===S.order.length-1 ? (S.done||S.review?'Hết':'Nộp bài') : 'Sau ›';
  $('#fin').textContent = S.review?'Quay lại':(S.done?'Kết quả':'Nộp bài');
  typeset(app);
  window.scrollTo({top:0});
}

function buildGrid(){
  const g=$('#grid'); if(!g) return;
  g.innerHTML = S.order.map((qi,n)=>{
    const st=stateOf(qi); let c='';
    if(st.answered && st.pick!==undefined) c = st.pick===Q[qi].ans?'ok':'bad';
    if(n===S.cur) c+=' cur';
    if(store.bm[Q[qi].id]) c+=' bm';
    return `<button class="${c}" data-n="${n}">${n+1}</button>`;
  }).join('');
  g.querySelectorAll('button').forEach(b=>b.onclick=()=>{ S.cur=+b.dataset.n; renderQ(); });
}

function choose(pos){
  if(S.review||S.done) return;
  const qi=S.order[S.cur], q=Q[qi];
  if(S.pick[qi]!==undefined) return;
  tick();
  const orig = permOf(qi)[pos];
  S.pick[qi]=orig;
  store.res[q.id] = {pick:orig, ok:orig===q.ans, t:Math.round((S.time[qi]||0)*10)/10, ts:Date.now()};
  save(); renderQ();
}

function toggleBm(){
  const q=Q[S.order[S.cur]];
  if(store.bm[q.id]) delete store.bm[q.id]; else store.bm[q.id]=1;
  save();
  const b=$('#bm'); b.classList.toggle('on', !!store.bm[q.id]); b.textContent=store.bm[q.id]?'★':'☆';
  buildGrid();
}

/* ---------------- Đồng hồ ---------------- */
let last=Date.now();
function tick(){
  const now=Date.now(); let dt=(now-last)/1000; last=now;
  if(dt>5) dt=0; // máy ngủ
  const te=$('#tot');
  if(!S||view!=='quiz'){ return; }
  if(S.review){ te.textContent='Xem lại'; return; }
  if(S.done){ te.textContent='Đã nộp bài'; te.classList.remove('warn'); return; }
  const qi=S.order[S.cur];
  if(!document.hidden && S.pick[qi]===undefined){
    S.time[qi]=(S.time[qi]||0)+dt;
    const e=$('#qt'); if(e) e.textContent=fmt(S.time[qi]);
  }
  if(S.limit){
    const rem=S.limit-(now-S.t0)/1000;
    te.textContent='⏳ '+fmt(Math.max(0,Math.ceil(rem)));
    te.classList.toggle('warn', rem<60);
    if(rem<=0){ S.timeUp=true; showSummary(); }
  } else {
    te.textContent='Tổng: '+fmt(Object.values(S.time).reduce((a,b)=>a+b,0));
  }
}
setInterval(tick, 500);
document.addEventListener('visibilitychange', ()=>{ last=Date.now(); });

/* ---------------- Tổng kết ---------------- */
function showSummary(){
  if(!S.done){ S.done=true; S.endTs=Date.now(); }
  view='summary'; nav.hidden=true;
  const te=$('#tot'); te.textContent=''; te.classList.remove('warn');
  let ok=0, bad=0, skip=0, tot=0; const byT={};
  S.order.forEach(qi=>{
    const p=S.pick[qi], t=Q[qi].sec; (byT[t]=byT[t]||{n:0,ok:0}).n++;
    if(p===undefined) skip++; else if(p===Q[qi].ans){ ok++; byT[t].ok++; } else bad++;
    tot+=S.time[qi]||0;
  });
  const n=S.order.length;
  const used=Math.min(S.limit||1e9,(S.endTs-S.t0)/1000);
  const trows=Object.keys(byT).map(t=>`<tr><td>${esc(t)}</td><td>${byT[t].ok}/${byT[t].n}</td><td>${Math.round(byT[t].ok*100/byT[t].n)}%</td></tr>`).join('');
  const rows = S.order.map((qi,i)=>{
    const p=S.pick[qi]; const st = p===undefined?'<span class="mut">Bỏ qua</span>':(p===Q[qi].ans?'<span class="good">Đúng</span>':'<span class="badc">Sai</span>');
    return `<tr class="clk" data-n="${i}"><td>${i+1}</td><td>${esc(stripTags(Q[qi].q)).slice(0,60)}…</td><td>${st}</td><td>${fmt(S.time[qi])}</td><td>${store.bm[Q[qi].id]?'<span style="color:var(--star)">★</span>':''}</td></tr>`;
  }).join('');
  app.innerHTML = `<div class="card">
    <h2 style="margin-top:0">Kết quả${S.timeUp?' <span class="badc" style="font-size:1rem">· hết giờ</span>':''}</h2>
    <p class="mut" style="margin-top:-6px">Ngày làm: ${fmtDate(S.t0)}${SAVED?' · bản đã lưu':''}</p>
    <div class="big">${ok}/${n} <span class="mut" style="font-size:1rem">(${n?Math.round(ok*100/n):0}%)</span></div>
    <p>Đúng <b class="good">${ok}</b> · Sai <b class="badc">${bad}</b> · Bỏ qua <b>${skip}</b><br>
    Thời gian làm bài: <b>${fmt(used)}</b>${S.limit?' / '+fmt(S.limit):''} · Trung bình: <b>${fmt(n?tot/n:0)}</b>/câu</p>
    <h3>Theo chủ đề</h3>
    <table><tr><th>Chủ đề</th><th>Đúng</th><th>Tỉ lệ</th></tr>${trows}</table>
    <h3>Từng câu <span class="mut" style="font-size:.85rem;font-weight:400">(bấm để xem lại đáp án và lời giải)</span></h3>
    <table><tr><th>#</th><th>Câu hỏi</th><th>KQ</th><th>Thời gian</th><th></th></tr>${rows}</table>
    <div class="btnrow">
      <button class="btn pri" id="savefile">💾 Lưu kết quả</button>
    </div>
    ${SAVED?'':`<div class="btnrow">
      <button class="btn" id="again">Làm lại (xáo trộn mới)</button>
      <button class="btn" id="wrong" ${bad+skip?'':'disabled'}>Làm lại câu sai / bỏ qua</button>
      <button class="btn" id="home">Tạo bài mới</button>
    </div>`}</div>`;
  $('#savefile').onclick=saveResult;
  app.querySelectorAll('tr.clk').forEach(tr=>tr.onclick=()=>{ S.cur=+tr.dataset.n; renderQ(); });
  if(!SAVED){
  $('#again').onclick=()=>startSession(S.order.slice(), false, S.limitMin);
  $('#wrong').onclick=()=>startSession(S.order.filter(qi=>S.pick[qi]!==Q[qi].ans), false, 0);
  $('#home').onclick=showStart;
  }
  typeset(app); window.scrollTo({top:0});
}

/* ---------------- Lưu kết quả ra file html ---------------- */
function pad(n){ return String(n).padStart(2,'0'); }
function fmtDate(ts){ const d=new Date(ts); return pad(d.getDate())+'/'+pad(d.getMonth()+1)+'/'+d.getFullYear()+' '+pad(d.getHours())+':'+pad(d.getMinutes()); }
function defaultName(ts){ const d=new Date(ts); return pad(d.getFullYear()%100)+pad(d.getMonth()+1)+pad(d.getDate()); } // YYMMDD

function buildResultHtml(){
  // chỉ lưu các câu có trong bài làm, giữ nguyên thứ tự câu và phương án
  const qs=S.order.map(qi=>Q[qi]);
  const snap={order:[], perm:{}, pick:{}, time:{}, bm:{}, t0:S.t0, endTs:S.endTs, limit:S.limit, limitMin:S.limitMin, timeUp:S.timeUp};
  S.order.forEach((qi,n)=>{
    snap.order.push(n);
    snap.perm[n]=permOf(qi);
    if(S.pick[qi]!==undefined) snap.pick[n]=S.pick[qi];
    snap.time[n]=S.time[qi]||0;
    if(store.bm[Q[qi].id]) snap.bm[Q[qi].id]=1;
  });
  const data={key:DATA.key, topics:DATA.topics.filter(t=>qs.some(q=>q.sec===t)), questions:qs};
  const json=(id,o)=>'<script type="application/json" id="'+id+'">'+JSON.stringify(o).replace(/</g,'\\u003c')+'<\/script>';
  const el=id=>document.getElementById(id).outerHTML;
  return ['<!DOCTYPE html>', '<html lang="vi"><head><meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">',
    '<title>'+esc(document.title)+'</title>', el('mjcfg'), el('mjsrc'), el('css'),
    '</head><body>', SKELETON, json('quizdata',data), json('saved',snap), el('appjs'), '</body></html>'].join('\n');
}

async function saveResult(){
  const name=defaultName(S.t0), content=buildResultHtml();
  // Chrome / Edge trên máy tính: hộp thoại "Lưu thành" của hệ điều hành
  if(window.showSaveFilePicker){
    try{
      const h=await window.showSaveFilePicker({suggestedName:name+'.html', types:[{description:'Trang HTML', accept:{'text/html':['.html']}}]});
      const w=await h.createWritable(); await w.write(content); await w.close();
      return;
    }catch(e){ if(e.name==='AbortError') return; } // bấm Hủy; lỗi khác thì dùng cách dưới
  }
  // Trình duyệt khác (Firefox, Safari, điện thoại): hỏi tên rồi tải file về
  let f=prompt('Đặt tên file kết quả:', name);
  if(f===null) return;
  f=f.trim().replace(/[\\/:*?"<>|]+/g,'-') || name;
  if(!/\.html?$/i.test(f)) f+='.html';
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([content],{type:'text/html;charset=utf-8'}));
  a.download=f; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(()=>URL.revokeObjectURL(a.href), 60000);
}

function openSaved(){
  S=Object.assign({cur:0, review:false, done:true}, SAVED);
  showSummary();
}

function finish(){
  if(S.review){ showBookmarks(); return; }
  if(!S.done){
    const left=S.order.filter(qi=>S.pick[qi]===undefined).length;
    if(left && !confirm('Còn '+left+' câu chưa làm. Nộp bài?')) return;
  }
  showSummary();
}

/* ---------------- Điều hướng ---------------- */
$('#prev').onclick=()=>{ if(S.cur>0){ S.cur--; renderQ(); } };
$('#next').onclick=()=>{
  if(S.cur<S.order.length-1){ S.cur++; renderQ(); }
  else finish();
};
$('#fin').onclick=finish;
document.addEventListener('keydown', e=>{
  if(view!=='quiz'||!S||e.ctrlKey||e.metaKey||e.altKey) return;
  const k=e.key.toLowerCase();
  if(k==='arrowright'||k==='enter'){ $('#next').click(); }
  else if(k==='arrowleft'){ $('#prev').click(); }
  else if(k==='b'){ toggleBm(); }
  else { let p=-1; if(/^[1-8]$/.test(k)) p=+k-1; else if(k.length===1 && LET.includes(k.toUpperCase())) p=LET.indexOf(k.toUpperCase()); if(p>=0 && p<Q[S.order[S.cur]].opts.length) choose(p); }
});

document.addEventListener('click', e=>{
  const im=e.target.closest && e.target.closest('img.tex-img');
  if(!im || im.closest('.opt')) return;
  const z=document.createElement('div'); z.id='zoom'; z.innerHTML='<img src="'+im.src+'">';
  z.onclick=()=>z.remove(); document.body.appendChild(z);
});

if(SAVED) openSaved(); else showStart();
</script></body></html>
"""

if __name__ == '__main__':
    main()

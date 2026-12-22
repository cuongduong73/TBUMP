#!/usr/bin/env python3
"""Đăng quiz lên GitHub Pages.

    python publish.py                          # hỏi từng bước
    python publish.py de1.html "Đề số 1"       # đăng file html
    python publish.py main.tex "Đề số 2"       # tự chạy tex2quiz.py rồi đăng
    python publish.py --list
    python publish.py --remove "Đề số 1"
Đăng lại với cùng tên hiển thị = cập nhật đề cũ.
"""
import datetime, html, json, re, shutil, subprocess, sys, tempfile, unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
QDIR = HERE / 'quizzes'
DB = HERE / 'quizzes.json'


def git(*args, check=True):
    return subprocess.run(['git', *args], cwd=HERE, check=check)


def slugify(t):
    t = t.replace('đ', 'd').replace('Đ', 'D')
    t = ''.join(c for c in unicodedata.normalize('NFD', t) if unicodedata.category(c) != 'Mn')
    return re.sub(r'[^A-Za-z0-9]+', '-', t).strip('-').lower() or 'quiz'


def load():
    return json.loads(DB.read_text(encoding='utf-8')) if DB.exists() else []


def save_and_push(items, message):
    DB.write_text(json.dumps(items, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    git('add', '-A', '--', 'quizzes', 'quizzes.json')
    if git('diff', '--cached', '--quiet', check=False).returncode:
        git('commit', '-m', message)
    else:
        print('Nội dung không đổi.')
    git('pull', '--rebase', '--autostash')
    git('push')
    print('Xong. Trang web sẽ cập nhật sau khoảng 1-2 phút.')


def publish(src, name):
    src = Path(src).expanduser().resolve()
    if not src.is_file():
        sys.exit(f'Không tìm thấy file: {src}')
    if src.suffix.lower() not in ('.html', '.htm', '.tex'):
        sys.exit('Chỉ nhận file .html hoặc .tex')
    items = load()
    old = next((q for q in items if q['name'] == name), None)
    if old:
        fname = old['file']
    else:
        base, n, used = slugify(name), 2, {q['file'] for q in items}
        fname = base + '.html'
        while fname in used:
            fname, n = f'{base}-{n}.html', n + 1
    with tempfile.TemporaryDirectory() as tmp:
        if src.suffix.lower() == '.tex':
            out = Path(tmp) / 'quiz.html'
            subprocess.run([sys.executable, str(HERE / 'tex2quiz.py'), str(src), '-o', str(out)], check=True)
            src = out
        text = src.read_text(encoding='utf-8')
    # tên trên đầu trang quiz trùng với tên ở trang chủ
    safe = html.escape(name)
    for tag in ('title', 'h1'):
        text = re.sub(f'<{tag}>.*?</{tag}>', lambda _: f'<{tag}>{safe}</{tag}>', text, count=1, flags=re.S)
    if 'class="back"' not in text:
        text = text.replace('<div class="hrow">', '<div class="hrow">\n  <a class="back" href="../index.html">‹ Kho đề</a>', 1)
    QDIR.mkdir(exist_ok=True)
    (QDIR / fname).write_text(text, encoding='utf-8')
    entry = {'name': name, 'file': fname, 'date': datetime.date.today().isoformat()}
    items = [entry] + [q for q in items if q['name'] != name]
    save_and_push(items, f'Đăng đề: {name}')


def remove(name):
    items = load()
    hit = next((q for q in items if q['name'] == name), None)
    if not hit:
        sys.exit(f'Không có đề tên "{name}"')
    (QDIR / hit['file']).unlink(missing_ok=True)
    save_and_push([q for q in items if q is not hit], f'Xóa đề: {name}')


def main():
    a = sys.argv[1:]
    if a == ['--list']:
        for q in load():
            print(f"{q['date']}  {q['name']}  ({q['file']})")
    elif len(a) == 2 and a[0] == '--remove':
        remove(a[1])
    elif len(a) <= 2:
        src = a[0] if a else input('Kéo thả file .html/.tex vào đây rồi Enter: ').strip().strip('"\'')
        default = Path(src).stem
        name = a[1] if len(a) == 2 else input(f'Tên hiển thị [{default}]: ').strip() or default
        publish(src, name)
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()

"""Extract UTF-8 text and render selected PDF pages. Run with uv."""
import argparse
import json
from pathlib import Path


def parse_pages(spec, count):
    result = set()
    for part in spec.split(','):
        if not part.strip():
            continue
        ends = part.split('-')
        first, last = int(ends[0]), int(ends[-1])
        if not 1 <= first <= last <= count:
            raise ValueError(f'Invalid page range: {part}; PDF has {count} pages')
        result.update(range(first, last + 1))
    return sorted(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--render-pages', default='')
    args = parser.parse_args()
    from pypdf import PdfReader
    reader = PdfReader(str(args.pdf))
    pages = [{'page': i + 1, 'text': page.extract_text() or ''}
             for i, page in enumerate(reader.pages)]
    args.out.mkdir(parents=True, exist_ok=True)
    payload = {'source': str(args.pdf.resolve()), 'pageCount': len(pages), 'pages': pages}
    (args.out / 'pages.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    (args.out / 'pages.txt').write_text('\n\n'.join(f"=== 第{p['page']}页 ===\n{p['text']}" for p in pages), encoding='utf-8')
    rendered = []
    if args.render_pages:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(args.pdf))
        for number in parse_pages(args.render_pages, len(pages)):
            page = doc[number - 1]
            bitmap = page.render(scale=2)
            output = args.out / f'page-{number:03d}.png'
            bitmap.to_pil().save(output)
            rendered.append(str(output.resolve()))
            bitmap.close()
            page.close()
        doc.close()
    print(json.dumps({'pages': len(pages), 'out': str(args.out.resolve()), 'rendered': rendered}, ensure_ascii=False))


if __name__ == '__main__':
    main()

"""Собирает фронтенд: подставляет data/category_params.json в шаблон.

page.html  — тело страницы (для публикации как Artifact)
index.html — самостоятельный HTML-документ (GitHub Pages / открыть двойным кликом)
"""
import json
from pathlib import Path

here = Path(__file__).resolve().parent
params = json.loads((here.parent / "data" / "category_params.json").read_text(encoding="utf-8"))
body = (here / "page.template.html").read_text(encoding="utf-8").replace(
    "/*PARAMS*/", json.dumps(params, ensure_ascii=False, separators=(",", ":")))
(here / "page.html").write_text(body, encoding="utf-8")
(here / "index.html").write_text(
    '<!doctype html>\n<html lang="ru">\n<head>\n<meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
    "<style>:root{color-scheme:light}body{margin:0}[hidden]{display:none!important}img{max-width:100%}</style>\n"
    "</head>\n<body>\n" + body + "\n</body>\n</html>\n", encoding="utf-8")
print("built page.html, index.html")

"""Render eval/notices.yaml into phone-screenshot PNGs in eval/images/ (needs Node + Playwright).

    python eval/render.py

Builds one self-contained HTML page per notice (fonts embedded from web/node_modules), then
asks eval/render.mjs to screenshot them at a phone size. Every image carries a SYNTHETIC
footer, and app names are fictional.
"""
from __future__ import annotations

import base64
import html
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / "web/node_modules/@fontsource"
COLORS = {"FoodDash Partner": "#c2362b", "QuickBasket Rider": "#6a2bb8", "RideNow Captain": "#1f6f43"}


def font_css() -> str:
    faces = [("noto-sans", "latin"), ("noto-sans-telugu", "telugu"), ("noto-sans-devanagari", "devanagari")]
    css = []
    for pkg, subset in faces:
        for weight in (400, 700):
            f = FONTS / pkg / "files" / f"{pkg}-{subset}-{weight}-normal.woff2"
            data = base64.b64encode(f.read_bytes()).decode()
            css.append(f"@font-face{{font-family:'N';font-weight:{weight};"
                       f"src:url(data:font/woff2;base64,{data}) format('woff2');}}")
    return "".join(css)


def page(n: dict, fonts: str) -> str:
    e = html.escape
    color = COLORS.get(n["app"], "#333")
    if n.get("layout") == "earnings":
        rows = "".join(f"<tr><td>{e(a)}</td><td class=r>{e(b)}</td></tr>" for a, b in n["rows"])
        content = f"<h2>{e(n['title'])}</h2><p class=t>{e(n['shown_time'])}</p><table>{rows}</table>"
    else:
        body = "".join(f"<p>{e(p)}</p>" for p in n["body"].split("\n\n"))
        content = (f"<div class=msg><div class=t>{e(n['shown_time'])}</div><h2>{e(n['title'])}</h2>{body}</div>")
    return f"""<!doctype html><html lang="{n['lang']}"><meta charset=utf-8><style>{fonts}
body{{margin:0;font-family:'N',sans-serif;background:#f1f1f1;color:#222;width:390px}}
.bar{{background:#111;color:#fff;font-size:12px;padding:6px 14px;display:flex;justify-content:space-between}}
.app{{background:{color};color:#fff;padding:14px 16px;font-weight:700;font-size:17px}}
.wrap{{padding:14px}} .msg{{background:#fff;border-radius:12px;padding:14px 16px;box-shadow:0 1px 2px #0002}}
.t{{color:#777;font-size:13px;margin-bottom:4px}} h2{{font-size:17px;margin:4px 0 8px}}
p{{font-size:15.5px;line-height:1.6;margin:0 0 10px}} table{{width:100%;background:#fff;border-radius:12px;border-collapse:collapse}}
td{{padding:10px 14px;border-bottom:1px solid #eee;font-size:15px}} .r{{text-align:right;font-weight:700}}
.foot{{color:#999;font-size:11px;text-align:center;padding:10px}}</style>
<div class=bar><span>9:41</span><span>4G ▮▮▮</span></div><div class=app>{e(n['app'])}</div>
<div class=wrap>{content}</div><div class=foot>SYNTHETIC CASE: dramatised · Hakku evaluation set</div></html>"""


def main():
    notices = yaml.safe_load((ROOT / "eval/notices.yaml").read_text(encoding="utf-8"))["notices"]
    fonts = font_css()
    out = ROOT / "eval/images"
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        manifest = []
        for n in notices:
            p = Path(d) / f"{n['id']}.html"
            p.write_text(page(n, fonts), encoding="utf-8")
            manifest.append({"html": str(p), "png": str(out / f"{n['id']}.png")})
        m = Path(d) / "manifest.json"
        m.write_text(json.dumps(manifest))
        env = {**os.environ}
        if "NODE_PATH" not in env:
            env["NODE_PATH"] = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
        subprocess.run(["node", str(ROOT / "eval/render.mjs"), str(m)], check=True, env=env)
    print(f"rendered {len(notices)} images into {out.relative_to(ROOT)}")


if __name__ == "__main__":
    sys.exit(main())

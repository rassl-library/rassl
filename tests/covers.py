"""Draw test covers in English, Sinhala and Tamil. Needs the Noto fonts and Playwright's Chromium (node)."""
import subprocess
import sys
from pathlib import Path

COVERS = {
    "en_front": ("en", "background:#efe9dc", "<h1>The Mahavamsa</h1><h2>The Great Chronicle of Ceylon</h2><p>Translated by<br>WILHELM GEIGER</p><p>Asian Educational Services</p>"),
    "en_back": ("en", "background:#33506b;color:#fff", "<p style='margin-top:300px'>An account of the kings of the island.</p><p>First published 1912</p><div style='background:#fff;padding:20px;display:inline-block'><img src='barcode.svg' width=420 height=170></div>"),
    "si_front": ("si", "background:#7a1f1f;color:#fff", "<h1>මහාවංසය</h1><h2>ශ්‍රී ලංකාවේ ඉතිහාසය</h2><p>මාර්ටින් වික්‍රමසිංහ</p><p>ගොඩගේ ප්‍රකාශකයෝ</p>"),
    "si_back": ("si", "background:#d9d2c0", "<p style='margin-top:300px'>පළමු මුද්‍රණය 1998</p><p>ISBN 978-955-20-3456-5</p>"),
    "ta_front": ("ta", "background:#123a5a;color:#fff", "<h1>யாழ்ப்பாண சரித்திரம்</h1><p>முத்துத்தம்பிப்பிள்ளை</p>"),
}
JS = """const {chromium}=require('playwright');(async()=>{const b=await chromium.launch();const p=await b.newPage({viewport:{width:900,height:1200}});
await p.goto('file://'+process.argv[2]+'/c.html');for(const i of process.argv.slice(3))await p.locator('#'+i).screenshot({path:process.argv[2]+'/'+i+'.png'});await b.close()})()"""


def draw(folder):
    import zxingcpp
    folder = Path(folder)
    (folder / "barcode.svg").write_text(zxingcpp.create_barcode("9788120602182", zxingcpp.BarcodeFormat.EAN13).to_svg().replace(
        "<svg ", '<svg viewBox="0 0 113 50" ', 1))
    (folder / "c.html").write_text("<meta charset=utf-8><style>h1{font-size:72px}</style>" + "".join(
        f"<div id={k} lang={l} style='width:800px;height:1100px;padding:80px;box-sizing:border-box;text-align:center;font:32px Noto Serif,Noto Sans Sinhala,Noto Sans Tamil;{css}'>{b}</div>"
        for k, (l, css, b) in COVERS.items()), encoding="utf-8")
    (folder / "s.js").write_text(JS)
    subprocess.run(["node", str(folder / "s.js"), str(folder), *COVERS], check=True)


if __name__ == "__main__":
    draw(sys.argv[1])

"""將 docs/report 的互動式圖表轉為報告書所需的 PNG（使用既有 Playwright Chromium）。

執行方式（於專案根目錄）：
    backend/.venv/bin/python docs/report/figures/render_figures.py

產出：docs/report/figures/{architecture, er-diagram, workflow, exp_charts}.png
"""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
REPORT = HERE.parent

# (HTML 檔, SVG 選擇器, 輸出檔, 寬, 高, 切換分頁的按鈕索引)
TARGETS = [
    ("architecture.html", "#diagram", "architecture.png", 1400, 700, None),
    ("er-diagram.html", "#er", "er-diagram.png", 1790, 1110, None),
]


def _extract_svg(page, selector: str, width: int, height: int) -> str:
    return page.evaluate(
        """([sel, w, h]) => {
            const svg = document.querySelector(sel).cloneNode(true);
            svg.setAttribute('width', w); svg.setAttribute('height', h);
            svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
            svg.removeAttribute('style');
            const vp = svg.querySelector('#viewport'); if (vp) vp.setAttribute('transform', '');
            return new XMLSerializer().serializeToString(svg);
        }""",
        [selector, width, height],
    )


def _shoot_svg(browser, svg_markup: str, out: Path, width: int, height: int) -> None:
    page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=2)
    page.set_content(f"<html><body style='margin:0'>{svg_markup}</body></html>")
    page.wait_for_timeout(300)
    page.locator("svg").first.screenshot(path=str(out))
    page.close()
    print(f"已輸出 {out.relative_to(REPORT.parent.parent)}")


def main() -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for html, sel, png, w, h, _ in TARGETS:
            page = browser.new_page(viewport={"width": 1600, "height": 1000})
            page.goto((REPORT / html).as_uri())
            page.wait_for_timeout(500)
            markup = _extract_svg(page, sel, w, h)
            page.close()
            _shoot_svg(browser, markup, HERE / png, w, h)

        # 流程圖：三個分頁各輸出一張，並以第一個分頁作為 workflow.png
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.goto((REPORT / "workflow.html").as_uri())
        for idx in range(3):
            page.locator("#tabs button").nth(idx).click()
            page.wait_for_timeout(300)
            vb = page.evaluate("document.querySelector('#wf').getAttribute('viewBox').split(' ').map(Number)")
            w, h = int(vb[2]), int(vb[3])
            markup = page.evaluate(
                """([w, h]) => { const s = document.querySelector('#wf').cloneNode(true);
                     s.setAttribute('width', w); s.setAttribute('height', h); s.removeAttribute('style');
                     return new XMLSerializer().serializeToString(s); }""",
                [w, h],
            )
            name = "workflow.png" if idx == 0 else f"workflow-{idx + 1}.png"
            _shoot_svg(browser, markup, HERE / name, w, h)
        page.close()

        svg = (HERE / "exp_charts.svg").read_text(encoding="utf-8")
        svg = svg.split("?>", 1)[1] if svg.startswith("<?xml") else svg
        _shoot_svg(browser, svg, HERE / "exp_charts.png", 1500, 940)
        browser.close()


if __name__ == "__main__":
    main()

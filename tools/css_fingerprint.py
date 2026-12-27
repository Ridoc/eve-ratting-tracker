#!/usr/bin/env python3
"""Computed-style fingerprint of every page/state/width, to prove a CSS refactor changes nothing.

  css_fingerprint.py capture URL COOKIE OUT.json   # needs a running, seeded app and its tracker_session cookie
  css_fingerprint.py diff A.json B.json            # exit 1 on any difference

No widths/heights are recorded, so clock text and data length cannot cause noise.
"""
import json
import re
import sys

PAGES = ["/", "/history", "/history/corp", "/tracker", "/statistics", "/pilots", "/pilots/progression",
         "/settings", "/settings/corp-sharing"]
WIDTHS = [375, 1024, 1440]
PROPS = ["display", "position", "margin-top", "margin-right", "margin-bottom", "margin-left", "padding-top",
         "padding-right", "padding-bottom", "padding-left", "border-top-width", "border-right-width",
         "border-bottom-width", "border-left-width", "border-top-style", "border-top-color", "border-radius",
         "font-family", "font-size", "font-weight", "font-style", "line-height", "letter-spacing", "text-transform",
         "text-align", "color", "background-color", "background-image", "box-shadow", "grid-template-columns",
         "grid-template-rows", "gap", "flex-direction", "flex-wrap", "flex-grow", "flex-shrink", "justify-content",
         "align-items", "overflow-x", "overflow-y", "visibility", "opacity", "z-index", "top", "left", "right",
         "bottom", "cursor", "white-space", "text-decoration-line", "transform", "transition-duration"]

JS = """(props) => {
  const out = {};
  const walk = (el, path) => {
    if (['SCRIPT','STYLE','LINK','META','TITLE','HEAD'].includes(el.tagName)) return;
    const cs = getComputedStyle(el), o = {};
    for (const p of props) o[p] = cs.getPropertyValue(p);
    out[path] = o;
    const seen = {};
    for (const c of el.children) {
      const k = c.tagName.toLowerCase() + (c.id ? '#' + c.id : '');
      seen[k] = (seen[k] || 0) + 1;
      walk(c, path + '/' + k + '[' + (seen[k] - 1) + ']');
    }
  };
  walk(document.body, 'body');
  return out;
}"""


def capture(url, cookie, out):
    from playwright.sync_api import sync_playwright
    result = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in WIDTHS:
            ctx = browser.new_context(viewport={"width": width, "height": 900})
            ctx.add_cookies([{"name": "tracker_session", "value": cookie, "url": url}])
            page = ctx.new_page()
            def snap(name):
                page.wait_for_timeout(700)
                result[f"{name}@{width}"] = page.evaluate(JS, PROPS)
            for path in PAGES:
                page.goto(url + path, wait_until="networkidle")
                snap(path)
            page.goto(url + "/tracker", wait_until="networkidle")
            if not page.locator("#startBtn").count():
                raise SystemExit("css_fingerprint: #startBtn missing at /tracker, tracker states cannot be captured")
            snap("tracker-start")
            page.click("#startBtn")
            page.wait_for_selector("#completeBtn", timeout=8000)
            snap("tracker-running")
            page.click("#completeBtn")
            page.wait_for_selector("#modalContent", timeout=8000)
            snap("tracker-modal")
            ctx.close()
        browser.close()
    with open(out, "w") as f:
        json.dump(result, f, sort_keys=True)
    print(f"captured {len(result)} snapshots, {sum(len(v) for v in result.values())} elements -> {out}")


def diff(a, b):
    A, B = json.load(open(a)), json.load(open(b))
    n = 0
    for key in sorted(set(A) | set(B)):
        if key not in A or key not in B:
            print(f"snapshot only in one side: {key}"); n += 1; continue
        for path in sorted(set(A[key]) | set(B[key])):
            x, y = A[key].get(path), B[key].get(path)
            if x is None or y is None:
                print(f"{key} {path}: element only in {'B' if x is None else 'A'}"); n += 1; continue
            for p in PROPS:
                if x[p] != y[p]:
                    n += 1
                    if n <= 40:
                        print(f"{key} {path} {p}: {x[p]!r} -> {y[p]!r}")
    print(f"{n} differences")
    return 1 if n else 0


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "capture":
        capture(*sys.argv[2:])
    elif len(sys.argv) == 4 and sys.argv[1] == "diff":
        sys.exit(diff(sys.argv[2], sys.argv[3]))
    else:
        print(__doc__); sys.exit(2)

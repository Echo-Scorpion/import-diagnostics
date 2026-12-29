"""Exercise the offline report in an isolated browser with the network disabled."""

import argparse
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from import_diagnostics import inspect_purchases, inspect_transfers, save_review, verify_history  # noqa: E402


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def fixtures(root):
    packet = root / "fictional"
    packet.mkdir()
    source = packet / "transfers.csv"
    source.write_bytes((ROOT / "examples/01-multiline-mismatch/transfers.csv").read_bytes())
    original = save_review(inspect_transfers(packet, packet="Bin check"), root)
    source.write_bytes(source.read_bytes().replace(b",4,", b",5,"))
    corrected = save_review(
        inspect_transfers(packet, packet="Bin check"),
        root,
        previous=original,
        note="Receiving slip checked.",
    )
    require(verify_history(corrected) == [corrected.name, original.name], "Correction history")
    source.write_bytes(source.read_bytes() + b'Z,"lost\nend\n')
    broken = save_review(inspect_transfers(packet), root)
    source.write_text(
        "movement,leg,part,location,qty,label\n" + "7" * 230 + ",out,P1,A,,<script>1</script>\n"
    )
    long = save_review(inspect_transfers(packet), root)
    empty = save_review(inspect_transfers(ROOT / "examples/10-empty-export"), root)
    unresolved = save_review(
        inspect_transfers(ROOT / "examples/10-empty-export", packet="Bin check"), root, previous=original
    )
    orders = save_review(inspect_purchases(ROOT / "demo/purchasing", packet="Receiving"), root)
    files = root / "split order"
    shutil.copytree(ROOT / "demo/purchasing", files)
    lines = files / "lines.csv"
    lines.write_bytes(lines.read_bytes().replace(b",10,active", b",5,active"))
    excess = save_review(inspect_purchases(files, packet="Split order"), root)
    receipts = files / "receipts.csv"
    receipts.write_bytes(receipts.read_bytes().split(b"R3,P1")[0])
    continuing = save_review(inspect_purchases(files, packet="Split order"), root, previous=excess)
    mixed = save_review(inspect_transfers(ROOT / "examples/08-mixed-results"), root)
    return {
        k: (v / "review.html").resolve().as_uri()
        for k, v in (
            ("review", original),
            ("corrected", corrected),
            ("incomplete", broken),
            ("empty", empty),
            ("unresolved", unresolved),
            ("continuing", continuing),
            ("long", long),
            ("purchasing", orders),
            ("mixed", mixed),
        )
    }


def contrast(page, selector):
    """Measure inherited opaque foreground and background in the actual CSS."""
    return page.locator(selector).first.evaluate("""node => {
        const rgb = s => s.match(/[0-9.]+/g).map(Number);
        function lum(s) {
          const [r,g,b] = rgb(s).map(v => v/255).map(v =>
              v <= .04045 ? v / 12.92 : Math.pow((v+.055)/1.055, 2.4));
          return 0.2126*r + 0.7152*g + 0.0722*b;
        }
        const fg = lum(getComputedStyle(node).color);
        while (node && getComputedStyle(node).backgroundColor === "rgba(0, 0, 0, 0)") node = node.parentElement;
        const bg = node ? lum(getComputedStyle(node).backgroundColor) : 1;
        return (Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05);
    }""")


def exercise(browser, urls, out):
    errors = []
    page = browser.new_page(offline=True, reduced_motion="reduce")
    page.set_default_timeout(10000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda r: errors.append(r.url) if not r.url.startswith("file:") else None)
    for width, height in ((1280, 800), (640, 850), (360, 800), (320, 600)):
        page.set_viewport_size({"width": width, "height": height})
        for key, url in urls.items():
            page.goto(url)
            require(page.locator(".controls").is_visible(), "Offline scripts failed")
            require(
                page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                f"{key} overflow at {width}px",
            )
            if key == "review":
                a, b = page.locator("#findings .trace").all()
                require("Lines 2–3" in a.inner_text() and "Line 4" in b.inner_text(), "Incorrect spans")
                require("00-9" in a.inner_text() and "00-9" in b.inner_text(), "Part hidden")
                if width >= 360:
                    pos = b.locator(".raw", has_text="4").first.bounding_box()
                    require(
                        pos and pos["y"] + pos["height"] <= height, f"Second count below fold at {width}"
                    )
                for sel in (
                    "body",
                    "h1",
                    "h3 span",
                    "summary",
                    "dt",
                    ".trace-head span",
                    "button[aria-pressed=true]",
                    ".brand a",
                ):
                    require(contrast(page, sel) >= 4.5, f"Contrast too low for {sel}")
            elif key == "incomplete":
                require(
                    "Coverage incomplete" in page.locator("h1").inner_text(),
                    "Missing incomplete warning",
                )
            elif key == "long":
                require("Blank" in page.locator("#findings").inner_text(), "Blank hidden")
                require(page.locator("script").count() == 1, "Data became markup")
            elif key == "empty":
                require("No data records" in page.locator("h1").inner_text(), "Incorrect empty state")
            elif key == "continuing":
                require(page.locator("#findings").is_visible(), "Ongoing issue hidden")
                require(
                    "Earlier evidence is missing" in page.locator(".intro").inner_text(), "No warning"
                )
            elif key == "unresolved":
                require(
                    "unverified" in page.locator("h1").inner_text()
                    and page.locator("#changes").is_visible(),
                    "Unresolved history is hidden behind a clean current status",
                )
                require("0007" in page.locator("#changes").inner_text(), "Lost the old ID")
                if out and width == 360:
                    page.screenshot(path=out / "unresolved.png", full_page=True)
            if out and (
                width in (1280, 360) and key == "review" or width == 1280 and key == "purchasing"
            ):
                page.screenshot(path=out / f"{key}-{width}.png", full_page=True)
        print("fit", width, len(urls), "states")
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(urls["review"])
    for _ in range(6):
        page.keyboard.press("Tab")
        if page.locator("input:focus").count():
            break
        require(
            page.evaluate("getComputedStyle(document.activeElement).outlineStyle !== 'none'"),
            "Missing keyboard focus outline",
        )
    require(page.locator("input:focus").count() == 1, "Search unreachable by keyboard")
    page.keyboard.type("does-not-exist")
    require("No matches" in page.get_by_role("status").inner_text(), "Empty result not announced")
    page.keyboard.press("Escape")
    require(page.locator("#findings article").is_visible(), "Escape did not reset")
    page.keyboard.type("zinc")
    require("zinc" in page.locator("#findings").inner_text(), "Search hit still hidden in details")
    page.keyboard.press("Escape")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    require(
        page.locator("#findings details").first.get_attribute("open") is not None, "Details not operable"
    )
    page.reload()
    require(page.locator("#findings").is_visible(), "Review did not reopen")
    page.goto(urls["corrected"])
    page.locator("button[aria-controls=changes]").focus()
    page.keyboard.press("Enter")
    require("Cleared" in page.locator("#changes").inner_text(), "Correction outcome not visible")
    if out:
        page.screenshot(path=out / "corrected.png", full_page=True)
    page.get_by_role("link", name="Open previous review").click()
    require(page.url == urls["review"], "History link changed the original")
    page.go_back()
    require(page.url == urls["corrected"], "Back navigation did not recover the correction")
    page.goto(urls["mixed"])
    page.locator("button[aria-controls=results]").click()
    page.locator("input").fill("no-such-record")
    page.emulate_media(media="print")
    require(page.locator("#findings article").first.is_visible(), "Print hides findings")
    page.emulate_media(media="screen")
    page.goto(urls["unresolved"])
    page.locator("button[aria-controls=sources]").click()
    require(not page.locator("#changes").is_visible(), "Sources did not replace the history")
    page.emulate_media(media="print")
    require(page.locator("#changes").is_visible(), "Print hides the unresolved history")
    require("0007" in page.locator("#changes").inner_text(), "Print loses the unresolved ID")
    page.goto(urls["continuing"])
    require(page.locator("#findings").is_visible(), "Print lost the ongoing finding")
    require(page.locator("#changes").is_visible(), "Print hid a missing contributor")
    require("Assigned receipt · R3 · P1" in page.locator("#changes").inner_text(), "Missing R3")
    page.close()
    page = browser.new_page(offline=True, java_script_enabled=False)
    page.goto(urls["review"])
    require(
        page.locator("#findings .trace").count() == 2 and not page.locator(".controls").is_visible(),
        "Static review is unusable",
    )
    page.close()
    require(not errors, str(errors))
    print("Keyboard, search, no-script, print, contrast, history and network checks passed")


def walkthrough(browser, source, out):
    errors = []
    page = browser.new_page(offline=True, reduced_motion="reduce")
    page.set_default_timeout(20000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda r: errors.append(r.url) if not r.url.startswith("file:") else None)
    home = source.resolve().as_uri()
    for width in (320, 360, 820, 1280):
        page.set_viewport_size({"width": width, "height": 850})
        page.goto(home)
        require(
            page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
            f"Walkthrough overflows at {width}",
        )
        if out and width in (360, 1280):
            page.screenshot(path=out / f"walkthrough-{width}.png", full_page=True)
    links = page.get_by_role("link")
    require(links.count() == 16, "Walkthrough links changed")
    for i in range(links.count()):
        target = links.nth(i)
        key = target.get_attribute("data-case")
        target.click()
        page.wait_for_url("**/review.html")
        require(page.locator("h1").is_visible() and page.locator(".controls").is_visible(), key)
        if key.endswith("-corrected"):
            page.locator("button[aria-controls=changes]").click()
            require("Cleared" in page.locator("#changes").inner_text(), key)
            require("Unverified" not in page.locator("#changes").inner_text(), key)
        page.go_back()
        require(page.url == home, "Lost position in the walkthrough")
    page.close()
    require(not errors, str(errors))
    print("All 16 local walkthrough links, corrected views and back navigation passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", help="Existing Chromium browser channel such as msedge.")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--showcase", type=Path, help="Optional generated index.html.")
    parser.add_argument("--executable", type=Path, help="Path to an existing Chromium executable.")
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="offline report ") as work:
        urls = fixtures(Path(work))
        with sync_playwright() as p:
            with p.chromium.launch(
                channel=args.channel, executable_path=args.executable, headless=True, timeout=70000
            ) as br:
                print("Browser", br.version)
                exercise(br, urls, args.screenshots)
                if args.showcase:
                    walkthrough(br, args.showcase, args.screenshots)


if __name__ == "__main__":
    main()

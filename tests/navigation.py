"""Exercise the WebUI with a local fixture and real Chromium mouse input."""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

VIEW = Path(__file__).resolve().parents[1] / "views" / "inspector"

BRIDGE = """
const info = {id: "test", time: 1, state: "ok", schema: 2, mode: "basic",
              message: "test", handlers: [], duration: 1000000};
const spans = [];
function add(parent, start, end, extra = {}) {
  const id = spans.length;
  spans.push({id, parent, name: "Test.call" + id, kind: id ? "stage" : "event",
              state: "ok", start: start * 1000, end: end * 1000,
              pauses: [], outputs: [], ...extra});
}
add(null, 0, 1000);
add(0, 100, 850);
add(1, 200, 400);
add(1, 450, 500, {helper: true});
add(0, 650, 920);
for (let i = 0; i < 20; i++) add(0, 700, 750);
add(0, 960, 970);
window.AstrBotPluginView = {
  ready: async () => {},
  apiGet: async path => path === "state" ?
    {enabled: false, mode: "basic", running: [], events: [info]} : {info, spans, pool: []}
};
"""

SNAPSHOTS = """
info.mode = "standard";
const pool = ["<snapshot limit>",
  {text: "before", keep: true, data: {deleted: null, list: [1, 2]}},
  {text: "after", keep: true, data: {added: false, list: [1, 3]}},
  {text: "second call"}
];
Object.assign(spans[0], {before: 1, after: 3});
Object.assign(spans[1], {before: 1, after: 2});
Object.assign(spans[2], {before: 2, after: 3});
Object.assign(spans[4], {start: 400000, before: 1, after: 0});
const other = {...info, id: "other", message: "another", time: 0};
window.AstrBotPluginView.apiGet = async path => path === "state" ?
  {enabled: false, mode: "standard", running: [], events: [info, other]} :
  {info: path === "event/other" ? other : info, spans, pool};
"""


def load(page, snapshots=False):
    page.route(
        "https://test.invalid/*",
        lambda route: route.fulfill(
            path=VIEW / Path(urlsplit(route.request.url).path).name
        ),
    )
    page.add_init_script(BRIDGE + (SNAPSHOTS if snapshots else ""))
    page.goto("https://test.invalid/index.html")


def check(page):
    load(page)
    mouse = page.mouse
    view = page.locator("#timeline")
    readout = page.locator(".time-readout")
    label = page.locator('.row[data-id="1"] .label')
    child = page.locator('.row[data-id="2"]')
    picked = page.locator(".row.picked")
    expect(readout).to_have_text("+0 ms")
    ticks = page.locator(".ticks").bounding_box()
    y = ticks["y"] + 16

    def x(ms):
        return ticks["x"] + ticks["width"] * ms / 1000

    def drag(button, start, end):
        mouse.move(*start)
        mouse.down(button=button)
        mouse.move(*end, steps=4)
        mouse.up(button=button)

    mouse.click(x(954), y)
    expect(readout).to_have_text("+920 ms")  # The 960 ms row is below the viewport.
    drag("left", (x(200), y + 80), (x(453), y + 80))
    expect(readout).to_have_text("+400 ms")  # Hidden helper.
    expect(picked).to_have_attribute("data-id", "0")
    label.click()
    expect(child).to_have_count(0)
    expect(picked).to_have_attribute("data-id", "1")
    expect(readout).to_have_text("+650 ms")
    mouse.click(x(105), y)
    expect(readout).to_have_text("+0 ms")  # Folded row.
    label.click()
    expect(child).to_be_visible()
    child.locator(".label").click()
    expect(picked).to_have_attribute("data-id", "2")
    bar = page.locator('.row[data-id="1"] .bar').bounding_box()
    mouse.click(x(778), bar["y"] + bar["height"] / 2)
    expect(picked).to_have_attribute("data-id", "1")
    expect(child).to_be_visible()
    expect(readout).to_have_text("+100 ms")
    expect(page.locator("#pin")).to_be_disabled()
    page.keyboard.press("ArrowRight")
    expect(readout).to_have_text("+200 ms")

    def scroll():
        return view.evaluate("v => [v.scrollLeft, v.scrollTop]")

    mouse.move(x(370), y + 80)
    mouse.wheel(0, -400)
    expect(page.locator("#fit")).to_have_text("200%")
    left, top = scroll()
    assert abs(left - ticks["width"] * 0.37) <= 2 and top == 0

    # The left column stays pinned while the zoomed time axis scrolls horizontally.
    names = child.locator(".names")
    track = child.locator(".track")
    row_y = names.bounding_box()["y"]
    label.hover()
    mouse.wheel(0, 48)
    page.wait_for_function("document.querySelector('#timeline').scrollTop === 48")
    assert scroll() == [left, 48]
    assert names.bounding_box()["y"] == track.bounding_box()["y"] == row_y - 48
    expect(page.locator("#fit")).to_have_text("200%")
    mouse.move(ticks["x"] - 12, y)
    mouse.wheel(0, -48)
    page.wait_for_function("document.querySelector('#timeline').scrollTop === 0")
    assert scroll() == [left, top]
    expect(page.locator("#fit")).to_have_text("200%")

    page.evaluate("""() => {
        window.controlWheels = [];
        window.addEventListener("wheel", e => {
            if (e.ctrlKey) window.controlWheels.push(e.defaultPrevented);
        });
    }""")
    page.keyboard.down("Control")
    mouse.wheel(0, 120)
    mouse.move(x(370), y + 80)
    mouse.wheel(0, -400)
    page.keyboard.up("Control")
    page.wait_for_function("window.controlWheels.length === 2")
    assert page.evaluate("window.controlWheels") == [True, True]
    assert scroll() == [left, top]
    expect(page.locator("#fit")).to_have_text("200%")
    page.keyboard.down("Shift")
    mouse.wheel(0, 60)
    page.keyboard.up("Shift")
    page.wait_for_function(
        "left => document.querySelector('#timeline').scrollLeft === left", arg=left + 60
    )
    drag("middle", (x(370), y + 80), (x(370) + 30, y + 60))
    assert scroll() == [left + 30, top + 20]
    expect(page.locator("#fit")).to_have_text("200%")
    expect(readout).to_have_text("+200 ms")
    mouse.wheel(0, 400)
    expect(page.locator("#fit")).to_have_text("100%")
    assert scroll() == [0, top + 20]


def check_comparison(page):
    load(page, snapshots=True)
    page.locator("#tabs button", has_text="对象树").click()
    cursor = page.locator(".time-readout")
    baseline = page.locator("#unpin")
    pin = page.locator("#pin")
    titles = page.locator(".compare-title")
    tree = page.locator(".compare-tree")
    expect(titles.first).to_contain_text("未设置")
    expect(titles.last).to_contain_text("Test.call0")
    page.locator('.row[data-id="1"] .bar').click()
    expect(cursor).to_have_text("+100 ms")
    expect(baseline).to_be_hidden()
    pin.click()
    expect(baseline).to_contain_text("+100 ms")
    page.keyboard.press("ArrowRight")
    expect(cursor).to_have_text("+200 ms")
    expect(titles.last).to_contain_text("Test.call2 · 开始")
    for kind, key in [("new", "added"), ("edited", "text"), ("removed", "deleted")]:
        row = tree.locator(f'[data-change="{kind}"]').filter(has_text=key).last
        expect(row).to_be_visible()
        assert (
            row.evaluate("r => getComputedStyle(r).backgroundColor")
            != "rgba(0, 0, 0, 0)"
        )
    expect(tree.locator(".compare-line", has_text="keep")).not_to_have_attribute(
        "data-change", "edited"
    )
    expect(tree).to_contain_text("null")
    expect(tree).to_contain_text("false")
    expect(page.locator(".change-counts")).to_contain_text("改动 2")

    # Two different snapshots occupy the same microsecond.
    page.keyboard.press("ArrowRight")
    expect(cursor).to_have_text("+400 ms")
    expect(titles.last).to_contain_text("Test.call2 · 结束")
    expect(tree).to_contain_text("second call")
    page.locator('.row[data-id="4"] .bar').click()
    expect(cursor).to_have_text("+400 ms")
    expect(titles.last).to_contain_text("Test.call4 · 开始")
    expect(page.locator(".change-counts")).to_have_text("字段相同")
    page.keyboard.press("ArrowRight")
    expect(cursor).to_have_text(
        "+700 ms"
    )  # Skip duplicate and hidden helper endpoints.
    expect(pin).to_be_disabled()
    expect(tree.locator("[data-change]")).to_have_count(0)
    page.keyboard.press("ArrowLeft")
    expect(cursor).to_have_text("+400 ms")
    page.locator("#maximize").click()
    page.keyboard.press("ArrowLeft")
    expect(titles.last).to_contain_text("+200 ms")
    expect(baseline).to_contain_text("+100 ms")
    page.locator("#maximize").click()
    page.locator("#search").press("ArrowLeft")
    expect(cursor).to_have_text("+200 ms")
    page.locator('.row[data-id="1"] .fold').click()
    expect(cursor).to_have_text("+0 ms")
    page.keyboard.press("ArrowRight")
    expect(cursor).to_have_text("+400 ms")
    expect(baseline).to_contain_text("+100 ms")
    page.locator("#tabs button", has_text="字段变化").click()
    expect(titles.last).to_contain_text("+400 ms")
    baseline.click()
    expect(baseline).to_be_hidden()
    pin.click()
    expect(baseline).to_contain_text("+400 ms")
    page.locator('.event-card[data-id="other"]').click()
    expect(cursor).to_have_text("+0 ms")
    expect(baseline).to_be_hidden()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        check(browser.new_page(viewport={"width": 1280, "height": 800}))
        check_comparison(browser.new_page(viewport={"width": 1280, "height": 800}))
        browser.close()
    print("Timeline navigation and snapshot comparison passed.")

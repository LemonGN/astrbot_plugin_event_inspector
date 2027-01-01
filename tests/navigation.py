"""Exercise the WebUI with a local fixture and real Chromium mouse input."""

import json
import os
import re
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


BOOKMARK_API = """
{
  const api = window.AstrBotPluginView;
  const get = api.apiGet, post = api.apiPost;
  api.apiGet = async (path, ...args) => {
    const result = await get(path, ...args);
    if (path === "state") return {...result, preferences:JSON.parse(sessionStorage.getItem("prefs") || "{}")};
    if (!path.startsWith("event/")) return result;
    return {...result, bookmarks: JSON.parse(sessionStorage.getItem(path) || "[]")};
  };
  api.apiPost = async (path, body) => {
    if (path === "preferences") {
      const saved = JSON.parse(sessionStorage.getItem("prefs") || "{}");
      sessionStorage.setItem("prefs", JSON.stringify({...saved, ...body}));
      return {saved:true};
    }
    if (path !== "bookmark") return post(path, body);
    const key = "event/" + body.event;
    const doc = await api.apiGet(key);
    const {span, edge, name} = body;
    const s = doc.spans[span];
    const marks = doc.bookmarks.filter(m => m.span !== span || m.edge !== edge);
    if (body.action !== "delete")
      marks.push({span, edge, name, at:s[edge], seq:s[edge === "start" ? "in" : "out"]?.seq});
    marks.sort((a,b) => a.at - b.at);
    sessionStorage.setItem(key, JSON.stringify(marks));
    return {bookmarks:marks};
  };
}
"""


def add_mark(page, name=None):
    page.locator("#add-bookmark").click()
    field = page.locator("#bookmark-name")
    if name:
        field.fill(name)
    field.press("Enter")
    expect(page.locator("#bookmark-dialog")).not_to_be_visible()


def compare_from_here(page):
    add_mark(page)
    page.locator("#bookmark-base").select_option(
        index=page.locator("#bookmark-base option").count() - 1
    )


def load(page, snapshots=False, extra=""):
    page.route(
        "https://test.invalid/*",
        lambda route: route.fulfill(
            path=VIEW / Path(urlsplit(route.request.url).path).name
        ),
    )
    page.add_init_script(
        BRIDGE + (SNAPSHOTS if snapshots else "") + extra + BOOKMARK_API
    )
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
    # Whitespace after the name selects the row without folding the branch.
    names = page.locator('.row[data-id="1"] .names').bounding_box()
    mouse.click(names["x"] + names["width"] - 20, names["y"] + names["height"] / 2)
    expect(picked).to_have_attribute("data-id", "1")
    expect(child).to_be_visible()
    expect(readout).to_have_text("+400 ms")
    label.click()
    expect(label).to_have_attribute("aria-expanded", "false")
    expect(child).to_have_count(0)
    expect(picked).to_have_attribute("data-id", "1")
    expect(readout).to_have_text("+650 ms")
    mouse.click(x(105), y)
    expect(readout).to_have_text("+100 ms")
    # A collapsed parent keeps both endpoints. Its hidden child at 200–400
    # cannot capture the cursor until the parent is expanded again.
    drag("left", (x(100), y), (x(846), y))
    expect(readout).to_have_text("+850 ms")
    drag("left", (x(850), y), (x(201), y))
    expect(readout).to_have_text("+100 ms")
    label.dblclick()
    expect(page.locator("#fit")).to_have_text("104%")
    expect(readout).to_have_text("+100 ms")
    expect(label).to_have_attribute("aria-expanded", "false")
    page.locator("#fit").click()
    label.click()
    expect(label).to_have_attribute("aria-expanded", "true")
    expect(child).to_be_visible()
    expect(readout).to_have_text("+100 ms")
    child.locator(".label").click()
    expect(picked).to_have_attribute("data-id", "2")
    expect(child).to_be_visible()
    expect(page.locator("#fit")).to_have_text("100%")
    bar = page.locator('.row[data-id="1"] .bar').bounding_box()
    mouse.click(x(778), bar["y"] + bar["height"] / 2)
    expect(picked).to_have_attribute("data-id", "1")
    expect(child).to_be_visible()
    expect(readout).to_have_text("+100 ms")
    expect(page.locator("#add-bookmark")).to_be_enabled()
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


def check_cursor(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    load(
        page,
        extra="""
        info.schema = 3;
        Object.assign(spans[1], {task:1, taskRoot:true, active:[[100000,200000]]});
    """,
    )
    loc = page.locator
    view, readout = loc("#timeline"), loc(".time-readout")
    expect(loc(".task-row")).to_be_visible()
    loc("#in").click()
    loc("#in").click()
    expect(loc("#fit")).to_have_text("400%")
    expect(readout).to_have_text("+0 ms")
    expect(loc(".chart.marked")).to_have_count(0)
    for ms in (100, 200, 400, 650, 700, 750, 850, 920, 960):
        page.keyboard.press("ArrowRight")
        expect(readout).to_have_text(f"+{ms} ms")
        expect(loc(".chart.marked")).to_have_count(1)
    expect(loc('.row[data-id="25"]')).to_be_in_viewport()
    page.keyboard.press("ArrowLeft")
    expect(readout).to_have_text("+920 ms")
    expect(loc("#fit")).to_have_text("400%")
    view.evaluate(
        "v => {v.scrollLeft = (v.scrollWidth-v.clientWidth)/2; v.scrollTop=0}"
    )
    expect(loc(".chart.marked")).to_have_count(0)
    left, right, y = view.evaluate("""v => [
        v.querySelector('.names').getBoundingClientRect().right,
        v.getBoundingClientRect().left + v.clientWidth,
        v.querySelector('.ticks').getBoundingClientRect().top + 10]""")
    mouse = page.mouse
    mouse.move((left + right) / 2, y)
    mouse.down()
    for direction, edge in [(1, right), (-1, left)]:
        start = view.evaluate("v => v.scrollLeft")
        mouse.move(edge + direction * 35, y, steps=3)
        for distance in (20, 55):
            page.wait_for_function(
                """([x, d, n]) => (document.querySelector('#timeline').scrollLeft-x)*d > n""",
                arg=[start, direction, distance],
            )
            cursor = loc(
                ".time-cursor"
            ).evaluate("""el =>
                el.getBoundingClientRect().left + parseFloat(getComputedStyle(el, '::before').left) + 1""")
            assert abs(cursor - edge) < 3, (cursor, edge)
    mouse.up()
    expect(readout).to_have_text("+400 ms")
    expect(loc(".chart.marked")).to_have_count(1)
    stopped = view.evaluate("v => v.scrollLeft")
    page.wait_for_timeout(80)
    assert view.evaluate("v => v.scrollLeft") == stopped
    loc("#fit").click()
    loc('.row[data-id="1"] .fold').click()
    mouse.click(left + 2, y)
    expect(readout).to_have_text("+0 ms")
    for ms in (100, 650, 700, 750, 850):
        page.keyboard.press("ArrowRight")
        expect(readout).to_have_text(f"+{ms} ms")
    for ms in (750, 700, 650, 100):
        page.keyboard.press("ArrowLeft")
        expect(readout).to_have_text(f"+{ms} ms")
    loc('.row[data-id="1"] .fold').click()
    expect(readout).to_have_text("+100 ms")
    loc('.row[data-id="1"] .fold').click()
    expect(readout).to_have_text("+100 ms")
    loc("#in").click()
    # A stationary pointer outside keeps scrolling until it hits the trace end.
    mouse.move((left + right) / 2, y)
    mouse.down()
    mouse.move(right + 40, y)
    page.wait_for_function("""() => {
        const v = document.querySelector('#timeline');
        return v.scrollLeft + v.clientWidth === v.scrollWidth;
    }""")
    expect(readout).to_have_text("+1000 ms")
    mouse.move(left - 40, y)
    page.wait_for_function("document.querySelector('#timeline').scrollLeft === 0")
    expect(readout).to_have_text("+0 ms")
    mouse.move(right + 40, y)
    page.wait_for_function("document.querySelector('#timeline').scrollLeft > 25")
    mouse.move((left + right) / 2, y)
    stopped = view.evaluate("v => v.scrollLeft")
    page.wait_for_timeout(80)
    assert view.evaluate("v => v.scrollLeft") == stopped
    mouse.up()
    assert not errors, errors


def check_deep_zoom(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # A one-microsecond call in a one-second event is narrower than a pixel.
    load(page, snapshots=True, extra="spans[2].end = spans[2].start + 1;")
    loc = page.locator
    bar = loc('.row[data-id="2"] .bar')
    fit = loc("#fit")
    view = loc("#timeline")
    expect(bar).to_be_visible()
    viewport = loc(".ticks").bounding_box()["width"]
    loc('.row[data-id="2"] .label').dblclick()
    expect(fit).to_have_text("78000000%")
    expect(loc(".time-readout")).to_have_text("+200 ms")
    fit.click()
    bar.dblclick()
    expect(fit).to_have_text("78000000%")
    expect(loc(".time-readout")).to_have_text("+200 ms")
    box = bar.bounding_box()
    assert abs(box["width"] - viewport * 0.78) < 1
    compare_from_here(page)
    page.keyboard.press("ArrowRight")
    expect(loc(".time-readout")).to_have_text("+200.001 ms")
    # Check actual geometry, not just the zoom readout.
    x = box["x"] + box["width"] / 4
    page.mouse.move(x, box["y"] + 5)
    page.mouse.wheel(0, -400)
    expect(fit).to_have_text("156000000%")
    enlarged = bar.bounding_box()
    assert abs(enlarged["width"] - 2 * box["width"]) < 1
    assert abs(enlarged["x"] + enlarged["width"] / 4 - x) < 2
    page.keyboard.down("Shift")
    page.mouse.wheel(0, 50)
    page.keyboard.up("Shift")
    page.wait_for_function(
        "x => Math.abs(document.querySelector('.row.picked .bar').getBoundingClientRect().left - x) < 1",
        arg=enlarged["x"] - 50,
    )
    loc("#in").click()
    expect(fit).to_have_text("312000000%")
    assert abs(bar.bounding_box()["width"] - 4 * box["width"]) < 1
    resize_pane(page, loc("#tree-divider"), -40)
    assert abs(bar.bounding_box()["width"] - (viewport + 40) * 3.12) < 1
    expect(loc("#bookmark-base option:checked")).to_contain_text("+200 ms")
    # The scroll surface moves down the event as we approach its edge.
    for _ in range(2):
        view.evaluate("el => el.scrollLeft = el.scrollWidth")
        page.wait_for_function("""() => {
            const view = document.getElementById('timeline');
            return view.scrollLeft + view.clientWidth < view.scrollWidth - 100;
        }""")
    expect(bar).to_be_hidden()
    # Leave the tree divider, which handles arrows for keyboard resizing.
    loc(".row.picked .label").focus()
    page.keyboard.press("ArrowRight")
    expect(loc(".time-readout")).to_have_text("+400 ms")
    expect(loc(".chart.marked")).to_have_count(1)
    page.keyboard.press("ArrowLeft")
    expect(loc(".time-readout")).to_have_text("+200.001 ms")
    expect(bar).to_be_visible()
    expect(fit).to_have_text("312000000%")
    fit.click()
    expect(fit).to_have_text("100%")
    expect(bar).to_be_visible()
    assert view.evaluate(
        "el => el.scrollLeft === 0 && el.clientWidth === el.scrollWidth"
    )
    expect(loc(".time-readout")).to_have_text("+200.001 ms")
    assert not errors, errors


def resize_pane(page, separator, dx, dy=0):
    rect = separator.bounding_box()
    x = rect["x"] + rect["width"] / 2
    y = rect["y"] + rect["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y + dy, steps=4)
    page.mouse.up()


def check_tree_width(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # Keep the deep branch out of the initial view until helpers are enabled.
    load(
        page,
        snapshots=True,
        extra="""
        let parentId = 2;
        for (let i = 0; i < 26; i++) {
          add(parentId, 205, 395, { helper: true, name: "Deep.call." + i });
          parentId = spans.length - 1;
        }
        """,
    )
    loc = page.locator
    chart = loc("#timeline")
    tree = loc(".ruler .names")
    separator = loc("#tree-divider")

    def width():
        return tree.bounding_box()["width"]

    expect(loc(".time-readout")).to_have_text("+0 ms")
    expect(tree).not_to_contain_text("总耗时")
    expect(chart.locator(".elapsed")).to_have_count(0)
    expect(loc(".event-card .elapsed").first).to_be_visible()
    expect(loc('.row[data-id="1"] .label')).to_have_attribute(
        "title", re.compile("总耗时 750 ms")
    )
    original = width()
    loc('.row[data-id="1"] .bar').click()
    compare_from_here(page)
    loc("#in").click()
    chart.evaluate(
        "el=>{el.scrollLeft=el.querySelector('.ticks').clientWidth*0.07;el.scrollTop=32}"
    )
    resize_pane(page, separator, 90, 20)
    assert width() == original + 90
    separator.press("ArrowLeft")
    assert width() == original + 65
    expect(loc(".row.picked")).to_have_attribute("data-id", "1")
    expect(loc(".time-readout")).to_have_text("+100 ms")
    expect(loc("#bookmark-base option:checked")).to_contain_text("+100 ms")
    expect(loc("#fit")).to_have_text("200%")
    assert chart.evaluate("""el => el.scrollTop === 32 &&
        Math.abs(el.scrollLeft / el.querySelector('.ticks').clientWidth - 0.07) < 0.002""")
    loc("#fit").click()
    resize_pane(page, separator, -600)
    narrow = width()
    assert narrow == int(separator.get_attribute("aria-valuemin")) < original
    loc("#helpers").check()
    expect(loc(".label", has_text="Deep.call.25")).to_have_count(1)
    assert width() > narrow
    resize_pane(page, separator, -400)
    assert width() == int(separator.get_attribute("aria-valuemin"))
    loc("#dock-right").click()
    for window in (1440, 390):
        page.set_viewport_size({"width": window, "height": 900})
        page.wait_for_function("""() => {
            const el = document.querySelector('#timeline');
            return el.clientWidth === el.querySelector('.chart').offsetWidth;
        }""")
        assert chart.evaluate("""el => {
            const end = document.getElementById('tree-divider').getBoundingClientRect();
            return [...el.querySelectorAll('.row')].every(row => {
                const guide = row.querySelector('.guide');
                const icon = row.querySelector('.fold,.leaf').getBoundingClientRect();
                const track = row.querySelector('.track').getBoundingClientRect();
                return (!guide || (guide.scrollWidth <= guide.clientWidth &&
                    guide.getBoundingClientRect().right <= icon.left)) &&
                    icon.right < end.left && row.querySelector('.label').clientWidth >= 24 &&
                    Math.abs(track.left - end.right) < 1 && track.width >= 100;
            });
        }""")
    page.set_viewport_size({"width": 320, "height": 900})
    assert loc("#chart-area").evaluate("el => el.scrollWidth > el.clientWidth")
    assert chart.evaluate("""el => {
        const last = el.querySelectorAll('.row .guide');
        const deepest = Math.max(...[...last].map(guide => guide.clientWidth));
        return deepest >= (28 - 1) * 5;
    }""")
    page.set_viewport_size({"width": 1440, "height": 900})
    loc("#dock-bottom").click()
    loc('.row[data-id="1"] .fold').click()
    assert width() == narrow
    resize_pane(page, separator, 80)
    page.reload()
    expect(loc(".time-readout")).to_have_text("+0 ms")
    # Reload also restores helper visibility. The deep branch opens again
    # and may temporarily raise the minimum until hidden or collapsed.
    expect(loc("#helpers")).to_be_checked()
    assert width() == max(narrow + 80, int(separator.get_attribute("aria-valuemin")))
    loc("#helpers").uncheck()
    assert width() == narrow + 80
    separator.dblclick()
    assert width() == original
    assert not errors, errors


def check_panes(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    load(page, snapshots=True)
    loc = page.locator
    chart = loc("#timeline")
    panel = loc("#details")
    separator = loc("#divider")
    cursor = loc(".time-readout")

    def bounds():
        return chart.bounding_box(), panel.bounding_box()

    def position():
        return chart.evaluate(
            "el => [el.scrollLeft/el.querySelector('.ticks').clientWidth,el.scrollTop]"
        )

    expect(cursor).to_have_text("+0 ms")
    original, below = bounds()
    assert original["y"] + original["height"] < below["y"]
    resize_pane(page, separator, 0, -30)
    bottom_height = panel.bounding_box()["height"]
    assert abs(bottom_height - below["height"] - 30) < 2
    loc('.row[data-id="1"] .bar').click()
    compare_from_here(page)
    loc("#in").click()
    chart.evaluate(
        "el=>{el.scrollLeft=el.querySelector('.ticks').clientWidth*0.07;el.scrollTop=32}"
    )
    expect(cursor).to_have_text("+100 ms")
    loc("#dock-right").click()
    expect(separator).to_have_attribute("aria-orientation", "vertical")
    side, right = bounds()
    assert side["x"] + side["width"] < right["x"]
    assert side["height"] > original["height"]
    resize_pane(page, separator, -36, 40)
    assert abs(panel.bounding_box()["width"] - right["width"] - 36) < 2
    separator.press("ArrowLeft")
    side_width = panel.bounding_box()["width"]
    assert abs(side_width - right["width"] - 61) < 2
    expect(cursor).to_have_text("+100 ms")
    expect(loc("#bookmark-base option:checked")).to_contain_text("+100 ms")
    loc("#dock-bottom").click()
    expect(separator).to_have_attribute("aria-orientation", "horizontal")
    assert abs(panel.bounding_box()["height"] - bottom_height) < 2
    separator.press("ArrowDown")
    assert abs(panel.bounding_box()["height"] - bottom_height + 25) < 2
    loc("#dock-right").click()
    assert abs(panel.bounding_box()["width"] - side_width) < 2
    loc("#maximize").click()
    expect(chart).to_be_hidden()
    expect(loc("#tree-divider")).to_be_hidden()
    loc("#maximize").click()
    expect(chart).to_be_visible()
    assert abs(panel.bounding_box()["width"] - side_width) < 2
    loc("#toggle-details").click()
    expect(panel).to_be_hidden()
    expect(separator).to_be_hidden()
    assert chart.bounding_box()["width"] == original["width"]
    loc("#toggle-list").click()
    expect(loc("aside")).to_be_hidden()
    expect(loc("#toggle-list")).to_have_attribute("aria-expanded", "false")
    assert chart.bounding_box()["width"] > original["width"] + 200
    assert chart.bounding_box()["height"] > original["height"] + 200
    expect(loc("#fit")).to_have_text("200%")
    expect(cursor).to_have_text("+100 ms")
    x, y = position()
    assert abs(x - 0.07) < 0.005 and y == 32, (x, y)
    loc('.row[data-id="2"] .bar').click()
    expect(panel).to_be_hidden()
    loc("#toggle-details").click()
    expect(loc("#node")).to_have_text("Test.call2")
    expect(loc("#dock-right")).to_have_attribute("aria-pressed", "true")
    loc("#toggle-details").click()
    page.reload()
    expect(cursor).to_have_text("+0 ms")
    expect(loc("aside")).to_be_hidden()
    expect(panel).to_be_hidden()
    loc("#toggle-details").click()
    loc("#toggle-list").click()
    assert abs(panel.bounding_box()["width"] - side_width) < 2
    page.set_viewport_size({"width": 900, "height": 740})
    expect(loc("#dock-right")).to_be_disabled()
    expect(loc("#dock-bottom")).to_have_attribute("aria-pressed", "true")
    loc("#toggle-list").click()
    expect(loc("#dock-right")).to_have_attribute("aria-pressed", "true")
    loc("#maximize").click()
    loc("#toggle-details").click()
    expect(panel).to_be_hidden()
    expect(chart).to_be_visible()
    loc("#dock-bottom").click()
    expect(panel).to_be_visible()
    expect(separator).to_have_attribute("aria-orientation", "horizontal")
    assert not errors, errors


def check_embedded_panes(page):
    """AstrBot embeds plugin pages without allow-same-origin or localStorage."""
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def route(request):
        name = Path(urlsplit(request.request.url).path).name
        if name == "host":
            request.fulfill(
                content_type="text/html",
                body=(
                    '<iframe sandbox="allow-scripts allow-forms allow-downloads" '
                    'width="1350" height="830" src="https://test.invalid/index.html"></iframe>'
                ),
            )
        else:
            request.fulfill(
                path=VIEW / name, headers={"Access-Control-Allow-Origin": "*"}
            )

    page.route("https://test.invalid/*", route)
    # Simulate the per-account plugin store outside the opaque iframe.
    preferences = {}
    page.expose_function("readPrefs", lambda: preferences.copy())
    page.expose_function("writePrefs", lambda data: preferences.update(data))
    page.add_init_script(
        BRIDGE
        + SNAPSHOTS
        + """
        const bridge = window.AstrBotPluginView;
        const get = bridge.apiGet;
        bridge.apiGet = async path => {
          const data = await get(path);
          if (path === "state") data.preferences = await window.readPrefs();
          return data;
        };
        bridge.apiPost = async (path, data) => {
          if (path !== "preferences") throw new Error(path);
          await window.writePrefs(data);
        };
    """
    )
    page.goto("https://test.invalid/host")
    loc = page.frame_locator("iframe").locator
    loc("#layout").select_option("logical")
    loc("#helpers").check()
    loc("#sort").select_option("duration")
    loc("#reset").click()
    expect(loc("#sort")).to_have_value("duration")
    loc("#dock-right").click()
    width = loc(".ruler .names").bounding_box()["width"]
    resize_pane(page, loc("#tree-divider"), -35)
    assert loc(".ruler .names").bounding_box()["width"] == width - 35
    loc("#toggle-details").click()
    loc("#toggle-list").click()
    expect(loc("#timeline")).to_be_visible()
    expect(loc("#details")).to_be_hidden()
    expect(loc("#event-list")).to_be_hidden()
    page.reload()
    expect(loc("#timeline")).to_be_visible()
    expect(loc("#event-list")).to_be_hidden()
    expect(loc("#details")).to_be_hidden()
    expect(loc("#layout")).to_have_value("logical")
    expect(loc("#helpers")).to_be_checked()
    expect(loc("#sort")).to_have_value("duration")
    assert loc(".ruler .names").bounding_box()["width"] == width - 35
    loc("#toggle-list").click()
    loc(".event-card").last.click()
    expect(loc("#subject")).to_have_text("another")
    expect(loc("#details")).to_be_hidden()
    loc("#toggle-details").click()
    expect(loc("#dock-right")).to_have_attribute("aria-pressed", "true")
    page.reload()
    expect(loc("#dock-right")).to_have_attribute("aria-pressed", "true")
    page.locator("iframe").evaluate("el => el.width='920'")
    expect(loc("#dock-bottom")).to_have_attribute("aria-pressed", "true")
    assert preferences["dock"] == "right"
    page.locator("iframe").evaluate("el => el.width='1350'")
    expect(loc("#dock-right")).to_have_attribute("aria-pressed", "true")
    assert not errors, errors


def check_comparison(page):
    load(page, snapshots=True)
    page.locator("#tabs button", has_text="对象树").click()
    cursor = page.locator(".time-readout")
    baseline = page.locator("#bookmark-base option:checked")
    expect(page.locator("#pin")).to_have_count(0)
    titles = page.locator(".compare-title")
    tree = page.locator(".compare-tree")
    expect(titles.first).to_contain_text("未设置")
    expect(titles.last).to_contain_text("Test.call0")
    page.locator('.row[data-id="1"] .bar').click()
    expect(cursor).to_have_text("+100 ms")
    expect(page.locator(".base-line")).to_be_hidden()
    compare_from_here(page)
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
    expect(page.locator("#add-bookmark")).to_be_enabled()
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
    expect(cursor).to_have_text("+100 ms")
    expect(titles.last).to_contain_text("Test.call1 · 开始")
    page.keyboard.press("ArrowRight")
    expect(cursor).to_have_text("+400 ms")
    expect(baseline).to_contain_text("+100 ms")
    page.locator("#tabs button", has_text="字段变化").click()
    expect(titles.last).to_contain_text("+400 ms")
    page.locator("#bookmark-base").select_option("")
    expect(page.locator(".base-line")).to_be_hidden()
    compare_from_here(page)
    expect(baseline).to_contain_text("+400 ms")
    page.locator('.event-card[data-id="other"]').click()
    expect(cursor).to_have_text("+0 ms")
    expect(page.locator(".base-line")).to_be_hidden()


def check_waterfall(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    load(
        page,
        extra="""
        info.schema = 3;
        spans.length = 3;
        add(2, 280, 710, {active: [[280000,400000],[550000,710000]],
             waits: [[400000,550000]], waitReason: "等待 Turn 的新事件"});
        for (const s of spans) s.task = s.id ? 1 : null;
        spans[0].active = [];
        spans[1].active = [[100000,170000],[810000,850000]];
        Object.assign(spans[2], {end:810000, active:[[200000,280000],[710000,810000]],
                                pauses:[{start:280000,end:710000}]});
        """,
    )
    parent = page.locator('.row[data-id="1"]')
    handler = page.locator('.row[data-id="2"]')
    child = page.locator('.row[data-id="3"]')
    gap = parent.locator(".unrecorded")
    expect(page.locator("#legend")).to_contain_text("未记录")
    expect(page.locator(".trace-range .unrecorded")).to_have_count(0)
    expect(gap).to_have_count(1)
    expect(gap).to_have_attribute("title", "未记录 30 ms · +170 ms → +200 ms")
    expect(gap).to_have_css("background-image", re.compile("repeating-linear-gradient"))
    assert gap.evaluate("""e => getComputedStyle(e).backgroundImage !==
        getComputedStyle(document.querySelector('#legend .overhead')).backgroundImage""")
    expect(handler.locator(".unrecorded")).to_have_count(0)
    expect(child.locator(".unrecorded")).to_have_count(0)
    lines = handler.locator(".segment.pause")
    expect(lines).to_have_count(2)
    for line in (lines.first, page.locator("#legend .pause")):
        expect(line).to_have_css("background-size", "100% 2px")
        expect(line).to_have_css("background-repeat", "no-repeat")
        expect(line).to_have_css("mask-image", "none")
    active = parent.locator(".segment.active").first
    nested = parent.locator(".segment.child").first
    assert active.bounding_box()["height"] == nested.bounding_box()["height"]
    assert active.evaluate(
        "e => getComputedStyle(e).backgroundColor"
    ) != nested.evaluate("e => getComputedStyle(e).backgroundColor")
    for wait in (handler.locator(".waitingChild"), child.locator(".wait")):
        expect(wait).to_have_css("background-image", "none")
        assert wait.evaluate("""e => getComputedStyle(e).backgroundColor ===
            getComputedStyle(e.closest('.row')).backgroundColor""")
        wait.hover()
        expect(wait).to_have_attribute(
            "title", re.compile("150 ms.*等待 Turn 的新事件")
        )
    expect(handler.locator(".waitingChild")).to_have_attribute(
        "title", re.compile("Test.call3.*同时处于 yield 暂停")
    )
    parent.locator(".fold").click()
    expect(gap).to_have_count(1)
    parent.locator(".wait").hover()
    expect(parent.locator(".wait")).to_have_attribute("title", re.compile("Test.call3"))
    assert not errors, errors


def check_task_track(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    load(
        page,
        extra="""
        info.schema = 3;
        spans.length = 1;
        spans[0].active = [];
        add(0,0,1000,{task:1,kind:"slice",active:[[0,100000],[600000,700000],[950000,1000000]],
           waits:[[200000,600000],[700000,950000]]});
        add(1,100,180,{task:1,helper:true,active:[[100000,180000]]});
        for(let i=0;i<15;i++) add(1,120+i,121+i,{task:1,active:[]});
        add(1,200,920,{task:2,taskRoot:true,active:[[200000,450000],[700000,920000]],
           waits:[[450000,700000]]});
        for(let i=0;i<18;i++) add(18,210+i,211+i,{task:2,active:[]});
        const get = window.AstrBotPluginView.apiGet;
        window.AstrBotPluginView.apiGet = async path => {
          const result = await get(path);
          if(path==="event/test") result.snapshotRanges = [
            {start:180000,end:200000,span:2,owner:1,task:1,edge:"out"}];
          return result;
        };
        """,
    )
    loc = page.locator
    runs = loc(".task-run")
    picked = loc(".task-run.highlight")
    task1 = loc('.task-root[data-task="1"]')
    task2 = loc('.task-root[data-task="2"]')
    t2 = loc('.task-run[data-task="2"]')
    loc("#view-settings").click()
    expect(loc("#show-tasks")).to_be_checked()
    expect(loc("#exclude-snapshots")).to_be_checked()
    loc("#exclude-snapshots").uncheck()
    loc("#show-costs").check()
    loc("#view-dialog button").click()
    expect(runs).to_have_count(5)
    expect(loc(".task-switch")).to_have_count(4)
    expect(runs.first).to_have_attribute("title", re.compile("T1.*200 ms"))
    expect(loc(".task-row + .cost-row")).to_be_visible()
    assert (
        runs.evaluate_all(
            "rs=>new Set(rs.map(r=>getComputedStyle(r).backgroundColor)).size"
        )
        == 1
    )
    task1.hover()
    expect(picked).to_have_count(3)
    task1.locator(".bar").click()
    page.mouse.move(1, 1)
    expect(picked).to_have_count(3)
    t2.first.hover()
    expect(picked).to_have_count(2)
    expect(loc(".task-summary")).to_contain_text("T2")
    page.mouse.move(1, 1)
    expect(picked).to_have_count(3)
    loc('.row[data-id="3"] .names').click()
    expect(picked).to_have_count(0)
    task1.locator(".fold").click()
    expect(task2).to_have_count(0)
    expect(runs).to_have_count(5)
    t2.last.click()
    page.mouse.move(2, 2)
    expect(task2).to_have_class(re.compile("picked"))
    expect(picked).to_have_count(2)
    expect(loc(".task-row")).to_be_in_viewport()

    def check_center(row):
        offset = row.evaluate("""e=>{
          const v=document.querySelector('#timeline'), r=e.getBoundingClientRect();
          return r.top + r.height/2 - (v.getBoundingClientRect().top + v.clientHeight +
              document.querySelector('.watch-strip').getBoundingClientRect().bottom)/2;
        }""")
        assert abs(offset) < 2, offset

    check_center(task2)
    loc('.row[data-id="19"] .names').click()
    expect(picked).to_have_count(0)
    task2.hover()
    expect(picked).to_have_count(2)
    page.mouse.move(1, 1)
    expect(picked).to_have_count(0)
    t2.first.hover()
    expect(picked).to_have_count(2)
    page.mouse.move(1, 1)
    expect(picked).to_have_count(0)
    task2.locator(".fold").click()
    t2.last.click()
    check_center(task2)
    runs.first.click()
    check_center(task1)
    expect(task1).to_have_class(re.compile("picked"))
    loc("#legend").click()
    expect(picked).to_have_count(0)
    loc("#view-settings").click()
    loc("#exclude-snapshots").check()
    expect(loc(".cost-row")).to_have_count(0)
    expect(runs.first).to_have_attribute("title", re.compile("T1.*180 ms"))
    expect(t2.first).to_have_attribute("title", re.compile("T2.*180 ms.*430 ms"))
    page.reload()
    expect(runs).to_have_count(5)
    loc("#in").click()
    assert (
        abs(
            runs.first.bounding_box()["width"] / loc(".ticks").bounding_box()["width"]
            - 180 / 980
        )
        < 0.001
    )
    loc("#view-settings").click()
    loc("#show-tasks").uncheck()
    loc("#exclude-snapshots").uncheck()
    expect(loc(".task-row")).to_have_count(0)
    expect(loc(".cost-row")).to_be_visible()
    page.reload()
    expect(loc(".cost-row")).to_be_visible()
    expect(loc(".task-row")).to_have_count(0)
    assert not errors, errors


def check_snapshot_time(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    load(
        page,
        snapshots=True,
        extra="""
        info.schema = 3;
        other.snapshotUs = info.snapshotUs = 100000;
        spans.length = 3;
        spans[0].active = [];
        Object.assign(spans[1], {task: 1, taskRoot:true, active:[[100000,150000],[400000,850000]]});
        Object.assign(spans[2], {task: 1, active:[[200000,400000]]});
        const get = window.AstrBotPluginView.apiGet;
        window.AstrBotPluginView.apiGet = async path => {
          const result = await get(path);
          if(path === "event/test") result.snapshotRanges = [
            {start:0,end:50000,span:1,owner:0,edge:"in"},
            {start:150000,end:200000,span:2,owner:1,edge:"in"}];
          return result;
        };
        """,
    )
    loc = page.locator
    toggle = loc("#exclude-snapshots")
    expect(loc("#total")).to_have_text("约 900 ms")
    loc("#view-settings").click()
    toggle.uncheck()
    loc("#view-dialog button").click()
    loc("#tabs button", has_text="对象树").click()
    loc('.row[data-id="1"] .bar').click()
    compare_from_here(page)
    loc('.row[data-id="2"] .bar').click()
    add_mark(page, "入口")
    expect(loc(".time-readout")).to_have_text("+200 ms")
    loc("#in").click()
    expect(loc("#fit")).to_have_text("200%")
    loc("#view-settings").click()
    expect(toggle).not_to_be_checked()
    loc("#show-costs").check()
    expect(loc(".cost-row")).to_be_visible()
    toggle.check()
    expect(loc("#show-costs")).to_be_disabled()
    expect(loc(".cost-row, .chart .overhead, .chart .overheadChild")).to_have_count(0)
    expect(loc("#total")).to_have_text("约 900 ms")
    expect(loc("#fit")).to_have_text("200%")
    expect(loc("#time-adjustment")).to_contain_text("实测 1 s")
    expect(loc(".time-readout")).to_have_text("+100 ms")
    expect(loc(".compare-title").first).to_contain_text("+50 ms")
    expect(loc("#bookmark-base")).to_have_value("1:start")
    expect(loc(".row.picked")).to_have_attribute("data-id", "2")
    expect(loc("#delete-bookmark")).to_be_visible()
    expect(loc(".delta-time")).to_have_text("Δt +50 ms")
    loc("#view-dialog button").click()
    loc("#rename-bookmark").click()
    loc("#bookmark-name").fill("改名")
    loc("#bookmark-name").press("Enter")
    expect(loc(".bookmark.chosen")).to_have_attribute(
        "title", re.compile("改名.*100 ms")
    )
    page.reload()
    expect(loc("#total")).to_have_text("约 900 ms")
    loc(".bookmark").last.click()
    expect(loc(".time-readout")).to_have_text("+100 ms")
    loc("#view-settings").click()
    toggle.uncheck()
    expect(loc(".cost-row")).to_be_visible()
    expect(loc(".time-readout")).to_have_text("+200 ms")
    expect(loc("#total")).to_have_text("1 s")
    toggle.check()
    loc("#view-dialog button").click()
    loc('.event-card[data-id="other"]').click()
    expect(loc("#total")).to_have_text("1 s")
    loc("#view-settings").click()
    expect(toggle).to_be_disabled()
    expect(toggle).not_to_be_checked()
    expect(loc("#cost-note")).to_contain_text("旧记录")
    assert not errors, errors


def check_bookmarks(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    load(page, snapshots=True)
    loc = page.locator
    loc("#tabs button", has_text="对象树").click()
    loc('.row[data-id="2"] .bar').click()
    page.keyboard.press("ArrowRight")
    loc("#add-bookmark").click()
    expect(loc("#bookmark-name")).to_have_value("Test.call2 的结尾")
    loc("#bookmark-name").press("Enter")
    expect(loc("#bookmark-base")).to_have_value("")
    expect(loc("#delete-bookmark")).to_be_visible()
    loc('.row[data-id="4"] .bar').click()
    expect(loc("#delete-bookmark")).to_be_hidden()
    add_mark(page, "另一个入口")
    expect(loc(".bookmark.group")).to_have_text("2")
    loc("#bookmark-base").select_option("2:end")
    expect(loc(".time-readout")).to_have_text("+400 ms")
    expect(loc(".delta-time")).to_have_text("Δt +0 μs")
    expect(loc(".compare-title").first).to_contain_text("Test.call2 · 结束")
    expect(loc(".compare-title").last).to_contain_text("Test.call4 · 开始")
    expect(loc(".base-line")).to_be_visible()
    loc("#rename-bookmark").click()
    loc("#bookmark-name").fill("同刻入口")
    loc("#bookmark-name").press("Enter")
    loc('.row[data-id="1"] .fold').click()
    loc(".bookmark.group").click()
    loc("#bookmark-options .bookmark-entry").first.click()
    expect(loc(".row.picked")).to_have_attribute("data-id", "2")
    expect(loc(".compare-title").last).to_contain_text("Test.call2 · 结束")
    loc("#search").press("Delete")
    expect(loc(".bookmark.group")).to_have_text("2")
    page.reload()
    expect(loc(".bookmark.group")).to_have_text("2")
    expect(loc("#delete-bookmark")).to_be_hidden()
    loc("#tabs button", has_text="时间标记").click()
    loc("#panel .bookmark-entry", has_text="同刻入口").click()
    expect(loc(".row.picked")).to_have_attribute("data-id", "4")
    loc("#tabs button", has_text="对象树").click()
    loc("#bookmark-base").select_option("4:start")
    loc("#delete-bookmark").click()
    expect(loc("#bookmark-base")).to_have_value("")
    expect(loc(".time-readout")).to_have_text("+400 ms")
    loc(".bookmark").click()
    page.keyboard.press("Delete")
    expect(loc(".bookmark")).to_have_count(0)
    expect(loc("#delete-bookmark")).to_be_hidden()
    assert not errors, errors


def check_execution_tree(page, path):
    docs = json.loads(Path(path).read_text())
    fixture = next(d for d in docs if d["info"]["message"] == "/tasks")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "https://test.invalid/*",
        lambda route: route.fulfill(
            path=VIEW / Path(urlsplit(route.request.url).path).name
        ),
    )
    page.add_init_script(
        "const fixture = "
        + json.dumps(fixture)
        + """;
        window.AstrBotPluginView = {
          ready: async () => {},
          apiGet: async path => path === "state" ?
            {enabled:false,mode:"full",running:[],events:[fixture.info]} : fixture
        };"""
        + BOOKMARK_API
    )
    page.goto("https://test.invalid/index.html")
    if "policy" in fixture:
        expect(page.locator("#level")).to_have_value("key")
        page.locator("#level").select_option("business")
    expect(page.locator(".row[data-kind=slice]")).to_have_count(2)
    expect(page.locator(".row[data-kind=pipeline] .segment.pause")).to_have_count(0)
    expect(page.locator(".trace-mark")).to_have_count(5)
    expect(page.locator(".row[data-kind=callback]")).to_have_count(4)
    expect(page.locator(".label", has_text=".recurse")).to_have_count(0)
    page.locator("#view-settings").click()
    page.locator("#show-tasks").check()
    page.locator("#view-dialog button").click()
    periods = page.locator(".task-run").count()
    assert periods > 0
    if "policy" in fixture:
        page.locator("#level").select_option("all")
    else:
        page.locator("#functions").check()
    expect(page.locator(".label", has_text=".recurse")).to_have_count(4)
    page.locator("#helpers").check()
    expect(page.locator(".row")).to_have_count(len(fixture["spans"]))
    child = page.locator(".row").filter(has_text="Probe.tasks.<locals>.child")
    expect(child.locator(".task")).to_have_count(1)
    child_task = child.get_attribute("data-task")
    expect(page.locator(".task-run")).to_have_count(periods)
    child.locator(".task").click()
    page.locator("#tabs button").first.click()
    expect(page.locator("#panel")).to_contain_text("Task 直接挂起")
    page.locator("#layout").select_option("tasks")
    expect(page.locator(".row.picked .guide")).to_have_text(re.compile("^[├└]$"))
    if "policy" in fixture:
        page.locator("#level").select_option("business")
    else:
        page.locator("#functions").uncheck()
    expect(page.locator(".label", has_text=".recurse")).to_have_count(0)
    expect(page.locator(".task-run")).to_have_count(periods)
    page.locator(f'.task-run[data-task="{child_task}"]').first.evaluate(
        "b => b.click()"
    )
    expect(page.locator(".row.picked")).to_have_attribute("data-task", child_task)
    expect(page.locator(".row.picked")).to_contain_text("Probe.tasks.<locals>.child")
    assert not errors, errors


def check_objects(page, path):
    fixture = next(
        d
        for d in json.loads(Path(path).read_text())
        if d["info"]["message"] == "/twice"
    )
    if "policy" not in fixture:
        return
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "https://test.invalid/*",
        lambda route: route.fulfill(
            path=VIEW / Path(urlsplit(route.request.url).path).name
        ),
    )
    page.add_init_script(
        "const fixture="
        + json.dumps(fixture)
        + """;
       const state={mode:"full",enabled:false,config:fixture.policy,
       presets:{basic:[],full:fixture.policy.options}, running:[],events:[fixture.info]};
       window.AstrBotPluginView={
       ready:async()=>{},apiGet:async path=>path==="state"?state:fixture,
       apiPost:async(path,body)=>{
         if (window.rejectSave) throw new Error("快照池字节数无效");
         window.submitted=body;
         state.mode=body.mode;
         state.enabled=body.enabled;
         if(body.config) state.config={...body.config,preset:body.mode};
         return state;
       }
       };"""
        + BOOKMARK_API
    )
    page.goto("https://test.invalid/index.html")
    loc = page.locator
    expect(loc("#level")).to_have_value("key")
    loc("#view-settings").click()
    loc("#exclude-snapshots").uncheck()
    expect(loc(".row .overhead").first).to_be_attached()
    expect(loc(".cost-row")).to_have_count(0)
    pattern = loc(".row .overhead").first.evaluate(
        "e => getComputedStyle(e).backgroundImage"
    )
    loc("#show-costs").check()
    loc("#view-dialog button").click()
    expect(loc(".cost-row .overhead").first).to_be_attached()
    assert "repeating-linear-gradient" in pattern
    expect(loc(".row .overhead").first).to_have_css("background-image", pattern)
    page.reload()
    expect(loc(".cost-row")).to_be_visible()
    loc("#view-settings").click()
    loc("#show-costs").uncheck()
    loc("#view-dialog button").click()
    expect(loc(".cost-row")).to_have_count(0)
    expect(loc("header #mode")).to_have_count(0)
    loc("#configure").click()
    expect(loc("#truncate-text")).to_be_checked()
    expect(loc("#text-limit")).to_have_value("4096")
    loc("#text-limit").fill("8192")
    loc("#truncate-text").uncheck()
    expect(loc("#text-limit")).to_be_disabled()
    loc("#preset").select_option("basic")
    expect(loc("#choices input:checked")).to_have_count(0)
    loc("[name=event]").check()
    loc("#once").check()
    loc("#scope-user").fill("sample-id")
    loc("#named-locals summary").click()
    loc("#locals").fill("Probe.twice:n")
    page.evaluate("window.rejectSave = true")
    loc("#apply").click()
    expect(loc("#settings-error")).to_contain_text("保存失败 · 快照池")
    expect(loc("#scope-user")).to_have_value("sample-id")
    expect(loc("#locals")).to_have_value("Probe.twice:n")
    page.evaluate("window.rejectSave = false")
    loc("#apply").click()
    expect(loc("#settings")).to_be_hidden()
    assert not page.evaluate("window.submitted.enabled")
    cfg = page.evaluate("window.submitted.config")
    assert cfg["scope"] == "key" and not cfg["includeKey"]
    assert cfg["history"] == "turn" and cfg["recent"] == 10
    assert not cfg["truncateText"] and cfg["textLimit"] == 8192
    loc("#configure").click()
    expect(loc("#truncate-text")).not_to_be_checked()
    expect(loc("#text-limit")).to_have_value("8192")
    loc("#truncate-text").check()
    loc("#text-limit").fill("0")
    loc("#apply").click()
    expect(loc("#settings")).to_be_visible()
    loc("#text-limit").fill("128")
    loc("#apply").click()
    expect(loc("#settings")).to_be_hidden()
    cfg = page.evaluate("window.submitted.config")
    assert cfg["truncateText"] and cfg["textLimit"] == 128
    assert (
        cfg["once"]
        and cfg["user"] == "sample-id"
        and cfg["options"] == ["event"]
        and cfg["locals"] == ["Probe.twice:n"]
    )
    loc("#capture").click()
    expect(loc("#capture")).to_have_text("停止追踪")
    expect(loc("#settings")).to_be_hidden()
    assert page.evaluate("window.submitted") == {"mode": "custom", "enabled": True}
    loc("#capture").click()
    expect(loc("#capture")).to_have_text("开始追踪")
    loc(".row").filter(has_text="Probe.twice").first.locator(".bar").click()
    compare_from_here(page)
    loc("[aria-label=对比方式]").select_option("span")
    field = loc(".property").filter(has=loc(".key", has_text=re.compile("^n$")))
    expect(field).to_have_attribute("data-change", "added")
    field.locator(".add-watch").first.click()
    expect(loc(".watch-row:has(.watch-label)")).to_contain_text("_extras.n")
    expect(loc(".sample")).to_have_count(3)
    loc("#changed").check()
    expect(loc(".row").filter(has_text="Probe.twice")).to_have_attribute(
        "data-delta", "changed"
    )
    changed = loc(".row[data-delta=changed]").count()
    loc(".sample", has_text="1").first.click()
    expect(loc(".row.picked")).to_contain_text("AstrMessageEvent.set_extra")
    expect(loc(".sources")).to_contain_text("出口")
    compare_from_here(page)
    loc(".sample", has_text="2").last.click()
    expect(field).to_have_attribute("data-change", "edited")
    expect(field).to_contain_text("←")
    assert loc(".row[data-delta=changed]").count() == changed
    loc("#tabs button", has_text="对象历史").click()
    expect(loc(".observation")).to_have_count(3)
    loc(".observation button").nth(1).click()
    expect(loc(".row.picked")).to_contain_text("AstrMessageEvent.set_extra")
    x = loc(".watch-label").bounding_box()["x"]
    loc(".watch-row:has(.watch-label) .track").hover()
    page.mouse.wheel(0, -270)
    expect(loc("#fit")).not_to_have_text("100%")
    resize_pane(page, loc("#tree-divider"), 70)
    assert abs(loc(".watch-label").bounding_box()["x"] - x) < 2
    ticks = loc(".ticks").bounding_box()
    for selector in (
        ".watch-row:has(.watch-label) .track",
        ".row.picked .track",
        ".time-cursor",
    ):
        rect = loc(selector).bounding_box()
        assert rect["x"] == ticks["x"] and rect["width"] == ticks["width"]
    loc("#watch-count").click()
    expect(loc(".watch-row:has(.watch-label)")).to_have_count(0)
    loc("#find").fill("Probe.twice")
    loc("#next-call").click()
    expect(loc(".row.picked")).to_contain_text("Probe.twice")
    assert not errors, errors


def check_fields(page):
    load(
        page,
        True,
        """
    Object.assign(info, { limited: true, objectCount: 1, snapshotBytes: 200,
      omissions: {"长文本": 8319, "媒体数据": 4, "快照字节": 10},
      distinctOmissions: {"长文本": 1, "媒体数据": 2, "快照字节": 3},
      earlyStop: "等待完成回调超时" });
    const policy = {options:["event"], scope:"key", textLimit:4096, limit:1500000};
    const objects = [{id:1, type:"TestEvent", group:"event"}];
    for (const span of spans) span.waits = [];
    Object.assign(spans[0], {in:{seq:1,versions:{1:1}},out:{seq:2,versions:{1:2}}});
    pool[1] = {text:"old", gone:123, data:{sub:1}, same:1};
    pool[2] = {text:"new", added:456, data:{sub:2}, same:1};
    window.AstrBotPluginView.apiGet = async path => path === "state" ?
       {enabled:false,mode:"standard",running:[],events:[info]} :
       {info,spans,pool,policy,objects};
    """,
    )
    loc = page.locator
    expect(loc("#meta")).not_to_contain_text("记录已截断")
    loc("#tabs button", has_text="概览").click()
    for label in (
        "部分字段已省略",
        "快照空间已耗尽",
        "追踪提前终止",
        "等待完成回调超时",
        "1 种不同内容 · 累计 8319 次",
    ):
        expect(loc("#panel")).to_contain_text(label)
    loc("#tabs button", has_text="关键对象").click()
    loc("[aria-label=对比方式]").select_option("span")
    expect(loc(".type-legend, .property .symbol")).to_have_count(0)
    expect(loc("#panel")).not_to_contain_text("点击字段名关注")
    keys = loc(".single-tree > .property .key")
    expect(keys).to_have_count(5)
    for theme in ("light", "dark"):
        page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
        positions = keys.evaluate_all("xs => xs.map(x=>x.getBoundingClientRect().left)")
        assert max(positions) - min(positions) < 1, positions
        for change, color in (
            ("added", "ok"),
            ("removed", "bad"),
            ("edited", "orange"),
        ):
            row = loc(f'.single-tree > .property[data-change="{change}"]')
            expect(row).to_have_count(1)
            assert row.evaluate(
                """(el, name) => {
              const color = selector => getComputedStyle(el.querySelector(selector)).color;
              const probe = document.createElement('span');
              el.append(probe);
              probe.style.color = 'var(--'+name+')';
              const result = color('.key') === getComputedStyle(probe).color
                && color('.value') !== color('.key');
              probe.remove();
              return result;
            }""",
                color,
            )
    expect(loc(".single-tree .branch")).to_have_attribute("aria-expanded", "true")
    loc(".single-tree .branch").click()
    expect(loc(".single-tree .branch")).to_have_attribute("aria-expanded", "false")
    expect(loc(".key", has_text="sub")).to_be_hidden()


def check_agent(page, path):
    docs = json.loads(Path(path).read_text())
    fixture = next(d for d in docs if d["info"]["message"] == "/byyield")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "https://test.invalid/*",
        lambda route: route.fulfill(
            path=VIEW / Path(urlsplit(route.request.url).path).name
        ),
    )
    page.add_init_script(
        "const fixture="
        + json.dumps(fixture)
        + """;
        window.AstrBotPluginView={ready:async()=>{},apiGet:async path=>path==="state"?
          {enabled:false,mode:"full",running:[],events:[fixture.info],config:fixture.policy,presets:{full:fixture.policy.options}}:fixture};
    """
    )
    page.goto("https://test.invalid/index.html")
    loc = page.locator
    loc("#tabs button", has_text="Agent").click()
    expect(loc("#panel")).to_contain_text("get_weather")
    expect(loc("#panel")).not_to_contain_text("NaN")
    loc(".agent-jump", has_text="后续请求").click()
    expect(loc("#node")).to_contain_text("_recorded_responses")
    expect(loc(".agent-view button", has_text="Step 2")).to_have_attribute(
        "aria-pressed", "true"
    )
    loc(".agent-view button", has_text="比较 Messages").click()
    expect(loc("#tabs .selected")).to_have_text("Messages")
    expect(loc(".message.new")).to_have_count(1)
    loc("#view-settings").click()
    expect(loc("#show-tasks")).to_be_checked()
    loc("#exclude-snapshots").uncheck()
    loc("#show-costs").check()
    loc("#view-dialog button").click()
    loc("#tabs button", has_text="事件流").click()
    expect(loc(".task-row + .cost-row + .agent-lanes")).to_be_visible()
    expect(loc(".agent-lanes .watch-row")).to_have_count(2)
    page.set_viewport_size({"width": 1340, "height": 840})
    page.wait_for_timeout(100)
    expect(loc(".agent-lanes .watch-row")).to_have_count(2)
    loc(".agent-record .agent-event.R").first.click()
    expect(loc(".agent-pin")).to_have_count(1)
    expect(loc("#node")).to_contain_text("AgentEventStream.emit")
    expect(loc(".agent-record.focused")).to_contain_text("R#1")
    loc(".agent-record.focused summary").first.click()
    loc(".agent-record.focused button", has_text="确认").click()
    expect(loc("#node")).to_contain_text("AgentEventStream.run")
    loc(".agent-record .agent-event.E", has_text="发布为").first.click()
    expect(loc("#node")).to_contain_text("AgentTurn.emit")
    loc(".agent-view button", has_text="跟随蓝线").click()
    expect(loc(".agent-pin")).to_have_count(0)
    expect(loc(".agent-view")).to_contain_text("待确认 1")
    expect(loc(".agent-view")).to_contain_text("已确认 0")
    expect(loc(".agent-record")).to_have_count(3)
    loc(".agent-filter.R").click()
    expect(loc(".agent-record")).to_have_count(1)
    loc("#tabs button", has_text="Agent").click()
    expect(loc(".agent-lanes")).to_have_count(0)
    expect(loc(".task-row + .cost-row")).to_be_visible()
    expect(loc("#panel")).not_to_contain_text("NaN")
    assert not errors, errors


def check_capabilities(page, path):
    docs = json.loads(Path(path + ".features").read_text())
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "https://test.invalid/*",
        lambda route: route.fulfill(
            path=VIEW / Path(urlsplit(route.request.url).path).name
        ),
    )
    page.add_init_script(
        "const fixtures="
        + json.dumps(docs)
        + """;
        const config=fixtures[0].policy;
        window.AstrBotPluginView={ready:async()=>{},apiGet:async path=>path==="state"?
          {enabled:false,mode:"full",running:[],events:fixtures.map(f=>f.info),config,presets:{full:config.options}}:
          fixtures.find(d=>d.info.id===path.split("/").pop())};
    """
    )
    page.goto("https://test.invalid/index.html")
    loc = page.locator
    panel = loc("#panel")
    loc("#search").fill("north zone")
    expect(loc("#matches")).not_to_have_text("0 条记录")
    loc("#search").fill("/capabilities")
    loc(".event-card", has_text="群 251").click()
    loc("#tabs button", has_text="子代理").click()
    expect(panel).to_contain_text("等待超时")
    loc(".cap-route", has_text="weather").click()
    expect(loc("#node")).to_contain_text("SubAgentService._execute")
    expect(panel).to_contain_text("获得名额")
    expect(panel).to_contain_text("人格筛选后的目录")
    loc("#tabs button", has_text="Skill").click()
    expect(panel).to_contain_text("含完整目录")
    expect(panel).to_contain_text("按范围读取")
    expect(panel).to_contain_text("拒绝读取")
    loc("select[aria-label='Skill 资源']").select_option("plugin/probe/skills/weather")
    expect(panel).to_contain_text("此处移除")
    expect(panel).not_to_contain_text("按范围读取")
    loc("#tabs button", has_text="MCP").click()
    expect(panel).to_contain_text("isError")
    expect(panel).to_contain_text("尝试 3")
    loc("select[aria-label='MCP 服务']").select_option("north zone")
    expect(loc("#panel .agent-grid")).not_to_contain_text("south_zone")
    loc(".cap-step button", has_text="重连").click()
    expect(loc("#node")).to_contain_text("MCPClient._reconnect")
    loc(".agent-jump", has_text="工具链").click()
    expect(loc("#tabs .selected")).to_have_text("Agent")
    loc(".agent-jump", has_text="MCP 详情").first.click()
    expect(loc("#tabs .selected")).to_have_text("MCP")
    loc("#tabs button", has_text="子代理").click()
    loc(".cap-route", has_text="结果投递").click()
    expect(panel).to_contain_text("生成唤醒事件")
    loc(".cap-route", has_text="唤醒消息").click()
    expect(loc("#tabs .selected")).to_have_text("子代理")
    expect(loc("#panel .agent-chip", has_text="唤醒消息")).to_have_count(1)
    loc(".cap-route", has_text="来源").click()
    expect(loc("#node")).to_contain_text("AgentResultDelivery._notify")
    expect(panel).not_to_contain_text("NaN")
    loc(".event-card", has_text="群 252").filter(has_text="子代理结果投递").click()
    loc("#tabs button", has_text="子代理").click()
    expect(panel).to_contain_text("已接受")
    assert not errors, errors


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        check(browser.new_page(viewport={"width": 1280, "height": 800}))
        check_cursor(browser.new_page(viewport={"width": 1360, "height": 870}))
        check_deep_zoom(browser.new_page(viewport={"width": 1360, "height": 870}))
        check_tree_width(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_panes(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_embedded_panes(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_comparison(browser.new_page(viewport={"width": 1280, "height": 800}))
        check_fields(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_waterfall(browser.new_page(viewport={"width": 1360, "height": 860}))
        check_task_track(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_snapshot_time(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_bookmarks(browser.new_page(viewport={"width": 1440, "height": 900}))
        if path := os.environ.get("INSPECTOR_TEST_DOCS"):
            check_execution_tree(
                browser.new_page(viewport={"width": 1440, "height": 900}), path
            )
        if path:
            check_objects(
                browser.new_page(viewport={"width": 1440, "height": 900}), path
            )
        if path and Path(path + ".agents").exists():
            check_agent(browser.new_page(viewport={"width": 1440, "height": 900}), path)
        if path and Path(path + ".features").exists():
            check_capabilities(
                browser.new_page(viewport={"width": 1440, "height": 900}), path
            )
        browser.close()
    print("Timeline navigation, pane layouts and snapshot comparison passed.")

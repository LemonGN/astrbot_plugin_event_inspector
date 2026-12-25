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


def load(page, snapshots=False, extra=""):
    page.route(
        "https://test.invalid/*",
        lambda route: route.fulfill(
            path=VIEW / Path(urlsplit(route.request.url).path).name
        ),
    )
    page.add_init_script(BRIDGE + (SNAPSHOTS if snapshots else "") + extra)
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
    bar.dblclick()
    expect(fit).to_have_text("78000000%")
    expect(loc(".time-readout")).to_have_text("+200 ms")
    box = bar.bounding_box()
    assert abs(box["width"] - viewport * 0.78) < 1
    loc("#pin").click()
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
    expect(loc("#unpin")).to_contain_text("+200 ms")
    # The scroll surface moves down the event as we approach its edge.
    for _ in range(2):
        view.evaluate("el => el.scrollLeft = el.scrollWidth")
        page.wait_for_function("""() => {
            const view = document.getElementById('timeline');
            return view.scrollLeft + view.clientWidth < view.scrollWidth - 100;
        }""")
    expect(bar).to_be_hidden()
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
    loc("#pin").click()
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
    expect(loc("#unpin")).to_contain_text("+100 ms")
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
    loc("#pin").click()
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
    expect(loc("#unpin")).to_contain_text("+100 ms")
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
    page.add_init_script(BRIDGE + SNAPSHOTS)
    page.goto("https://test.invalid/host")
    loc = page.frame_locator("iframe").locator
    loc("#dock-right").click()
    width = loc(".ruler .names").bounding_box()["width"]
    resize_pane(page, loc("#tree-divider"), -35)
    assert loc(".ruler .names").bounding_box()["width"] == width - 35
    loc("#toggle-details").click()
    loc("#toggle-list").click()
    expect(loc("#timeline")).to_be_visible()
    expect(loc("#details")).to_be_hidden()
    expect(loc("#event-list")).to_be_hidden()
    loc("#toggle-list").click()
    loc(".event-card").last.click()
    expect(loc("#subject")).to_have_text("another")
    expect(loc("#details")).to_be_hidden()
    loc("#toggle-details").click()
    expect(loc("#dock-right")).to_have_attribute("aria-pressed", "true")
    assert not errors, errors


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
    if "policy" in fixture:
        page.locator("#level").select_option("all")
    else:
        page.locator("#functions").check()
    expect(page.locator(".label", has_text=".recurse")).to_have_count(4)
    page.locator("#helpers").check()
    expect(page.locator(".row")).to_have_count(len(fixture["spans"]))
    child = page.locator(".row").filter(has_text="Probe.tasks.<locals>.child")
    expect(child.locator(".task")).to_have_count(1)
    child.locator(".task").click()
    page.locator("#tabs button").first.click()
    expect(page.locator("#panel")).to_contain_text("异步等待")
    page.locator("#layout").select_option("tasks")
    expect(page.locator(".row.picked .guide")).to_have_text(re.compile("^[├└]$"))
    if "policy" in fixture:
        page.locator("#level").select_option("business")
    else:
        page.locator("#functions").uncheck()
    expect(page.locator(".label", has_text=".recurse")).to_have_count(0)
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
       apiPost:async(path,body)=>{window.submitted=body;return state}
       };"""
    )
    page.goto("https://test.invalid/index.html")
    loc = page.locator
    expect(loc("#level")).to_have_value("key")
    loc("#capture").click()
    loc("#preset").select_option("basic")
    expect(loc("#choices input:checked")).to_have_count(0)
    loc("[name=event]").check()
    loc("#once").check()
    loc("#scope-user").fill("sample-id")
    loc("#locals").fill("Probe.twice:n")
    loc("#apply").click()
    page.wait_for_function("window.submitted !== undefined")
    cfg = page.evaluate("window.submitted.config")
    assert (
        cfg["once"]
        and cfg["user"] == "sample-id"
        and cfg["options"] == ["event"]
        and cfg["locals"] == ["Probe.twice:n"]
    )
    loc(".row").filter(has_text="Probe.twice").first.locator(".bar").click()
    loc("#pin").click()
    loc("[aria-label=对比方式]").select_option("span")
    field = loc(".property").filter(has=loc(".key", has_text=re.compile("^n$")))
    expect(field).to_have_attribute("data-change", "added")
    field.locator(".add-watch").first.click()
    expect(loc(".watch-row")).to_contain_text("_extras.n")
    expect(loc(".sample")).to_have_count(3)
    loc("#changed").check()
    expect(loc(".row").filter(has_text="Probe.twice")).to_have_attribute(
        "data-delta", "changed"
    )
    changed = loc(".row[data-delta=changed]").count()
    loc(".sample", has_text="1").first.click()
    expect(loc(".row.picked")).to_contain_text("AstrMessageEvent.set_extra")
    expect(loc(".sources")).to_contain_text("出口")
    loc("#pin").click()
    loc(".sample", has_text="2").last.click()
    expect(field).to_have_attribute("data-change", "edited")
    expect(field).to_contain_text("←")
    assert loc(".row[data-delta=changed]").count() == changed
    loc("#tabs button", has_text="对象历史").click()
    expect(loc(".observation")).to_have_count(3)
    loc(".observation button").nth(1).click()
    expect(loc(".row.picked")).to_contain_text("AstrMessageEvent.set_extra")
    x = loc(".watch-label").bounding_box()["x"]
    loc(".watch-row .track").hover()
    page.mouse.wheel(0, -270)
    expect(loc("#fit")).not_to_have_text("100%")
    resize_pane(page, loc("#tree-divider"), 70)
    assert abs(loc(".watch-label").bounding_box()["x"] - x) < 2
    ticks = loc(".ticks").bounding_box()
    for selector in (".watch-row .track", ".row.picked .track", ".time-cursor"):
        rect = loc(selector).bounding_box()
        assert rect["x"] == ticks["x"] and rect["width"] == ticks["width"]
    loc("#watch-count").click()
    expect(loc(".watch-row")).to_have_count(0)
    loc("#find").fill("Probe.twice")
    loc("#next-call").click()
    expect(loc(".row.picked")).to_contain_text("Probe.twice")
    assert not errors, errors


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
    loc("#tabs button", has_text="事件流").click()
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
        check_deep_zoom(browser.new_page(viewport={"width": 1360, "height": 870}))
        check_tree_width(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_panes(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_embedded_panes(browser.new_page(viewport={"width": 1440, "height": 900}))
        check_comparison(browser.new_page(viewport={"width": 1280, "height": 800}))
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

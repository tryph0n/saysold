"""The style, the script and the pages of offline.html, as a real browser keeps them in the phone. See sw.js."""

import os
import runpy
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import config.settings
from django.contrib.staticfiles.finders import find
from django.core.handlers.wsgi import WSGIHandler
from django.core.management import call_command
from django.templatetags.static import static
from django.test import override_settings, tag

from .test_offline import Phone, expect

with mock.patch.dict(
    os.environ, SAYSOLD_DEBUG="0", SAYSOLD_HOST="localhost", SAYSOLD_SECRET_KEY="-"
):
    ON_A_SERVER = runpy.run_path(config.settings.__file__)

STYLE, SCRIPT, KEYPAD = "book/style.css", "book/queue.js", "book/keypad.js"
FONTS = ["book/fonts/readex-pro-latin.woff2", "book/fonts/readex-pro-arabic.woff2"]


class PhoneWithFiles(Phone):
    """Its server can get another style."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # Django looks here before it looks in the apps.
        settings = override_settings(STATICFILES_DIRS=[folder.name])
        self.style = Path(folder.name, STYLE)
        self.original = Path(find(STYLE)).read_text()
        settings.enable()
        self.addCleanup(settings.disable)
        # Years old: a browser that is told nothing takes such a file as good for months, and does not ask again.
        self.write_style("none")
        os.utime(self.style, (0, 0))
        super().setUp()

    def write_style(self, outline):
        """Another style, that a page tells by the outline of its body."""
        self.style.parent.mkdir(exist_ok=True)
        self.style.write_text(f"{self.original}\nbody {{ outline-style: {outline} }}\n")

    def expect_style(self, outline):
        expect(self.page.locator("body")).to_have_css("outline-style", outline)

    def in_the_phone(self, address, words):
        """Whether the copy of this address holds these words."""
        return self.page.evaluate(
            "async ([address, words]) => Boolean((await (await caches.match(address))?.text())?.includes(words))",
            [address, words],
        )


@tag("browser")
class PlainNamesTest(PhoneWithFiles):
    """As on the computer of a developer: the names never change."""

    def test_a_changed_style_shows_at_the_second_load(self):
        self.write_style("dotted")
        self.page.goto(self.live_server_url)
        self.wait_for(
            lambda: self.in_the_phone(static(STYLE), "outline-style: dotted"),
            "the first load brings the new style",
        )
        self.page.goto(self.live_server_url)
        self.expect_style("dotted")

    def test_a_phone_with_no_room_left_still_shows_the_style(self):
        self.write_style("dotted")
        self.page.evaluate(
            "async (name) => { await (await caches.open('files')).delete(name) }",
            static(STYLE),
        )
        self.phone.new_cdp_session(self.page).send(
            "Storage.overrideQuotaForOrigin",
            {"origin": self.live_server_url, "quotaSize": 1},
        )
        self.page.goto(self.live_server_url)
        self.expect_style("dotted")
        self.assertFalse(self.in_the_phone(static(STYLE), ""))

    def test_a_page_of_a_later_version_is_kept_when_this_script_does_not_know_it(self):
        address = self.karim.get_absolute_url()

        def answer_with_another_page(route):
            page = route.fetch()
            route.fulfill(
                response=page,
                body=page.text().replace('id="offline"', 'id="of-a-later-version"'),
            )

        self.page.route(
            f"**{address}",
            lambda route: (
                route.fallback()
                if route.request.is_navigation_request()
                else answer_with_another_page(route)
            ),
        )
        self.page.goto(self.live_server_url + address)
        self.wait_for(
            lambda: self.in_the_phone(address, "of-a-later-version"),
            "the phone keeps the page of the later version",
        )
        self.until("Boolean(timer)")  # its sums are corrected
        expect(self.page.locator("#offline")).to_be_hidden()


@tag("browser")
@override_settings(
    STORAGES=ON_A_SERVER["STORAGES"], MIDDLEWARE=ON_A_SERVER["MIDDLEWARE"]
)
class HashedNamesTest(PhoneWithFiles):
    """As on a server: the name of a file changes with its content."""

    @classmethod
    def static_handler(cls, _app):
        """In the place of the test server, which would serve the files itself: WhiteNoise does it, inside the app."""

        def serve(environ, start_response):
            path = environ["PATH_INFO"] + "?" + environ["QUERY_STRING"]
            cls.asked.append(path)
            if path in cls.broken:
                cls.answering.wait()
                start_response("503 Service Unavailable", [])
                return []
            return cls.app(environ, start_response)

        return serve

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = override_settings(STATIC_ROOT=folder.name)
        settings.enable()
        self.addCleanup(settings.disable)
        type(self).asked, type(self).broken = [], set()
        type(self).answering = threading.Event()  # when unset, a broken file hangs
        self.answering.set()
        self.addCleanup(self.answering.set)
        self.release()
        super().setUp()

    def release(self):
        """What an update does: collect the files, alone in their folder, and start the app again."""
        call_command(
            "collectstatic",
            clear=True,
            interactive=False,
            ignore=["admin"],
            verbosity=0,
        )
        type(self).app = WSGIHandler()

    def start_again(self, broken=()):
        """A phone that never saw the app, but for the session, opens a page that queue.js does not keep."""
        self.page.evaluate(
            """async () => {
              await (await navigator.serviceWorker.getRegistration()).unregister();
              for (const name of await caches.keys()) await caches.delete(name);
            }"""
        )
        self.broken.update(static(name) + "?" for name in broken)
        self.open("/offline/")

    def open(self, address):
        """Without its fonts: a page that waits for them is not loaded yet, but it is there."""
        self.page.goto(self.live_server_url + address, wait_until="domcontentloaded")

    def kept(self, names):
        return [name for name in names if self.in_the_phone(static(name), "")]

    def mark_the_files(self):
        """A mark on each copy: a file that is written again loses it."""
        self.page.evaluate(
            """async () => {
              const files = await caches.open('files');
              for (const { url } of await files.keys()) {
                const copy = await files.match(url), headers = new Headers(copy.headers);
                headers.set('X-Mark', 'first');
                await files.put(url, new Response(await copy.blob(), { headers }));
              }
            }"""
        )

    def marked(self, name):
        return self.page.evaluate(
            "async (name) => (await caches.match(name))?.headers.get('X-Mark') === 'first'",
            name,
        )

    def test_a_file_is_written_once_and_never_asked_for_again(self):
        names = [static(STYLE), static(SCRIPT), static(KEYPAD)]
        self.assertNotIn("/static/book/style.css", names)
        self.assertEqual(
            self.page.locator("[rel=stylesheet]").get_attribute("href"), names[0]
        )
        self.mark_the_files()
        self.asked.clear()
        for _ in range(2):
            with self.page.expect_response("**/sell/"):  # queue.js has renewed "/"
                self.page.goto(self.live_server_url)
        # A page can take its style from memory. This always goes through the service worker. The last one is not there,
        # so it comes from the server, and what the others would ask for or write is done before it.
        unknown = "/static/book/unknown.css"
        self.page.evaluate(
            "async (names) => { for (const name of names) await fetch(name) }",
            [*names, unknown],
        )
        self.assertEqual(
            [path for path in self.asked if "/static/" in path], [unknown + "?"]
        )
        self.assertEqual([self.marked(name) for name in names], [True] * 3)
        self.assertFalse(self.in_the_phone(unknown, ""))  # an error is not kept

    def test_an_update_brings_the_new_style_and_leaves_the_other_files(self):
        old = static(STYLE)
        self.mark_the_files()
        self.write_style("dotted")
        self.release()
        self.assertNotEqual(static(STYLE), old)
        self.page.goto(self.live_server_url)  # its copy, and the new version behind it
        for address in ["/", "/offline/?in"]:
            self.wait_for(lambda: self.in_the_phone(address, static(STYLE)), address)  # noqa: B023 - runs inside this turn
        self.assertEqual([self.marked(old), self.marked(static(SCRIPT))], [True, True])
        self.cut_the_network()
        self.page.goto(self.live_server_url)
        self.expect_style("dotted")

    def test_an_update_that_is_cut_short_leaves_the_pages_of_the_version_before(self):
        old, last = static(STYLE), "/offline/?in"
        self.write_style("dotted")
        self.release()
        self.broken.add(last)
        self.asked.clear()
        self.page.goto(self.live_server_url)
        self.wait_for(lambda: last in self.asked, "the update asks for its last page")
        self.until(
            "async () => !(await navigator.serviceWorker.getRegistration()).installing"
        )
        for address in ["/offline/", last]:
            self.assertTrue(self.in_the_phone(address, old), address)
        self.broken.clear()
        self.page.goto(self.live_server_url)
        self.wait_for(lambda: self.in_the_phone(last, static(STYLE)), last)

    def test_a_file_that_is_asked_for_twice_at_once_is_written_once(self):
        worker = self.phone.service_workers[0]
        worker.evaluate(
            """() => {
              self.written = [];
              const put = Cache.prototype.put;
              Cache.prototype.put = function (url, answer) { self.written.push(url); return put.call(this, url, answer); };
            }"""
        )
        self.page.evaluate(
            """async (name) => {
              await (await caches.open('files')).delete(name);
              await Promise.all([fetch(name), fetch(name), fetch(name)]);
            }""",
            static(STYLE),
        )
        self.assertEqual(
            worker.evaluate("self.written"), [self.live_server_url + static(STYLE)]
        )

    def test_a_file_whose_answer_hangs_is_asked_for_once(self):
        slow, other = "/static/book/slow.css", "/static/book/other.css"
        self.broken.add(slow + "?")
        self.answering.clear()
        self.page.evaluate(
            """async ([slow, other]) => {
              window.answers = Promise.all([fetch(slow), fetch(slow), fetch(slow)]);
              await fetch(other);  // comes after them, and is not held up
            }""",
            [slow, other],
        )
        self.answering.set()
        self.assertEqual(
            self.page.evaluate("async () => (await answers).map((a) => a.status)"),
            [503] * 3,
        )
        self.assertEqual(self.asked.count(slow + "?"), 1)

    def test_the_service_worker_brings_the_fonts(self):
        self.start_again()
        self.wait_for(lambda: self.kept(FONTS) == FONTS, "sw.js keeps the fonts")

    def test_one_page_without_the_service_worker_is_enough_to_have_the_fonts_offline(
        self,
    ):
        self.page.evaluate(
            "async (names) => { for (const name of names) await (await caches.open('files')).delete(name) }",
            [static(name) for name in FONTS],
        )
        # Like the page of a first visit, a page that is loaded again in full has no service worker. The next one has.
        with self.page.expect_navigation():
            self.phone.new_cdp_session(self.page).send(
                "Page.reload", {"ignoreCache": True}
            )
        self.assertFalse(
            self.page.evaluate("Boolean(navigator.serviceWorker.controller)")
        )
        self.wait_for(lambda: self.kept(FONTS) == FONTS, "queue.js keeps the fonts")
        self.cut_the_network()
        self.page.goto(self.live_server_url)
        self.assertTrue(
            self.page.evaluate("document.fonts.check('1rem \"Readex Pro\"')")
        )

    def test_the_app_opens_offline_when_its_fonts_did_not_come(self):
        self.write_style("dotted")
        self.release()
        for case, prepare in [
            ("refused", self.answering.set),
            ("hangs", self.answering.clear),
        ]:
            with self.subTest(case):
                prepare()
                self.start_again(broken=FONTS)
                self.until("Boolean(navigator.serviceWorker.controller)")
                self.open("/")
                self.wait_for(
                    lambda: self.in_the_phone("/", "Karim"), "the copy of the page"
                )
                self.cut_the_network()
                self.open("/")
                expect(self.page.get_by_role("link", name="New sale")).to_be_visible()
                self.expect_style("dotted")
                files = [STYLE, SCRIPT, KEYPAD]
                self.assertEqual(self.kept([*files, *FONTS]), files)
                self.bring_the_network_back()

    def test_a_page_is_not_kept_without_its_style(self):
        self.start_again(broken=[STYLE])
        self.page.goto(self.live_server_url)
        expect(self.page.locator("#offline")).to_be_visible()
        self.assertFalse(self.in_the_phone("/", ""))

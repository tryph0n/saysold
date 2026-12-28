from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from queue import Queue
from threading import Barrier, BrokenBarrierError, Event
from unittest import mock

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.cache.backends.locmem import LocMemCache
from django.db import OperationalError, connection
from django.test import (
    RequestFactory,
    SimpleTestCase,
    TestCase,
    override_settings,
)

from book.sign_in import Attempt, SignInForm, address_of

RIGHT = "cotton-and-linen"
QUARTER = 15 * 60


def direct(address, **headers):
    return address_of(RequestFactory().get("/login/", REMOTE_ADDR=address, **headers))


def behind_the_socket(forwarded):
    return direct("", HTTP_X_FORWARDED_FOR=forwarded)


class AddressTest(SimpleTestCase):
    def test_a_false_header_on_a_direct_connection_changes_nothing(self):
        self.assertEqual(
            direct("192.0.2.1", HTTP_X_FORWARDED_FOR="203.0.113.9"), "192.0.2.1"
        )

    def test_behind_the_socket_the_last_address_of_the_header_counts(self):
        self.assertEqual(behind_the_socket("203.0.113.9, 192.0.2.1"), "192.0.2.1")

    def test_the_addresses_of_one_ipv6_block_are_one_address(self):
        for written in [
            "2001:db8:0:1::",
            "2001:db8:0:1:ffff:ffff:ffff:ffff",
            "2001:db8:0:1::1%eth0",
        ]:
            with self.subTest(written):
                self.assertEqual(behind_the_socket(written), "2001:db8:0:1::/64")
        self.assertEqual(behind_the_socket("2001:db8:0:2::"), "2001:db8:0:2::/64")

    def test_an_ipv4_address_written_as_ipv6_is_the_ipv4_address(self):
        self.assertEqual(behind_the_socket("::ffff:192.0.2.1"), "192.0.2.1")

    def test_a_missing_address_and_an_unreadable_one_are_the_same_address(self):
        missing = direct("")
        self.assertNotEqual(missing, behind_the_socket("192.0.2.1"))
        for written in [
            "192.0.2.1:50000",
            "192.0.2.1,",  # the one before the last is not from Caddy
        ]:
            with self.subTest(written):
                self.assertEqual(behind_the_socket(written), missing)


def sign_in(name="rana", password="no", address="192.0.2.1", **headers):
    """How the form answers: "in", or the code of its error."""
    request = RequestFactory().post("/login/", REMOTE_ADDR=address, **headers)
    form = SignInForm(request, {"username": name, "password": password})
    if form.is_valid():
        return "in"
    [[error, *_], *_] = form.errors.as_data().values()
    return error.code


def during_the_check(act):
    """The password is checked as always, but something happens just before."""

    def check(*args, **kwargs):
        act()
        return authenticate(*args, **kwargs)

    return mock.patch("django.contrib.auth.forms.authenticate", check)


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]
)  # quick, for tests only
class LockTest(TestCase):
    def setUp(self):
        User.objects.create_user("Rana", password=RIGHT)
        cache.clear()
        self.addCleanup(cache.clear)
        clock = mock.patch("time.time", return_value=1_900_000_000)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def assert_wrong(self, times, **tried):
        """Each of these tries reaches the password check."""
        self.assertEqual(
            [sign_in(**tried) for _ in range(times)], ["invalid_login"] * times
        )

    def test_after_ten_errors_a_name_waits_at_that_address_and_not_elsewhere(self):
        self.assert_wrong(10)
        self.assertEqual(sign_in(password=RIGHT), "wait")
        self.assertEqual(sign_in(password=RIGHT, address="198.51.100.7"), "in")

    def test_after_fifty_errors_on_different_names_an_address_waits(self):
        self.assert_wrong(1, name="nobody 0")
        self.assertEqual(sign_in(password=RIGHT), "in")  # changes nothing
        for n in range(1, 50):
            self.assert_wrong(1, name=f"nobody {n}")
        self.assertEqual(sign_in(password=RIGHT), "wait")

    def test_after_a_hundred_errors_from_many_addresses_a_name_waits_everywhere(self):
        self.assert_wrong(10)
        for _ in range(100):  # one address that goes on adds nothing
            self.assertEqual(sign_in(), "wait")
        for n in range(90):
            self.assert_wrong(1, address=f"203.0.113.{n}")
        self.assertEqual(sign_in(password=RIGHT, address="198.51.100.7"), "wait")

    def test_a_right_password_clears_the_errors_of_the_name_at_that_address(self):
        self.assert_wrong(9)
        self.assertEqual(sign_in(password=RIGHT), "in")
        self.assert_wrong(9)
        self.assertEqual(sign_in(password=RIGHT), "in")

    def test_the_wait_ends_a_quarter_of_an_hour_after_the_first_error(self):
        self.assert_wrong(1)
        self.clock.return_value += QUARTER - 1
        self.assert_wrong(9)
        self.assertEqual(sign_in(), "wait")  # makes nothing longer
        self.clock.return_value += 1
        self.assert_wrong(10)
        self.assertEqual(sign_in(), "wait")

    def test_a_right_password_does_not_start_the_quarter_of_an_hour(self):
        self.assertEqual(sign_in(password=RIGHT), "in")
        self.clock.return_value += QUARTER - 1
        for n in range(50):
            self.assert_wrong(1, name=f"nobody {n}")
        self.clock.return_value += 1
        self.assertEqual(sign_in(password=RIGHT), "wait")

    def test_a_name_waits_the_same_however_it_is_typed_and_if_nobody_has_it(self):
        for name in ["rana", "nobody"]:
            with self.subTest(name):
                self.assert_wrong(5, name=name)
                self.assert_wrong(5, name=name.upper())
                self.assertEqual(sign_in(name), "wait")

    def test_two_addresses_of_one_ipv6_block_share_a_count(self):
        for address in ["2001:db8:0:1::1", "2001:db8:0:1::2"]:
            self.assert_wrong(5, address="", HTTP_X_FORWARDED_FOR=address)
        self.assertEqual(
            sign_in(address="", HTTP_X_FORWARDED_FOR="2001:db8:0:1::1"), "wait"
        )

    def test_an_empty_password_is_not_a_try(self):
        self.assert_wrong(9)
        for _ in range(2):  # not counted, and it does not clear the errors
            self.assertEqual(sign_in(password=""), "required")
        self.assert_wrong(1)
        self.assertEqual(sign_in(password=RIGHT), "wait")

    def test_a_try_that_ends_in_an_error_of_the_server_stays_counted(self):
        broken = mock.Mock(side_effect=OperationalError("database is locked"))
        with during_the_check(broken):
            for _ in range(10):
                with self.assertRaises(OperationalError):
                    sign_in()
        self.assertEqual(sign_in(password=RIGHT), "wait")

    def test_a_count_that_ends_during_the_check_gives_the_normal_answer(self):
        def end():
            self.clock.return_value += QUARTER

        with during_the_check(end):
            self.assert_wrong(1)

    def test_a_try_is_not_given_back_to_a_count_that_began_after_it(self):
        for newer, left in [(0, 50), (1, 49)]:
            with self.subTest(newer=newer):
                cache.clear()
                attempt = Attempt("rana", "192.0.2.1")
                attempt.reserve()
                self.clock.return_value += QUARTER
                self.assert_wrong(newer, name="somebody")
                attempt.give_back()
                answers = [sign_in(name=f"nobody {n}") for n in range(51)]
                self.assertEqual(answers.count("invalid_login"), left)

    def test_of_twenty_tries_at_the_same_time_ten_reach_the_password_check(self):
        seen, all_seen = Queue(), Event()

        def check(*args, **kwargs):
            """A wrong password, known only once each try is here or refused."""
            seen.put("checked")
            all_seen.wait(timeout=20)

        def one_try():
            try:
                if sign_in() == "wait":
                    seen.put("refused")
            finally:
                connection.close()  # the one of this thread

        with (
            mock.patch("django.contrib.auth.forms.authenticate", check),
            ThreadPoolExecutor(20) as threads,
        ):
            for _ in range(20):
                threads.submit(one_try)
            try:
                answers = [seen.get(timeout=5) for _ in range(20)]
            finally:
                all_seen.set()  # else a failure here waits for each thread
        self.assertEqual(answers.count("checked"), 10)

    def test_two_tries_that_read_the_counts_together_do_not_both_pass(self):
        together = Barrier(2)
        read = LocMemCache.get

        def slow_read(*args, **kwargs):
            """Wait a moment for the other try: with the lock it cannot be here."""
            found = read(*args, **kwargs)
            with suppress(BrokenBarrierError):
                together.wait(timeout=0.2)
            return found

        self.assert_wrong(9)
        with (
            mock.patch.object(LocMemCache, "get", slow_read),
            ThreadPoolExecutor(2) as threads,
        ):
            tries = [threads.submit(Attempt("rana", "192.0.2.1").reserve) for _ in "ab"]
        self.assertEqual(sorted(t.result() for t in tries), [False, True])

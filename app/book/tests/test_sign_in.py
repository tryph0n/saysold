from django.test import RequestFactory, SimpleTestCase

from book.sign_in import address_of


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

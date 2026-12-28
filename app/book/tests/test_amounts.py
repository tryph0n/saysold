from django.test import SimpleTestCase

from book.amounts import read_amount, read_phone, show_amount


class ReadAmountTest(SimpleTestCase):
    def test_every_way_of_writing_dollars(self):
        for typed, cents in {
            "1500": 150000,
            "1,500": 150000,
            "1.500": 150000,
            "1 500": 150000,
            "1.500.000": 150000000,
            "1500.50": 150050,
            "1500,5": 150050,
            "1,500.50": 150050,
            "1.500,50": 150050,
            "0.50": 50,
            "12,34": 1234,
            "١٥٠٠": 150000,
            "١٬٥٠٠": 150000,
            "١٥٠٠٫٥٠": 150050,
            "١،٥٠٠": 150000,
            "۱۵۰۰": 150000,
            "1 500 000,50": 150000050,
        }.items():
            with self.subTest(typed):
                self.assertEqual(read_amount(typed, "USD"), cents)

    def test_pounds_have_no_cents(self):
        self.assertEqual(read_amount("8,900,000", "LBP"), 8900000)
        self.assertEqual(read_amount("1500.00", "LBP"), 1500)
        with self.assertRaises(ValueError):
            read_amount("1.5", "LBP")  # a million and a half, perhaps

    def test_in_doubt_it_refuses(self):
        for typed in [
            "",
            "0",
            "-5",
            "abc",
            "1e3",
            "²",
            "1.5000",
            "1,500,50",
            "0.500",
            "15,00,000",
            "1..5",
            "1,",
            "9" * 20,
        ]:
            with self.subTest(typed), self.assertRaises(ValueError):
                read_amount(typed, "USD")

    def test_a_sum_that_can_be_read_two_ways_is_refused(self):
        for typed in ["1\u066b500", "١٫٥٠٠", "1500 180", "100 50", "1 5", "1 500 50"]:
            with self.subTest(typed), self.assertRaises(ValueError):
                read_amount(typed, "USD")

    def test_the_invisible_marks_of_whatsapp_do_not_matter(self):
        self.assertEqual(read_amount("\u202a\u200e1500\u202c\ufeff", "USD"), 150000)

    def test_it_is_always_shown_the_same_way(self):
        self.assertEqual(show_amount(150000, "USD"), "$1,500")
        self.assertEqual(show_amount(150050, "USD"), "$1,500.50")
        self.assertEqual(show_amount(8900000, "LBP"), "LBP\u00a08,900,000")

    def test_phone_numbers_become_international(self):
        for typed in [
            "03 123 456",
            "3123456",
            "+961 3 123 456",
            "00961-3-123456",
            "٠٣١٢٣٤٥٦",
            "+961 (0)3 123 456",
            "961 03 123 456",
        ]:
            with self.subTest(typed):
                self.assertEqual(read_phone(typed, "961"), "9613123456")
        for typed in [
            "+90 532 123 45 67",
            "\u202a+90 532 123 45 67\u202c",
        ]:  # the second one copied from the contacts
            self.assertEqual(read_phone(typed, "961"), "905321234567")
        self.assertEqual(read_phone("", "961"), "")

    def test_the_zero_in_front_goes_or_stays_as_the_country_says(self):
        for typed, number in {
            "+33 (0)6 12 34 56 78": "33612345678",
            "(+33) 6 12 34 56 78": "33612345678",
            "tel:+33612345678": "33612345678",
            "+39 06 1234 5678": "390612345678",  # Italy keeps its zero
            "0039 06 1234 5678": "390612345678",
        }.items():
            with self.subTest(typed):
                self.assertEqual(read_phone(typed, "961"), number)

    def test_a_number_that_is_not_complete_is_refused(self):
        for typed in [
            "03 123 456 / 03 111 222",  # nothing is raised by the library, but it is not possible
            "03 123 456, 03 111 222",  # the library raises
            "03 12",
            "+963 1234567",  # a length that works only inside one area
            "hello",
        ]:
            with self.subTest(typed), self.assertRaises(ValueError):
                read_phone(typed, "961")

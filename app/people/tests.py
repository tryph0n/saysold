from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

User = get_user_model()
PASSWORD = "silk-and-wool"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AdminTest(TestCase):
    def setUp(self):
        self.client.force_login(
            User.objects.create_superuser("Owner", password=PASSWORD)
        )

    def test_the_owner_sees_creates_and_changes_the_accounts(self):
        User.objects.create_user("Rana", password=PASSWORD)
        self.assertContains(self.client.get("/admin/people/user/"), "Rana")

        added = self.client.post(
            "/admin/people/user/add/",
            {"username": "Sami", "password1": PASSWORD, "password2": PASSWORD},
        )
        self.assertEqual(added.status_code, 302)
        self.assertTrue(User.objects.get(username="Sami").check_password(PASSWORD))

        rana = User.objects.get(username="Rana")
        changed = self.client.post(
            f"/admin/people/user/{rana.pk}/change/",
            {
                "username": "Rana",
                "first_name": "Rana K",
                "last_login_0": "",
                "date_joined_0": "2030-01-01",
                "date_joined_1": "00:00:00",
            },
        )
        self.assertEqual(changed.status_code, 302)
        rana.refresh_from_db()
        self.assertEqual(rana.first_name, "Rana K")

    def test_the_groups_stay_hidden(self):
        self.assertEqual(self.client.get("/admin/auth/group/").status_code, 404)

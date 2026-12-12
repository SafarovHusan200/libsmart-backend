import json
from datetime import timedelta
from unittest import mock

import numpy as np
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from app_user import views as user_views
from app_user.codes import MAX_ATTEMPTS, check_code, issue_code
from app_user.models import Customer, User

FAKE_IMAGE = "aGVsbG8="  # base64("hello") — face_recognition mock qilinadi

LOCMEM_EMAIL = override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")


def make_customer(phone="998900000001", password="secret123", verified=True, email="u@example.com",
                  interests='["fizika", "tarix"]', face_encoding=None):
    user = User.objects.create_user(phone=phone, password=password, full_name="Test User",
                                    email=email, role="customer", is_verified=verified)
    customer = Customer.objects.create(
        user=user, birth_date="2000-01-01", gender="m", language="uz", state="UZ",
        region="Toshkent", education="oliy", occupation="talaba", interests=interests,
        face_encoding=face_encoding,
    )
    return user, customer


def face_mocks(encoding=None):
    """Ro'yxatdan o'tish/profil uchun face_recognition ni almashtiradi."""
    enc = np.zeros(128) if encoding is None else encoding
    return (
        mock.patch("app_user.serializers.face_recognition.load_image_file", return_value=np.zeros((2, 2, 3))),
        mock.patch("app_user.serializers.face_recognition.face_encodings", return_value=[enc]),
    )


class BaseTestCase(APITestCase):
    def setUp(self):
        cache.clear()  # throttle hisoblagichlarini tozalash


@LOCMEM_EMAIL
class RegisterAndVerifyTests(BaseTestCase):
    payload = {
        "phone": "998901112233", "password": "secret123", "full_name": "Ali Valiyev",
        "email": "ali@example.com", "birth_date": "2000-01-01", "gender": "m", "language": "uz",
        "state": "UZ", "region": "Toshkent", "education": "oliy", "occupation": "talaba",
        "interests": ["fizika", "tarix"], "image_base64": FAKE_IMAGE,
    }

    def register(self, **overrides):
        p1, p2 = face_mocks()
        with p1, p2:
            return self.client.post("/api/user/customer/register/", {**self.payload, **overrides}, format="json")

    def test_register_sends_6_digit_code(self):
        r = self.register()
        self.assertEqual(r.status_code, 201, r.data)
        user = User.objects.get(phone=self.payload["phone"])
        self.assertFalse(user.is_verified)
        self.assertEqual(len(user.sms_code), 6)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(user.sms_code, mail.outbox[0].body)
        self.assertEqual(user.customer_profile.interest_list, ["fizika", "tarix"])

    def test_register_requires_email(self):
        data = {k: v for k, v in self.payload.items() if k != "email"}
        p1, p2 = face_mocks()
        with p1, p2:
            r = self.client.post("/api/user/customer/register/", data, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("email", r.data)
        self.assertFalse(User.objects.filter(phone=self.payload["phone"]).exists())

    def test_register_rolls_back_when_email_fails(self):
        with mock.patch("app_user.serializers.send_code_email", side_effect=OSError("smtp down")):
            r = self.register()
        self.assertEqual(r.status_code, 400)
        self.assertIn("email", r.data)
        self.assertFalse(User.objects.filter(phone=self.payload["phone"]).exists())
        # Qayta urinish ishlaydi (telefon "band" bo'lib qolmagan)
        self.assertEqual(self.register().status_code, 201)

    def test_verify_with_correct_code(self):
        self.register()
        user = User.objects.get(phone=self.payload["phone"])
        r = self.client.post("/api/user/customer/verify/", {"phone": user.phone, "sms_code": user.sms_code}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        user.refresh_from_db()
        self.assertTrue(user.is_verified)
        self.assertIsNone(user.sms_code)

    def test_verify_wrong_code_is_rejected(self):
        self.register()
        user = User.objects.get(phone=self.payload["phone"])
        wrong = "000000" if user.sms_code != "000000" else "111111"
        r = self.client.post("/api/user/customer/verify/", {"phone": user.phone, "sms_code": wrong}, format="json")
        self.assertEqual(r.status_code, 400)
        user.refresh_from_db()
        self.assertFalse(user.is_verified)
        self.assertEqual(user.sms_code_attempts, 1)

    def test_resend_code(self):
        self.register()
        user = User.objects.get(phone=self.payload["phone"])
        old = user.sms_code
        r = self.client.post("/api/user/customer/verify/resend/", {"phone": user.phone}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        user.refresh_from_db()
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn(user.sms_code, mail.outbox[1].body)
        self.assertIsNotNone(old)


class CodeLogicTests(BaseTestCase):
    def test_code_expires(self):
        user, _ = make_customer()
        code = issue_code(user)
        user.sms_code_sent_at = timezone.now() - timedelta(minutes=16)
        user.save()
        ok, _err = check_code(user, code)
        self.assertFalse(ok)
        self.assertIsNone(user.sms_code)

    def test_code_locked_after_max_attempts(self):
        user, _ = make_customer()
        code = issue_code(user)
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(MAX_ATTEMPTS):
            self.assertFalse(check_code(user, wrong)[0])
        # To'g'ri kod ham endi qabul qilinmaydi
        self.assertFalse(check_code(user, code)[0])


class LoginTests(BaseTestCase):
    def test_verified_customer_can_login(self):
        make_customer(verified=True)
        r = self.client.post("/api/user/customer/login/", {"phone": "998900000001", "password": "secret123"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIn("access_token", r.data)

    def test_unverified_customer_cannot_login(self):
        make_customer(verified=False)
        r = self.client.post("/api/user/customer/login/", {"phone": "998900000001", "password": "secret123"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.data["code"], "not_verified")

    def test_wrong_password(self):
        make_customer()
        r = self.client.post("/api/user/customer/login/", {"phone": "998900000001", "password": "bad"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_login_is_throttled(self):
        make_customer()
        codes = [
            self.client.post("/api/user/customer/login/", {"phone": "998900000001", "password": "bad"}, format="json").status_code
            for _ in range(11)
        ]
        self.assertEqual(codes[-1], 429)


@LOCMEM_EMAIL
class PasswordResetTests(BaseTestCase):
    def test_reset_by_phone_sends_to_owner_email(self):
        user, _ = make_customer(email="owner@example.com")
        # Emaili yo'q boshqa foydalanuvchilar ham bor (avval 500 xatoga sabab bo'lardi)
        User.objects.create_user(phone="1", password="x", full_name="A")
        User.objects.create_user(phone="2", password="x", full_name="B")

        r = self.client.post("/api/user/customer/reset-password/request/",
                             {"phone": user.phone, "email": "owner@example.com"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(mail.outbox[0].to, ["owner@example.com"])

    def test_reset_rejects_mismatched_email(self):
        user, _ = make_customer(email="owner@example.com")
        r = self.client.post("/api/user/customer/reset-password/request/",
                             {"phone": user.phone, "email": "attacker@example.com"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_reset_user_without_email(self):
        User.objects.create_user(phone="5", password="x", full_name="A")
        r = self.client.post("/api/user/customer/reset-password/request/", {"phone": "5"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_full_reset_flow(self):
        user, _ = make_customer()
        self.client.post("/api/user/customer/reset-password/request/", {"phone": user.phone}, format="json")
        user.refresh_from_db()
        r = self.client.post("/api/user/customer/reset-password/confirm/",
                             {"phone": user.phone, "sms_code": user.sms_code, "new_password": "newpass123"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.post("/api/user/customer/login/", {"phone": user.phone, "password": "newpass123"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)


class ProfileTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.user, self.customer = make_customer(face_encoding=json.dumps([0.1] * 128))
        self.client.force_authenticate(self.user)

    def test_profile_interests_is_readable_string(self):
        r = self.client.get("/api/user/customer/profile/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["interests"], "fizika, tarix")

    def test_profile_update_returns_interest_list(self):
        r = self.client.patch("/api/user/customer/profile-update/", {"interests": ["kimyo", "fizika"]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["interests"], ["kimyo", "fizika"])

    def test_face_encoding_is_hidden_and_not_writable(self):
        r = self.client.patch("/api/user/customer/profile-update/", {"face_encoding": "[1,2,3]"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("face_encoding", r.data)
        self.customer.refresh_from_db()
        self.assertEqual(json.loads(self.customer.face_encoding), [0.1] * 128)


class InterestParsingTests(BaseTestCase):
    def test_parse_formats(self):
        self.assertEqual(Customer.parse_interests('["fizika", "tarix"]'), ["fizika", "tarix"])
        self.assertEqual(Customer.parse_interests("fizika, tarix"), ["fizika", "tarix"])
        self.assertEqual(Customer.parse_interests(""), [])
        self.assertEqual(Customer.parse_interests(None), [])


class FaceLoginTests(BaseTestCase):
    url = "/api/user/customer/face-login/"

    def setUp(self):
        super().setUp()
        enc_a = np.zeros(128)
        enc_b = np.zeros(128)
        enc_b[0] = 1.0  # A dan masofa = 1.0
        self.user_a, _ = make_customer(phone="111", face_encoding=json.dumps(enc_a.tolist()))
        self.user_b, _ = make_customer(phone="222", face_encoding=json.dumps(enc_b.tolist()))

    def post_face(self, unknown, liveness=True, extra=None):
        view = user_views.FaceLoginAPIView
        with mock.patch.object(view, "base64_to_image", return_value=np.zeros((10, 10, 3), dtype=np.uint8)), \
             mock.patch.object(user_views.face_recognition, "face_locations", return_value=[(0, 5, 5, 0)]), \
             mock.patch.object(user_views.face_recognition, "face_encodings", return_value=[unknown]), \
             mock.patch.object(view, "check_liveness", return_value=liveness):
            return self.client.post(self.url, {"image_base64": FAKE_IMAGE, **(extra or {})}, format="json")

    def test_face_login_matches_closest_customer(self):
        unknown = np.zeros(128)
        unknown[0] = 0.1  # A ga 0.1, B ga 0.9
        r = self.post_face(unknown)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["phone"], "111")

    def test_liveness_cannot_be_disabled_by_client(self):
        unknown = np.zeros(128)
        r = self.post_face(unknown, liveness=False, extra={"liveness": "false"})
        self.assertEqual(r.status_code, 400)

    def test_ambiguous_match_is_rejected(self):
        unknown = np.zeros(128)
        unknown[0] = 0.49  # A ga 0.49, B ga 0.51 — juda yaqin, noaniq
        r = self.post_face(unknown)
        self.assertEqual(r.status_code, 401)

    def test_unverified_customer_face_login(self):
        self.user_a.is_verified = False
        self.user_a.save()
        unknown = np.zeros(128)
        unknown[0] = 0.1
        r = self.post_face(unknown)
        self.assertEqual(r.status_code, 403)

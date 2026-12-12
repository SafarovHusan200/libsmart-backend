import os
import shutil
import tempfile
from unittest import mock

import requests
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase

from app_book.models import Book, CategoryBook
from app_user.models import Customer, Notification, User


def make_book(category, title="Fizika asoslari", relation="fizika"):
    return Book.objects.create(
        category=category, title_uz=title, creator_uz="Muallif", subject_uz="fan",
        description_uz="tavsif", publisher_uz="Nashriyot", date="2020", format="pdf",
        language="uz", rights="CC", relation_uz=relation,
    )


def make_customer(phone="998900000001", interests='["fizika"]'):
    user = User.objects.create_user(phone=phone, password="x", full_name="Mijoz",
                                    role="customer", is_verified=True)
    Customer.objects.create(user=user, birth_date="2000-01-01", gender="m", language="uz",
                            state="UZ", region="T", education="oliy", occupation="talaba",
                            interests=interests)
    return user


class BookPermissionTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.category = CategoryBook.objects.create(name_uz="Fan")
        self.book = make_book(self.category)
        self.customer = make_customer()
        self.admin = User.objects.create_user(phone="900", password="x", full_name="Admin", role="admin")

    def test_anonymous_cannot_modify(self):
        self.assertEqual(self.client.put(f"/api/book/category/update/{self.category.id}/", {"name": "X"}, format="json").status_code, 401)
        self.assertEqual(self.client.delete(f"/api/book/category/delete/{self.category.id}/").status_code, 401)
        self.assertEqual(self.client.patch(f"/api/book/book/update/{self.book.id}/", {"title_uz": "X"}, format="multipart").status_code, 401)
        self.assertEqual(self.client.delete(f"/api/book/book/delete/{self.book.id}/").status_code, 401)
        self.assertTrue(Book.objects.filter(id=self.book.id).exists())

    def test_customer_cannot_create_or_delete(self):
        self.client.force_authenticate(self.customer)
        r = self.client.post("/api/book/category/create/", {"name": "Yangi"}, format="json")
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/book/book/create/", {"category": self.category.id, "title_uz": "X"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.delete(f"/api/book/book/delete/{self.book.id}/").status_code, 403)

    def test_admin_can_manage_books_and_customers_are_notified(self):
        self.client.force_authenticate(self.admin)
        r = self.client.post("/api/book/book/create/", {
            "category": self.category.id, "title_uz": "Yangi kitob", "creator_uz": "a", "subject_uz": "s",
            "description_uz": "d", "publisher_uz": "p", "date": "2024", "format": "pdf",
            "language": "uz", "rights": "r",
        }, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Notification.objects.filter(customer__user=self.customer).count(), 1)

        r = self.client.patch(f"/api/book/book/update/{self.book.id}/", {"title_uz": "Yangilangan"}, format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.client.delete(f"/api/book/book/delete/{self.book.id}/").status_code, 200)

    def test_public_read_endpoints_still_open(self):
        self.assertEqual(self.client.get("/api/book/category/list/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/book/books/{self.book.id}/").status_code, 200)


class RandomBookTests(APITestCase):
    def test_books_match_json_interests(self):
        category = CategoryBook.objects.create(name_uz="Fan")
        for i in range(3):
            make_book(category, title=f"Fizika {i}", relation="fizika")
        for i in range(3):
            make_book(category, title=f"Tarix {i}", relation="tarix")
        user = make_customer(interests='["fizika"]')
        self.client.force_authenticate(user)

        r = self.client.get("/api/book/book/random/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data), 3)
        self.assertTrue(all(b["relation_uz"] == "fizika" for b in r.data))


@mock.patch("requests.get", side_effect=requests.ConnectionError("down"))
class ExternalApiDownTests(APITestCase):
    """Tashqi API (api.miku.uz) ishlamasa ham endpointlar ishlashi kerak."""

    def setUp(self):
        cache.clear()
        category = CategoryBook.objects.create(name_uz="Fan")
        make_book(category)

    def test_stats_returns_local_data(self, _get):
        r = self.client.get("/api/stats/")
        self.assertEqual(r.status_code, 200, getattr(r, "data", None))
        self.assertEqual(r.data["total_books"], 1)
        self.assertEqual(r.data["external_books"], 0)

    def test_all_books_format_unchanged(self, _get):
        r = self.client.get("/api/book/all-books/?page=1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.data.keys()), {"count", "next", "previous", "results"})
        self.assertEqual(r.data["count"], 1)

    def test_all_books_cyrillic_search(self, _get):
        r = self.client.get("/api/book/all-books/?search=физика")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["count"], 1)


def fake_response(payload):
    resp = mock.Mock(status_code=200)
    resp.json.return_value = payload
    return resp


class AllBooksPaginationTests(APITestCase):
    """all-books: javob formati va tartibi (avval mahalliy, keyin tashqi) o'zgarmagan."""

    def setUp(self):
        cache.clear()
        category = CategoryBook.objects.create(name_uz="Fan")
        self.local_ids = [make_book(category, title=f"Kitob {i}").id for i in range(3)]
        self.external = [{"id": f"ext-{i}", "title_uz": f"Tashqi {i}"} for i in range(15)]

    def test_pages_combine_local_then_external_and_external_is_cached(self):
        with mock.patch("app_book.external.requests.get",
                        return_value=fake_response({"count": 15, "data": self.external})) as get:
            r1 = self.client.get("/api/book/all-books/?page=1")
            r2 = self.client.get("/api/book/all-books/?page=2")
            stats = self.client.get("/api/stats/")

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.data["count"], 18)
        ids1 = [b["id"] for b in r1.data["results"]]
        # Mahalliy kitoblar -id bo'yicha, keyin tashqilar
        self.assertEqual(ids1[:3], sorted(self.local_ids, reverse=True))
        self.assertEqual(ids1[3:], [f"ext-{i}" for i in range(7)])
        self.assertIn("average_rating", r1.data["results"][0])
        self.assertIsNotNone(r1.data["next"])

        self.assertEqual([b["id"] for b in r2.data["results"]], [f"ext-{i}" for i in range(7, 15)])
        self.assertIsNone(r2.data["next"])

        self.assertEqual(stats.data["external_books"], 15)
        # Uchta so'rov — tashqi API faqat bir marta chaqirildi
        self.assertEqual(get.call_count, 1)

    def test_search_filters_external_too(self):
        with mock.patch("app_book.external.requests.get",
                        return_value=fake_response({"count": 15, "data": self.external})):
            r = self.client.get("/api/book/all-books/?search=Tashqi 1")
        # "Tashqi 1", "Tashqi 10".."Tashqi 14"
        self.assertEqual(r.data["count"], 6)

    def test_page_out_of_range(self):
        with mock.patch("app_book.external.requests.get", side_effect=requests.ConnectionError("down")):
            r = self.client.get("/api/book/all-books/?page=99")
        self.assertEqual(r.status_code, 404)


class FakePage:
    def __init__(self, text):
        self.text = text

    def get_text(self, _kind):
        return self.text


class FakeDoc:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __len__(self):
        return len(self.pages)

    def load_page(self, i):
        return FakePage(self.pages[i])


class LargeTextSearchTests(APITestCase):
    url = "/api/book/book-search-large-text/"

    def setUp(self):
        cache.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        os.makedirs(os.path.join(self.media, "books"))
        with open(os.path.join(self.media, "books", "a.pdf"), "wb") as f:
            f.write(b"%PDF-fake")
        category = CategoryBook.objects.create(name_uz="Fan")
        self.book = make_book(category)
        Book.objects.filter(id=self.book.id).update(file="books/a.pdf")

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def test_short_query_rejected(self):
        r = self.client.post(self.url, {"matn": "ab"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_pdf_text_is_cached(self):
        doc = FakeDoc(["Birinchi sahifa", "Bu yerda kvant fizikasi haqida", "kvant yana"])
        with mock.patch("app_book.views.fitz.open", return_value=doc) as fitz_open:
            r1 = self.client.post(self.url, {"matn": "kvant"}, format="json")
            r2 = self.client.post(self.url, {"matn": "sahifa"}, format="json")

        self.assertEqual(r1.status_code, 200)
        data = r1.json()
        self.assertEqual(data["count"], 1)
        self.assertEqual([m["page"] for m in data["results"][0]["matches"]], [2, 3])
        self.assertEqual(r2.json()["results"][0]["matches"][0]["page"], 1)
        # PDF faqat bir marta ochildi, ikkinchi qidiruv keshdan
        self.assertEqual(fitz_open.call_count, 1)

    def test_matches_per_book_are_limited(self):
        doc = FakeDoc(["kvant " * 100])
        with mock.patch("app_book.views.fitz.open", return_value=doc):
            r = self.client.post(self.url, {"matn": "kvant"}, format="json")
        self.assertEqual(len(r.json()["results"][0]["matches"]), 20)

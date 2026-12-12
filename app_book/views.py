from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from .models import CategoryBook, Book, BookRating, BookLike, SearchHistory, DownloadHistory
from .serializers import CategoryBookSerializer, BookSerializer, BookRatingSerializer,  BookShortSerializer,BookListSerializer, BookDetailSerializer, BookLikeSerializer
from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
import random
from app_user.models import Customer,  Notification
from django.db.models import Avg, Q
from .pagination import  BookPagination
from django.http import FileResponse, Http404
from rest_framework.permissions import AllowAny
from app_user.permissions import IsLibraryStaff

class CategoryBookListAPIView(APIView):
    def get(self, request):
        categories = CategoryBook.objects.all()
        serializer = CategoryBookSerializer(categories, many=True)
        return Response(serializer.data)


class CategoryBookCreateAPIView(APIView):
    permission_classes = [IsLibraryStaff]

    def post(self, request):
        serializer = CategoryBookSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class CategoryBookUpdateAPIView(APIView):
    permission_classes = [IsLibraryStaff]

    def put(self, request, pk):
        category = get_object_or_404(CategoryBook, pk=pk)
        serializer = CategoryBookSerializer(category, data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class CategoryBookDeleteAPIView(APIView):
    permission_classes = [IsLibraryStaff]

    def delete(self, request, pk):
        category = get_object_or_404(CategoryBook, pk=pk)
        category.delete()
        return Response({"detail": "Deleted"}, status=status.HTTP_204_NO_CONTENT)


# ---------- Book Views ----------

class BookListAPIView(APIView):
    def get(self, request):
        books = Book.objects.all()
        serializer = BookSerializer(books, many=True)
        return Response(serializer.data)


class BookCreateAPIView(APIView):
    permission_classes = [IsLibraryStaff]

    def post(self, request):
        serializer = BookSerializer(data=request.data)
        if serializer.is_valid():
            book = serializer.save()

            # 🔔 Yangi kitob haqida barcha mijozlarga bildirishnoma yaratamiz
            message = f"Yangi kitob qo‘shildi: {book.title_uz}"
            Notification.objects.bulk_create(
                [Notification(customer_id=cid, message=message)
                 for cid in Customer.objects.values_list("id", flat=True)],
                batch_size=1000,
            )

            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


from rest_framework.parsers import MultiPartParser, FormParser

class BookUpdateAPIView(APIView):
    permission_classes = [IsLibraryStaff]
    parser_classes = (MultiPartParser, FormParser)

    def patch(self, request, pk):
        book = get_object_or_404(Book, pk=pk)
        serializer = BookSerializer(book, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

class BookDeleteAPIView(APIView):
    permission_classes = [IsLibraryStaff]

    def delete(self, request, pk):
        book = get_object_or_404(Book, pk=pk)
        book.delete()
        return Response({"detail": "Kitob muvaffaqiyatli o‘chirildi."}, status=status.HTTP_200_OK)


class RandomBookListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        try:
            customer = user.customer_profile
            interest_list = customer.interest_list
        except Customer.DoesNotExist:
            # Agar profil yo'q bo‘lsa, random kitoblar chiqariladi
            books = list(Book.objects.all())
            random_books = random.sample(books, min(len(books), 20))
            serializer = BookSerializer(random_books, many=True)
            return Response(serializer.data)

        if interest_list:
            query = Q()
            for interest in interest_list:
                query |= Q(relation__icontains=interest)
            matched_books = Book.objects.filter(query).distinct()

            if matched_books.exists():
                books = list(matched_books)
                selected_books = random.sample(books, min(len(books), 20))
            else:
                # Agar qiziqishlar bo‘yicha hech narsa topilmasa, random kitoblar chiqariladi
                books = list(Book.objects.all())
                selected_books = random.sample(books, min(len(books), 20))
        else:
            # Agar qiziqishlar bo‘sh bo‘lsa, random kitoblar chiqariladi
            books = list(Book.objects.all())
            selected_books = random.sample(books, min(len(books), 20))

        serializer = BookSerializer(selected_books, many=True)
        return Response(serializer.data)
    
class BookDetailAPIView(APIView):
    def get(self, request, pk):
        book = get_object_or_404(Book, pk=pk)
        serializer = BookDetailSerializer(book)

        similar_books = []

        # --- 1. Title-ga yaqin kitoblar ---
        title_filter = Q()
        if book.title_uz:
            title_filter |= Q(title_uz__icontains=book.title_uz)
        if book.title_ru:
            title_filter |= Q(title_ru__icontains=book.title_ru)
        if book.title_en:
            title_filter |= Q(title_en__icontains=book.title_en)

        if title_filter:
            title_books_qs = Book.objects.filter(title_filter).exclude(id=book.id)
            title_books = list(title_books_qs)
            similar_books += title_books[:10]  # title-ga mos kitoblarni birinchi qo'shish

        # --- Agar 10 taga yetmagan bo'lsa, author bo'yicha qo'shish ---
        if len(similar_books) < 10:
            author_filter = Q()
            if book.creator_uz:
                author_filter |= Q(creator_uz=book.creator_uz)
            if book.creator_ru:
                author_filter |= Q(creator_ru=book.creator_ru)
            if book.creator_en:
                author_filter |= Q(creator_en=book.creator_en)

            if author_filter:
                author_books_qs = Book.objects.filter(author_filter).exclude(
                    id__in=[b.id for b in similar_books] + [book.id]
                )
                author_books = list(author_books_qs)
                remaining_slots = 10 - len(similar_books)
                similar_books += author_books[:remaining_slots]

        # --- Agar hali ham yetarli bo'lmasa, relation bo'yicha qo'shish ---
        if len(similar_books) < 10:
            relation_books_qs = Book.objects.filter(relation=book.relation).exclude(
                id__in=[b.id for b in similar_books] + [book.id]
            )
            relation_books = list(relation_books_qs)
            remaining_slots = 10 - len(similar_books)
            similar_books += relation_books[:remaining_slots]

        similar_books_serializer = BookShortSerializer(similar_books, many=True)

        return Response({
            "book": serializer.data,
            "similar_books": similar_books_serializer.data
        }, status=status.HTTP_200_OK)
##############################  BOOK RATING ###################################
class BookRatingCreateAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user

        # Foydalanuvchi Customer ekanligini tekshiramiz
        try:
            customer = user.customer_profile
        except Customer.DoesNotExist:
            return Response({'error': 'Faqat mijozlar baho bera oladi.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = BookRatingSerializer(data=request.data)
        if serializer.is_valid():
            book = serializer.validated_data['book']

            # Oldin baho berilganmi, tekshiramiz
            if BookRating.objects.filter(customer=customer, book=book).exists():
                return Response({'error': 'Siz bu kitobga allaqachon baho bergansiz.'}, status=status.HTTP_400_BAD_REQUEST)

            serializer.save(customer=customer)
            return Response({'message': 'Baho muvaffaqiyatli qo‘shildi.'}, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
from django.utils import timezone
from .uztranslit import UzTranslit
from .external import get_external_books


class CombinedBookList:
    """Mahalliy queryset + tashqi ro'yxatni bitta "virtual ro'yxat" sifatida ko'rsatadi.

    Paginator faqat kerakli bo'lakni so'raydi, shuning uchun barcha kitoblar
    xotiraga yuklanmaydi va serializatsiya qilinmaydi.
    """

    def __init__(self, local_books, external_items):
        self.local_books = local_books
        self.external_items = external_items
        self._local_count = None

    @property
    def local_count(self):
        if self._local_count is None:
            lb = self.local_books
            self._local_count = len(lb) if isinstance(lb, list) else lb.count()
        return self._local_count

    def __len__(self):
        return self.local_count + len(self.external_items)

    def __getitem__(self, index):
        if not isinstance(index, slice):
            raise TypeError("Faqat slice qo'llab-quvvatlanadi")
        start, stop, _ = index.indices(len(self))
        result = []
        if start < self.local_count:
            local_slice = self.local_books[start:min(stop, self.local_count)]
            result.extend(BookListSerializer(local_slice, many=True).data)
        ext_start = max(start - self.local_count, 0)
        ext_stop = max(stop - self.local_count, 0)
        result.extend(self.external_items[ext_start:ext_stop])
        return result


class AllBookListAPIView(APIView):
    permission_classes = []  # Allow public access

    def get(self, request):
        search = request.query_params.get('search', '').strip()
        category_id = request.query_params.get('category')
        min_rating = request.query_params.get('min_rating')
        ordering = request.query_params.get('ordering')

        # 1️⃣ Mahalliy bazadan olish
        books = Book.objects.annotate(avg_rating=Avg('ratings__rating'))

        if search:
            def is_cyrillic(text):
                return any('А' <= c <= 'я' or c in 'ЎўҒғҚқҲҳЁё' for c in text)

            if is_cyrillic(search):
                search = UzTranslit.to_latin(search)

            books = books.filter(
                Q(title__icontains=search) |
                Q(creator__icontains=search) |
                Q(subject__icontains=search) |
                Q(description__icontains=search)
            )

            # Qidiruv tarixini saqlash
            self._save_search_history(request, search, books.first())

        if category_id:
            books = books.filter(category_id=category_id)

        if min_rating:
            try:
                min_rating = float(min_rating)
                books = books.filter(avg_rating__gte=min_rating)
            except ValueError:
                return Response({'error': 'Rating raqam bo‘lishi kerak.'}, status=status.HTTP_400_BAD_REQUEST)

        # Tartiblash
        if ordering == 'random':
            books = list(books)
            random.shuffle(books)
        elif ordering == 'rating':
            books = books.order_by('avg_rating')
        elif ordering == '-rating':
            books = books.order_by('-avg_rating')
        else:
            books = books.order_by('-id')

        # 2️⃣ Tashqi API'dan ma’lumot (keshlangan — har so'rovda tashqi API kutilmaydi)
        external_data = get_external_books()
        if search:
            search_lower = search.lower()
            # Qidiruvni tashqi ma’lumotlarda ham bajarish
            external_data = [
                item for item in external_data
                if search_lower in " ".join([
                    str(item.get("title_uz", "")),
                    str(item.get("creator_uz", "")),
                    str(item.get("subject_uz", "")),
                    str(item.get("description_uz", "")),
                ]).lower()
            ]

        # 🔹 Ikkala manba birlashtiriladi (avval mahalliy, keyin tashqi) va sahifalanadi.
        # Faqat joriy sahifadagi kitoblar bazadan olinadi va serializatsiya qilinadi.
        combined_data = CombinedBookList(books, external_data)
        paginator = BookPagination()
        page = paginator.paginate_queryset(combined_data, request)
        return paginator.get_paginated_response(page)

    def _save_search_history(self, request, query, book=None):
        try:
            customer = None
            if request.user.is_authenticated and hasattr(request.user, 'customer_profile'):
                customer = request.user.customer_profile
            SearchHistory.objects.create(
                customer=customer,
                query=query,
                book=book,
                searched_at=timezone.now()
            )
        except Exception as e:
            print(f"Error saving search history: {str(e)}")




class BookLikeCreateAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        customer = get_object_or_404(Customer, user=request.user)
        book_id = request.data.get("book")

        if not book_id:
            return Response({"error": "Kitob ID jo'natilmagan."}, status=status.HTTP_400_BAD_REQUEST)

        book = get_object_or_404(Book, id=book_id)

        # oldin yoqtirilgan bo'lsa, error qaytaramiz
        if BookLike.objects.filter(customer=customer, book=book).exists():
            return Response({"error": "Bu kitob allaqachon yoqtirilgan."}, status=status.HTTP_400_BAD_REQUEST)

        book_like = BookLike.objects.create(customer=customer, book=book)
        serializer = BookLikeSerializer(book_like)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

# 📄 2. Yoqtirgan kitoblar ro'yxati
class BookLikeListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        customer = get_object_or_404(Customer, user=request.user)
        likes = BookLike.objects.filter(customer=customer)
        serializer = BookLikeSerializer(likes, many=True)
        return Response(serializer.data)

# ❌ 3. Yoqtirgan kitobni o'chirish
class BookLikeDeleteAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, book_id):
        customer = get_object_or_404(Customer, user=request.user)
        book = get_object_or_404(Book, id=book_id)

        like = BookLike.objects.filter(customer=customer, book=book).first()
        if not like:
            return Response({"error": "Bu kitob yoqtirilmagan."}, status=status.HTTP_404_NOT_FOUND)

        like.delete()
        return Response({"message": "Kitob yoqtirishlardan o'chirildi."}, status=status.HTTP_204_NO_CONTENT)
    








class BookDownloadAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, pk):
        try:
            book = Book.objects.get(pk=pk)
        except Book.DoesNotExist:
            raise Http404("Kitob topilmadi.")

        if not book.is_download_allowed:
            return Response({"detail": "Bu kitobni yuklab olishga ruxsat berilmagan."}, status=status.HTTP_403_FORBIDDEN)

        if not book.file:
            return Response({"detail": "Bu kitobda fayl mavjud emas."}, status=status.HTTP_404_NOT_FOUND)

        # Yuklab olish sonini oshirish
        book.download_count += 1
        book.save(update_fields=["download_count"])

        # Yuklab olish tarixini saqlash
        customer = None
        if request.user.is_authenticated:
            customer = getattr(request.user, 'customer_profile', None)

        DownloadHistory.objects.create(
            customer=customer,
            book=book,
            device_info=request.META.get('HTTP_USER_AGENT', '')  # Qurilma haqida info
        )

        return FileResponse(book.file.open(), as_attachment=True, filename=book.file.name.split("/")[-1])
    




class DownloadedBooksAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        customer = getattr(request.user, 'customer_profile', None)
        if not customer:
            return Response({"detail": "Foydalanuvchi aniqlanmadi."}, status=400)

        # Takrorlanmas kitoblar ro‘yxati
        downloaded_books = DownloadHistory.objects.filter(customer=customer).values_list("book", flat=True).distinct()

        # Kitoblarni yuklash
        from .models import Book
        books = Book.objects.filter(id__in=downloaded_books)

        serializer = BookSerializer(books, many=True, context={'request': request})
        return Response(serializer.data)
    



import concurrent.futures
import json
import logging
import os
import re

import fitz  # PyMuPDF
from django.conf import settings
from django.http import JsonResponse

logger = logging.getLogger(__name__)


class BookSearchLargeTextAPIView(APIView):
    """Kitoblar (PDF) ichidan matn qidirish.

    PDF matni birinchi marta ajratib olinadi va MEDIA_ROOT/book_text_cache/ ga
    saqlanadi; keyingi qidiruvlar PDF'ni qayta ochmaydi. Fayl almashtirilsa
    (hajmi yoki vaqti o'zgarsa) kesh avtomatik yangilanadi.
    """
    throttle_scope = "heavy_search"

    MIN_QUERY_LENGTH = 3
    MAX_QUERY_LENGTH = 200
    MAX_MATCHES_PER_BOOK = 20
    MAX_RESULTS = 50
    MAX_WORKERS = 4
    CACHE_DIR_NAME = "book_text_cache"

    def post(self, request):
        query = str(request.data.get('matn', '')).strip().lower()

        if not query:
            return JsonResponse({"error": "Qidirish matni kerak"}, status=400)
        if len(query) < self.MIN_QUERY_LENGTH:
            return JsonResponse({"error": f"Qidirish matni kamida {self.MIN_QUERY_LENGTH} ta belgidan iborat bo‘lishi kerak"}, status=400)
        if len(query) > self.MAX_QUERY_LENGTH:
            return JsonResponse({"error": f"Qidirish matni {self.MAX_QUERY_LENGTH} ta belgidan oshmasligi kerak"}, status=400)

        pattern = re.compile(re.escape(query), re.IGNORECASE)

        books = Book.objects.filter(
            Q(file__isnull=False) & ~Q(file="")
        ).only('id', 'title', 'creator', 'file').order_by('id')

        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.MAX_WORKERS) as executor:
            futures = {executor.submit(self.process_book, book, pattern): book.id for book in books}
            for future in concurrent.futures.as_completed(futures):
                result = future.result()
                if result:
                    results.append(result)

        results.sort(key=lambda r: r["id"])
        results = results[:self.MAX_RESULTS]
        return JsonResponse({"count": len(results), "results": results})

    # --- PDF matni keshi ---
    def _cache_path(self, book, file_path):
        stat = os.stat(file_path)
        cache_dir = os.path.join(settings.MEDIA_ROOT, self.CACHE_DIR_NAME)
        os.makedirs(cache_dir, exist_ok=True)
        return os.path.join(cache_dir, f"{book.id}_{int(stat.st_mtime)}_{stat.st_size}.json")

    def get_pages_text(self, book):
        file_path = book.file.path
        if not file_path.lower().endswith(".pdf"):
            return []

        cache_path = self._cache_path(book, file_path)
        if os.path.exists(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass  # buzilgan kesh — qayta yaratamiz

        with fitz.open(file_path) as doc:
            pages = [doc.load_page(i).get_text("text") for i in range(len(doc))]

        # Eski kesh fayllarini o'chirish va yangisini atomik yozish
        prefix = f"{book.id}_"
        cache_dir = os.path.dirname(cache_path)
        for name in os.listdir(cache_dir):
            if name.startswith(prefix) and os.path.join(cache_dir, name) != cache_path:
                try:
                    os.remove(os.path.join(cache_dir, name))
                except OSError:
                    pass
        tmp_path = f"{cache_path}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(pages, f, ensure_ascii=False)
        os.replace(tmp_path, cache_path)
        return pages

    def process_book(self, book, pattern):
        try:
            matches = []
            for page_num, text in enumerate(self.get_pages_text(book), start=1):
                for match in pattern.finditer(text):
                    matches.append({
                        "page": page_num,
                        "snippet": self.get_snippet(text, match.start(), match.end())
                    })
                    if len(matches) >= self.MAX_MATCHES_PER_BOOK:
                        break
                if len(matches) >= self.MAX_MATCHES_PER_BOOK:
                    break

            if matches:
                return {
                    "id": book.id,
                    "title": book.title,
                    "creator": book.creator,
                    "matches": matches
                }
        except Exception as e:
            logger.warning("PDF qidiruv xato: %s - %s", book.title, e)
        return None

    def get_snippet(self, text, start_idx, end_idx, context_length=120):
        """Get context around the match"""
        start = max(start_idx - context_length // 2, 0)
        end = min(end_idx + context_length // 2, len(text))
        return text[start:end].replace("\n", " ").strip()

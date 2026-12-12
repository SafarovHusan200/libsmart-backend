import base64
import io
import json
import re

import face_recognition
from django.db import transaction
from rest_framework import serializers

from .codes import check_code, issue_code, send_code_email
from .models import User, Customer, Notification


class InterestsField(serializers.ListField):
    """Ro'yxat qabul qiladi; bazadagi JSON/vergulli matnni ro'yxat qilib qaytaradi."""

    def __init__(self, **kwargs):
        kwargs.setdefault("child", serializers.CharField())
        kwargs.setdefault("required", False)
        super().__init__(**kwargs)

    def to_representation(self, data):
        return super().to_representation(Customer.parse_interests(data))


def decode_face_image(image_base64):
    """Base64 rasmni ochadi va (image_bytes, face_encoding_json) qaytaradi."""
    try:
        if "base64," in image_base64:
            image_base64 = image_base64.split("base64,")[1]
        image_base64 = re.sub(r'\s+', '', image_base64)
        image_bytes = base64.b64decode(image_base64)
        image_np = face_recognition.load_image_file(io.BytesIO(image_bytes))
        encodings = face_recognition.face_encodings(image_np)
    except Exception:
        raise serializers.ValidationError("Yuz rasmi noto‘g‘ri formatda yoki o‘qib bo‘lmadi.")

    if not encodings:
        raise serializers.ValidationError("Yuz aniqlanmadi.")

    return image_bytes, json.dumps(encodings[0].tolist())


class RegisterSerializer(serializers.ModelSerializer):
    # Customer uchun qo‘shimcha maydonlar
    birth_date = serializers.DateField()
    gender = serializers.CharField()
    language = serializers.CharField()
    state = serializers.CharField()
    region = serializers.CharField()
    education = serializers.CharField()
    occupation = serializers.CharField()
    interests = InterestsField()  # JSON list sifatida qabul qiladi

    # Tasdiqlash kodi emailga yuboriladi, shuning uchun email majburiy
    email = serializers.EmailField()

    # 🔹 Yuz rasmi (base64 formatda)
    image_base64 = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = [
            'phone', 'password', 'full_name', 'email',
            'birth_date', 'gender', 'language', 'state', 'region', 'education',
            'occupation', 'interests', 'image_base64'
        ]
        extra_kwargs = {
            'password': {'write_only': True},
        }

    def create(self, validated_data):
        # 🎯 Customer ma'lumotlarini ajratib olamiz
        customer_data = {
            key: validated_data.pop(key)
            for key in ['birth_date', 'gender', 'language', 'region', 'state', 'education', 'occupation']
        }
        # interests ni json tarzda string qilib saqlaymiz
        customer_data['interests'] = json.dumps(validated_data.pop('interests', []), ensure_ascii=False)

        password = validated_data.pop('password')
        image_base64 = validated_data.pop('image_base64')

        # ✅ Yuz encodingini bazaga yozishdan oldin olamiz
        _, face_encoding = decode_face_image(image_base64)

        # ✅ Foydalanuvchi, profil va email — bitta tranzaksiyada:
        # email yuborilmasa, foydalanuvchi ham yaratilmaydi (qayta urinish mumkin bo'ladi).
        with transaction.atomic():
            user = User.objects.create_user(password=password, role='customer', **validated_data)
            Customer.objects.create(user=user, face_encoding=face_encoding, **customer_data)
            code = issue_code(user)
            try:
                send_code_email(user, code, purpose="verify")
            except Exception:
                raise serializers.ValidationError(
                    {"email": ["Tasdiqlash kodini emailga yuborib bo‘lmadi. Email manzilini tekshiring."]}
                )

        return user


class VerifyCodeSerializer(serializers.Serializer):
    phone = serializers.CharField()
    sms_code = serializers.CharField()

    def validate(self, attrs):
        user = User.objects.filter(phone=attrs.get("phone")).first()
        if user is None:
            raise serializers.ValidationError("Telefon raqam yoki kod noto‘g‘ri.")

        ok, error = check_code(user, attrs.get("sms_code"))
        if not ok:
            raise serializers.ValidationError(error)

        user.is_verified = True
        user.save(update_fields=["is_verified"])
        return {"message": "Tasdiqlash muvaffaqiyatli yakunlandi."}


class ResendCodeSerializer(serializers.Serializer):
    phone = serializers.CharField()

    def validate(self, attrs):
        user = User.objects.filter(phone=attrs.get("phone")).first()
        if user is None or not user.email:
            raise serializers.ValidationError("Foydalanuvchi topilmadi.")
        if user.is_verified:
            raise serializers.ValidationError("Hisob allaqachon tasdiqlangan.")

        code = issue_code(user)
        try:
            send_code_email(user, code, purpose="verify")
        except Exception:
            raise serializers.ValidationError("Kodni emailga yuborib bo‘lmadi.")
        return {"message": "Yangi kod emailga yuborildi."}


class PasswordResetRequestSerializer(serializers.Serializer):
    phone = serializers.CharField()
    email = serializers.EmailField(required=False, allow_blank=True)

    def validate(self, attrs):
        user = User.objects.filter(phone=attrs.get("phone")).first()
        email = (attrs.get("email") or "").strip()

        # Email yuborilgan bo'lsa, u telefon egasining emailiga mos kelishi shart
        if user is None or (email and (user.email or "").lower() != email.lower()):
            raise serializers.ValidationError("Foydalanuvchi topilmadi.")
        if not user.email:
            raise serializers.ValidationError("Bu foydalanuvchiga email biriktirilmagan.")

        code = issue_code(user)
        try:
            send_code_email(user, code, purpose="reset")
        except Exception:
            raise serializers.ValidationError("Kodni emailga yuborib bo‘lmadi.")

        return {"message": "Kod emailga yuborildi."}


class PasswordResetConfirmSerializer(serializers.Serializer):
    phone = serializers.CharField()
    sms_code = serializers.CharField()
    new_password = serializers.CharField(min_length=6, write_only=True)

    def validate(self, attrs):
        user = User.objects.filter(phone=attrs.get("phone")).first()
        if user is None:
            raise serializers.ValidationError("Noto‘g‘ri kod yoki telefon raqam.")

        ok, error = check_code(user, attrs.get("sms_code"))
        if not ok:
            raise serializers.ValidationError(error)

        user.set_password(attrs.get("new_password"))
        # Kod emailga kelgani uchun email egaligi ham tasdiqlangan hisoblanadi
        user.is_verified = True
        user.save(update_fields=["password", "is_verified"])

        return {"message": "Parol muvaffaqiyatli tiklandi."}


class CustomerProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source='user.full_name')
    phone = serializers.CharField(source='user.phone')
    email = serializers.EmailField(source='user.email', allow_null=True)
    date_joined = serializers.DateTimeField(source='user.date_joined', read_only=True)
    # Frontend (profile sahifasi) matn kutadi va ", " bo'yicha bo'ladi
    interests = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = [
            'full_name',
            'phone',
            'email',
            'date_joined',  # 👈 qo‘shildi
            'birth_date',
            'gender',
            'language',
            'state',
            'region',
            'education',
            'occupation',
            'interests',
            "profile_image"
        ]

    def get_interests(self, obj):
        return ", ".join(obj.interest_list)


from django.core.files.base import ContentFile
class CustomerSerializer(serializers.ModelSerializer):
    interests = InterestsField()
    image_base64 = serializers.CharField(write_only=True, required=False)

    class Meta:
        model = Customer
        # face_encoding — biometrik ma'lumot: API orqali ko'rsatilmaydi va o'zgartirilmaydi
        fields = [
            'birth_date', 'gender', 'language', 'state', 'region',
            'education', 'occupation', 'interests', "profile_image", "image_base64"
        ]

    def update(self, instance, validated_data):
        # 🔹 interests ni JSON string qilib saqlaymiz
        if "interests" in validated_data:
            validated_data["interests"] = json.dumps(validated_data.get("interests", []), ensure_ascii=False)

        # 🔹 agar rasm base64 yuborilgan bo‘lsa — yuz encodingi faqat server tomonida hisoblanadi
        image_base64 = validated_data.pop("image_base64", None)
        if image_base64:
            image_bytes, face_encoding = decode_face_image(image_base64)
            instance.face_encoding = face_encoding
            instance.profile_image.save(
                f"profile_{instance.id}.jpg",
                ContentFile(image_bytes),
                save=False
            )

        # 🔹 qolgan maydonlarni yangilash
        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        instance.save()
        return instance

from app_book.models import SearchHistory
from app_book.serializers import BookDetailSerializer
class SearchHistorySerializer(serializers.ModelSerializer):
    book = BookDetailSerializer(read_only=True)  # To‘liq kitob ma’lumotlarini qo‘shamiz

    class Meta:
        model = SearchHistory
        fields = ['id', 'query', 'searched_at', 'book']


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ['id', 'message', 'created_at', 'is_read']
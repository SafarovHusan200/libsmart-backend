import json

from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin, BaseUserManager
from django.db import models
from django.utils import timezone

class UserManager(BaseUserManager):
    def create_user(self, phone, password=None, **extra_fields):
        if not phone:
            raise ValueError("Telefon raqam kiritilishi shart")
        extra_fields.setdefault('is_active', True)
        user = self.model(phone=phone, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        return self.create_user(phone, password, **extra_fields)

class User(AbstractBaseUser, PermissionsMixin):
    username = None  # <=== BU YERGA QO‘SHING

    ROLE_CHOICES = (
        ('admin', 'Admin'),
        ('customer', 'Mijoz'),
        ('director', 'Direktor'),
        ('employee', 'Xodim'),
    )
 
    phone = models.CharField("Telefon raqam", max_length=20, unique=True)
    email = models.EmailField("Email", null=True, blank=True)
    full_name = models.CharField("F.I.O.", max_length=255)
    role = models.CharField("Rol", max_length=20, choices=ROLE_CHOICES, default='customer')
    
    is_active = models.BooleanField("Faolmi", default=True)
    is_staff = models.BooleanField("Staff huquqi", default=False)
    date_joined = models.DateTimeField("Ro'yxatdan o'tgan sana", default=timezone.now)

    # Verification
    sms_code = models.CharField("Tasdiqlash kodi", max_length=6, blank=True, null=True)
    sms_code_sent_at = models.DateTimeField("Kod yuborilgan vaqt", blank=True, null=True)
    sms_code_attempts = models.PositiveSmallIntegerField("Kodni kiritish urinishlari", default=0)
    is_verified = models.BooleanField("Tasdiqlangan", default=False)

    USERNAME_FIELD = 'phone'
    REQUIRED_FIELDS = []

    objects = UserManager()

    def __str__(self):
        return f"{self.full_name} ({self.role})"

    class Meta:
        verbose_name = "Foydalanuvchi"
        verbose_name_plural = "Foydalanuvchilar"


class Customer(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='customer_profile', verbose_name="Foydalanuvchi")
    birth_date = models.DateField("Tug‘ilgan sana")
    gender = models.CharField("Jinsi", max_length=20)
    language = models.CharField("Tili", max_length=20)
    state = models.CharField("Yashash davlat", max_length=255)
    region = models.CharField("Yashash hududi", max_length=255)
    education = models.CharField("Ta’lim darajasi", max_length=50)
    occupation = models.CharField("Kasbi", max_length=255)
    interests = models.TextField("Qiziqishlari", blank=True)
    face_encoding = models.TextField("Yuz vektori (128 float)", blank=True, null=True)
    profile_image =  models.ImageField(upload_to="IMAGE/profile_image/",  blank=True, null=True)


    def __str__(self):
        return f"{self.user.full_name} - Customer"

    @staticmethod
    def parse_interests(value):
        """Qiziqishlarni ro'yxat sifatida qaytaradi.

        Bazada JSON ('["fizika", "tarix"]') yoki eski vergulli format
        ('fizika, tarix') bo'lishi mumkin — ikkalasi ham qo'llab-quvvatlanadi.
        """
        if not value:
            return []
        if isinstance(value, (list, tuple)):
            items = value
        else:
            text = str(value).strip()
            try:
                decoded = json.loads(text)
                items = decoded if isinstance(decoded, list) else [decoded]
            except (ValueError, TypeError):
                items = text.split(",")
        return [str(item).strip() for item in items if str(item).strip()]

    @property
    def interest_list(self):
        return self.parse_interests(self.interests)

    class Meta:
        verbose_name = "Mijoz"
        verbose_name_plural = "Mijozlar"



class Notification(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="notifications")
    message = models.TextField("Xabar matni")
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False, verbose_name="O'qilganmi?")

    class Meta:
        verbose_name = "Bildirishnoma"
        verbose_name_plural = "Bildirishnomalar"

    def __str__(self):
        return f"{self.customer.user.username} - {self.message[:30]}"

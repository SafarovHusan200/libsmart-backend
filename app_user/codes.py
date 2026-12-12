"""Tasdiqlash / parol tiklash kodlarini yaratish, yuborish va tekshirish."""
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

CODE_TTL = timedelta(minutes=15)
MAX_ATTEMPTS = 5

_CODE_FIELDS = ["sms_code", "sms_code_sent_at", "sms_code_attempts"]


def issue_code(user):
    """Yangi 6 xonali kod yaratadi va foydalanuvchiga saqlaydi."""
    code = f"{secrets.randbelow(10**6):06d}"
    user.sms_code = code
    user.sms_code_sent_at = timezone.now()
    user.sms_code_attempts = 0
    user.save(update_fields=_CODE_FIELDS)
    return code


def _clear_code(user):
    user.sms_code = None
    user.sms_code_sent_at = None
    user.sms_code_attempts = 0
    user.save(update_fields=_CODE_FIELDS)


def check_code(user, code):
    """Kodni tekshiradi. (True, None) yoki (False, xato_matni) qaytaradi.

    Muvaffaqiyatli bo'lsa yoki kod yaroqsiz holga kelsa, kod o'chiriladi.
    """
    if not user.sms_code or not user.sms_code_sent_at:
        return False, "Kod topilmadi. Iltimos, yangi kod so‘rang."

    if timezone.now() - user.sms_code_sent_at > CODE_TTL:
        _clear_code(user)
        return False, "Kod muddati tugagan. Iltimos, yangi kod so‘rang."

    if user.sms_code_attempts >= MAX_ATTEMPTS:
        _clear_code(user)
        return False, "Urinishlar soni tugadi. Iltimos, yangi kod so‘rang."

    if not secrets.compare_digest(str(user.sms_code), str(code or "").strip()):
        user.sms_code_attempts += 1
        user.save(update_fields=["sms_code_attempts"])
        return False, "Telefon raqam yoki kod noto‘g‘ri."

    _clear_code(user)
    return True, None


def send_code_email(user, code, purpose="verify"):
    """Kodni foydalanuvchi emailiga yuboradi. Xato bo'lsa exception ko'taradi."""
    if purpose == "reset":
        subject = "🔐 Parolni tiklash"
        text_content = f"Parolni tiklash kodingiz: {code}"
        html_content = f"""
        <html><body>
        <div style="font-family:Arial;padding:20px;background:#fff;border-radius:10px">
        <h3>Parolni tiklash uchun kod:</h3>
        <div style="font-size:30px;color:#d9534f;text-align:center;margin:20px 0;">{code}</div>
        <p style="color:#777">Kod 15 daqiqa amal qiladi.</p>
        </div></body></html>
        """
    else:
        subject = "📩 Ro‘yxatdan o‘tish uchun tasdiqlash kodi"
        text_content = f"Sizning tasdiqlash kodingiz: {code}"
        html_content = f"""
        <html><body>
        <div style="font-family:Arial;padding:20px;background:#fff;border-radius:10px">
        <h3 style="color:#333">📚 Kutubxonaga hush kelibsiz!</h3>
        <p style="font-size:16px;color:#555">
        Hurmatli <strong>{user.full_name}</strong>, quyidagi tasdiqlash kodini kiriting:</p>
        <div style="font-size:30px;color:#1a73e8;text-align:center;margin:20px 0;">{code}</div>
        <p style="color:#777">Kod 15 daqiqa amal qiladi.</p>
        </div></body></html>
        """

    msg = EmailMultiAlternatives(subject, text_content, settings.DEFAULT_FROM_EMAIL, [user.email])
    msg.attach_alternative(html_content, "text/html")
    msg.send()

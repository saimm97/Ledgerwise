import io
import uuid

from django import forms
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_AVATAR_BYTES = 3 * 1024 * 1024
AVATAR_SIZE = 256


class AvatarForm(forms.Form):
    """A profile picture. The upload is decoded and re-saved as a small square JPEG, so only a real image is kept."""
    picture = forms.FileField(label="Profile picture")

    def clean_picture(self):
        upload = self.cleaned_data["picture"]
        if upload.size > MAX_AVATAR_BYTES:
            raise forms.ValidationError("Please choose a picture smaller than 3 MB.")
        try:
            image = Image.open(upload)
            image.load()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
            raise forms.ValidationError("That file is not a picture we can read. Use a JPG, PNG or WebP image.")
        image = ImageOps.exif_transpose(image).convert("RGB")
        image = ImageOps.fit(image, (AVATAR_SIZE, AVATAR_SIZE))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=88)
        return ContentFile(buffer.getvalue(), name=f"avatar-{uuid.uuid4().hex[:10]}.jpg")

    def save(self, user):
        old = user.avatar.name if user.avatar else ""
        user.avatar.save(f"{user.pk}-{self.cleaned_data['picture'].name}", self.cleaned_data["picture"], save=False)
        user.save(update_fields=["avatar"])
        if old and old != user.avatar.name:
            user.avatar.storage.delete(old)

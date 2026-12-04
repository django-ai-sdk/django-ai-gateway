from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import TextField, Value
from django.db.models.functions import Cast

from django_ai_gateway.audit import record_command
from django_ai_gateway.fields import UNREADABLE, get_fernet
from django_ai_gateway.models import ProjectProvider


class Command(BaseCommand):
    help = (
        "Re-encrypt every provider key with the newest key in GATEWAY_FERNET_KEYS. Order: add the "
        "new key first in GATEWAY_FERNET_KEYS for both proxy and dashboard, restart them, rotate, then "
        "remove the old key."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        fernet = get_fernet()
        unreadable = [
            str(row)
            for row in ProjectProvider.objects.select_related("project", "provider")
            if row.api_key is UNREADABLE
        ]
        if unreadable:
            raise CommandError(
                "These keys cannot be decrypted with GATEWAY_FERNET_KEYS, so nothing was rotated: "
                f"{', '.join(unreadable)}. Keep the old Fernet key in the list until rotation is done."
            )
        with transaction.atomic():
            stored = (
                ProjectProvider.objects.select_for_update()
                .exclude(api_key="")
                .annotate(ciphertext=Cast("api_key", TextField()))
                .values_list("pk", "ciphertext")
            )
            rotated = 0
            for pk, ciphertext in stored:
                new_ciphertext = fernet.rotate(ciphertext.encode()).decode()
                ProjectProvider.objects.filter(pk=pk).update(
                    api_key=Value(new_ciphertext, output_field=TextField())
                )
                rotated += 1
        record_command("rotate_keys", changes={"provider keys re-encrypted": [None, rotated]})
        self.stdout.write(f"Re-encrypted {rotated} provider keys.")

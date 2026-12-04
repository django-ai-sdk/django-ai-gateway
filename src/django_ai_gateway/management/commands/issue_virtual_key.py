from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from django_ai_gateway.audit import record_command
from django_ai_gateway.models import Project


class Command(BaseCommand):
    help = "Issue a new virtual key for a project. Replaces the old key; prints the token once."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("project", help="Project slug")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            project = Project.objects.get(slug=options["project"])
        except Project.DoesNotExist:
            raise CommandError(f"No project {options['project']!r}.") from None
        previous = project.virtual_key_prefix
        token = project.issue_virtual_key()
        record_command(
            "issue_virtual_key",
            project,
            {
                "virtual key": [
                    f"vk_{previous}_…" if previous else None,
                    f"vk_{project.virtual_key_prefix}_…",
                ]
            },
        )
        self.stdout.write(token)

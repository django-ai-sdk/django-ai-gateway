from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import Count, Sum

from django_ai_gateway.models import Usage

GROUPS = {"project": "project__slug", "model": "model", "provider": "provider"}


class Command(BaseCommand):
    help = "Calls and tokens, grouped by project, model or provider."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--project", help="Only this project slug")
        parser.add_argument(
            "--since",
            type=lambda day: datetime.fromisoformat(day).replace(tzinfo=UTC),
            help="YYYY-MM-DD",
        )
        parser.add_argument("--by", choices=GROUPS, default="project")

    def handle(self, *args: Any, **options: Any) -> None:
        rows = Usage.objects.all()
        if options["project"]:
            rows = rows.filter(project__slug=options["project"])
        if options["since"]:
            rows = rows.filter(started_at__gte=options["since"])
        group = GROUPS[options["by"]]
        totals = (
            rows.values(group)
            .annotate(
                calls=Count("pk"),
                input_tokens=Sum("input_tokens"),
                output_tokens=Sum("output_tokens"),
            )
            .order_by(group)
        )
        self.stdout.write(f"{options['by']:<40} {'calls':>8} {'input':>12} {'output':>12}")
        for row in totals:
            self.stdout.write(
                f"{row[group]:<40} {row['calls']:>8} {row['input_tokens'] or 0:>12} {row['output_tokens'] or 0:>12}"
            )

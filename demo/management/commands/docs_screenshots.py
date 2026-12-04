from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.db.models import Q
from django.test import Client, override_settings
from django_ai_gateway.models import AuditEvent, AuditSource, Project, Provider

MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
NO_MOTION = (
    "<style>*,*::before,*::after{transition:none!important;animation:none!important}</style>"
)


class Command(BaseCommand):
    help = "Screenshot the dashboard pages for the docs. Run it on a seeded database."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--out", default="docs/content/screenshots")
        parser.add_argument("--chrome", default=os.environ.get("CHROME", MAC_CHROME))
        parser.add_argument("--width", type=int, default=1440)
        parser.add_argument("--dark", action="store_true", help="Also take dark screenshots.")

    def handle(self, *args: Any, **options: Any) -> None:
        chrome = shutil.which(options["chrome"]) or options["chrome"]
        if not Path(chrome).exists():
            raise CommandError("Chrome not found. Pass --chrome or set CHROME.")
        if not Project.objects.filter(slug="molenwijk-transport").exists():
            raise CommandError("Run seed_demo first.")
        out = Path(options["out"])
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as html_dir:
            pages = self.render_pages(Path(html_dir))
            for name, (path, height) in pages.items():
                themes = (("", 1), ("-dark", 0)) if options["dark"] else (("", 1),)
                for suffix, scheme in themes:
                    target = out / f"{name}{suffix}.png"
                    subprocess.run(
                        [
                            chrome,
                            "--headless=new",
                            "--disable-gpu",
                            "--hide-scrollbars",
                            "--force-device-scale-factor=2",
                            f"--blink-settings=preferredColorScheme={scheme}",
                            f"--window-size={options['width']},{height}",
                            f"--screenshot={target.resolve()}",
                            path.as_uri(),
                        ],
                        check=True,
                        capture_output=True,
                    )
                    self.stdout.write(str(target))

    def render_pages(self, html_dir: Path) -> dict[str, tuple[Path, int]]:
        support = Project.objects.get(slug="molenwijk-transport")
        sovereign = Provider.objects.get(slug="sovereign")
        pages = {
            "overview": ("/?range=7d", 1340),
            "project-overview": (f"/projects/{support.pk}/", 1080),
            "project-providers": (f"/projects/{support.pk}/?tab=providers", 760),
            "project-models": (f"/projects/{support.pk}/?tab=models", 900),
            "project-limits": (f"/projects/{support.pk}/?tab=limits", 820),
            "provider": (f"/providers/{sovereign.pk}/", 1180),
            "usage": ("/usage/", 1000),
            "audit": ("/audit/", 760),
        }
        static_root = Path(finders.find("gateway/css/app.css") or "").parents[2]
        rendered = {}
        with (
            override_settings(
                GATEWAY_REQUIRE_MFA=False,
                GATEWAY_PUBLIC_URL="https://gateway.example.com",
                ALLOWED_HOSTS=["testserver"],
                SECURE_SSL_REDIRECT=False,
            ),
            transaction.atomic(),
        ):
            user = User.objects.create_superuser("docs", "", None)
            client = Client()
            client.force_login(user)
            AuditEvent.objects.filter(Q(source=AuditSource.COMMAND) | Q(actor=user)).delete()
            for name, (url, height) in pages.items():
                response = client.get(url)
                if response.status_code != 200:
                    raise CommandError(f"{url} answered {response.status_code}.")
                html = response.content.decode()
                html = html.replace(f'="{settings.STATIC_URL}', f'="{static_root.as_uri()}/')
                html = html.replace('="/static/', f'="{static_root.as_uri()}/')
                html = html.replace("</head>", f"{NO_MOTION}</head>", 1)
                path = html_dir / f"{name}.html"
                path.write_text(html)
                rendered[name] = (path, height)
            transaction.set_rollback(True)
        return rendered

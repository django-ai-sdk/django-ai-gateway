from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from django.db import close_old_connections
from django.db.models import Count, Max

from django_ai_gateway.fields import UNREADABLE
from django_ai_gateway.models import (
    Alias,
    Endpoint,
    Project,
    ProjectParameters,
    ProjectProvider,
    Provider,
)
from django_ai_gateway.utils import hash_token

if TYPE_CHECKING:
    from collections.abc import Mapping

log = logging.getLogger("gateway")

CONFIG_MODELS = (Provider, Endpoint, Alias, Project, ProjectProvider, ProjectParameters)
NO_PARAMETERS: Mapping[str, tuple[Mapping[str, object], ...]] = MappingProxyType({})

type Fingerprint = tuple[tuple[int, object], ...]


@dataclass(frozen=True, slots=True)
class EndpointView:
    base_url: str
    auth_scheme: str


@dataclass(frozen=True, slots=True)
class ProjectView:
    id: int
    slug: str
    virtual_key_prefix: str
    provider: str
    api_key: str = field(repr=False)
    endpoints: Mapping[str, EndpointView]
    aliases: Mapping[str, str]
    max_tokens_per_month: int | None = None
    max_tokens_per_day: int | None = None
    max_requests_per_minute: int | None = None
    max_open_streams: int | None = None
    parameters: Mapping[str, tuple[Mapping[str, object], ...]] = NO_PARAMETERS

    def get_endpoint(self, api_style: str) -> EndpointView | None:
        return self.endpoints.get(api_style)

    def get_provider_model(self, model: str) -> str:
        return self.aliases.get(model, model)

    def get_parameters(self, model: str) -> tuple[Mapping[str, object], ...]:
        return self.parameters.get(model, ())


@dataclass(frozen=True, slots=True)
class Snapshot:
    projects_by_key_hash: Mapping[str, ProjectView]

    def get_project(self, token: str) -> ProjectView | None:
        return self.projects_by_key_hash.get(hash_token(token)) if token else None


EMPTY_SNAPSHOT = Snapshot(MappingProxyType({}))


def build_snapshot() -> Snapshot:
    views = {}
    for project in _load_projects():
        connection = next(
            (
                row
                for row in project.project_providers.all()
                if row.provider_id == project.provider_id
            ),
            None,
        )
        if connection is None or connection.api_key is UNREADABLE:
            log.warning(
                "project %s: active provider not connected or its key unreadable; calls get 401",
                project.slug,
            )
            continue
        provider = project.provider
        key_hash = project.virtual_key_hash
        key_prefix = project.virtual_key_prefix
        # _load_projects already leaves these out; the checks narrow the types
        if provider is None or key_hash is None or key_prefix is None:
            continue
        own_parameters = {row.alias_id: row.parameters for row in project.model_parameters.all()}
        parameters = {}
        for alias in provider.aliases.all():
            patches = tuple(
                patch for patch in (alias.parameters, own_parameters.get(alias.pk)) if patch
            )
            if patches:
                parameters[alias.name] = patches
        views[key_hash] = ProjectView(
            id=project.pk,
            slug=project.slug,
            virtual_key_prefix=key_prefix,
            provider=provider.slug,
            api_key=connection.api_key,
            endpoints=MappingProxyType(
                {
                    row.api_style: EndpointView(row.base_url, row.auth_scheme)
                    for row in provider.endpoints.all()
                }
            ),
            aliases=MappingProxyType(
                {row.name: row.provider_model for row in provider.aliases.all()}
            ),
            max_tokens_per_month=project.max_tokens_per_month,
            max_tokens_per_day=project.max_tokens_per_day,
            max_requests_per_minute=project.max_requests_per_minute,
            max_open_streams=project.max_open_streams,
            parameters=MappingProxyType(parameters),
        )
    return Snapshot(MappingProxyType(views))


def _load_projects() -> list[Project]:
    return list(
        Project.objects.filter(
            disabled_at__isnull=True, virtual_key_hash__isnull=False, provider__isnull=False
        )
        .select_related("provider")
        .prefetch_related(
            "project_providers",
            "model_parameters",
            "provider__endpoints",
            "provider__aliases",
        )
    )


def get_config_fingerprint() -> Fingerprint:
    return tuple(
        tuple(model.objects.aggregate(count=Count("pk"), latest=Max("updated_at")).values())
        for model in CONFIG_MODELS
    )


class SnapshotStore:
    def __init__(self) -> None:
        self.current: Snapshot = EMPTY_SNAPSHOT
        self._fingerprint: Fingerprint | None = None
        self._last_error = ""

    def is_current(self, fingerprint: Fingerprint) -> bool:
        return fingerprint == self._fingerprint

    def get_changed_snapshot(self) -> tuple[Fingerprint, Snapshot] | None:
        close_old_connections()
        fingerprint = get_config_fingerprint()
        if self.is_current(fingerprint):
            return None
        return fingerprint, build_snapshot()

    async def arefresh(self) -> None:
        changed = await sync_to_async(self.get_changed_snapshot)()
        if changed is not None:
            self._fingerprint, self.current = changed
            log.info("snapshot rebuilt: %d projects", len(self.current.projects_by_key_hash))

    async def arun(self, interval: float = 1.0) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.arefresh()
                self._last_error = ""
            except Exception as error:
                if repr(error) != self._last_error:
                    self._last_error = repr(error)
                    log.exception("snapshot refresh failed, keeping the last good one")

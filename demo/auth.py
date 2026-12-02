from __future__ import annotations

from typing import TYPE_CHECKING, Any

from allauth.account.adapter import DefaultAccountAdapter, get_adapter
from allauth.account.forms import LoginForm
from allauth.account.internal.stagekit import clear_login
from allauth.mfa.adapter import DefaultMFAAdapter
from allauth.mfa.models import Authenticator
from allauth.mfa.webauthn.forms import AddWebAuthnForm
from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django_ai_gateway.forms import StyledFormMixin
from django_ai_gateway.views.base import is_staff

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest, HttpResponse

NOT_STAFF = "Only active staff accounts can sign in to the dashboard."
SECOND_FACTORS = [Authenticator.Type.WEBAUTHN, Authenticator.Type.TOTP]


def has_second_factor(user: AbstractBaseUser | AnonymousUser) -> bool:
    return user.is_authenticated and DefaultMFAAdapter().is_mfa_enabled(user, types=SECOND_FACTORS)


def needs_second_factor(user: AbstractBaseUser | AnonymousUser) -> bool:
    return settings.GATEWAY_REQUIRE_MFA and not has_second_factor(user)


class StaffAccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request: HttpRequest) -> bool:
        return False

    def pre_login(
        self, request: HttpRequest, user: AbstractBaseUser, **kwargs: Any
    ) -> HttpResponse | None:
        response = super().pre_login(request, user, **kwargs)
        if response is None and not is_staff(user):
            clear_login(request)
            messages.error(request, NOT_STAFF)
            return redirect("account_login")
        return response


class GatewayMFAAdapter(DefaultMFAAdapter):
    def get_public_key_credential_rp_entity(self) -> dict[str, str]:
        entity = super().get_public_key_credential_rp_entity()
        return {
            "id": settings.GATEWAY_WEBAUTHN_RP_ID or entity["id"],
            "name": settings.GATEWAY_WEBAUTHN_RP_NAME,
        }


class StaffLoginForm(StyledFormMixin, LoginForm):
    uses_password_manager = True

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        if self.user is not None and not is_staff(self.user):
            self.user = None
            raise get_adapter(self.request).validation_error("username_password_mismatch")
        return cleaned_data


class AddPasskeyForm(AddWebAuthnForm):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        passwordless = self.fields["passwordless"]
        passwordless.initial = True
        passwordless.label = "Passkey"
        passwordless.help_text = (
            "Sign in with this key alone. Your device asks for a fingerprint, face or PIN. "
            "Leave it off for a hardware key that only backs up your password."
        )


class SecondFactorMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_view(
        self, request: HttpRequest, view: Callable[..., Any], args: Any, kwargs: Any
    ) -> HttpResponse | None:
        match = request.resolver_match
        if (
            match is not None
            and match.namespace == "dashboard"
            and is_staff(request.user)
            and needs_second_factor(request.user)
        ):
            messages.warning(
                request, "Add a passkey or an authenticator app before using the dashboard."
            )
            return redirect("mfa_index")
        return None

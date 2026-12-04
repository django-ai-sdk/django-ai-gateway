from __future__ import annotations

from typing import Any, cast

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator

from django_ai_gateway.models import Alias, Endpoint, Project, ProjectProvider, Provider, Schema

IDENTIFIER_FIELDS = {"slug", "name", "provider_model", "base_url"}
CODE_ATTRS = {"spellcheck": "false", "autocapitalize": "off", "translate": "no"}
NO_PASSWORD_MANAGER = {
    "autocomplete": "off",
    "data-1p-ignore": "true",
    "data-lpignore": "true",
    "data-bwignore": "true",
    "data-form-type": "other",
}


def style_fields(form: forms.BaseForm) -> None:
    for name, field in form.fields.items():
        widget = field.widget
        if isinstance(widget, forms.RadioSelect):
            continue
        css = "select" if isinstance(widget, forms.Select) else "input"
        if not getattr(form, "uses_password_manager", False):
            widget.attrs.update(NO_PASSWORD_MANAGER)
        if isinstance(field, forms.IntegerField):
            widget.attrs.update(inputmode="numeric", placeholder="No limit")
            widget.attrs["data-width"] = "narrow"
        elif isinstance(field, forms.SlugField):
            widget.attrs.update(CODE_ATTRS)
            widget.attrs["data-width"] = "narrow"
            css += " font-mono"
        elif name in IDENTIFIER_FIELDS and not isinstance(
            form, NewProjectForm | ProjectNameForm | ProviderForm
        ):
            widget.attrs.update(CODE_ATTRS)
            css += " font-mono"
        widget.attrs["class"] = f"{widget.attrs.get('class', '')} {css}".strip()


class StyledFormMixin(forms.BaseForm):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        style_fields(self)


class StyledInlineFormSet(forms.BaseInlineFormSet):
    def add_fields(self, form: forms.ModelForm, index: int | None) -> None:
        super().add_fields(form, index)
        style_fields(form)
        for field in form.fields.values():
            if field.help_text:
                field.widget.attrs["placeholder"] = field.help_text.removeprefix("For example ")
                field.help_text = ""


API_KEY_CHARACTERS = RegexValidator(
    r"\A[\x21-\x7e]+\Z", "Paste the key without spaces, line breaks or other special characters."
)
ACTIVE_PROVIDER_NOT_CONNECTED = "Add this provider to the project first."


LIMIT_FIELDS = (
    "max_tokens_per_month",
    "max_tokens_per_day",
    "max_requests_per_minute",
    "max_open_streams",
)
COMPACT_MULTIPLIERS = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


class CompactIntegerField(forms.IntegerField):
    widget = forms.TextInput
    default_error_messages = {"invalid": "Enter a whole number, such as 400000 or 400K."}

    def to_python(self, value: Any) -> int | None:
        if isinstance(value, str):
            text = value.strip().lower().replace(",", "").replace("_", "").replace(" ", "")
            if text[-1:] in COMPACT_MULTIPLIERS:
                try:
                    number = float(text[:-1]) * COMPACT_MULTIPLIERS[text[-1]]
                    whole = int(number)
                except (ValueError, OverflowError):
                    raise ValidationError(self.error_messages["invalid"], code="invalid") from None
                if number != whole:
                    raise ValidationError(self.error_messages["invalid"], code="invalid")
                text = str(whole)
            value = text
        return super().to_python(value)

    def prepare_value(self, value: Any) -> Any:
        return f"{value:,}" if isinstance(value, int) else value


class NewProjectForm(StyledFormMixin, forms.ModelForm):
    provider = forms.ModelChoiceField(
        queryset=Provider.objects.order_by("name"),
        required=False,
        empty_label="Add one later",
        help_text="It becomes the active provider.",
    )
    api_key = forms.CharField(
        label="API key",
        required=False,
        widget=forms.PasswordInput(render_value=False),
        validators=[API_KEY_CHARACTERS],
        help_text="Leave empty if the provider needs no key.",
    )

    class Meta:
        model = Project
        fields = ["name", "slug"]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["name"].error_messages["required"] = "Enter a name, for example Acme web."
        self.fields["slug"].error_messages |= {
            "required": "Enter a slug: lowercase letters, numbers and hyphens.",
            "invalid": "Use only lowercase letters, numbers, hyphens and underscores.",
        }
        self.fields["slug"].help_text = "Can't be changed later."
        self.fields["api_key"].widget.attrs.update(
            placeholder="Paste the provider key…", spellcheck="false"
        )

    def save(self, commit: bool = True) -> Project:
        project = super().save(commit=False)
        provider = self.cleaned_data["provider"]
        project.provider = provider
        project.save()
        if provider is not None:
            project.project_providers.create(
                provider=provider, api_key=self.cleaned_data["api_key"]
            )
        return project


class ProjectLimitsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Project
        fields = list(LIMIT_FIELDS)
        field_classes = dict.fromkeys(LIMIT_FIELDS, CompactIntegerField)
        labels = {
            "max_tokens_per_month": "tokens per month",
            "max_tokens_per_day": "tokens per day",
            "max_requests_per_minute": "requests per minute",
            "max_open_streams": "answers streaming at once",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in LIMIT_FIELDS:
            field = self.fields[name]
            field.required = False
            field.help_text = ""
            field.widget.attrs["placeholder"] = "For example 400K"
            self.fields[f"{name}_on"] = forms.BooleanField(
                required=False,
                initial=getattr(self.instance, name) is not None,
                widget=forms.CheckboxInput(
                    attrs={"role": "switch", "class": "input", "aria-label": f"Limit {field.label}"}
                ),
            )

    def clean(self) -> dict[str, Any]:
        super().clean()
        cleaned_data = self.cleaned_data
        for name in LIMIT_FIELDS:
            if not cleaned_data.get(f"{name}_on"):
                cleaned_data[name] = None
                # Django skips fields missing from the POST; an off switch must still clear it.
                setattr(self.instance, name, None)
            elif cleaned_data.get(name) is None and name not in self.errors:
                self.add_error(name, "Enter a number, or switch this limit off.")
        return cleaned_data


class ProjectNameForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name"]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["name"].error_messages["required"] = "Enter a name, for example Acme web."


class ConnectProviderForm(StyledFormMixin, forms.ModelForm):
    api_key = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        validators=[API_KEY_CHARACTERS],
    )
    make_active = forms.BooleanField(required=False, label="Make it the active provider")

    class Meta:
        model = ProjectProvider
        fields = ["provider", "api_key"]
        labels = {"api_key": "API key"}

    def __init__(self, *args: Any, project: Project, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.project = project
        provider = cast("forms.ModelChoiceField", self.fields["provider"])
        provider.queryset = Provider.objects.exclude(projects=project)
        provider.empty_label = None
        self.fields["api_key"].help_text = "Leave empty if the provider needs no key."
        self.fields["api_key"].widget.attrs.update(
            placeholder="Paste the provider key…", spellcheck="false"
        )
        self.fields["make_active"].initial = project.provider_id is None

    def save(self, commit: bool = True) -> ProjectProvider:
        self.instance.project = self.project
        connection = super().save(commit)
        if self.cleaned_data["make_active"]:
            self.project.provider = connection.provider
            self.project.save(update_fields=["provider", "updated_at"])
        return connection


class ReplaceKeyForm(StyledFormMixin, forms.Form):
    api_key = forms.CharField(
        label="New API key",
        widget=forms.PasswordInput(render_value=False),
        validators=[API_KEY_CHARACTERS],
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["api_key"].widget.attrs.update(
            placeholder="Paste the new key…", spellcheck="false"
        )


class ProviderForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Provider
        fields = ["name", "slug"]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["slug"]


class ChoiceGroup(forms.RadioSelect):
    template_name = "gateway/widgets/choice_group.html"

    def __init__(self, label: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.label = label

    def get_context(self, name: str, value: Any, attrs: dict[str, Any] | None) -> dict[str, Any]:
        context = super().get_context(name, value, attrs)
        context["widget"]["label"] = self.label
        return context


class EndpointForm(forms.ModelForm):
    schema = forms.ChoiceField(
        choices=Schema.choices,
        widget=ChoiceGroup("API style"),
        label="API style",
    )

    class Meta:
        model = Endpoint
        fields = ["schema", "base_url", "auth_scheme"]


EndpointFormSet = forms.inlineformset_factory(
    Provider,
    Endpoint,
    form=EndpointForm,
    formset=StyledInlineFormSet,
    fields=["schema", "base_url", "auth_scheme"],
    labels={"base_url": "Address", "auth_scheme": "Key goes in"},
    help_texts={"base_url": "For example https://openrouter.ai/api/v1"},
    extra=0,
    can_delete=True,
)

AliasFormSet = forms.inlineformset_factory(
    Provider,
    Alias,
    formset=StyledInlineFormSet,
    fields=["name", "provider_model"],
    labels={"name": "Name in your apps", "provider_model": "Model at this provider"},
    help_texts={
        "name": "For example sure-xs",
        "provider_model": "For example openai/gpt-oss-120b:nitro",
    },
    extra=0,
    can_delete=True,
)
